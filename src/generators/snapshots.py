"""
Phase 6/7: 月度快照生成器
生成 subscription_monthly 和 user_monthly
关键：实现 churn gap 检测 + recovery 排除
"""
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Dict, List, Tuple, Optional
from src.utils.time_utils import (
    get_month_start, get_next_month_start, is_in_month,
    is_active_at_month_end, get_month_end_snapshot_ts
)
from src.utils.constraint_solver import ConstraintSolver


def generate_subscription_monthly(
    subscriptions: pd.DataFrame,
    dim_plan: pd.DataFrame,
    dim_month: pd.DataFrame,
    config
) -> pd.DataFrame:
    """
    生成订阅级月度快照（向量化版本）
    
    Args:
        subscriptions: 订阅表
        dim_plan: 计划维度表
        dim_month: 月份维度表
        config: Config 对象
    
    Returns:
        DataFrame with columns: subscription_id, user_id, month_start, paid_active_at_month_start,
                                paid_active_at_month_end, is_paid_active_in_month, paid_active_days_in_month,
                                plan_id, plan_tier, plan_term, amortized_net_mrr_usd, auto_renew_on, ...
    """
    # 创建月份和订阅的笛卡尔积（使用 merge 的 key=1 技巧）
    subscriptions['key'] = 1
    dim_month['key'] = 1
    cartesian = subscriptions.merge(dim_month, on='key', suffixes=('', '_month'))
    subscriptions = subscriptions.drop('key', axis=1)
    dim_month = dim_month.drop('key', axis=1)
    
    # 向量化计算：判断是否在该月有活动
    is_ongoing = cartesian['subscription_end_ts'].isna()
    cartesian['is_active'] = (
        (is_ongoing & (cartesian['subscription_start_ts'] < cartesian['next_month_start'])) |
        (~is_ongoing & (cartesian['subscription_start_ts'] < cartesian['next_month_start']) & 
         (cartesian['subscription_end_ts'] > cartesian['month_start']))
    )
    
    # 过滤掉不活跃的订阅
    active_subs = cartesian[cartesian['is_active']].copy()
    
    # 向量化计算月初/月末状态
    active_subs['paid_active_at_month_start'] = active_subs['subscription_start_ts'] <= active_subs['month_start']
    # 向量化计算月末状态：entitlement_end_ts >= next_month_start 视为月末仍活跃
    active_subs['paid_active_at_month_end'] = (
        active_subs['subscription_end_ts'].isna() |  # Ongoing
        (active_subs['subscription_end_ts'] >= active_subs['next_month_start'])  # 结束时间 >= 下月第一天
    )
    active_subs['is_paid_active_in_month'] = (
        active_subs['paid_active_at_month_start'] |
        active_subs['paid_active_at_month_end'] |
        ((active_subs['subscription_start_ts'] < active_subs['next_month_start']) &
         (active_subs['subscription_end_ts'].isna() | (active_subs['subscription_end_ts'] > active_subs['month_start'])))
    )
    
    # 向量化计算付费有效天数
    start_in_month = pd.concat([
        active_subs['subscription_start_ts'],
        active_subs['month_start']
    ], axis=1).max(axis=1)
    
    end_in_month = pd.concat([
        active_subs['subscription_end_ts'].fillna(active_subs['next_month_start']),
        active_subs['next_month_start']
    ], axis=1).min(axis=1)
    
    active_subs['paid_active_days_in_month'] = (
        (end_in_month - start_in_month).dt.days.where(active_subs['is_paid_active_in_month'], 0)
    )
    
    # 合并计划信息
    active_subs = active_subs.merge(
        dim_plan[['plan_id', 'plan_tier', 'plan_term']],
        left_on='initial_plan_id',
        right_on='plan_id',
        how='left'
    )
    
    # 向量化计算摊销后净 MRR
    term_months_map = {'monthly': 1, 'quarterly': 3, 'annual': 12}
    active_subs['term_months'] = active_subs['plan_term'].map(term_months_map).fillna(1)
    active_subs['amortized_net_mrr_usd'] = (
        (active_subs['base_price_usd'] - active_subs['discount_usd']) / active_subs['term_months']
    )
    
    # 选择并重命名列
    result = active_subs[[
        'subscription_id', 'user_id', 'month_start',
        'paid_active_at_month_start', 'paid_active_at_month_end',
        'is_paid_active_in_month', 'paid_active_days_in_month',
        'plan_id', 'plan_tier', 'plan_term', 'amortized_net_mrr_usd',
        'auto_renew_on', 'subscription_start_ts', 'cancel_request_ts', 'subscription_end_ts'
    ]].copy()
    
    result['latest_start_ts'] = result['subscription_start_ts']  # 简化：假设无 plan change
    
    return result


