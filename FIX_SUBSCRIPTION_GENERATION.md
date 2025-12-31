# 订阅生成逻辑修复方案

## 问题诊断

### 当前状态
质量检查显示大量约束失败：
- **Gross Churn Rate**: 2-12%（目标 4-6%）
- **Net Churn Rate**: 3-10%（目标 0-3%）
- **M1 Retention**: 6-20%（目标 70-85%）
- **Active Base Stability**: 变化过大（目标 <5%）
- **Reconciliation**: 差异过大（目标 <0.5%）

### 根本原因
`generate_subscriptions()` 函数中的 `_determine_subscription_end()` **完全忽略了 `monthly_flows`**，而是随机生成订阅结束时间：

```python
# 当前实现（错误）
def _determine_subscription_end(...):
    # 简化实现：基于 churn 概率和 tenure 计算
    # 实际实现应该从 monthly_flows 中分配  ❌ 注释说应该，但没实现
    months_to_end = int(np.random.choice([1, 2, 3, 6, 12, 24], ...))  # 随机！
    subscription_end_ts = subscription_start_ts + timedelta(days=months_to_end * 30)
```

这导致：
1. 实际 churn 数量 ≠ 目标 churn 数量（`monthly_flows['churned_at_end']`）
2. 无法满足硬约束（Gross/Net Churn Rate）
3. 无法满足对账公式（Reconciliation）

---

## 修复策略

### 核心思路：两阶段生成

**阶段 1：生成所有订阅（初始状态为 ongoing）**
- 为每个用户生成首次订阅
- 所有订阅初始 `subscription_end_ts = None`（ongoing）

**阶段 2：按月份分配 churn（基于 monthly_flows）**
- 遍历每个月份
- 从 `monthly_flows[month]` 获取目标 churn 数量
- 找到该月月初活跃的候选用户
- 使用 `constraint_solver.allocate_churn_users()` 选择 churn 用户
- 设置这些用户的订阅结束时间为该月内

### 关键设计点

1. **Churn 分配时机**
   - 必须在订阅生成之后，因为需要知道哪些用户在该月活跃
   - 必须在 `subscription_monthly` 生成之前，因为快照需要准确的结束时间

2. **候选用户池**
   - 对于月份 M，候选用户 = 在 M 月初 `paid_active_at_month_start = True` 的用户
   - 需要排除已经 churn 的用户（避免重复分配）

3. **订阅结束时间分配**
   - 目标 churn 数量 = `monthly_flows[month]['churned_at_end']`
   - 使用 `constraint_solver.allocate_churn_users()` 选择用户（考虑 tenure、engagement、binding）
   - 设置 `subscription_end_ts` 为该月内的随机时间点

4. **多订阅处理**
   - 如果用户有多个订阅，只对主订阅（或最早结束的订阅）设置结束时间
   - 或者：对每个订阅独立处理，但确保用户级 churn 数量匹配

---

## 实现步骤

### Step 1: 重构 `generate_subscriptions()`

**当前结构：**
```python
def generate_subscriptions(users, dim_plan, config, monthly_flows):
    subscriptions = []
    for user in users:
        # 生成订阅
        subscription_end_ts = _determine_subscription_end(...)  # ❌ 随机
        subscriptions.append({...})
    return pd.DataFrame(subscriptions)
```

**新结构：**
```python
def generate_subscriptions(users, dim_plan, config, monthly_flows):
    # 阶段 1: 生成所有订阅（初始为 ongoing）
    subscriptions = _generate_initial_subscriptions(users, dim_plan, config)
    
    # 阶段 2: 按月份分配 churn
    subscriptions = _allocate_churns_by_month(
        subscriptions, users, monthly_flows, config
    )
    
    return subscriptions
```

### Step 2: 实现 `_generate_initial_subscriptions()`

```python
def _generate_initial_subscriptions(users, dim_plan, config):
    """
    生成所有用户的初始订阅（所有订阅都是 ongoing）
    """
    subscriptions = []
    subscription_id_counter = 1
    
    for _, user in users.iterrows():
        # 生成首次订阅
        plan_id = _select_plan(dim_plan, ...)
        subscription_start_ts = user['signup_ts'] + timedelta(days=...)
        
        subscriptions.append({
            'subscription_id': f"S{subscription_id_counter:08d}",
            'user_id': user['user_id'],
            'subscription_start_ts': subscription_start_ts,
            'subscription_end_ts': None,  # 初始为 ongoing
            'auto_renew_on': ...,
            ...
        })
        subscription_id_counter += 1
        
        # 多订阅场景（15% 用户）
        if np.random.random() < 0.15:
            # 生成第二个订阅（也是 ongoing）
            ...
    
    return pd.DataFrame(subscriptions)
```

