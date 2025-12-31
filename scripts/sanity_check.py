"""
Sanity-Check 主脚本
检查所有 Hard/Soft Constraints 和对账公式
"""
import argparse
import pandas as pd
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.config import Config
from src.validators.hard_checks import check_hard_constraints
from src.validators.reconciliation import check_reconciliation


def main():
    parser = argparse.ArgumentParser(description='Sanity-Check for Synthetic Data')
    parser.add_argument('--data-dir', type=str, required=True, help='Data directory (S3 local path)')
    parser.add_argument('--config', type=str, required=True, help='Config file path')
    parser.add_argument('--check-type', type=str, choices=['hard', 'soft', 'reconciliation', 'all'], 
                       default='all', help='Check type')
    parser.add_argument('--output-report', type=str, help='Output report path (HTML)')
    
    args = parser.parse_args()
    
    # 加载配置
    config = Config(args.config)
    
    # 加载数据
    data_dir = Path(args.data_dir)
    user_monthly_path = data_dir / 'user_monthly'
    
    print("Loading user_monthly data...")
    user_monthly_files = list(user_monthly_path.glob('**/*.parquet'))
    if len(user_monthly_files) == 0:
        print(f"Error: No user_monthly files found in {user_monthly_path}")
        print(f"\n💡 Hint: You need to run data generation first:")
        print(f"   python run_pipeline.py --config {args.config} --seed 42 --skip-mysql")
        return
    
    # 读取 Parquet 文件并重建 month_start 列（从分区路径提取）
    dfs = []
    for parquet_file in user_monthly_files:
        df = pd.read_parquet(parquet_file)
        
        # 从分区路径提取月份：path/to/user_monthly/month=2024-01/part-00000.parquet
        path_parts = parquet_file.parts
        month_str = None
        for part in path_parts:
            if part.startswith('month='):
                month_str = part.split('=')[1]
                break
        
        if month_str:
            # 重建 month_start 列
            df['month_start'] = pd.to_datetime(month_str + '-01')
        else:
            # 如果没有分区信息，尝试从文件名或其他方式获取
            print(f"Warning: Could not extract month from path: {parquet_file}")
            continue
        
        dfs.append(df)
    
    if len(dfs) == 0:
        print("Error: No valid data files found")
        return
    
    user_monthly = pd.concat(dfs, ignore_index=True)
    
    # 确保 month_start 是 datetime 类型
    user_monthly['month_start'] = pd.to_datetime(user_monthly['month_start'])
    
    print(f"Loaded {len(user_monthly)} user_monthly records")
    
    # 执行检查
    results = {}
    
    if args.check_type in ['hard', 'all']:
        print("\n=== Checking Hard Constraints ===")
        hard_results = check_hard_constraints(user_monthly, config)
        results['hard'] = hard_results
        
        # 打印结果
        for key, result in hard_results.items():
            status = result.get('status', 'UNKNOWN')
            status_symbol = '✅' if status == 'PASS' else '❌' if status == 'FAIL' else '⚠️'
            print(f"{status_symbol} {key}: {status}")
            if status == 'FAIL':
                print(f"   Details: {result}")
    
    if args.check_type in ['reconciliation', 'all']:
        print("\n=== Checking Reconciliation Formula ===")
        recon_results = check_reconciliation(user_monthly, config)
        results['reconciliation'] = recon_results
        
        # 打印结果
        for month, result in recon_results.items():
            status = result.get('status', 'UNKNOWN')
            status_symbol = '✅' if status == 'PASS' else '❌'
            print(f"{status_symbol} {month}: {status} (diff={result.get('diff_pct', 0):.4f})")
    
    # 生成报告
    if args.output_report:
        generate_html_report(results, args.output_report)
        print(f"\nReport saved to: {args.output_report}")
    
    # 总结
    print("\n=== Summary ===")
    total_checks = sum(len(v) for v in results.values())
    passed_checks = sum(
        sum(1 for r in v.values() if r.get('status') == 'PASS')
        for v in results.values()
    )
    failed_checks = sum(
        sum(1 for r in v.values() if r.get('status') == 'FAIL')
        for v in results.values()
    )
    
    print(f"Total checks: {total_checks}")
    print(f"Passed: {passed_checks} ✅")
    print(f"Failed: {failed_checks} ❌")
    
    if failed_checks > 0:
        print("\n⚠️  Some checks failed. Please review the details above.")
        sys.exit(1)
    else:
        print("\n✅ All checks passed!")


def generate_html_report(results: dict, output_path: str):
    """生成 HTML 报告"""
    html = """
    <!DOCTYPE html>
    <html>
    <head>
        <title>Sanity-Check Report</title>
        <style>
            body { font-family: Arial, sans-serif; margin: 20px; }
            table { border-collapse: collapse; width: 100%; }
            th, td { border: 1px solid #ddd; padding: 8px; text-align: left; }
            th { background-color: #f2f2f2; }
            .pass { background-color: #d4edda; }
            .fail { background-color: #f8d7da; }
        </style>
    </head>
    <body>
        <h1>Sanity-Check Report</h1>
    """
    
    for check_type, check_results in results.items():
        html += f"<h2>{check_type.upper()} Checks</h2>"
        html += "<table>"
        html += "<tr><th>Check</th><th>Status</th><th>Details</th></tr>"
        
        for key, result in check_results.items():
            status = result.get('status', 'UNKNOWN')
            status_class = 'pass' if status == 'PASS' else 'fail'
            html += f"<tr class='{status_class}'>"
            html += f"<td>{key}</td>"
            html += f"<td>{status}</td>"
            html += f"<td>{result}</td>"
            html += "</tr>"
        
        html += "</table>"
    
    html += """
    </body>
    </html>
    """
    
    with open(output_path, 'w') as f:
        f.write(html)


if __name__ == '__main__':
    main()

