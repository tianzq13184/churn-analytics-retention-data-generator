"""
数据量估算工具
"""
from src.config import Config


def estimate_mysql_size(config: Config) -> float:
    """估算 MySQL 存储大小（GB）"""
    total_users = config.generation_controls['population']['total_users']
    months = len(config.get_time_range_months())
    
    size_mb = 0
    
    # users (全量)
    size_mb += total_users * 0.1  # ~100 bytes per user
    
    # acquisition_attribution (全量)
    size_mb += total_users * 0.04  # ~40 bytes per user
    
    # subscriptions (全量，假设平均 1.2 订阅/用户)
    size_mb += total_users * 1.2 * 0.2  # ~200 bytes per subscription
    
    # billing_events (最近 90 天)
    recent_90_days_ratio = 90 / (months * 30)
    size_mb += total_users * 1.2 * 12 * recent_90_days_ratio * 0.2  # ~200 bytes per event
    
    # user_monthly_hot (最近 6 个月)
    recent_6_months_ratio = 6 / months
    size_mb += total_users * recent_6_months_ratio * 0.5  # ~500 bytes per record
    
    return size_mb / 1024  # Convert to GB


def estimate_s3_size(config: Config) -> float:
    """估算 S3 存储大小（GB，压缩后）"""
    total_users = config.generation_controls['population']['total_users']
    months = len(config.get_time_range_months())
    
    size_mb = 0
    
    # billing_events (全量，Parquet 压缩)
    size_mb += total_users * 1.2 * 12 * months * 0.07  # ~70 bytes per event (compressed)
    
    # subscription_monthly (全量，Parquet 压缩)
    size_mb += total_users * 1.2 * months * 0.04  # ~40 bytes per record (compressed)
    
    # user_monthly (全量，Parquet 压缩)
    size_mb += total_users * months * 0.05  # ~50 bytes per record (compressed)
    
    # user_events (降量后，Parquet 压缩)
    # 假设只保留关键事件，采样率 10%
    size_mb += total_users * 50 * months * 0.1 * 0.02  # ~20 bytes per event (compressed, sampled)
    
    # user_watch_daily (降量后，Parquet 压缩)
    # 假设只保留活跃用户（50%）
    size_mb += total_users * 0.5 * months * 0.01  # ~10 bytes per record (compressed)
    
    return size_mb / 1024  # Convert to GB