def generate_user_monthly(
    subscription_monthly: pd.DataFrame,
    subscriptions: pd.DataFrame,  # 原始订阅表，用于 churn 检测（需要所有订阅，不限于当月）
    billing_events: pd.DataFrame,
    config,
    monthly_flows: Dict[str, Dict]  # 月度 flows 盘子
) -> pd.DataFrame:
    """
    生成用户级月度快照（KPI 主表）
    
    关键：实现 churn gap 检测 + recovery 排除
    
    Args:
        subscription_monthly: 订阅级月度快照
        billing_events: 支付事件表
        config: Config 对象
        monthly_flows: 月度 flows 字典
    
    Returns:
        DataFrame with columns: user_id, month_start, paid_active_at_month_start, paid_active_at_month_end,
                                CHURN_EVENT_IN_MONTH, CHURNED_AT_END, paid_churn_event_ts_user, ...
    """
    churn_gap_threshold = timedelta(seconds=config.generation_controls['global_constants']['churn_gap_threshold'])
    
    user_monthly_rows = []
    
    # 按用户和月份聚合
    for (user_id, month_start), sub_monthly in subscription_monthly.groupby(['user_id', 'month_start']):
        # #region agent log
        import json
        log_path = '/Users/kurttian/work/churn-analytics-retention-data-generator/.cursor/debug.log'
        try:
            with open(log_path, 'a') as f:
                f.write(json.dumps({
                    'location': 'snapshots.py:generate_user_monthly:before_detect',
                    'message': 'Before churn detection',
                    'data': {
                        'user_id': user_id,
                        'month_start': month_start.isoformat() if hasattr(month_start, 'isoformat') else str(month_start),
                        'subscription_count': len(sub_monthly),
                        'subscription_end_ts_list': [str(ts) if ts is not None else 'None' for ts in sub_monthly['subscription_end_ts'].tolist()],
                        'paid_active_at_month_end': sub_monthly['paid_active_at_month_end'].any()
                    },
                    'timestamp': int(datetime.now().timestamp() * 1000),
                    'sessionId': 'debug-session',
                    'runId': 'run1',
                    'hypothesisId': 'E'
                }) + '\n')
        except: pass
        # #endregion
        
        # 用户级状态聚合
        paid_active_at_month_start = sub_monthly['paid_active_at_month_start'].any()
        paid_active_at_month_end = sub_monthly['paid_active_at_month_end'].any()
        is_paid_active_in_month = sub_monthly['is_paid_active_in_month'].any()
        
        # MRR 聚合
        amortized_net_mrr_usd_user = sub_monthly['amortized_net_mrr_usd'].sum()
        
        # 计算 churn 事件（churn gap 检测 + recovery 排除）
        # 注意：需要传入该用户的所有订阅（不限于当月），以便检测跨月 gap
        user_all_subscriptions = subscriptions[subscriptions['user_id'] == user_id].copy()
        # 转换为 subscription_monthly 格式（用于 churn 检测）
        user_subscription_monthly = pd.DataFrame({
            'subscription_id': user_all_subscriptions['subscription_id'],
            'user_id': user_all_subscriptions['user_id'],
            'subscription_start_ts': user_all_subscriptions['subscription_start_ts'],
            'subscription_end_ts': user_all_subscriptions['subscription_end_ts'],
        })
        
        # #region agent log
        try:
            with open(log_path, 'a') as f:
                f.write(json.dumps({
                    'location': 'snapshots.py:generate_user_monthly:all_subscriptions',
                    'message': 'Using all subscriptions for churn detection',
                    'data': {
                        'user_id': user_id,
                        'month_start': month_start.isoformat() if hasattr(month_start, 'isoformat') else str(month_start),
                        'subscriptions_in_month': len(sub_monthly),
                        'all_subscriptions_count': len(user_all_subscriptions),
                        'all_subscription_end_ts': [str(ts) if ts is not None else 'None' for ts in user_all_subscriptions['subscription_end_ts'].tolist()]
                    },
                    'timestamp': int(datetime.now().timestamp() * 1000),
                    'sessionId': 'debug-session',
                    'runId': 'post-fix',
                    'hypothesisId': 'G'
                }) + '\n')
        except: pass
        # #endregion
        
        paid_churn_event_ts_user, CHURN_EVENT_IN_MONTH = _detect_churn_event(
            user_id=user_id,
            month_start=month_start,
            subscription_monthly=user_subscription_monthly,  # 使用该用户的所有订阅
            billing_events=billing_events,
            churn_gap_threshold=churn_gap_threshold,
            config=config
        )
        
        # 计算 churn 状态
        CHURNED_AT_END = CHURN_EVENT_IN_MONTH and not paid_active_at_month_end
        
        # 派生字段
        first_paid_start_ts = sub_monthly['subscription_start_ts'].min()
        had_paid_before_month_start = (
            first_paid_start_ts is not None and 
            first_paid_start_ts < month_start
        )
        
        had_paid_before_end = (
            paid_churn_event_ts_user is not None and
            first_paid_start_ts is not None and
            first_paid_start_ts < paid_churn_event_ts_user
        ) if paid_churn_event_ts_user is not None else False
        
        # 主订阅选择（按优先级）
        primary_subscription_id = _select_primary_subscription(sub_monthly)
        
        user_monthly_rows.append({
            'user_id': user_id,
            'month_start': month_start,
            'paid_active_at_month_start': paid_active_at_month_start,
            'paid_active_at_month_end': paid_active_at_month_end,
            'is_paid_active_in_month': is_paid_active_in_month,
            'amortized_net_mrr_usd_user': amortized_net_mrr_usd_user,
            'primary_subscription_id': primary_subscription_id,
            'first_paid_start_ts': first_paid_start_ts,
            'had_paid_before_month_start': had_paid_before_month_start,
            'had_paid_before_end': had_paid_before_end,
            'paid_churn_event_ts_user': paid_churn_event_ts_user,
            'CHURN_EVENT_IN_MONTH': CHURN_EVENT_IN_MONTH,
            'CHURNED_AT_END': CHURNED_AT_END,
        })
        
        # #region agent log
        if CHURN_EVENT_IN_MONTH:
            try:
                with open(log_path, 'a') as f:
                    f.write(json.dumps({
                        'location': 'snapshots.py:generate_user_monthly:churn_written',
                        'message': 'Churn event written to user_monthly',
                        'data': {
                            'user_id': user_id,
                            'month_start': month_start.isoformat() if hasattr(month_start, 'isoformat') else str(month_start),
                            'CHURN_EVENT_IN_MONTH': CHURN_EVENT_IN_MONTH,
                            'CHURNED_AT_END': CHURNED_AT_END,
                            'paid_active_at_month_end': paid_active_at_month_end,
                            'paid_churn_event_ts_user': paid_churn_event_ts_user.isoformat() if paid_churn_event_ts_user else None
                        },
                        'timestamp': int(datetime.now().timestamp() * 1000),
                        'sessionId': 'debug-session',
                        'runId': 'post-fix',
                        'hypothesisId': 'F'
                    }) + '\n')
            except: pass
        # #endregion
    
    return pd.DataFrame(user_monthly_rows)


