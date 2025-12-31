"""
Phase 0: 维度表生成器
生成 dim_plan 和 dim_month
"""
import pandas as pd
from datetime import datetime
from dateutil.relativedelta import relativedelta
from typing import List


def generate_dim_plan() -> pd.DataFrame:
    """
    生成订阅计划维度表
    
    Returns:
        DataFrame with columns: plan_id, plan_tier, plan_term, list_price_usd
    """
    plans = []
    
    # 定义计划
    plan_configs = [
        # Basic tier
        {'tier': 'basic', 'term': 'monthly', 'price': 7.0},
        {'tier': 'basic', 'term': 'quarterly', 'price': 18.0},  # 3 months
        {'tier': 'basic', 'term': 'annual', 'price': 70.0},  # 12 months
        
        # Standard tier
        {'tier': 'standard', 'term': 'monthly', 'price': 14.0},
        {'tier': 'standard', 'term': 'quarterly', 'price': 36.0},
        {'tier': 'standard', 'term': 'annual', 'price': 140.0},
        
        # Premium tier
        {'tier': 'premium', 'term': 'monthly', 'price': 21.0},
        {'tier': 'premium', 'term': 'quarterly', 'price': 54.0},
        {'tier': 'premium', 'term': 'annual', 'price': 210.0},
    ]
    
    for i, config in enumerate(plan_configs, 1):
        plan_id = f"{config['tier']}_{config['term']}"
        plans.append({
            'plan_id': plan_id,
            'plan_tier': config['tier'],
            'plan_term': config['term'],
            'list_price_usd': config['price'],
        })
    
    return pd.DataFrame(plans)


def generate_dim_month(config) -> pd.DataFrame:
    """
    生成月份维度表
    
    Args:
        config: Config 对象
    
    Returns:
        DataFrame with columns: month_start, next_month_start
    """
    months = []
    current = config.start_date.replace(day=1)
    end_month = config.end_date.replace(day=1)
    
    while current <= end_month:
        next_month = current + relativedelta(months=1)
        months.append({
            'month_start': current,
            'next_month_start': next_month,
        })
        current = next_month
    
    return pd.DataFrame(months)




