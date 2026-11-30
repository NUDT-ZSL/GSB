"""Business error codes and exception types used by the runtime-filter chain."""

from dataclasses import dataclass


class RuntimeFilterError(Exception):
    """Base class for recoverable runtime-filter failures."""

    code = "RTF_ERROR"

    def __init__(self, message: str, *, detail: dict | None = None):
        super().__init__(message)
        self.message = message
        self.detail = detail or {}


class PlanError(RuntimeFilterError):
    code = "PLAN_INVALID"


class ConfigurationError(RuntimeFilterError):
    code = "CONFIG_INVALID"


class KeyNormalizationError(RuntimeFilterError):
    code = "KEY_NORMALIZATION_FAILED"


class BloomFilterError(RuntimeFilterError):
    code = "BLOOM_ERROR"


class FilterDeserializationError(BloomFilterError):
    code = "FILTER_DESERIALIZE_FAILED"


class PartitionUnreadableError(RuntimeFilterError):
    code = "PARTITION_UNREADABLE"


class StatsSummaryError(RuntimeFilterError):
    code = "STATS_SUMMARY_INVALID"


@dataclass(frozen=True)
class BusinessCode:
    """Stable codes written to the error ledger."""

    code: str
    message: str


CODES = {
    "DIM_KEY_COLUMN_MISSING": BusinessCode(
        "DIM_KEY_COLUMN_MISSING", "维表构建端缺少连接键列"
    ),
    "PROBE_KEY_COLUMN_MISSING": BusinessCode(
        "PROBE_KEY_COLUMN_MISSING", "事实表扫描端缺少连接键列"
    ),
    "BUILD_KEY_HAS_NULL": BusinessCode(
        "BUILD_KEY_HAS_NULL", "维表构建端连接键存在空值，过滤器不得生成"
    ),
    "KEY_TYPE_MISMATCH": BusinessCode(
        "KEY_TYPE_MISMATCH", "维表与事实表连接键类型不一致，过滤器不得生成"
    ),
    "BUILD_KEY_NORMALIZATION_FAILED": BusinessCode(
        "BUILD_KEY_NORMALIZATION_FAILED", "维表连接键无法按声明类型归一"
    ),
    "PLAN_KEY_MISSING": BusinessCode(
        "PLAN_KEY_MISSING", "计划中缺少连接键声明"
    ),
    "FILTER_CAPACITY_ZERO": BusinessCode(
        "FILTER_CAPACITY_ZERO", "过滤器规格容量为零，跳过过滤器并全扫描"
    ),
    "FILTER_MEMORY_LIMIT_ZERO": BusinessCode(
        "FILTER_MEMORY_LIMIT_ZERO", "过滤器内存上限为零，跳过过滤器并全扫描"
    ),
    "STATS_TABLE_MISSING": BusinessCode(
        "STATS_TABLE_MISSING", "分区统计摘要表缺失，回退全扫描"
    ),
    "STATS_COLUMN_MISSING": BusinessCode(
        "STATS_COLUMN_MISSING", "分区统计摘要列缺失，回退全扫描"
    ),
    "STATS_ROW_MISSING": BusinessCode(
        "STATS_ROW_MISSING", "分区统计摘要缺少连接键列记录，回退全扫描"
    ),
    "STATS_HISTOGRAM_INVALID": BusinessCode(
        "STATS_HISTOGRAM_INVALID", "分区统计摘要直方图不可用，回退全扫描"
    ),
    "PARTITION_UNREADABLE": BusinessCode(
        "PARTITION_UNREADABLE", "分区数据文件不可读，跳过该分区并继续其余分区"
    ),
    "FILTER_DESERIALIZE_FAILED": BusinessCode(
        "FILTER_DESERIALIZE_FAILED", "过滤器序列化往返失败，回退全扫描"
    ),
    "FALSE_POSITIVE_RATE_EXCEEDED": BusinessCode(
        "FALSE_POSITIVE_RATE_EXCEEDED", "分区实测误判率超过上限，过滤器失效并回退全扫描"
    ),
    "ESTIMATED_HIT_RATIO_ABOVE_THRESHOLD": BusinessCode(
        "ESTIMATED_HIT_RATIO_ABOVE_THRESHOLD", "估算命中比例不低于回退阈值，回退全扫描"
    ),
    "FILTER_DISABLED_BY_PLAN": BusinessCode(
        "FILTER_DISABLED_BY_PLAN", "计划显式关闭该运行时过滤器"
    ),
    "FILTER_BUILD_FAILED": BusinessCode(
        "FILTER_BUILD_FAILED", "布隆过滤器构建失败，跳过过滤器并回退全扫描"
    ),
    "FILTER_NOT_BUILT": BusinessCode(
        "FILTER_NOT_BUILT", "过滤器未构建，回退全扫描"
    ),
    "NO_FILTER_OPPORTUNITY": BusinessCode(
        "NO_FILTER_OPPORTUNITY", "分区没有可应用的运行时过滤器，回退全扫描"
    ),
    "PROBE_KEY_NORMALIZATION_FAILED": BusinessCode(
        "PROBE_KEY_NORMALIZATION_FAILED", "事实表连接键无法按声明类型归一，回退全扫描"
    ),
    "PARTITION_FILTER_FALLBACK": BusinessCode(
        "PARTITION_FILTER_FALLBACK", "同一分区其他过滤器失效，本分区整体回退全扫描"
    ),
    "RESULT_MISMATCH": BusinessCode(
        "RESULT_MISMATCH", "过滤结果与无过滤基准不一致，拒绝输出查询结果"
    ),
}
