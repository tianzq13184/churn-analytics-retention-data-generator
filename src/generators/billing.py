"""
Phase 3: 支付事件生成器
生成 billing_events（success/failed + grace + recovery）
关键：is_recovery_success 必须和 recovery_success_ts 一致
"""
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import List
from src.utils.time_utils import to_la_time


def generate_billing_events(
    subscriptions: pd.DataFrame,
    config
) -> pd.DataFrame:
    """
    生成支付事件表（向量化版本）
    
    Args:
        subscriptions: 订阅表
        config: Config 对象
    
    Returns:
        DataFrame with columns: billing_event_id, user_id, subscription_id, attempt_ts, 
                                amount_usd, status, failure_reason, grace_period_end_ts,
                                recovery_success_ts, is_recovery_success
    """
    np.random.seed(config.get('global_constants.random_seed', 42))
    
    payment_failure_rate = config.generation_controls['billing_model']['payment_failure_rate']
    recovery_rate = config.generation_controls['billing_model']['recovery_rate_within_grace']
    grace_period_days = config.generation_controls['billing_model']['grace_period_days']
    
    # 为每个订阅生成所有计费周期的时间点
    billing_rows = []
    
    for idx, sub in subscriptions.iterrows():
        subscription_id = sub['subscription_id']
        user_id = sub['user_id']
        subscription_start_ts = sub['subscription_start_ts']
        subscription_end_ts = sub['subscription_end_ts']
        base_price_usd = sub['base_price_usd']
        discount_usd = sub['discount_usd']
        amount_usd = base_price_usd - discount_usd
        
        # 计算订阅周期（按月）
        end_ts = config.end_date if subscription_end_ts is None else subscription_end_ts
        
        # 生成所有计费周期的时间点（向量化）
        billing_periods = []
        current_ts = subscription_start_ts
        while current_ts < end_ts:
            billing_periods.append(current_ts)
            current_ts = current_ts + timedelta(days=30)
        
        if not billing_periods:
            continue
        
        # 向量化生成支付结果
        n_periods = len(billing_periods)
        payment_success = np.random.random(n_periods) >= payment_failure_rate
        
        # 为每个周期生成事件
        for i, attempt_ts in enumerate(billing_periods):
            if payment_success[i]:
                # 支付成功
                billing_rows.append({
                    'user_id': user_id,
                    'subscription_id': subscription_id,
                    'attempt_ts': to_la_time(attempt_ts),
                    'amount_usd': amount_usd,
                    'status': 'success',
                    'failure_reason': None,
                    'grace_period_end_ts': None,
                    'recovery_success_ts': None,
                    'is_recovery_success': False,
                })
            else:
                # 支付失败
                grace_period_end_ts = attempt_ts + timedelta(days=grace_period_days)
                recovery_within_grace = np.random.random() < recovery_rate
                
                if recovery_within_grace:
                    recovery_days = np.random.randint(1, grace_period_days + 1)
                    recovery_success_ts = attempt_ts + timedelta(days=recovery_days)
                    is_recovery_success = True
                else:
                    recovery_success_ts = None
                    is_recovery_success = False
                
                billing_rows.append({
                    'user_id': user_id,
                    'subscription_id': subscription_id,
                    'attempt_ts': to_la_time(attempt_ts),
                    'amount_usd': amount_usd,
                    'status': 'failed',
                    'failure_reason': np.random.choice(['insufficient_funds', 'card_expired', 'network_error']),
                    'grace_period_end_ts': to_la_time(grace_period_end_ts),
                    'recovery_success_ts': to_la_time(recovery_success_ts) if recovery_success_ts else None,
                    'is_recovery_success': is_recovery_success,
                })
    
    # 创建 DataFrame 并生成 billing_event_id
    df = pd.DataFrame(billing_rows)
    if len(df) > 0:
        df['billing_event_id'] = [f"B{i:08d}" for i in range(1, len(df) + 1)]
        df = df[['billing_event_id', 'user_id', 'subscription_id', 'attempt_ts', 
                 'amount_usd', 'status', 'failure_reason', 'grace_period_end_ts',
                 'recovery_success_ts', 'is_recovery_success']]
    
    # 验证：is_recovery_success 必须和 recovery_success_ts 一致
    if len(df) > 0:
        assert (df['is_recovery_success'] == df['recovery_success_ts'].notna()).all(), \
            "is_recovery_success must be consistent with recovery_success_ts"
    
    return df




