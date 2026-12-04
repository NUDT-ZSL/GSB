"""明确的业务错误码。

续训校验失败时抛出 :class:`BusinessError`，CLI 以非零码退出并打印
``BUSINESS_CODE=<code>``，便于训练平台侧集成与核对。
"""
from __future__ import annotations


class BusinessError(Exception):
    """带业务码的内核错误。"""

    def __init__(self, code: str, message: str, details: dict | None = None):
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict:
        return {"business_code": self.code, "message": self.message, "details": self.details}


# 检查点 / 续训业务码
CKPT_NOT_FOUND = "CKPT_NOT_FOUND"
CKPT_BAD_JSON = "CKPT_BAD_JSON"
CKPT_SCHEMA_VERSION = "CKPT_SCHEMA_VERSION"
CKPT_SEED_MISMATCH = "CKPT_SEED_MISMATCH"
CKPT_MANIFEST_HASH_MISMATCH = "CKPT_MANIFEST_HASH_MISMATCH"
CKPT_CONFIG_HASH_MISMATCH = "CKPT_CONFIG_HASH_MISMATCH"
CKPT_SCRIPT_HASH_MISMATCH = "CKPT_SCRIPT_HASH_MISMATCH"
CKPT_SCENARIO_MISMATCH = "CKPT_SCENARIO_MISMATCH"
CKPT_CURSOR_OUT_OF_RANGE = "CKPT_CURSOR_OUT_OF_RANGE"
CKPT_CURSOR_ORDER_GAP = "CKPT_CURSOR_ORDER_GAP"
CKPT_QUEUE_REF_INVALID = "CKPT_QUEUE_REF_INVALID"
CKPT_WATER_MISMATCH = "CKPT_WATER_MISMATCH"
CKPT_BUCKET_STATE_INVALID = "CKPT_BUCKET_STATE_INVALID"
CKPT_HEAP_INVALID = "CKPT_HEAP_INVALID"
CKPT_RECORD_MISSING = "CKPT_RECORD_MISSING"

# 运行 / 中断业务码
INTERRUPT_TARGET_MISSING = "INTERRUPT_TARGET_MISSING"
SCENARIO_NOT_FOUND = "SCENARIO_NOT_FOUND"
INPUT_FILE_MISSING = "INPUT_FILE_MISSING"
VERIFY_FAILED = "VERIFY_FAILED"


BUSINESS_CODE_DESCRIPTIONS = {
    CKPT_NOT_FOUND: "持久化检查点记录不存在，拒绝续训",
    CKPT_BAD_JSON: "检查点文件不是合法 JSON，拒绝续训",
    CKPT_SCHEMA_VERSION: "检查点 schema 版本不受支持，拒绝续训",
    CKPT_SEED_MISMATCH: "检查点种子与分片清单种子不一致，拒绝续训",
    CKPT_MANIFEST_HASH_MISMATCH: "检查点记录的分片清单哈希与当前清单不一致，拒绝续训",
    CKPT_CONFIG_HASH_MISMATCH: "检查点记录的运行配置哈希与当前配置不一致，拒绝续训",
    CKPT_SCRIPT_HASH_MISMATCH: "检查点记录的训练步事件脚本哈希与当前脚本不一致，拒绝续训",
    CKPT_SCENARIO_MISMATCH: "检查点场景与请求续训的场景不一致，拒绝续训",
    CKPT_CURSOR_OUT_OF_RANGE: "样本消费位点超出消费顺序范围，拒绝续训",
    CKPT_CURSOR_ORDER_GAP: "检查点消费位点与已持久化样本引用不连续，拒绝续训",
    CKPT_QUEUE_REF_INVALID: "队列中样本引用在分片清单中不存在或属性不匹配，拒绝续训",
    CKPT_WATER_MISMATCH: "持久化队列水位与队列内样本引用数量不一致，拒绝续训",
    CKPT_BUCKET_STATE_INVALID: "梯度桶就绪/通信状态与桶划分或事件脚本不一致，拒绝续训",
    CKPT_HEAP_INVALID: "检查点中的待处理事件堆无法恢复，拒绝续训",
    CKPT_RECORD_MISSING: "检查点缺少必要的状态记录段，拒绝续训",
    INTERRUPT_TARGET_MISSING: "未在事件流中找到声明的中断落点，无法生成中断检查点",
    SCENARIO_NOT_FOUND: "工作区中不存在指定场景目录",
    INPUT_FILE_MISSING: "清单声明的样本分片文件缺失",
    VERIFY_FAILED: "验收核对未通过",
}
