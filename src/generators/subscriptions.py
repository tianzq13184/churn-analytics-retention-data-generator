"""
Phase 2: 订阅生命周期生成器
生成 subscriptions（支持多订阅，明确 allow_overlap 开关）
"""
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import List, Dict, Optional
from src.utils.time_utils import to_la_time, is_in_month, get_next_month_start
from src.utils.constraint_solver import ConstraintSolver


def generate_subscriptions(
    users: pd.DataFrame,
    dim_plan: pd.DataFrame,
    config,
    monthly_flows: Dict[str, Dict]  # 月度 flows 盘子（从 constraint_solver 获取）
) -> pd.DataFrame:
    """
    生成订阅表（两阶段生成：先生成所有订阅，再按月份分配 churn）
    
    核心策略：先定月度 flows 盘子，再下钻到订阅结束事件
    
    Args:
        users: 用户表
        dim_plan: 计划维度表
        config: Config 对象
        monthly_flows: 月度 flows 字典 {month_start_str: {churned_at_end: int, ...}}
    
    Returns:
        DataFrame with columns: subscription_id, user_id, initial_plan_id, subscription_start_ts,
                                cancel_request_ts, subscription_end_ts, auto_renew_on, base_price_usd, discount_usd
    """
    np.random.seed(config.get('global_constants.random_seed', 42))
    
    # 阶段 1: 生成所有订阅（初始为 ongoing）
    subscriptions = _generate_initial_subscriptions(users, dim_plan, config)
    
    # 阶段 2: 按月份分配 churn（基于 monthly_flows）
    subscriptions = _allocate_churns_by_month(
        subscriptions, users, monthly_flows, config
    )
    
    return subscriptions


def _select_plan(dim_plan: pd.DataFrame, plan_term_dist: Dict[str, float]) -> str:
    """选择计划（满足 plan_term 分布）"""
    # 先按 term 选择
    term = np.random.choice(
        list(plan_term_dist.keys()),
        p=list(plan_term_dist.values())
    )
    
    # 再按 tier 选择（均匀分布）
    available_plans = dim_plan[dim_plan['plan_term'] == term]
    if len(available_plans) == 0:
        # Fallback: 选择第一个计划
        return dim_plan.iloc[0]['plan_id']
    
    plan_row = available_plans.sample(n=1).iloc[0]
    return plan_row['plan_id']


def _generate_initial_subscriptions(
    users: pd.DataFrame,
    dim_plan: pd.DataFrame,
    config
) -> pd.DataFrame:
    """
    生成所有用户的初始订阅（所有订阅都是 ongoing）
    
    Args:
        users: 用户表
        dim_plan: 计划维度表
        config: Config 对象
    
    Returns:
        DataFrame with columns: subscription_id, user_id, initial_plan_id, subscription_start_ts,
                                cancel_request_ts, subscription_end_ts, auto_renew_on, base_price_usd, discount_usd
    """
    allow_overlap = config.generation_controls['multi_subscription_model']['allow_overlap']
    overlap_window_days = config.generation_controls['multi_subscription_model']['overlap_window_days']
    plan_term_dist = config.generation_controls['binding_model']['plan_term_distribution']
    auto_renew_rate = config.generation_controls['binding_model']['auto_renew_adoption_rate']
    discount_rate = config.generation_controls['revenue_model']['discount_rate']
    avg_discount_pct = config.generation_controls['revenue_model']['average_discount_pct']
    
    subscriptions = []
    subscription_id_counter = 1
    
    # 按用户生成订阅
    for _, user in users.iterrows():
        user_id = user['user_id']
        signup_ts = user['signup_ts']
        
        # 首次订阅生成
        plan_id = _select_plan(dim_plan, plan_term_dist)
        plan_row = dim_plan[dim_plan['plan_id'] == plan_id].iloc[0]
        
        subscription_start_ts = signup_ts + timedelta(days=np.random.randint(0, 7))  # 注册后 0-7 天开始订阅
        subscription_start_ts = to_la_time(subscription_start_ts)
        
        auto_renew_on = np.random.random() < auto_renew_rate
        base_price_usd = plan_row['list_price_usd']
        discount_usd = base_price_usd * avg_discount_pct if np.random.random() < discount_rate else 0.0
        
        subscriptions.append({
            'subscription_id': f"S{subscription_id_counter:08d}",
            'user_id': user_id,
            'initial_plan_id': plan_id,
            'subscription_start_ts': subscription_start_ts,
            'cancel_request_ts': None,  # 初始为 None，后续在 churn 分配时设置
            'subscription_end_ts': None,  # 初始为 ongoing
            'auto_renew_on': auto_renew_on,
            'base_price_usd': base_price_usd,
            'discount_usd': discount_usd,
        })
        
        subscription_id_counter += 1
        
        # 多订阅场景（upgrade/downgrade）
        if np.random.random() < 0.15:  # 15% 用户有多个订阅
            _generate_multi_subscription_initial(
                user_id=user_id,
                first_subscription_start=subscription_start_ts,
                dim_plan=dim_plan,
                config=config,
                allow_overlap=allow_overlap,
                overlap_window_days=overlap_window_days,
                subscriptions=subscriptions,
                subscription_id_counter=subscription_id_counter
            )
            subscription_id_counter += 1
    
    return pd.DataFrame(subscriptions)


