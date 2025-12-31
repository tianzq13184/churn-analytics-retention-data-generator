# Synthetic Data Generator for Subscription Churn Analytics

> **版本**: 1.0  
> **目标**: 生成 Apple TV 类订阅业务的合成数据，满足所有 Hard/Soft 约束和 KPI 要求

---

## 快速开始

### 1. 环境要求

```bash
Python 3.10+
pip install -r requirements.txt
```

### 2. 安装依赖

```bash
pip install numpy pandas pyarrow faker pyyaml sqlalchemy mysql-connector-python tqdm
```

### 3. 配置 MySQL（可选，如果只生成 S3 数据可跳过）

```bash
# 创建数据库
mysql -u root -p
CREATE DATABASE churn_analytics;
```

### 4. 运行数据生成

```bash
# 使用默认配置（最小 demo：120K 用户，15 个月）
python run_pipeline.py --config configs/demo.yaml --seed 42

# 使用自定义配置
python run_pipeline.py --config configs/custom.yaml --seed 42 --mysql-host localhost --mysql-user root --mysql-password your_password

# 只生成 S3 数据（跳过 MySQL）
python run_pipeline.py --config configs/demo.yaml --seed 42 --skip-mysql

# 指定输出目录
python run_pipeline.py --config configs/demo.yaml --seed 42 --output-dir ./output
```

### 5. 运行 Sanity-Check

```bash
# 检查所有约束
python scripts/sanity_check.py --data-dir ./output --config configs/demo.yaml

# 只检查 Hard Constraints
python scripts/sanity_check.py --data-dir ./output --config configs/demo.yaml --check-type hard

# 生成详细报告
python scripts/sanity_check.py --data-dir ./output --config configs/demo.yaml --output-report ./reports/sanity_report.html
```

---

## 目录结构

```
synthetic_data_generator/
├── configs/
│   ├── demo.yaml              # 最小 demo 配置（120K 用户，15 个月）
│   ├── production.yaml        # 生产级配置（5M 用户，18 个月）
│   └── controls.yaml          # 默认参数配置
├── src/
│   ├── config.py              # 配置加载与验证
│   ├── generators/
│   │   ├── __init__.py
│   │   ├── dim.py             # Phase 0: 维度表
│   │   ├── users.py           # Phase 1: 用户基础信息
│   │   ├── subscriptions.py   # Phase 2: 订阅生命周期
│   │   ├── billing.py         # Phase 3: 支付事件
│   │   ├── engagement.py      # Phase 5: 行为事件
│   │   ├── snapshots.py       # Phase 6/7: 月度快照
│   │   └── reactivation.py    # Phase 7.5: 回流生成
│   ├── writers/
│   │   ├── __init__.py
│   │   ├── mysql_writer.py    # MySQL 写入（热数据）
│   │   └── parquet_writer.py  # Parquet 写入（S3 模拟）
│   ├── validators/
│   │   ├── __init__.py
│   │   ├── hard_checks.py     # Hard Constraints 检查
│   │   ├── soft_checks.py     # Soft Constraints 检查
│   │   └── reconciliation.py  # 对账公式检查
│   └── utils/
│       ├── __init__.py
│       ├── time_utils.py      # 时间工具（时区、区间计算）
│       ├── constraint_solver.py  # 约束求解器（先定盘子再填事件）
│       └── data_estimator.py  # 数据量估算
├── scripts/
│   ├── sanity_check.py        # Sanity-Check 主脚本
│   └── estimate_size.py       # 数据量估算脚本
├── run_pipeline.py            # 主入口（按 phase 顺序执行）
├── requirements.txt           # Python 依赖
└── README.md                  # 本文档
```

---

## 配置说明

### 核心参数

| 参数 | 说明 | 默认值 |
|------|------|--------|
| `population.start_date` | 数据生成起始日期 | 2024-01-01 |
| `population.end_date` | 数据生成结束日期（**必须明确**） | 2025-08-01 |
| `population.total_users` | 总用户数 | 120000 |
| `churn_model.base_gross_churn_rate` | Gross Churn Rate | 0.05 (5%) |
| `reactivation_model.reactivation_base_rate` | Reactivation Rate | 0.15 (15%) |

### 时间锚点

所有"最近N天/月"的计算基于 `end_date` 参数：
- `recent_90_days_start = end_date - 90 days`
- `recent_6_months_start = end_date - 6 months`

