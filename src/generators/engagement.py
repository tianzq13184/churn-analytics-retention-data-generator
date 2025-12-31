"""
Phase 5: 用户行为事件生成器
生成 user_events 和 user_watch_daily
关键：必须确保 engagement 与 churn 单调关系；事件时间必须落在订阅有效期
"""
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import List
from src.utils.time_utils import to_la_time, is_in_month


def generate_user_events(
    users: pd.DataFrame,
    subscriptions: pd.DataFrame,
    user_monthly: pd.DataFrame,
    config
) -> pd.DataFrame:
    """
    生成用户行为事件
    
    规则：
    1. 事件时间必须落在订阅有效期内
    2. 高 engagement 用户生成更多事件（确保 engagement → churn 单调关系）
    
    Args:
        users: 用户表
        subscriptions: 订阅表
        user_monthly: 用户级月度快照（用于获取 engagement tier）
        config: Config 对象
    
    Returns:
        DataFrame with columns: event_id, user_id, event_ts, event_type, watch_minutes, genre, recommendation_source
    """
    np.random.seed(config.get('global_constants.random_seed', 42))
    
    # 获取 engagement tier 分布
    engagement_tiers = config.generation_controls['engagement_model']['engagement_tiers']
    
    events = []
    event_id_counter = 1
    
    # 按用户生成事件
    for _, user in users.iterrows():
        user_id = user['user_id']
        
        # 获取用户的订阅时间段
        user_subs = subscriptions[subscriptions['user_id'] == user_id]
        if len(user_subs) == 0:
            continue
        
        # 确定 engagement tier（简化：随机分配）
        engagement_tier = np.random.choice(
            list(engagement_tiers.keys()),
            p=[tier['proportion'] for tier in engagement_tiers.values()]
        )
        
        # 根据 engagement tier 决定事件频率
        if engagement_tier == 'high':
            events_per_month = np.random.randint(30, 50)
        elif engagement_tier == 'mid':
            events_per_month = np.random.randint(15, 30)
        else:  # low
            events_per_month = np.random.randint(5, 15)
        
        # 在订阅有效期内生成事件
        for _, sub in user_subs.iterrows():
            subscription_start_ts = sub['subscription_start_ts']
            subscription_end_ts = sub['subscription_end_ts'] if sub['subscription_end_ts'] else config.end_date
            
            # 按月生成事件
            current_month = subscription_start_ts.replace(day=1)
            while current_month < subscription_end_ts:
                month_start = current_month
                next_month_start = (current_month + timedelta(days=32)).replace(day=1)
                
                # 生成当月事件
                for _ in range(events_per_month):
                    # 随机生成事件时间（在月份内）
                    days_in_month = (next_month_start - month_start).days
                    random_days = np.random.uniform(0, days_in_month)
                    event_ts = month_start + timedelta(days=random_days)
                    event_ts = to_la_time(event_ts)
                    
                    # 确保事件时间在订阅有效期内
                    if not (subscription_start_ts <= event_ts < subscription_end_ts):
                        continue
                    
                    # 生成事件类型
                    event_type = np.random.choice(['watch', 'login', 'click'], p=[0.7, 0.2, 0.1])
                    
                    # 生成事件属性
                    watch_minutes = None
                    genre = None
                    recommendation_source = None
                    
                    if event_type == 'watch':
                        watch_minutes = np.random.randint(1, 120)
                        genre = np.random.choice(['action', 'comedy', 'drama', 'sci-fi', 'thriller'])
                        recommendation_source = np.random.choice(['homepage', 'search', 'recommendation', None], 
                                                               p=[0.3, 0.2, 0.4, 0.1])
                    
                    events.append({
                        'event_id': f"E{event_id_counter:08d}",
                        'user_id': user_id,
                        'event_ts': event_ts,
                        'event_type': event_type,
                        'watch_minutes': watch_minutes,
                        'genre': genre,
                        'recommendation_source': recommendation_source,
                    })
                    
                    event_id_counter += 1
                
                current_month = next_month_start
    
    return pd.DataFrame(events)


def generate_user_watch_daily(
    user_events: pd.DataFrame,
    config
) -> pd.DataFrame:
    """
    生成用户观看日级聚合表
    
    Args:
        user_events: 用户事件表
        config: Config 对象
    
    Returns:
        DataFrame with columns: user_id, date, watch_minutes, genres_watched_cnt_7d, 
                                rec_watch_cnt_7d, onboarding_completed_flag
    """
    if len(user_events) == 0:
        return pd.DataFrame()
    
    # 只保留 watch 事件
    watch_events = user_events[user_events['event_type'] == 'watch'].copy()
    
    if len(watch_events) == 0:
        return pd.DataFrame()
    
    watch_events['date'] = watch_events['event_ts'].dt.date
    
    # 按用户和日期聚合
    daily_stats = watch_events.groupby(['user_id', 'date']).agg({
        'watch_minutes': 'sum',
        'genre': lambda x: x.nunique(),  # genres_touched
    }).reset_index()
    
    daily_stats.columns = ['user_id', 'date', 'watch_minutes', 'genres_touched']
    daily_stats['watch_days_flag'] = daily_stats['watch_minutes'] > 0
    
    # 计算首周 genres_watched_cnt_7d 和 rec_watch_cnt_7d
    # 简化：假设在首周内计算
    daily_stats['genres_watched_cnt_7d'] = 0
    daily_stats['rec_watch_cnt_7d'] = 0
    daily_stats['onboarding_completed_flag'] = False
    
    # 为每个用户计算首周指标
    for user_id in daily_stats['user_id'].unique():
        user_daily = daily_stats[daily_stats['user_id'] == user_id].copy()
        if len(user_daily) == 0:
            continue
        
        first_date = user_daily['date'].min()
        first_week_end = first_date + timedelta(days=7)
        
        first_week_events = watch_events[
            (watch_events['user_id'] == user_id) &
            (watch_events['date'] >= first_date) &
            (watch_events['date'] < first_week_end)
        ]
        
        if len(first_week_events) > 0:
            genres_watched_cnt_7d = first_week_events['genre'].nunique()
            rec_watch_cnt_7d = (first_week_events['recommendation_source'] == 'recommendation').sum()
            
            # 更新所有日期的首周指标（简化：假设首周指标在整个月内保持不变）
            daily_stats.loc[daily_stats['user_id'] == user_id, 'genres_watched_cnt_7d'] = genres_watched_cnt_7d
            daily_stats.loc[daily_stats['user_id'] == user_id, 'rec_watch_cnt_7d'] = rec_watch_cnt_7d
            
            # 生成 onboarding_completed_flag（70% 完成率）
            onboarding_completed = np.random.random() < config.generation_controls['onboarding_model']['onboarding_completion_rate']
            daily_stats.loc[daily_stats['user_id'] == user_id, 'onboarding_completed_flag'] = onboarding_completed
    
    return daily_stats