### Step 3: 实现 `_allocate_churns_by_month()`

```python
def _allocate_churns_by_month(subscriptions, users, monthly_flows, config):
    """
    按月份分配 churn（基于 monthly_flows）
    """
    from src.utils.constraint_solver import ConstraintSolver
    from src.utils.time_utils import get_month_start, get_next_month_start
    
    constraint_solver = ConstraintSolver(config)
    subscriptions = subscriptions.copy()
    
    # 按月份遍历
    for month_str, flows in monthly_flows.items():
        month_start = datetime.strptime(month_str, '%Y-%m').replace(day=1)
        next_month_start = get_next_month_start(month_start)
        
        target_churned = flows['churned_at_end']
        if target_churned == 0:
            continue
        
        # 找到该月月初活跃的候选用户
        # 候选用户 = 在该月月初有活跃订阅的用户
        active_at_start = _get_active_users_at_month_start(
            subscriptions, month_start
        )
        
        if len(active_at_start) < target_churned:
            # 候选用户不足，记录警告
            print(f"Warning: Not enough active users in {month_str}: "
                  f"{len(active_at_start)} < {target_churned}")
            continue
        
        # 计算候选用户的 tenure、engagement、binding（用于分配权重）
        candidate_users = _enrich_candidate_users(
            active_at_start, users, subscriptions, month_start, config
        )
        
        # 使用 constraint_solver 选择 churn 用户
        churned_users = constraint_solver.allocate_churn_users(
            churned_at_end=target_churned,
            candidate_users=candidate_users,
            month_start=month_start
        )
        
        # 设置这些用户的订阅结束时间（在该月内）
        for user_id in churned_users['user_id']:
            user_subs = subscriptions[subscriptions['user_id'] == user_id]
            if len(user_subs) == 0:
                continue
            
            # 选择主订阅（或最早结束的订阅）
            primary_sub = _select_primary_subscription_for_churn(user_subs)
            
            # 设置结束时间（在该月内随机时间点）
            end_ts = month_start + timedelta(
                days=np.random.uniform(0, (next_month_start - month_start).days)
            )
            subscriptions.loc[
                subscriptions['subscription_id'] == primary_sub['subscription_id'],
                'subscription_end_ts'
            ] = to_la_time(end_ts)
            
            # 生成取消请求时间（提前 0-30 天）
            cancel_lead_days = np.random.randint(0, 31)
            cancel_ts = end_ts - timedelta(days=cancel_lead_days)
            subscriptions.loc[
                subscriptions['subscription_id'] == primary_sub['subscription_id'],
                'cancel_request_ts'
            ] = to_la_time(cancel_ts)
    
    return subscriptions
```

### Step 4: 实现辅助函数

```python
def _get_active_users_at_month_start(subscriptions, month_start):
    """
    获取在月份 M 月初活跃的用户列表
    """
    # 找到在 month_start 有活跃订阅的用户
    active_subs = subscriptions[
        (subscriptions['subscription_start_ts'] <= month_start) &
        (
            subscriptions['subscription_end_ts'].isna() |  # ongoing
            (subscriptions['subscription_end_ts'] > month_start)  # 还未结束
        )
    ]
    return active_subs['user_id'].unique()

def _enrich_candidate_users(active_user_ids, users, subscriptions, month_start, config):
    """
    为候选用户计算 tenure、engagement、binding（用于分配权重）
    """
    candidate_df = users[users['user_id'].isin(active_user_ids)].copy()
    
    # 计算 tenure（从首次订阅开始到 month_start）
    user_first_subs = subscriptions.groupby('user_id')['subscription_start_ts'].min()
    candidate_df['first_subscription_start'] = candidate_df['user_id'].map(user_first_subs)
    candidate_df['tenure_days'] = (
        month_start - candidate_df['first_subscription_start']
    ).dt.days
    
    # 分配 engagement_tier（简化：随机分配，后续可以基于实际 engagement 数据）
    engagement_tiers = config.generation_controls['engagement_model']['engagement_tiers']
    tier_names = list(engagement_tiers.keys())
    tier_probs = [tier['proportion'] for tier in engagement_tiers.values()]
    candidate_df['engagement_tier'] = np.random.choice(
        tier_names, size=len(candidate_df), p=tier_probs
    )
    
    # 分配 binding_level（基于 auto_renew_on）
    user_subs = subscriptions[subscriptions['user_id'].isin(active_user_ids)]
    user_auto_renew = user_subs.groupby('user_id')['auto_renew_on'].any()
    candidate_df['binding_level'] = candidate_df['user_id'].map(
        lambda uid: 'high' if user_auto_renew.get(uid, False) else 'low'
    )
    
    return candidate_df[['user_id', 'tenure_days', 'engagement_tier', 'binding_level']]

def _select_primary_subscription_for_churn(user_subs):
    """
    选择应该 churn 的订阅（主订阅或最早结束的订阅）
    """
    # 如果只有一个订阅，直接返回
    if len(user_subs) == 1:
        return user_subs.iloc[0]
    
    # 如果有多个订阅，选择主订阅（按优先级）
    # 优先级：paid > trial, long-term > monthly, higher tier > lower tier
    # 简化：选择 subscription_start_ts 最早的
    return user_subs.sort_values('subscription_start_ts').iloc[0]
```

