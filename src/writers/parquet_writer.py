"""
Parquet 写入器（S3 本地目录模拟）
"""
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from pathlib import Path
from typing import Optional
from datetime import datetime


class ParquetWriter:
    """Parquet 写入器（按月份分区）"""
    
    def __init__(self, base_path: str, compression: str = 'snappy'):
        self.base_path = Path(base_path)
        self.base_path.mkdir(parents=True, exist_ok=True)
        self.compression = compression
    
    def write_table(
        self,
        df: pd.DataFrame,
        table_name: str,
        partition_cols: Optional[list] = None,
        partition_values: Optional[dict] = None
    ):
        """
        写入 Parquet 文件
        
        Args:
            df: DataFrame
            table_name: 表名
            partition_cols: 分区列（例如 ['month']）
            partition_values: 分区值（例如 {'month': '2024-01'}）
        """
        if len(df) == 0:
            return
        
        # 构建输出路径
        if partition_cols and partition_values:
            # 按分区写入
            partition_path = '/'.join([f"{col}={val}" for col, val in zip(partition_cols, partition_values.values())])
            output_dir = self.base_path / table_name / partition_path
        else:
            output_dir = self.base_path / table_name
        
        output_dir.mkdir(parents=True, exist_ok=True)
        
        # 写入 Parquet
        table = pa.Table.from_pandas(df)
        output_file = output_dir / "part-00000.parquet"
        
        pq.write_table(
            table,
            output_file,
            compression=self.compression,
            use_dictionary=True,
        )
    
    def write_by_month(
        self,
        df: pd.DataFrame,
        table_name: str,
        month_col: str = 'month_start'
    ):
        """按月份分区写入"""
        if len(df) == 0:
            return
        
        # 按月份分组写入
        for month_start, month_df in df.groupby(month_col):
            month_str = month_start.strftime('%Y-%m') if isinstance(month_start, datetime) else str(month_start)
            self.write_table(
                month_df.drop(columns=[month_col]),
                table_name,
                partition_cols=['month'],
                partition_values={'month': month_str}
            )
    
    def write_by_month_and_type(
        self,
        df: pd.DataFrame,
        table_name: str,
        month_col: str = 'month_start',
        type_col: str = 'event_type'
    ):
        """按月份和类型二级分区写入（用于 user_events）"""
        if len(df) == 0:
            return
        
        for (month_start, event_type), group_df in df.groupby([month_col, type_col]):
            month_str = month_start.strftime('%Y-%m') if isinstance(month_start, datetime) else str(month_start)
            self.write_table(
                group_df.drop(columns=[month_col, type_col]),
                table_name,
                partition_cols=['month', 'event_type'],
                partition_values={'month': month_str, 'event_type': event_type}
            )




