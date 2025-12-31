"""
Hard Constraints 检查
"""
import pandas as pd
from typing import Dict, List
from datetime import datetime


def check_hard_constraints(
    user_monthly: pd.DataFrame,
    config
) -> Dict[str, Dict]:
    """
    检查所有 Hard Constraints
    
    Returns:
        {
            'gross_churn_rate': {'status': 'PASS/FAIL', 'details': {...}},
            'net_churn_rate': {'status': 'PASS/FAIL', 'details': {...}},
            'm1_retention': {'status': 'PASS/FAIL', 'details': {...}},
            'active_base_stability': {'status': 'PASS/FAIL', 'details': {...}},
        }
    """
    results = {}
    
    # 按月份检查
    for month_start, month_df in user_monthly.groupby('month_start'):
        month_str = month_start.strftime('%Y-%m') if isinstance(month_start, datetime) else str(month_start)
        
        # 1. Gross Churn Rate (4-6%)
        gross_churn_result = check_gross_churn_rate(month_df, config, month_str)
        results[f'gross_churn_rate_{month_str}'] = gross_churn_result
        
        # 2. Net Churn Rate (0-3%)
        net_churn_result = check_net_churn_rate(month_df, config, month_str)
        results[f'net_churn_rate_{month_str}'] = net_churn_result
        
        # 3. Active Base 稳定性（波动 < 5%）
        if month_str != user_monthly['month_start'].min().strftime('%Y-%m'):
            stability_result = check_active_base_stability(user_monthly, month_str)
            results[f'active_base_stability_{month_str}'] = stability_result
    
    # 4. M1 Retention (70-85%)
    m1_retention_result = check_m1_retention(user_monthly, config)
    results['m1_retention'] = m1_retention_result
    
    return results


def check_gross_churn_rate(month_df: pd.DataFrame, config, month_str: str) -> Dict:
    """检查 Gross Churn Rate (4-6%)
    
    注意：Gross Churn Rate 应该使用 CHURN_EVENT_IN_MONTH（事件口径），
    而不是 CHURNED_AT_END（状态口径），因为即使月内回流也不应抵消 gross churn。
    """
    active_paid_at_start = (month_df['paid_active_at_month_start'] == True).sum()
    # 使用 CHURN_EVENT_IN_MONTH 而不是 CHURNED_AT_END
    churn_events_in_month = (month_df['CHURN_EVENT_IN_MONTH'] == True).sum()
    
    if active_paid_at_start == 0:
        return {'status': 'SKIP', 'message': 'No active users at start'}
    
    gross_churn_rate = churn_events_in_month / active_paid_at_start
    target_min = 0.04
    target_max = 0.06
    
    status = 'PASS' if target_min <= gross_churn_rate <= target_max else 'FAIL'
    
    return {
        'status': status,
        'month': month_str,
        'constraint': 'Gross Churn Rate',
        'actual': gross_churn_rate,
        'target_min': target_min,
        'target_max': target_max,
        'active_paid_at_start': active_paid_at_start,
        'churn_events_in_month': churn_events_in_month,
        'churned_at_end': (month_df['CHURNED_AT_END'] == True).sum(),  # 保留用于对比
    }


def check_net_churn_rate(month_df: pd.DataFrame, config, month_str: str) -> Dict:
    """检查 Net Churn Rate (0-3%)"""
    active_paid_at_start = (month_df['paid_active_at_month_start'] == True).sum()
    churned_at_end = (month_df['CHURNED_AT_END'] == True).sum()
    
    # 简化：假设 reactivated_and_active_at_end 可以从后续月份推导
    # 实际应该从 monthly_flows 获取
    reactivated_and_active_at_end = 0  # TODO: 从数据中获取
    
    if active_paid_at_start == 0:
        return {'status': 'SKIP', 'message': 'No active users at start'}
    
    net_churn = churned_at_end - reactivated_and_active_at_end
    net_churn_rate = net_churn / active_paid_at_start
    target_min = 0.0
    target_max = 0.03
    
    status = 'PASS' if target_min <= net_churn_rate <= target_max else 'FAIL'
    
    return {
        'status': status,
        'month': month_str,
        'constraint': 'Net Churn Rate',
        'actual': net_churn_rate,
        'target_min': target_min,
        'target_max': target_max,
        'net_churn': net_churn,
    }


def check_active_base_stability(user_monthly: pd.DataFrame, month_str: str) -> Dict:
    """检查 Active Base 稳定性（波动 < 5%）"""
    # 获取当前月和上月的 active_paid_at_start
    current_month = pd.to_datetime(month_str + '-01')
    prev_month = current_month - pd.DateOffset(months=1)
    prev_month_str = prev_month.strftime('%Y-%m')
    
    current_active = user_monthly[user_monthly['month_start'] == current_month]['paid_active_at_month_start'].sum()
    prev_active = user_monthly[user_monthly['month_start'] == prev_month]['paid_active_at_month_start'].sum()
    
    if prev_active == 0:
        return {'status': 'SKIP', 'message': 'No previous month data'}
    
    change_pct = abs(current_active - prev_active) / prev_active
    target_max = 0.05  # 5%
    
    status = 'PASS' if change_pct < target_max else 'FAIL'
    
    return {
        'status': status,
        'month': month_str,
        'constraint': 'Active Base Stability',
        'actual': change_pct,
        'target_max': target_max,
        'current_active': current_active,
        'prev_active': prev_active,
    }


def check_m1_retention(user_monthly: pd.DataFrame, config) -> Dict:
    """检查 M1 Retention (70-85%)"""
    # 找出所有首次付费的用户
    first_paid_users = user_monthly[
        user_monthly['first_paid_start_ts'].notna()
    ].copy()
    
    if len(first_paid_users) == 0:
        return {'status': 'SKIP', 'message': 'No first paid users'}
    
    # 按 cohort 计算 M1 Retention
    cohorts = []
    for cohort_month, cohort_users in first_paid_users.groupby(
        first_paid_users['first_paid_start_ts'].dt.to_period('M')
    ):
        cohort_size = len(cohort_users)
        
        # 计算 M1 Retention（首月后仍在订阅）
        m1_month = cohort_month + 1
        m1_users = user_monthly[
            (user_monthly['month_start'].dt.to_period('M') == m1_month) &
            (user_monthly['user_id'].isin(cohort_users['user_id'])) &
            (user_monthly['paid_active_at_month_end'] == True)
        ]
        
        m1_retention = len(m1_users) / cohort_size if cohort_size > 0 else 0
        
        cohorts.append({
            'cohort_month': str(cohort_month),
            'cohort_size': cohort_size,
            'm1_retention': m1_retention,
        })
    
    if len(cohorts) == 0:
        return {'status': 'SKIP', 'message': 'No cohort data'}
    
    avg_m1_retention = sum(c['m1_retention'] for c in cohorts) / len(cohorts)
    target_min = 0.70
    target_max = 0.85
    
    status = 'PASS' if target_min <= avg_m1_retention <= target_max else 'FAIL'
    
    return {
        'status': status,
        'constraint': 'M1 Retention',
        'actual': avg_m1_retention,
        'target_min': target_min,
        'target_max': target_max,
        'cohorts': cohorts,
    }


