"""
配置加载与验证模块
"""
import yaml
from pathlib import Path
from typing import Dict, Any
from datetime import datetime, timedelta
from dateutil.relativedelta import relativedelta
import pytz


class Config:
    """配置管理器"""
    
    def __init__(self, config_path: str):
        self.config_path = Path(config_path)
        self.raw_config = self._load_yaml()
        self.generation_controls = self.raw_config['generation_controls']
        self.storage = self.raw_config.get('storage', {})
        self.data_reduction = self.raw_config.get('data_reduction', {})
        
        # 验证配置
        self._validate()
        
        # 解析时间参数（转换为 LA 时区，确保与时间工具一致）
        LA_TZ = pytz.timezone('America/Los_Angeles')
        self.start_date = LA_TZ.localize(datetime.strptime(
            self.generation_controls['population']['start_date'], 
            '%Y-%m-%d'
        ))
        self.end_date = LA_TZ.localize(datetime.strptime(
            self.generation_controls['population']['end_date'], 
            '%Y-%m-%d'
        ))
        
        # 计算时间锚点（用于"最近N天/月"的计算）
        self.recent_90_days_start = self.end_date - timedelta(days=90)
        self.recent_6_months_start = self.end_date - relativedelta(months=6)
        
    def _load_yaml(self) -> Dict[str, Any]:
        """加载 YAML 配置文件"""
        with open(self.config_path, 'r', encoding='utf-8') as f:
            return yaml.safe_load(f)
    
    def _validate(self):
        """验证配置完整性"""
        required_keys = [
            'generation_controls.population.start_date',
            'generation_controls.population.end_date',
            'generation_controls.churn_model.base_gross_churn_rate',
            'generation_controls.reactivation_model.reactivation_base_rate',
        ]
        
        for key_path in required_keys:
            keys = key_path.split('.')
            value = self.raw_config
            for key in keys:
                if key not in value:
                    raise ValueError(f"Missing required config: {key_path}")
                value = value[key]
        
        # 验证 end_date 必须明确
        if not self.generation_controls['population'].get('end_date'):
            raise ValueError("end_date must be explicitly set (required for 'recent N days/months' calculations)")
        
        # 验证 churn rate 在合理区间
        churn_rate = self.generation_controls['churn_model']['base_gross_churn_rate']
        if not (0.04 <= churn_rate <= 0.06):
            raise ValueError(f"base_gross_churn_rate must be in [0.04, 0.06], got {churn_rate}")
    
    def get(self, key_path: str, default: Any = None) -> Any:
        """获取配置值（支持点号路径）"""
        keys = key_path.split('.')
        value = self.raw_config
        for key in keys:
            if isinstance(value, dict) and key in value:
                value = value[key]
            else:
                return default
        return value
    
    def get_time_range_months(self) -> list:
        """获取所有月份列表"""
        months = []
        current = self.start_date.replace(day=1)
        end_month = self.end_date.replace(day=1)
        
        while current <= end_month:
            months.append(current)
            current = current + relativedelta(months=1)
        
        return months
    
    def is_recent_90_days(self, ts: datetime) -> bool:
        """判断时间是否在最近 90 天内"""
        return self.recent_90_days_start <= ts < self.end_date
    
    def is_recent_6_months(self, month_start: datetime) -> bool:
        """判断月份是否在最近 6 个月内"""
        return self.recent_6_months_start <= month_start < self.end_date

