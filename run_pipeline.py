"""
主入口：按 phase 顺序执行数据生成
"""
import argparse
import numpy as np
import pandas as pd
from pathlib import Path
from tqdm import tqdm
import sys
from dateutil.relativedelta import relativedelta

# 添加项目路径
sys.path.insert(0, str(Path(__file__).parent))

from src.config import Config
from src.generators.dim import generate_dim_plan, generate_dim_month
from src.generators.users import generate_users, generate_acquisition_attribution
from src.generators.subscriptions import generate_subscriptions
from src.generators.billing import generate_billing_events
from src.generators.snapshots import generate_subscription_monthly, generate_user_monthly
from src.generators.reactivation import generate_reactivations
from src.writers.parquet_writer import ParquetWriter
from src.writers.mysql_writer import MySQLWriter
from src.utils.constraint_solver import ConstraintSolver


def main():
    parser = argparse.ArgumentParser(description='Synthetic Data Generator for Subscription Churn Analytics')
    parser.add_argument('--config', type=str, required=True, help='Config file path')
    parser.add_argument('--seed', type=int, default=42, help='Random seed')
    parser.add_argument('--output-dir', type=str, default='./output', help='Output directory')
    parser.add_argument('--skip-mysql', action='store_true', help='Skip MySQL writes')
    parser.add_argument('--mysql-host', type=str, default='localhost', help='MySQL host')
    parser.add_argument('--mysql-port', type=int, default=3306, help='MySQL port')
    parser.add_argument('--mysql-user', type=str, default='root', help='MySQL user')
    parser.add_argument('--mysql-password', type=str, default='', help='MySQL password')
    
    args = parser.parse_args()
    
    # 设置随机种子
    np.random.seed(args.seed)
    
    # 加载配置
    print("Loading config...")
    config = Config(args.config)
    
    # 初始化写入器
    parquet_writer = ParquetWriter(
        base_path=Path(args.output_dir) / 's3',
        compression=config.storage.get('s3', {}).get('compression', 'snappy')
    )
    
    mysql_writer = None
    if not args.skip_mysql and config.storage.get('mysql', {}).get('enabled', False):
        try:
            mysql_writer = MySQLWriter(
                host=args.mysql_host,
                port=args.mysql_port,
                database=config.storage['mysql']['database'],
                user=args.mysql_user,
                password=args.mysql_password,
                config=config
            )
            print("MySQL connection established")
        except Exception as e:
            print(f"Warning: Failed to connect to MySQL: {e}")
            print("Continuing without MySQL writes...")
            mysql_writer = None
    
    # Phase 0: 维度表
    print("\n=== Phase 0: Generating dimension tables ===")
    dim_plan = generate_dim_plan()
    dim_month = generate_dim_month(config)
    
    if mysql_writer:
        mysql_writer.write_table(dim_plan, 'dim_plan')
        mysql_writer.write_table(dim_month, 'dim_month')
    parquet_writer.write_table(dim_plan, 'dim_plan')
    parquet_writer.write_table(dim_month, 'dim_month')
    
    # Phase 1: 用户基础信息
    print("\n=== Phase 1: Generating users ===")
    users = generate_users(config, dim_month)
    acquisition_attribution = generate_acquisition_attribution(users, config)
    
    if mysql_writer:
        mysql_writer.write_table(users, 'users')
        mysql_writer.write_table(acquisition_attribution, 'acquisition_attribution')
    parquet_writer.write_table(users, 'users')
    parquet_writer.write_table(acquisition_attribution, 'acquisition_attribution')
    
    # Phase 2: 订阅生命周期（需要先计算月度 flows）
    print("\n=== Phase 2: Generating subscriptions ===")
    
    # 先计算月度 flows 盘子（满足硬约束）
    constraint_solver = ConstraintSolver(config)
    monthly_flows = {}
    active_paid_at_start = 0
    
    for month_start in config.get_time_range_months():
        # 简化：假设 active_paid_at_start 平滑增长
        if month_start == config.start_date.replace(day=1):
            active_paid_at_start = len(users) // len(config.get_time_range_months())
        else:
            # 基于上月 flows 计算
            prev_month = month_start - relativedelta(months=1)
            prev_month_str = prev_month.strftime('%Y-%m')
            if prev_month_str in monthly_flows:
                active_paid_at_start = monthly_flows[prev_month_str]['active_paid_at_end']
            else:
                active_paid_at_start = len(users) // len(config.get_time_range_months())
        
        # 计算当月 flows
        paid_adds = int(np.random.normal(
            config.generation_controls['population']['monthly_new_users_mean'],
            config.generation_controls['population']['monthly_new_users_std']
        ))
        paid_adds = max(0, paid_adds)
        
        prev_month = month_start - relativedelta(months=1)
        prev_month_str = prev_month.strftime('%Y-%m')
        previous_churned_at_end = monthly_flows.get(prev_month_str, {}).get('churned_at_end', 0)
        
        flows = constraint_solver.solve_monthly_flows(
            month_start=month_start,
            active_paid_at_start=active_paid_at_start,
            paid_adds=paid_adds,
            previous_churned_at_end=previous_churned_at_end
        )
        
        monthly_flows[month_start.strftime('%Y-%m')] = flows
    
    subscriptions = generate_subscriptions(users, dim_plan, config, monthly_flows)
    
    if mysql_writer:
        mysql_writer.write_table(subscriptions, 'subscriptions')
    parquet_writer.write_table(subscriptions, 'subscriptions')
    
    # Phase 3: 支付事件
    print("\n=== Phase 3: Generating billing events ===")
    billing_events = generate_billing_events(subscriptions, config)
    
    if mysql_writer:
        mysql_writer.write_billing_events(billing_events, 'billing_events')
    # 转换 attempt_ts 为 month_start 用于分区
    if len(billing_events) > 0:
        billing_events['month_start'] = pd.to_datetime(billing_events['attempt_ts']).dt.to_period('M').dt.to_timestamp()
        parquet_writer.write_by_month(billing_events, 'billing_events', month_col='month_start')
    
    # Phase 6: 订阅级月度快照
    print("\n=== Phase 6: Generating subscription_monthly ===")
    subscription_monthly = generate_subscription_monthly(subscriptions, dim_plan, dim_month, config)
    parquet_writer.write_by_month(subscription_monthly, 'subscription_monthly')
    
    # Phase 7: 用户级月度快照
    print("\n=== Phase 7: Generating user_monthly ===")
    user_monthly = generate_user_monthly(subscription_monthly, subscriptions, billing_events, config, monthly_flows)
    
    if mysql_writer:
        mysql_writer.write_user_monthly_hot(user_monthly, 'user_monthly_hot')
    parquet_writer.write_by_month(user_monthly, 'user_monthly')
    
    # Phase 7.5: 回流生成
    print("\n=== Phase 7.5: Generating reactivations ===")
    reactivation_subscriptions = generate_reactivations(
        user_monthly, subscriptions, dim_plan, config, monthly_flows
    )
    
    if len(reactivation_subscriptions) > 0:
        # 合并到 subscriptions
        subscriptions = pd.concat([subscriptions, reactivation_subscriptions], ignore_index=True)
        
        # 重新生成相关表
        billing_events_new = generate_billing_events(reactivation_subscriptions, config)
        billing_events = pd.concat([billing_events, billing_events_new], ignore_index=True)
        
        subscription_monthly_new = generate_subscription_monthly(
            reactivation_subscriptions, dim_plan, dim_month, config
        )
        subscription_monthly = pd.concat([subscription_monthly, subscription_monthly_new], ignore_index=True)
        
        user_monthly = generate_user_monthly(subscription_monthly, subscriptions, billing_events, config, monthly_flows)
        
        # 重新写入
        if mysql_writer:
            mysql_writer.write_table(reactivation_subscriptions, 'subscriptions', if_exists='append')
            mysql_writer.write_billing_events(billing_events_new, 'billing_events')
            mysql_writer.write_user_monthly_hot(user_monthly, 'user_monthly_hot')
        parquet_writer.write_by_month(subscription_monthly_new, 'subscription_monthly')
        parquet_writer.write_by_month(user_monthly, 'user_monthly')
    
    print("\n=== Data generation completed ===")
    print(f"Output directory: {args.output_dir}")
    print(f"Total users: {len(users)}")
    print(f"Total subscriptions: {len(subscriptions)}")
    print(f"Total billing events: {len(billing_events)}")
    print(f"Total user_monthly records: {len(user_monthly)}")


if __name__ == '__main__':
    main()

