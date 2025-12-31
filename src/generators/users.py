"""
Phase 1: 用户基础信息生成器
生成 users 和 acquisition_attribution
"""
import pandas as pd
import numpy as np
from faker import Faker
from datetime import datetime, timedelta
from typing import Tuple
from src.utils.time_utils import to_la_time


def generate_users(config, dim_month: pd.DataFrame) -> pd.DataFrame:
    """
    生成用户表（向量化版本）
    
    Args:
        config: Config 对象
        dim_month: 月份维度表
    
    Returns:
        DataFrame with columns: user_id, signup_ts, signup_date, country, region, device_type, 
                                profiles_enabled_flag, num_profiles
    """
    np.random.seed(config.get('global_constants.random_seed', 42))
    fake = Faker()
    Faker.seed(config.get('global_constants.random_seed', 42))
    
    total_users = config.generation_controls['population']['total_users']
    monthly_new_users_mean = config.generation_controls['population']['monthly_new_users_mean']
    monthly_new_users_std = config.generation_controls['population']['monthly_new_users_std']
    profiles_enabled_rate = config.generation_controls['population']['profiles_enabled_rate']
    num_profiles_range = config.generation_controls['population']['num_profiles_range']
    
    users = []
    user_id_counter = 1
    
    # 按月份生成用户（满足 monthly_new_users 分布）
    for _, month_row in dim_month.iterrows():
        month_start = month_row['month_start']
        next_month_start = month_row['next_month_start']
        
        # 生成当月新增用户数（正态分布）
        monthly_new_users = int(np.random.normal(monthly_new_users_mean, monthly_new_users_std))
        monthly_new_users = max(1, monthly_new_users)  # 至少 1 个用户
        
        if user_id_counter + monthly_new_users > total_users:
            monthly_new_users = total_users - user_id_counter + 1
        
        if monthly_new_users <= 0:
            break
        
        # 向量化生成 signup_ts（在月份内均匀分布）
        days_in_month = (next_month_start - month_start).days
        random_days = np.random.uniform(0, days_in_month, size=monthly_new_users)
        signup_ts_list = [to_la_time(month_start + timedelta(days=d)) for d in random_days]
        signup_date_list = [ts.date() for ts in signup_ts_list]
        
        # 向量化生成用户属性
        user_ids = [f"U{i:08d}" for i in range(user_id_counter, user_id_counter + monthly_new_users)]
        countries = [fake.country() for _ in range(monthly_new_users)]
        regions = [fake.state() for _ in range(monthly_new_users)]
        device_types = np.random.choice(['mobile', 'tablet', 'tv', 'web'], 
                                       size=monthly_new_users, 
                                       p=[0.4, 0.2, 0.3, 0.1])
        
        # 向量化生成家庭共享相关字段
        profiles_enabled_flags = np.random.random(monthly_new_users) < profiles_enabled_rate
        num_profiles_list = np.where(
            profiles_enabled_flags,
            np.random.randint(num_profiles_range['min'], num_profiles_range['max'] + 1, size=monthly_new_users),
            np.ones(monthly_new_users, dtype=int)
        )
        
        # 批量创建用户记录
        month_users = pd.DataFrame({
            'user_id': user_ids,
            'signup_ts': signup_ts_list,
            'signup_date': signup_date_list,
            'country': countries,
            'region': regions,
            'device_type': device_types,
            'profiles_enabled_flag': profiles_enabled_flags,
            'num_profiles': num_profiles_list,
        })
        
        users.append(month_users)
        user_id_counter += monthly_new_users
        
        if user_id_counter > total_users:
            break
    
    # 合并所有月份的用户
    if users:
        df = pd.concat(users, ignore_index=True)
        # 确保不超过 total_users
        if len(df) > total_users:
            df = df.head(total_users)
        return df
    else:
        return pd.DataFrame(columns=['user_id', 'signup_ts', 'signup_date', 'country', 'region', 
                                     'device_type', 'profiles_enabled_flag', 'num_profiles'])


def generate_acquisition_attribution(users: pd.DataFrame, config) -> pd.DataFrame:
    """
    生成拉新归因表（1:1 关联 users，向量化版本）
    
    Args:
        users: 用户表
        config: Config 对象
    
    Returns:
        DataFrame with columns: user_id, channel, campaign, utm_source, first_touch_ts, last_touch_ts
    """
    np.random.seed(config.get('global_constants.random_seed', 42))
    
    # Channel 分布：organic 60%, paid 30%, partner 10%
    channel_dist = {
        'organic': 0.60,
        'paid': 0.30,
        'partner': 0.10,
    }
    
    n_users = len(users)
    if n_users == 0:
        return pd.DataFrame(columns=['user_id', 'channel', 'campaign', 'utm_source', 
                                    'first_touch_ts', 'last_touch_ts'])
    
    # 向量化生成 channel
    channels = np.random.choice(
        list(channel_dist.keys()),
        size=n_users,
        p=list(channel_dist.values())
    )
    
    # 向量化生成 campaign 和 utm_source
    campaigns = []
    utm_sources = []
    
    for channel in channels:
        if channel == 'organic':
            campaigns.append(None)
            utm_sources.append('direct')
        elif channel == 'paid':
            campaigns.append(f"campaign_{np.random.randint(1, 11)}")
            utm_sources.append(np.random.choice(['google', 'facebook', 'twitter']))
        else:  # partner
            campaigns.append(f"partner_{np.random.randint(1, 6)}")
            utm_sources.append('partner')
    
    # 创建 DataFrame
    df = pd.DataFrame({
        'user_id': users['user_id'].values,
        'channel': channels,
        'campaign': campaigns,
        'utm_source': utm_sources,
        'first_touch_ts': users['signup_ts'].values,
        'last_touch_ts': users['signup_ts'].values,  # 简化：假设首次触达即最后触达
    })
    
    return df