def _allocate_churns_by_month(
    subscriptions: pd.DataFrame,
    users: pd.DataFrame,
    monthly_flows: Dict[str, Dict],
    config
) -> pd.DataFrame:
    """
    按月份分配 churn（基于 monthly_flows）
    
    Args:
        subscriptions: 初始订阅表（所有订阅都是 ongoing）
        users: 用户表
        monthly_flows: 月度 flows 字典
        config: Config 对象
    
    Returns:
        更新后的订阅表（已分配 churn）
    """
    constraint_solver = ConstraintSolver(config)
    subscriptions = subscriptions.copy()
    
    # 按月份遍历
    for month_str, flows in sorted(monthly_flows.items()):
        # 解析月份字符串（格式：'2024-01'）
        from src.utils.time_utils import LA_TZ
        month_start = datetime.strptime(month_str, '%Y-%m').replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        # 确保 month_start 是 timezone-aware（LA 时区）
        if month_start.tzinfo is None:
            month_start = LA_TZ.localize(month_start)
        
        next_month_start = get_next_month_start(month_start)
        
        target_churned = flows['churned_at_end']
        if target_churned == 0:
            continue
        
        # 找到该月月初活跃的候选用户
        active_user_ids = _get_active_users_at_month_start(
            subscriptions, month_start
        )
        
        if len(active_user_ids) < target_churned:
            # 候选用户不足，记录警告
            print(f"Warning: Not enough active users in {month_str}: "
                  f"{len(active_user_ids)} < {target_churned}")
            # 使用所有可用用户
            target_churned = len(active_user_ids)
            if target_churned == 0:
                continue
        
        # 计算候选用户的 tenure、engagement、binding（用于分配权重）
        candidate_users = _enrich_candidate_users(
            active_user_ids, users, subscriptions, month_start, config
        )
        
        if len(candidate_users) < target_churned:
            target_churned = len(candidate_users)
            if target_churned == 0:
                continue
        
        # 使用 constraint_solver 选择 churn 用户
        churned_users = constraint_solver.allocate_churn_users(
            churned_at_end=target_churned,
            candidate_users=candidate_users,
            month_start=month_start
        )
        
        # 设置这些用户的订阅结束时间（在该月内）
        for _, churned_user in churned_users.iterrows():
            user_id = churned_user['user_id']
            user_subs = subscriptions[subscriptions['user_id'] == user_id]
            if len(user_subs) == 0:
                continue
            
            # 选择主订阅（或最早开始的订阅）
            primary_sub = _select_primary_subscription_for_churn(user_subs)
            
            # 设置结束时间（在该月内随机时间点）
            days_in_month = (next_month_start - month_start).days
            random_days = np.random.uniform(0, days_in_month)
            end_ts = month_start + timedelta(days=random_days)
            end_ts = to_la_time(end_ts)
            
            subscriptions.loc[
                subscriptions['subscription_id'] == primary_sub['subscription_id'],
                'subscription_end_ts'
            ] = end_ts
            
            # 生成取消请求时间（提前 0-30 天）
            cancel_lead_days = np.random.randint(0, 31)
            cancel_ts = end_ts - timedelta(days=cancel_lead_days)
            subscriptions.loc[
                subscriptions['subscription_id'] == primary_sub['subscription_id'],
                'cancel_request_ts'
            ] = to_la_time(cancel_ts)
    
    return subscriptions


def _get_active_users_at_month_start(subscriptions: pd.DataFrame, month_start: datetime) -> List[str]:
    """
    获取在月份 M 月初活跃的用户列表
    
    Args:
        subscriptions: 订阅表
        month_start: 月份第一天
    
    Returns:
        活跃用户 ID 列表
    """
    # 找到在 month_start 有活跃订阅的用户
    active_subs = subscriptions[
        (subscriptions['subscription_start_ts'] <= month_start) &
        (
            subscriptions['subscription_end_ts'].isna() |  # ongoing
            (subscriptions['subscription_end_ts'] > month_start)  # 还未结束
        )
    ]
    return active_subs['user_id'].unique().tolist()


