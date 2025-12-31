"""
对账公式检查
"""
import pandas as pd
from typing import Dict
from datetime import datetime


def check_reconciliation(user_monthly: pd.DataFrame, config) -> Dict:
    """
    检查对账公式
    
    公式：Active Paid @End(M) ≈ Active Paid @Start(M) + PaidAdds(M) - ChurnedAtEnd(M) + ReactivatedAndActiveAtEnd(M)
    
    允许差异 < 0.5%
    """
    results = {}
    
    for month_start, month_df in user_monthly.groupby('month_start'):
        month_str = month_start.strftime('%Y-%m') if isinstance(month_start, datetime) else str(month_start)
        
        active_paid_at_start = (month_df['paid_active_at_month_start'] == True).sum()
        active_paid_at_end = (month_df['paid_active_at_month_end'] == True).sum()
        churned_at_end = (month_df['CHURNED_AT_END'] == True).sum()
        
        # TODO: 从数据中获取 PaidAdds 和 ReactivatedAndActiveAtEnd
        # 简化：假设可以从前后月份推导
        paid_adds = 0  # TODO: 从数据中获取
        reactivated_and_active_at_end = 0  # TODO: 从数据中获取
        
        expected_end = (
            active_paid_at_start + 
            paid_adds - 
            churned_at_end + 
            reactivated_and_active_at_end
        )
        
        diff = abs(active_paid_at_end - expected_end)
        diff_pct = diff / active_paid_at_start if active_paid_at_start > 0 else 0
        
        tolerance = 0.005  # 0.5%
        status = 'PASS' if diff_pct < tolerance else 'FAIL'
        
        results[month_str] = {
            'status': status,
            'month': month_str,
            'active_paid_at_start': active_paid_at_start,
            'paid_adds': paid_adds,
            'churned_at_end': churned_at_end,
            'reactivated_and_active_at_end': reactivated_and_active_at_end,
            'expected_end': expected_end,
            'actual_end': active_paid_at_end,
            'diff': diff,
            'diff_pct': diff_pct,
            'tolerance': tolerance,
        }
    
    return results