def _detect_churn_event(
    user_id: str,
    month_start: datetime,
    subscription_monthly: pd.DataFrame,
    billing_events: pd.DataFrame,
    churn_gap_threshold: timedelta,
    config
) -> Tuple[Optional[datetime], bool]:
    """
    检测 churn 事件（churn gap 检测 + recovery 排除）
    
    规则：
    1. Intervals Merge：合并用户所有订阅的付费覆盖区间
    2. Gap 检测：找出相邻覆盖段的 gap
    3. Gap 阈值：gap_duration >= churn_gap_threshold
    4. 支付恢复排除：如果 billing_events 显示 failed 后在 grace 内 is_recovery_success=TRUE，则不产生 churn event
    
    Returns:
        (paid_churn_event_ts_user, CHURN_EVENT_IN_MONTH)
    """
    # #region agent log
    import json
    log_path = '/Users/kurttian/work/churn-analytics-retention-data-generator/.cursor/debug.log'
    try:
        with open(log_path, 'a') as f:
            f.write(json.dumps({
                'location': 'snapshots.py:_detect_churn_event:entry',
                'message': 'Churn detection started',
                'data': {
                    'user_id': user_id,
                    'month_start': month_start.isoformat(),
                    'subscription_count': len(subscription_monthly),
                    'churn_gap_threshold_days': churn_gap_threshold.total_seconds() / 86400
                },
                'timestamp': int(datetime.now().timestamp() * 1000),
                'sessionId': 'debug-session',
                'runId': 'run1',
                'hypothesisId': 'A'
            }) + '\n')
    except: pass
    # #endregion
    
    next_month_start = get_next_month_start(month_start)
    
    # 1. Intervals Merge：合并用户所有订阅的付费覆盖区间
    intervals = []
    for _, sub in subscription_monthly.iterrows():
        start_ts = sub['subscription_start_ts']
        end_ts = sub['subscription_end_ts']
        
        if end_ts is None:
            # Ongoing，覆盖到 end_date
            intervals.append((start_ts, config.end_date))
        else:
            intervals.append((start_ts, end_ts))
    
    # #region agent log
    try:
        with open(log_path, 'a') as f:
            f.write(json.dumps({
                'location': 'snapshots.py:_detect_churn_event:intervals',
                'message': 'Raw intervals before merge',
                'data': {
                    'user_id': user_id,
                    'month_start': month_start.isoformat(),
                    'intervals': [(str(s), str(e)) for s, e in intervals]
                },
                'timestamp': int(datetime.now().timestamp() * 1000),
                'sessionId': 'debug-session',
                'runId': 'run1',
                'hypothesisId': 'A'
            }) + '\n')
    except: pass
    # #endregion
    
    # 排序并合并重叠区间
    intervals.sort(key=lambda x: x[0])
    merged_intervals = []
    for start, end in intervals:
        if not merged_intervals or start > merged_intervals[-1][1]:
            merged_intervals.append((start, end))
        else:
            # 合并重叠区间
            merged_intervals[-1] = (merged_intervals[-1][0], max(merged_intervals[-1][1], end))
    
    # #region agent log
    try:
        with open(log_path, 'a') as f:
            f.write(json.dumps({
                'location': 'snapshots.py:_detect_churn_event:merged',
                'message': 'Merged intervals',
                'data': {
                    'user_id': user_id,
                    'month_start': month_start.isoformat(),
                    'merged_intervals': [(str(s), str(e)) for s, e in merged_intervals],
                    'merged_count': len(merged_intervals)
                },
                'timestamp': int(datetime.now().timestamp() * 1000),
                'sessionId': 'debug-session',
                'runId': 'run1',
                'hypothesisId': 'A'
            }) + '\n')
    except: pass
    # #endregion
    
    # 2. Gap 检测：找出相邻覆盖段的 gap
    for i in range(len(merged_intervals) - 1):
        current_end = merged_intervals[i][1]
        next_start = merged_intervals[i + 1][0]
        
        gap_duration = next_start - current_end
        
        # #region agent log
        try:
            with open(log_path, 'a') as f:
                f.write(json.dumps({
                    'location': 'snapshots.py:_detect_churn_event:gap_check',
                    'message': 'Checking gap between intervals',
                    'data': {
                        'user_id': user_id,
                        'month_start': month_start.isoformat(),
                        'interval_index': i,
                        'current_end': str(current_end),
                        'next_start': str(next_start),
                        'gap_duration_seconds': gap_duration.total_seconds(),
                        'gap_duration_days': gap_duration.total_seconds() / 86400,
                        'churn_gap_threshold_seconds': churn_gap_threshold.total_seconds(),
                        'gap_meets_threshold': gap_duration >= churn_gap_threshold,
                        'current_end_in_month': is_in_month(current_end, month_start),
                        'next_start_in_month': is_in_month(next_start, month_start)
                    },
                    'timestamp': int(datetime.now().timestamp() * 1000),
                    'sessionId': 'debug-session',
                    'runId': 'post-fix',
                    'hypothesisId': 'H'
                }) + '\n')
        except: pass
        # #endregion
        
        # 3. Gap 阈值检查
        if gap_duration >= churn_gap_threshold:
            # 4. 支付恢复排除：检查是否有支付恢复
            gap_start = current_end
            gap_end = next_start
            
            # 查找该时间窗口内的支付失败事件
            user_billing = billing_events[
                (billing_events['user_id'] == user_id) &
                (billing_events['status'] == 'failed') &
                (billing_events['attempt_ts'] >= gap_start) &
                (billing_events['attempt_ts'] < gap_end)
            ]
            
            # 检查是否有支付恢复成功
            has_recovery = False
            for _, billing in user_billing.iterrows():
                if billing['is_recovery_success'] and billing['recovery_success_ts'] <= billing['grace_period_end_ts']:
                    has_recovery = True
                    break
            
            # #region agent log
            try:
                with open(log_path, 'a') as f:
                    f.write(json.dumps({
                        'location': 'snapshots.py:_detect_churn_event:gap_recovery_check',
                        'message': 'Checking recovery for gap',
                        'data': {
                            'user_id': user_id,
                            'month_start': month_start.isoformat(),
                            'gap_start': str(gap_start),
                            'gap_end': str(gap_end),
                            'has_recovery': has_recovery,
                            'billing_events_count': len(user_billing)
                        },
                        'timestamp': int(datetime.now().timestamp() * 1000),
                        'sessionId': 'debug-session',
                        'runId': 'post-fix',
                        'hypothesisId': 'H'
                    }) + '\n')
            except: pass
            # #endregion
            
            if not has_recovery:
                # 符合条件的 churn event
                churn_event_ts = current_end
                
                # 检查是否在月份内
                churn_in_month = is_in_month(churn_event_ts, month_start)
                
                # #region agent log
                try:
                    with open(log_path, 'a') as f:
                        f.write(json.dumps({
                            'location': 'snapshots.py:_detect_churn_event:gap_churn_check',
                            'message': 'Checking if gap churn is in month',
                            'data': {
                                'user_id': user_id,
                                'month_start': month_start.isoformat(),
                                'churn_event_ts': str(churn_event_ts),
                                'churn_in_month': churn_in_month,
                                'next_month_start': str(get_next_month_start(month_start))
                            },
                            'timestamp': int(datetime.now().timestamp() * 1000),
                            'sessionId': 'debug-session',
                            'runId': 'post-fix',
                            'hypothesisId': 'H'
                        }) + '\n')
                except: pass
                # #endregion
                
                if churn_in_month:
                    return churn_event_ts, True
    
    # 3. 检查最后一个 interval 的结束（如果最后一个订阅结束且无后续订阅，也是 churn）
    if len(merged_intervals) > 0:
        last_interval_end = merged_intervals[-1][1]
        
        # #region agent log
        try:
            with open(log_path, 'a') as f:
                f.write(json.dumps({
                    'location': 'snapshots.py:_detect_churn_event:last_interval',
                    'message': 'Checking last interval end',
                    'data': {
                        'user_id': user_id,
                        'month_start': month_start.isoformat(),
                        'last_interval_end': str(last_interval_end),
                        'end_date': str(config.end_date),
                        'is_before_end_date': last_interval_end < config.end_date,
                        'is_in_month': is_in_month(last_interval_end, month_start) if last_interval_end < config.end_date else False
                    },
                    'timestamp': int(datetime.now().timestamp() * 1000),
                    'sessionId': 'debug-session',
                    'runId': 'run1',
                    'hypothesisId': 'B'
                }) + '\n')
        except: pass
        # #endregion
        
        # 如果最后一个 interval 结束时间在 end_date 之前（不是 ongoing），且结束时间在月份内
        if last_interval_end < config.end_date and is_in_month(last_interval_end, month_start):
            # 检查是否有支付恢复（在结束时间附近）
            gap_start = last_interval_end - timedelta(days=7)  # 检查结束前 7 天内的支付失败
            gap_end = last_interval_end + timedelta(days=1)  # 检查结束后 1 天内的恢复
            
            user_billing = billing_events[
                (billing_events['user_id'] == user_id) &
                (billing_events['status'] == 'failed') &
                (billing_events['attempt_ts'] >= gap_start) &
                (billing_events['attempt_ts'] < gap_end)
            ]
            
            # 检查是否有支付恢复成功
            has_recovery = False
            for _, billing in user_billing.iterrows():
                if billing['is_recovery_success'] and billing['recovery_success_ts'] <= billing['grace_period_end_ts']:
                    has_recovery = True
                    break
            
            if not has_recovery:
                # 符合条件的 churn event（最后一个订阅结束）
                # #region agent log
                try:
                    with open(log_path, 'a') as f:
                        f.write(json.dumps({
                            'location': 'snapshots.py:_detect_churn_event:churn_found',
                            'message': 'Churn event detected from last interval',
                            'data': {
                                'user_id': user_id,
                                'month_start': month_start.isoformat(),
                                'churn_event_ts': str(last_interval_end),
                                'has_recovery': has_recovery
                            },
                            'timestamp': int(datetime.now().timestamp() * 1000),
                            'sessionId': 'debug-session',
                            'runId': 'run1',
                            'hypothesisId': 'B'
                        }) + '\n')
                except: pass
                # #endregion
                return last_interval_end, True
    
    # #region agent log
    try:
        with open(log_path, 'a') as f:
            f.write(json.dumps({
                'location': 'snapshots.py:_detect_churn_event:no_churn',
                'message': 'No churn event detected',
                'data': {
                    'user_id': user_id,
                    'month_start': month_start.isoformat(),
                    'merged_intervals_count': len(merged_intervals)
                },
                'timestamp': int(datetime.now().timestamp() * 1000),
                'sessionId': 'debug-session',
                'runId': 'run1',
                'hypothesisId': 'C'
            }) + '\n')
    except: pass
    # #endregion
    
    return None, False


