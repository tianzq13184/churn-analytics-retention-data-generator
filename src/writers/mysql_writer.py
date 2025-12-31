"""
MySQL 写入器（热数据）
支持批量写入和自动清理（基于 end_date 计算"最近N天/月"）
"""
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
import pandas as pd
from typing import Optional
from datetime import datetime, timedelta
from dateutil.relativedelta import relativedelta


class MySQLWriter:
    """MySQL 写入器（支持热数据保留策略）"""
    
    def __init__(
        self,
        host: str,
        port: int,
        database: str,
        user: str,
        password: str,
        config
    ):
        self.config = config
        connection_string = f"mysql+mysqlconnector://{user}:{password}@{host}:{port}/{database}"
        self.engine = create_engine(connection_string, echo=False)
        self.Session = sessionmaker(bind=self.engine)
    
    def write_table(
        self,
        df: pd.DataFrame,
        table_name: str,
        if_exists: str = 'replace',
        chunk_size: int = 10000
    ):
        """
        写入表（批量写入）
        
        Args:
            df: DataFrame
            table_name: 表名
            if_exists: 'replace' 或 'append'
            chunk_size: 每批写入行数
        """
        if len(df) == 0:
            return
        
        # 批量写入
        for i in range(0, len(df), chunk_size):
            chunk = df.iloc[i:i + chunk_size]
            chunk.to_sql(
                table_name,
                self.engine,
                if_exists=if_exists if i == 0 else 'append',
                index=False,
                method='multi',
                chunksize=chunk_size
            )
    
    def write_billing_events(
        self,
        df: pd.DataFrame,
        table_name: str = 'billing_events'
    ):
        """
        写入 billing_events（只保留最近 90 天）
        
        规则：基于 end_date 计算 recent_90_days_start，只保留该时间之后的数据
        """
        if len(df) == 0:
            return
        
        # 过滤：只保留最近 90 天的数据
        recent_90_days_start = self.config.recent_90_days_start
        filtered_df = df[df['attempt_ts'] >= recent_90_days_start].copy()
        
        if len(filtered_df) == 0:
            return
        
        # 先清理旧数据
        with self.engine.connect() as conn:
            conn.execute(text(
                f"DELETE FROM {table_name} WHERE attempt_ts < :cutoff"
            ), {'cutoff': recent_90_days_start})
            conn.commit()
        
        # 写入新数据
        self.write_table(filtered_df, table_name, if_exists='append')
    
    def write_user_monthly_hot(
        self,
        df: pd.DataFrame,
        table_name: str = 'user_monthly_hot'
    ):
        """
        写入 user_monthly_hot（只保留最近 6 个月）
        
        规则：基于 end_date 计算 recent_6_months_start，只保留该时间之后的数据
        """
        if len(df) == 0:
            return
        
        # 过滤：只保留最近 6 个月的数据
        recent_6_months_start = self.config.recent_6_months_start
        filtered_df = df[df['month_start'] >= recent_6_months_start].copy()
        
        if len(filtered_df) == 0:
            return
        
        # 先清理旧数据
        with self.engine.connect() as conn:
            conn.execute(text(
                f"DELETE FROM {table_name} WHERE month_start < :cutoff"
            ), {'cutoff': recent_6_months_start})
            conn.commit()
        
        # 写入新数据
        self.write_table(filtered_df, table_name, if_exists='append')




