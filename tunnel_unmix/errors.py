"""流水线统一错误类型与业务错误码。

错误码约定（与任务要求一一对应）：
    E_CHAN   通道标识缺失/重复/数量或尺寸不一致
    E_DEPTH  位深声明与像素取值范围不符
    E_ALIGN  色卡-扫描图几何对齐偏移超出容差或尺寸不一致
    E_EST    串扰矩阵估计失败或条件数超上限
    E_REPORT 结构化报告字段缺失或数值超出声明范围
    E_CONFIG 配置文件缺失或格式错误
    E_IO     样本包读写失败
    E_LADDER 泄漏阶梯分级不满足单调升级
"""

from __future__ import annotations


class PipelineError(Exception):
    """所有可预期流水线错误的基类。"""

    code = "E_INTERNAL"
    exit_code = 1

    def __init__(self, message: str, *, field: str | None = None,
                 details: dict | None = None):
        super().__init__(f"[{self.code}] {message}")
        self.message = message
        self.field = field
        self.details = details or {}

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "message": self.message,
            "field": self.field,
            "details": self.details,
        }


class ChanError(PipelineError):
    code = "E_CHAN"
    exit_code = 2


class DepthError(PipelineError):
    code = "E_DEPTH"
    exit_code = 2


class AlignError(PipelineError):
    code = "E_ALIGN"
    exit_code = 2


class EstimationError(PipelineError):
    code = "E_EST"
    exit_code = 3


class ReportError(PipelineError):
    code = "E_REPORT"
    exit_code = 4


class ConfigError(PipelineError):
    code = "E_CONFIG"
    exit_code = 5


class BundleIOError(PipelineError):
    code = "E_IO"
    exit_code = 6


class LadderError(PipelineError):
    code = "E_LADDER"
    exit_code = 7