### 多订阅重叠规则

```yaml
multi_subscription_model:
  allow_overlap: false  # 默认强制串行
  overlap_window_days: 2  # 允许重叠窗口（仅当 allow_overlap=true）
```

---

## 输出结构

### MySQL（热数据）

```
MySQL Database: churn_analytics
├── users (全量)
├── acquisition_attribution (全量)
├── subscriptions (全量)
├── billing_events (最近 90 天)
└── user_monthly_hot (最近 6 个月)
```

### S3（本地目录模拟）

```
./output/s3/
├── billing_events/
│   └── month=2024-01/
│       └── part-00000.parquet
├── subscription_monthly/
│   └── month=2024-01/
│       └── part-00000.parquet
├── user_monthly/
│   └── month=2024-01/
│       └── part-00000.parquet
├── user_events/
│   └── month=2024-01/
│       └── event_type=watch/
│           └── part-00000.parquet
└── user_watch_daily/
    └── month=2024-01/
        └── part-00000.parquet
```

---

## 约束求解策略

### 生成流程（先定盘子再填事件）

1. **Phase 7: 先生成月度 flows（满足硬约束）**
   - 计算 `ChurnedAtEnd(M) = Active Paid @Start(M) × base_gross_churn_rate`
   - 计算 `ReactivatedAndActiveAtEnd(M) = ChurnedAtEnd(M-1) × reactivation_base_rate`
   - 验证对账公式：`Active Paid @End(M) ≈ Active Paid @Start(M) + PaidAdds(M) - ChurnedAtEnd(M) + ReactivatedAndActiveAtEnd(M)`

2. **Phase 2/3: 下钻到订阅结束事件（使统计上匹配软约束）**
   - 从 `ChurnedAtEnd(M)` 用户池中选择 churn 用户（按 tenure/engagement/binding 分布）
   - 生成 `subscription_end_ts` 和 `billing_events`

3. **Phase 5: 下钻到 engagement 事件（使统计上匹配 Engagement → Churn）**
   - 为高/低 engagement 用户生成相应的 `watch_minutes`

### 自动诊断与调参

如果 Hard Constraint 检查失败，脚本会输出：
- 哪个月、哪个约束、差多少
- 自动调参建议（例如：`base_gross_churn_rate` 需要从 0.05 调整到 0.048）

---

## 数据量估算

运行估算脚本：

```bash
python scripts/estimate_size.py --config configs/demo.yaml
```

输出示例：
```
MySQL 估算: 10.5 GB (目标: ≤ 15 GB) ✅
S3 估算: 55 GB (目标: ≤ 100 GB) ✅
```

如果超限，脚本会自动建议降量策略。

---

## 故障排查

### 问题 1: Hard Constraint 检查失败

**症状**: `Gross Churn Rate` 不在 4-6% 区间内

**解决**:
1. 检查 `base_gross_churn_rate` 配置
2. 运行自动诊断：`python scripts/sanity_check.py --data-dir ./output --config configs/demo.yaml --diagnose`
3. 根据建议调整配置

### 问题 2: 对账公式差异 > 0.5%

**症状**: `Active Paid @End` 与 `Start + flows` 差异过大

**解决**:
1. 检查 Reactivation 生成逻辑
2. 检查多订阅场景下的状态聚合
3. 运行对账检查：`python scripts/sanity_check.py --data-dir ./output --check-type reconciliation`

### 问题 3: MySQL 存储超限

**症状**: MySQL 数据量 > 15 GB

**解决**:
1. 缩短 `billing_events` 保留窗口（从 90 天降到 60 天）
2. 缩短 `user_monthly_hot` 保留窗口（从 6 个月降到 3 个月）
3. 运行估算脚本验证：`python scripts/estimate_size.py --config configs/demo.yaml`

---

## 性能优化

### 批量写入

- MySQL: 使用 `bulk_insert_mappings`，每批 10000 条
- Parquet: 使用 `pyarrow.parquet.write_table`，每批 100000 条

### 内存优化

- 按月份分片生成，避免全量数据加载到内存
- 使用生成器（generator）而非列表（list）

### 并行化（可选）

- Phase 5 (engagement) 可以按用户并行生成
- Phase 6/7 (snapshots) 可以按月份并行生成

---

## 许可证

MIT License




