"""
约束求解器模块
实现"先定盘子再填事件"的生成策略
"""
from typing import Dict, List, Tuple
from datetime import datetime
from dateutil.relativedelta import relativedelta
import numpy as np
import pandas as pd


class ConstraintSolver:
    """
    约束求解器
    
    核心策略：先定月度 flows 盘子（满足硬约束），再下钻到用户/订阅/事件
    """
    
    def __init__(self, config):
        self.config = config
        self.churn_rate = config.generation_controls['churn_model']['base_gross_churn_rate']
        self.reactivation_rate = config.generation_controls['reactivation_model']['reactivation_base_rate']
        self.reactivation_early_proportion = config.generation_controls['reactivation_model']['reactivation_early_proportion']
        self.m1_retention = config.generation_controls['retention_model']['m1_retention_target']
        
    def solve_monthly_flows(
        self, 
        month_start: datetime,
        active_paid_at_start: int,
        paid_adds: int,
        previous_churned_at_end: int = 0
    ) -> Dict[str, int]:
        """
        求解月度 flows（满足硬约束）
        
        Args:
            month_start: 月份第一天
            active_paid_at_start: 月初付费活跃用户数
            paid_adds: 当月付费新增用户数
            previous_churned_at_end: 上月 churn 用户数（用于计算 reactivation）
        
        Returns:
            {
                'active_paid_at_start': int,
                'paid_adds': int,
                'churned_at_end': int,  # 满足 Gross Churn Rate 4-6%
                'reactivated_and_active_at_end': int,  # 满足 Net Churn Rate 0-3%
                'active_paid_at_end': int,  # 验证对账公式
            }
        """
        # 第一步：计算 ChurnedAtEnd（满足 Gross Churn Rate 4-6%）
        churned_at_end = int(active_paid_at_start * self.churn_rate)
        
        # 第二步：计算 ReactivatedAndActiveAtEnd（满足 Net Churn Rate 0-3%）
        # 70% 的回流发生在早期窗口（churn 后 30 天内）
        natural_reactivated = int(
            previous_churned_at_end * self.reactivation_rate * self.reactivation_early_proportion
        )
        
        # 计算确保 Net Churn Rate ≤ 3% 所需的最小 reactivation
        # net_churn_rate = (churned_at_end - reactivated) / active_paid_at_start ≤ 0.03
        # 因此：reactivated ≥ churned_at_end - 0.03 * active_paid_at_start
        max_net_churn = int(active_paid_at_start * 0.03)  # 最大允许 net churn（3%）
        min_required_reactivated = max(0, churned_at_end - max_net_churn)
        
        # 使用自然 reactivation 和最小必需 reactivation 中的较大值
        # 但不超过 churned_at_end（不能有负 net churn）
        reactivated_and_active_at_end = max(natural_reactivated, min_required_reactivated)
        reactivated_and_active_at_end = min(reactivated_and_active_at_end, churned_at_end)
        
        # 第三步：计算 Active Paid @End（验证对账公式）
        active_paid_at_end = (
            active_paid_at_start + 
            paid_adds - 
            churned_at_end + 
            reactivated_and_active_at_end
        )
        
        # 验证对账公式（差异 < 0.5%）
        expected_end = active_paid_at_start + paid_adds - churned_at_end + reactivated_and_active_at_end
        diff_pct = abs(active_paid_at_end - expected_end) / active_paid_at_start if active_paid_at_start > 0 else 0
        
        if diff_pct > 0.005:  # 0.5%
            raise ValueError(
                f"Reconciliation formula violation in {month_start.strftime('%Y-%m')}: "
                f"diff={diff_pct:.4f} > 0.5%"
            )
        
        # 验证 Net Churn Rate（0-3%）
        net_churn = churned_at_end - reactivated_and_active_at_end
        net_churn_rate = net_churn / active_paid_at_start if active_paid_at_start > 0 else 0
        
        if not (0 <= net_churn_rate <= 0.03):
            raise ValueError(
                f"Net Churn Rate violation in {month_start.strftime('%Y-%m')}: "
                f"net_churn_rate={net_churn_rate:.4f} not in [0, 0.03]"
            )
        
        return {
            'active_paid_at_start': active_paid_at_start,
            'paid_adds': paid_adds,
            'churned_at_end': churned_at_end,
            'reactivated_and_active_at_end': reactivated_and_active_at_end,
            'active_paid_at_end': active_paid_at_end,
            'net_churn_rate': net_churn_rate,
        }
    
    def allocate_churn_users(
        self,
        churned_at_end: int,
        candidate_users: pd.DataFrame,
        month_start: datetime
    ) -> pd.DataFrame:
        """
        从候选用户池中分配 churn 用户（使统计上匹配软约束）
        
        Args:
            churned_at_end: 目标 churn 用户数
            candidate_users: 候选用户 DataFrame（必须包含：user_id, tenure_days, engagement_tier, binding_level）
            month_start: 月份第一天
        
        Returns:
            选中的 churn 用户 DataFrame
        """
        if len(candidate_users) < churned_at_end:
            raise ValueError(
                f"Not enough candidate users: {len(candidate_users)} < {churned_at_end}"
            )
        
        # 按软约束分布选择 churn 用户
        # 1. Early churn > Mature churn (1.5-3x)
        # 2. 高 engagement churn < 低 engagement churn
        # 3. 低绑定 early churn 显著更高
        
        # 计算选择权重
        candidate_users = candidate_users.copy()
        candidate_users['churn_weight'] = 1.0
        
        # Early churn 权重（前 90 天）
        early_churn_multiplier = self.config.generation_controls['churn_model']['early_churn_multiplier']
        candidate_users.loc[candidate_users['tenure_days'] <= 90, 'churn_weight'] *= early_churn_multiplier
        
        # Engagement 权重（低 engagement 权重更高）
        engagement_tiers = self.config.generation_controls['engagement_model']['engagement_tiers']
        for tier, config in engagement_tiers.items():
            multiplier = config['churn_multiplier']
            candidate_users.loc[candidate_users['engagement_tier'] == tier, 'churn_weight'] *= multiplier
        
        # 绑定权重（低绑定 early churn 权重更高）
        binding_gap = self.config.generation_controls['binding_model']['binding_vs_early_churn_gap']
        low_binding_early = (candidate_users['binding_level'] == 'low') & (candidate_users['tenure_days'] <= 90)
        candidate_users.loc[low_binding_early, 'churn_weight'] *= (1 + binding_gap)
        
        # 按权重采样
        weights = candidate_users['churn_weight'].values
        weights = weights / weights.sum()  # 归一化
        
        selected_indices = np.random.choice(
            len(candidate_users),
            size=churned_at_end,
            replace=False,
            p=weights
        )
        
        return candidate_users.iloc[selected_indices].copy()
    
    def diagnose_constraint_violation(
        self,
        month_start: datetime,
        actual_churn_rate: float,
        target_churn_rate: float,
        tolerance: float = 0.001
    ) -> Dict[str, any]:
        """
        诊断约束违反并给出调参建议
        
        Args:
            month_start: 月份第一天
            actual_churn_rate: 实际 churn rate
            target_churn_rate: 目标 churn rate
            tolerance: 容忍度
        
        Returns:
            诊断报告和建议
        """
        diff = actual_churn_rate - target_churn_rate
        
        if abs(diff) <= tolerance:
            return {
                'status': 'PASS',
                'message': f"Churn rate within tolerance: {actual_churn_rate:.4f} vs {target_churn_rate:.4f}"
            }
        
        # 计算需要调整的参数
        current_rate = self.config.generation_controls['churn_model']['base_gross_churn_rate']
        suggested_rate = current_rate - diff
        
        return {
            'status': 'FAIL',
            'month': month_start.strftime('%Y-%m'),
            'constraint': 'Gross Churn Rate',
            'actual': actual_churn_rate,
            'target': target_churn_rate,
            'diff': diff,
            'suggestion': {
                'parameter': 'churn_model.base_gross_churn_rate',
                'current': current_rate,
                'suggested': max(0.04, min(0.06, suggested_rate)),  # 限制在 [0.04, 0.06]
                'reason': f"Adjust base_gross_churn_rate from {current_rate:.4f} to {suggested_rate:.4f} to meet target"
            }
        }

