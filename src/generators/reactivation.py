"""
Phase 7.5: 回流生成器
对 churn 用户生成新订阅（时间分布满足"70%在30天内回流"）
"""
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import List, Dict
from src.utils.time_utils import to_la_time
from src.generators.subscriptions import _select_plan


def generate_reactivations(
    user_monthly: pd.DataFrame,
    subscriptions: pd.DataFrame,
    dim_plan: pd.DataFrame,
    config,
    monthly_flows: Dict[str, Dict]
) -> pd.DataFrame:
    """
    生成回流订阅
    
    规则：
    1. 用户曾经 churn（存在 paid_churn_event_ts_user）
    2. Gap 持续时间 >= churn_gap_threshold
    3. 时间分布：70% 在 churn 后 30 天内回流
    
    Args:
        user_monthly: 用户级月度快照
        subscriptions: 现有订阅表
        dim_plan: 计划维度表
        config: Config 对象
        monthly_flows: 月度 flows 字典
    
    Returns:
        新增的订阅 DataFrame
    """
    np.random.seed(config.get('global_constants.random_seed', 42))
    
    reactivation_base_rate = config.generation_controls['reactivation_model']['reactivation_base_rate']
    reactivation_early_window_days = config.generation_controls['reactivation_model']['reactivation_early_window_days']
    reactivation_early_proportion = config.generation_controls['reactivation_model']['reactivation_early_proportion']
    churn_gap_threshold_days = config.generation_controls['churn_model']['churn_gap_threshold_days']
    
    # 找出所有 churn 用户
    churned_users = user_monthly[
        (user_monthly['CHURNED_AT_END'] == True) &
        (user_monthly['paid_churn_event_ts_user'].notna())
    ].copy()
    
    if len(churned_users) == 0:
        return pd.DataFrame()
    
    # 按用户分组，获取每个用户的最后 churn 时间
    user_last_churn = churned_users.groupby('user_id').agg({
        'paid_churn_event_ts_user': 'max',
        'month_start': 'max'
    }).reset_index()
    
    reactivation_subscriptions = []
    subscription_id_counter = len(subscriptions) + 1
    
    for _, user_churn in user_last_churn.iterrows():
        user_id = user_churn['user_id']
        churn_ts = user_churn['paid_churn_event_ts_user']
        churn_month = user_churn['month_start']
        
        # 计算回流概率（基于 churn 后时长、历史 ARPU、历史 Engagement）
        # 简化：基于 reactivation_base_rate
        if np.random.random() < reactivation_base_rate:
            # 决定回流时间（70% 在早期窗口）
            if np.random.random() < reactivation_early_proportion:
                # 早期回流（churn 后 7-30 天）
                days_after_churn = np.random.randint(7, reactivation_early_window_days + 1)
            else:
                # 晚期回流（churn 后 30-90 天）
                days_after_churn = np.random.randint(
                    reactivation_early_window_days + 1,
                    config.generation_controls['reactivation_model']['reactivation_late_window_days'] + 1
                )
            
            reactivation_start_ts = churn_ts + timedelta(days=days_after_churn)
            reactivation_start_ts = to_la_time(reactivation_start_ts)
            
            # 确保不超出 end_date
            if reactivation_start_ts > config.end_date:
                continue
            
            # 选择新计划（可能 downgrade/upgrade）
            plan_term_dist = config.generation_controls['binding_model']['plan_term_distribution']
            new_plan_id = _select_plan(dim_plan, plan_term_dist)
            plan_row = dim_plan[dim_plan['plan_id'] == new_plan_id].iloc[0]
            
            # 生成新订阅
            auto_renew_on = np.random.random() < config.generation_controls['binding_model']['auto_renew_adoption_rate']
            base_price_usd = plan_row['list_price_usd']
            discount_usd = base_price_usd * config.generation_controls['revenue_model']['average_discount_pct'] if np.random.random() < config.generation_controls['revenue_model']['discount_rate'] else 0.0
            
            # 确定结束时间（可能 ongoing）
            months_to_end = np.random.choice([1, 2, 3, 6, 12, None], p=[0.1, 0.1, 0.1, 0.2, 0.3, 0.2])
            if months_to_end is None:
                reactivation_end_ts = None  # Ongoing
            else:
                reactivation_end_ts = reactivation_start_ts + timedelta(days=int(months_to_end) * 30)
                reactivation_end_ts = to_la_time(reactivation_end_ts)
                if reactivation_end_ts > config.end_date:
                    reactivation_end_ts = None  # Ongoing
            
            reactivation_subscriptions.append({
                'subscription_id': f"S{subscription_id_counter:08d}",
                'user_id': user_id,
                'initial_plan_id': new_plan_id,
                'subscription_start_ts': reactivation_start_ts,
                'cancel_request_ts': None,
                'subscription_end_ts': reactivation_end_ts,
                'auto_renew_on': auto_renew_on,
                'base_price_usd': base_price_usd,
                'discount_usd': discount_usd,
            })
            
            subscription_id_counter += 1
    
    return pd.DataFrame(reactivation_subscriptions)