def _select_primary_subscription(sub_monthly: pd.DataFrame):
    """
    选择主订阅（按优先级）
    
    优先级：
    1. paid 优先于 trial
    2. plan_term 长期（annual/quarterly）优先于 monthly
    3. plan_tier 更高优先（premium > standard > basic）
    4. paid_active_days_in_month 更长
    5. latest_start_ts 更晚
    """
    if len(sub_monthly) == 0:
        return None
    
    # 按优先级排序
    sub_monthly = sub_monthly.copy()
    sub_monthly['priority'] = 0
    
    # 1. plan_term 优先级（annual > quarterly > monthly）
    term_priority = {'annual': 3, 'quarterly': 2, 'monthly': 1}
    sub_monthly['priority'] += sub_monthly['plan_term'].map(term_priority).fillna(0)
    
    # 2. plan_tier 优先级（premium > standard > basic）
    tier_priority = {'premium': 3, 'standard': 2, 'basic': 1}
    sub_monthly['priority'] += sub_monthly['plan_tier'].map(tier_priority).fillna(0) * 0.1
    
    # 3. paid_active_days_in_month 更长
    sub_monthly['priority'] += sub_monthly['paid_active_days_in_month'] * 0.01
    
    # 4. latest_start_ts 更晚（转换为天数）
    max_start = sub_monthly['latest_start_ts'].max()
    sub_monthly['priority'] += (sub_monthly['latest_start_ts'] - max_start).dt.total_seconds() / 86400 * 0.001
    
    # 选择优先级最高的
    primary = sub_monthly.loc[sub_monthly['priority'].idxmax()]
    return primary['subscription_id']