---

## 代码改动清单

### 需要修改的文件

1. **`src/generators/subscriptions.py`**
   - [ ] 重构 `generate_subscriptions()` 为两阶段
   - [ ] 实现 `_generate_initial_subscriptions()`
   - [ ] 实现 `_allocate_churns_by_month()`
   - [ ] 实现 `_get_active_users_at_month_start()`
   - [ ] 实现 `_enrich_candidate_users()`
   - [ ] 实现 `_select_primary_subscription_for_churn()`
   - [ ] 删除或重构 `_determine_subscription_end()`（不再随机生成）

2. **`src/utils/constraint_solver.py`**
   - [ ] 确保 `allocate_churn_users()` 方法可用（已存在，检查是否需要调整）

3. **`run_pipeline.py`**
   - [ ] 确保 `monthly_flows` 正确传递给 `generate_subscriptions()`

---

## 测试验证

### 验证步骤

1. **运行数据生成**
   ```bash
   python run_pipeline.py --config configs/demo.yaml --seed 42 --skip-mysql
   ```

2. **运行质量检查**
   ```bash
   python scripts/sanity_check.py --data-dir ./output/s3 --config configs/demo.yaml
   ```

3. **验证指标**
   - ✅ Gross Churn Rate: 所有月份应在 4-6%
   - ✅ Net Churn Rate: 所有月份应在 0-3%
   - ✅ Active Base Stability: 所有月份变化应 <5%
   - ✅ Reconciliation: 所有月份差异应 <0.5%
   - ✅ M1 Retention: 应在 70-85%（需要额外验证）

### 预期结果

修复后，质量检查应该显示：
- **Gross Churn Rate**: ✅ 所有月份 PASS（4-6%）
- **Net Churn Rate**: ✅ 所有月份 PASS（0-3%）
- **Active Base Stability**: ✅ 所有月份 PASS（<5%）
- **Reconciliation**: ✅ 所有月份 PASS（<0.5%）

---

## 潜在问题和解决方案

### 问题 1: 候选用户不足
**场景**: 某月目标 churn 1000 人，但月初活跃用户只有 800 人

**解决方案**:
- 记录警告，churn 所有可用用户
- 或者：调整 `monthly_flows` 的计算逻辑，确保目标 churn 不超过可用用户数

### 问题 2: 多订阅用户的 churn 分配
**场景**: 用户有 2 个订阅，应该 churn 哪个？

**解决方案**:
- 优先 churn 主订阅（按优先级规则）
- 或者：churn 最早开始的订阅
- 确保用户级 churn 数量匹配（一个用户只 churn 一次）

### 问题 3: Reactivation 的影响
**场景**: 用户在某月 churn，但同月 reactivate

**解决方案**:
- Reactivation 在 Phase 7.5 生成，不影响 Phase 2 的 churn 分配
- 确保 reactivation 后生成的新订阅不影响已分配的 churn 数量

### 问题 4: 性能考虑
**场景**: 120K 用户 × 15 个月，需要遍历所有月份

**解决方案**:
- 使用向量化操作（已优化）
- 批量处理用户（按月份分组）
- 缓存中间结果（active users per month）

---

## 实施优先级

### Phase 1: 核心修复（必须）
1. 重构 `generate_subscriptions()` 为两阶段
2. 实现 `_allocate_churns_by_month()`
3. 实现辅助函数

### Phase 2: 优化和验证（重要）
1. 添加错误处理和警告
2. 性能优化（向量化）
3. 完整测试验证

### Phase 3: 增强功能（可选）
1. 支持多订阅场景的精细控制
2. 支持基于实际 engagement 数据的 churn 分配
3. 支持更复杂的 tenure curve 分配

---

## 时间估算

- **核心修复**: 2-3 小时
- **测试和调试**: 1-2 小时
- **优化和文档**: 1 小时
- **总计**: 4-6 小时

---

## 参考资料

- `src/utils/constraint_solver.py`: 约束求解器实现
- `src/generators/subscriptions.py`: 当前订阅生成逻辑
- `scripts/sanity_check.py`: 质量检查脚本
- `configs/demo.yaml`: 配置参数