def _enrich_candidate_users(
    active_user_ids: List[str],
    users: pd.DataFrame,
    subscriptions: pd.DataFrame,
    month_start: datetime,
    config
) -> pd.DataFrame:
    """
    为候选用户计算 tenure、engagement、binding（用于分配权重）
    
    Args:
        active_user_ids: 活跃用户 ID 列表
        users: 用户表
        subscriptions: 订阅表
        month_start: 月份第一天
        config: Config 对象
    
    Returns:
        包含 tenure_days, engagement_tier, binding_level 的 DataFrame
    """
    candidate_df = users[users['user_id'].isin(active_user_ids)].copy()
    
    # 计算 tenure（从首次订阅开始到 month_start）
    user_first_subs = subscriptions.groupby('user_id')['subscription_start_ts'].min()
    candidate_df['first_subscription_start'] = candidate_df['user_id'].map(user_first_subs)
    candidate_df['tenure_days'] = (
        month_start - candidate_df['first_subscription_start']
    ).dt.days.fillna(0).astype(int)
    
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


def _select_primary_subscription_for_churn(user_subs: pd.DataFrame) -> pd.Series:
    """
    选择应该 churn 的订阅（主订阅或最早开始的订阅）
    
    Args:
        user_subs: 用户的所有订阅
    
    Returns:
        选中的订阅 Series
    """
    # 如果只有一个订阅，直接返回
    if len(user_subs) == 1:
        return user_subs.iloc[0]
    
    # 如果有多个订阅，选择主订阅（按优先级）
    # 优先级：paid > trial, long-term > monthly, higher tier > lower tier
    # 简化：选择 subscription_start_ts 最早的（主订阅）
    return user_subs.sort_values('subscription_start_ts').iloc[0]


def _generate_multi_subscription_initial(
    user_id: str,
    first_subscription_start: datetime,
    dim_plan: pd.DataFrame,
    config,
    allow_overlap: bool,
    overlap_window_days: int,
    subscriptions: List[Dict],
    subscription_id_counter: int
):
    """
    生成多订阅（初始版本，所有订阅都是 ongoing）
    
    Args:
        user_id: 用户 ID
        first_subscription_start: 第一个订阅开始时间
        dim_plan: 计划维度表
        config: Config 对象
        allow_overlap: 是否允许重叠
        overlap_window_days: 允许重叠窗口
        subscriptions: 订阅列表（追加新订阅）
        subscription_id_counter: 订阅 ID 计数器
    """
    # 第二个订阅的开始时间（基于第一个订阅）
    if allow_overlap:
        # 允许重叠模式：在第一个订阅开始后 0-2 天开始
        overlap_days = np.random.randint(0, overlap_window_days + 1)
        second_start = first_subscription_start + timedelta(days=overlap_days)
    else:
        # 强制串行模式：在第一个订阅开始后 1 天开始（简化，实际应该等第一个结束）
        second_start = first_subscription_start + timedelta(days=1)
    
    # 选择新计划（可能 upgrade/downgrade）
    plan_term_dist = config.generation_controls['binding_model']['plan_term_distribution']
    new_plan_id = _select_plan(dim_plan, plan_term_dist)
    plan_row = dim_plan[dim_plan['plan_id'] == new_plan_id].iloc[0]
    
    auto_renew_on = np.random.random() < config.generation_controls['binding_model']['auto_renew_adoption_rate']
    base_price_usd = plan_row['list_price_usd']
    discount_usd = base_price_usd * config.generation_controls['revenue_model']['average_discount_pct'] if np.random.random() < config.generation_controls['revenue_model']['discount_rate'] else 0.0
    
    subscriptions.append({
        'subscription_id': f"S{subscription_id_counter:08d}",
        'user_id': user_id,
        'initial_plan_id': new_plan_id,
        'subscription_start_ts': to_la_time(second_start),
        'cancel_request_ts': None,  # 初始为 None
        'subscription_end_ts': None,  # 初始为 ongoing
        'auto_renew_on': auto_renew_on,
        'base_price_usd': base_price_usd,
        'discount_usd': discount_usd,
    })


# _generate_multi_subscription 已重构为 _generate_multi_subscription_initial
# 保留此函数以保持向后兼容（如果其他地方有调用）
def _generate_multi_subscription(
    user_id: str,
    first_subscription_end: Optional[datetime],
    dim_plan: pd.DataFrame,
    config,
    allow_overlap: bool,
    overlap_window_days: int,
    subscriptions: List[Dict],
    subscription_id_counter: int
):
    """
    生成多订阅（已废弃，使用 _generate_multi_subscription_initial）
    保留此函数以保持向后兼容
    """
    # 此函数已不再使用，多订阅在 _generate_initial_subscriptions 中处理
    pass

