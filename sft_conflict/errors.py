"""业务错误码与显式异常。

训练过程中任何异常输入都会抛出 :class:`PipelineError`，由命令行入口统一
映射为非零退出码与 ``{"error_code", "message"}`` 结构，绝不静默跳过。
"""

from __future__ import annotations


class PipelineError(Exception):
    """带业务错误码的流水线异常基类。"""

    error_code = "E_PIPELINE"

    def __init__(self, message: str, *, sample_id: str | None = None):
        super().__init__(message)
        self.message = message
        self.sample_id = sample_id

    def to_dict(self) -> dict:
        payload = {"error_code": self.error_code, "message": self.message}
        if self.sample_id is not None:
            payload["sample_id"] = self.sample_id
        return payload


class MissingFieldError(PipelineError):
    """样本缺失必填输入字段。"""

    error_code = "E_MISSING_FIELD"


class InvalidDifficultyError(PipelineError):
    """任务难度标签非法（不在 易/中/难 中）。"""

    error_code = "E_INVALID_DIFFICULTY"


class MissingDifficultyError(PipelineError):
    """样本缺失难度标签（该类样本不得进入训练批次）。"""

    error_code = "E_MISSING_DIFFICULTY"


class UnknownTaskError(PipelineError):
    """出现清单之外的任务名。"""

    error_code = "E_UNKNOWN_TASK"


class SchemaError(PipelineError):
    """样本或配置文件整体结构不合法。"""

    error_code = "E_SCHEMA"


class NonFiniteGradientError(PipelineError):
    """梯度计算出现 NaN/Inf，禁止进入参数更新。"""

    error_code = "E_NON_FINITE_GRADIENT"


class NonFiniteLossError(PipelineError):
    """损失出现 NaN/Inf。"""

    error_code = "E_NON_FINITE_LOSS"


class ManifestError(PipelineError):
    """运行清单缺失、损坏或复算结果不一致。"""

    error_code = "E_MANIFEST"


class ConfigError(PipelineError):
    """基座/训练配置不合法。"""

    error_code = "E_CONFIG"


ERROR_EXIT_CODES: dict[str, int] = {
    "E_MISSING_FIELD": 11,
    "E_MISSING_DIFFICULTY": 12,
    "E_INVALID_DIFFICULTY": 13,
    "E_UNKNOWN_TASK": 14,
    "E_SCHEMA": 15,
    "E_NON_FINITE_GRADIENT": 21,
    "E_NON_FINITE_LOSS": 22,
    "E_MANIFEST": 31,
    "E_CONFIG": 32,
    "E_PIPELINE": 90,
}
