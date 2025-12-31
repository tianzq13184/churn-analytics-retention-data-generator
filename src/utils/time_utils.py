"""
时间工具模块
处理时区、时间区间计算、月末快照等
"""
from datetime import datetime, timedelta
from typing import Optional
from dateutil.relativedelta import relativedelta
import pytz


LA_TZ = pytz.timezone('America/Los_Angeles')


def to_la_time(ts: datetime) -> datetime:
    """转换为 LA 时区时间"""
    if ts.tzinfo is None:
        # 假设是 UTC，转换为 LA
        ts = pytz.UTC.localize(ts)
    return ts.astimezone(LA_TZ)


def get_month_start(month: datetime) -> datetime:
    """获取月份第一天 00:00:00（LA 时区）"""
    month_start = month.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if month_start.tzinfo is None:
        month_start = LA_TZ.localize(month_start)
    return month_start


def get_next_month_start(month: datetime) -> datetime:
    """获取下个月第一天 00:00:00（LA 时区）"""
    next_month = month + relativedelta(months=1)
    return get_month_start(next_month)


def is_in_month(ts: datetime, month_start: datetime) -> bool:
    """
    判断时间是否在月份内（半开区间 [month_start, next_month_start)）
    
    Args:
        ts: 待判断的时间
        month_start: 月份第一天 00:00:00
    
    Returns:
        True if month_start <= ts < next_month_start
    """
    next_month_start = get_next_month_start(month_start)
    return month_start <= ts < next_month_start


def is_active_at_month_end(entitlement_end_ts: Optional[datetime], month_start: datetime) -> bool:
    """
    判断月末是否仍有付费权益（边界包含规则）
    
    规则：entitlement_end_ts >= next_month_start_ts 视为月末仍活跃
    
    Args:
        entitlement_end_ts: 权益结束时间（None 表示 ongoing）
        month_start: 月份第一天
    
    Returns:
        True if 月末仍有权益
    """
    next_month_start = get_next_month_start(month_start)
    
    if entitlement_end_ts is None:
        # Ongoing，视为月末仍活跃
        return True
    
    # 边界包含：>= 视为活跃
    return entitlement_end_ts >= next_month_start


def get_month_end_snapshot_ts(month_start: datetime) -> datetime:
    """
    获取月末快照时间点
    
    规则：month_end_snapshot_ts = next_month_start_ts（下月第一天的前一瞬间）
    
    工程等价：entitlement_end_ts >= next_month_start_ts 视为月末仍活跃
    """
    return get_next_month_start(month_start)


def calculate_tenure_days(first_paid_start_ts: datetime, reference_ts: datetime) -> int:
    """计算订阅时长（天数）"""
    if first_paid_start_ts is None:
        return 0
    delta = reference_ts - first_paid_start_ts
    return max(0, delta.days)


def get_tenure_bucket(tenure_days: int) -> str:
    """获取 tenure 分桶"""
    if tenure_days <= 30:
        return "0-30"
    elif tenure_days <= 90:
        return "31-90"
    elif tenure_days <= 180:
        return "91-180"
    elif tenure_days <= 365:
        return "181-365"
    else:
        return "366+"


def is_early_churn(tenure_days: int, churn_ts: datetime, first_paid_start_ts: datetime) -> bool:
    """
    判断是否为 Early Churn（前 90 天）
    
    Args:
        tenure_days: 订阅时长（天数）
        churn_ts: Churn 事件时间
        first_paid_start_ts: 首次付费开始时间
    
    Returns:
        True if churn 发生在首次付费后 90 天内
    """
    if first_paid_start_ts is None:
        return False
    
    delta = churn_ts - first_paid_start_ts
    return 0 <= delta.days <= 90

