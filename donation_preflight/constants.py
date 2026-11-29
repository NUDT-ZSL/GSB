"""Shared constants for the offline donation preflight simulator."""

from __future__ import annotations

SCHEMA_VERSION = "1.0"
TOOL_NAME = "donation-content-coding-preflight"
TOOL_VERSION = "1.0.0"
GENERATOR_VERSION = "1.0.0"
DEFAULT_SEED = 20261130

ALLOWED_ENCODINGS = frozenset({"br", "deflate", "gzip", "identity"})
ENCODING_ORDER = ("br", "deflate", "gzip", "identity")
INTERFACE_TYPES = ("donation_submit", "project_query")
INTERFACE_LABELS = {
    "donation_submit": "捐赠提交",
    "project_query": "项目查询",
}

CATEGORY_ORDER = (
    "negotiation_hit",
    "plaintext_fallback",
    "untransmittable",
    "failover_undecodable",
    "decode_check_failed",
)
CATEGORY_LABELS = {
    "negotiation_hit": "协商命中",
    "plaintext_fallback": "明文回退",
    "untransmittable": "不可传输",
    "failover_undecodable": "转投不可解码",
    "decode_check_failed": "解码校验失败",
}

ERROR_CODES = {
    "CFG-001": "非法内容编码标识",
    "CFG-002": "接口可提供编码声明为空",
    "CFG-003": "瞬断转投目标不是已声明备用实例",
    "CFG-004": "标识重复",
    "CFG-005": "引用不存在",
    "CFG-006": "压缩级别非法",
    "CFG-007": "偏好权重非法",
    "CFG-008": "事件类型非法",
    "CFG-009": "客户端可解码编码声明为空",
    "CFG-010": "字段类型或取值非法",
    "CFG-011": "逻辑时刻顺序非法",
    "CFG-012": "策略参数非法",
    "CFG-013": "策略参数引用不存在",
    "CFG-014": "策略参数含未知字段",
}

FAILURE_ORIGINS = {
    "upstream_intersection_empty": "初次协商时客户端与上游可提供集合交集为空",
    "preference_ordering_error": "偏好权重排序或确定性次序应用错误",
    "negotiation_selection_error": "非转投请求的编码选择与解码能力不一致",
    "failover_encoding_mismatch": "转投后编码集合不匹配或解码校验失败",
}

DEFAULT_COMPRESSION_LEVELS = {
    "gzip": 6,
    "deflate": 6,
    "br": 5,
}

BR_SIMULATION_MAGIC = b"BR01"
BR_SIMULATION_BACKEND = "bz2"
