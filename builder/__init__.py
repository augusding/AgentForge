"""
AgentForge V3 — Profile Builder 模块

将客户业务流程、岗位职责、行业经验转化为可运行的 Profile 配置。
用 AI 生成 AI 的配置，4天完成客户交付。
"""

from builder.models import BuildPhase, BuildSession, IntakeData, GeneratedProfile, CalibrationCase
from builder.engine import BuilderEngine
from builder.intake import IntakeCollector
from builder.generator import ProfileGenerator
from builder.validator import ProfileValidator
from builder.calibrator import ProfileCalibrator
from builder.exporter import ProfileExporter
from builder.optimizer import ProfileOptimizer

__all__ = [
    # Models
    "BuildPhase",
    "BuildSession",
    "IntakeData",
    "GeneratedProfile",
    "CalibrationCase",
    # Engine
    "BuilderEngine",
    # Modules
    "IntakeCollector",
    "ProfileGenerator",
    "ProfileValidator",
    "ProfileCalibrator",
    "ProfileExporter",
    "ProfileOptimizer",
]
