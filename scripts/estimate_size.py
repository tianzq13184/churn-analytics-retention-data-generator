"""
数据量估算脚本
根据 controls.yaml 估算 MySQL/S3 大小，并在超限时自动建议降量
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.config import Config


def estimate_data_sizes(config: Config) -> dict:
    """
    估算数据大小
    
    Returns:
        {
            'mysql': {'size_gb': float, 'target_gb': 15, 'status': 'OK/EXCEED'},
            's3': {'size_gb': float, 'target_gb': 100, 'status': 'OK/EXCEED'},
            'suggestions': [...]
        }
    """
    total_users = config.generation_controls['population']['total_users']
    months = len(config.get_time_range_months())
    
    # MySQL 估算
    mysql_size = 0
    
    # users (全量)
    mysql_size += total_users * 0.0001  # ~100 bytes per user
    
    # acquisition_attribution (全量)
    mysql_size += total_users * 0.00004  # ~40 bytes per user
    
    # subscriptions (全量，假设平均 1.2 订阅/用户)
    mysql_size += total_users * 1.2 * 0.0002  # ~200 bytes per subscription
    
    # billing_events (最近 90 天)
    recent_90_days_ratio = 90 / (months * 30)
    mysql_size += total_users * 1.2 * 12 * recent_90_days_ratio * 0.0002  # ~200 bytes per event
    
    # user_monthly_hot (最近 6 个月)
    recent_6_months_ratio = 6 / months
    mysql_size += total_users * recent_6_months_ratio * 0.0005  # ~500 bytes per record
    
    mysql_size_gb = mysql_size / 1024
    mysql_target_gb = 15
    mysql_status = 'OK' if mysql_size_gb <= mysql_target_gb else 'EXCEED'
    
    # S3 估算（压缩后）
    s3_size = 0
    
    # billing_events (全量，Parquet 压缩)
    s3_size += total_users * 1.2 * 12 * months * 0.00007  # ~70 bytes per event (compressed)
    
    # subscription_monthly (全量，Parquet 压缩)
    s3_size += total_users * 1.2 * months * 0.00004  # ~40 bytes per record (compressed)
    
    # user_monthly (全量，Parquet 压缩)
    s3_size += total_users * months * 0.00005  # ~50 bytes per record (compressed)
    
    # user_events (降量后，Parquet 压缩)
    # 假设只保留关键事件，采样率 10%
    s3_size += total_users * 50 * months * 0.1 * 0.00002  # ~20 bytes per event (compressed, sampled)
    
    # user_watch_daily (降量后，Parquet 压缩)
    # 假设只保留活跃用户（50%）
    s3_size += total_users * 0.5 * months * 0.00001  # ~10 bytes per record (compressed)
    
    s3_size_gb = s3_size / 1024
    s3_target_gb = 100
    s3_status = 'OK' if s3_size_gb <= s3_target_gb else 'EXCEED'
    
    # 生成建议
    suggestions = []
    
    if mysql_status == 'EXCEED':
        suggestions.append({
            'type': 'mysql',
            'action': 'Reduce billing_events retention from 90 days to 60 days',
            'estimated_savings_gb': (90 - 60) / 90 * total_users * 1.2 * 12 * recent_90_days_ratio * 0.0002 / 1024
        })
        suggestions.append({
            'type': 'mysql',
            'action': 'Reduce user_monthly_hot retention from 6 months to 3 months',
            'estimated_savings_gb': (6 - 3) / 6 * total_users * recent_6_months_ratio * 0.0005 / 1024
        })
    
    if s3_status == 'EXCEED':
        suggestions.append({
            'type': 's3',
            'action': 'Reduce user_events sampling rate from 10% to 5%',
            'estimated_savings_gb': 0.05 * total_users * 50 * months * 0.00002 / 1024
        })
        suggestions.append({
            'type': 's3',
            'action': 'Reduce user_watch_daily active user ratio from 50% to 30%',
            'estimated_savings_gb': 0.2 * total_users * months * 0.00001 / 1024
        })
    
    return {
        'mysql': {
            'size_gb': mysql_size_gb,
            'target_gb': mysql_target_gb,
            'status': mysql_status
        },
        's3': {
            'size_gb': s3_size_gb,
            'target_gb': s3_target_gb,
            'status': s3_status
        },
        'suggestions': suggestions
    }


def main():
    parser = argparse.ArgumentParser(description='Estimate data sizes')
    parser.add_argument('--config', type=str, required=True, help='Config file path')
    
    args = parser.parse_args()
    
    config = Config(args.config)
    estimates = estimate_data_sizes(config)
    
    print("=== Data Size Estimates ===")
    print(f"\nMySQL:")
    print(f"  Estimated: {estimates['mysql']['size_gb']:.2f} GB")
    print(f"  Target: {estimates['mysql']['target_gb']} GB")
    print(f"  Status: {estimates['mysql']['status']} {'✅' if estimates['mysql']['status'] == 'OK' else '❌'}")
    
    print(f"\nS3:")
    print(f"  Estimated: {estimates['s3']['size_gb']:.2f} GB")
    print(f"  Target: {estimates['s3']['target_gb']} GB")
    print(f"  Status: {estimates['s3']['status']} {'✅' if estimates['s3']['status'] == 'OK' else '❌'}")
    
    if estimates['suggestions']:
        print(f"\n=== Suggestions (if exceeded) ===")
        for suggestion in estimates['suggestions']:
            print(f"\n{suggestion['type'].upper()}: {suggestion['action']}")
            print(f"  Estimated savings: {suggestion['estimated_savings_gb']:.2f} GB")


if __name__ == '__main__':
    main()




