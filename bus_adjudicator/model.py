"""业务模型常量与字段定义。"""

from __future__ import annotations

import os

# 固定点标度：公平债务/配额信用以 1_000_000 为 1 个槽位消息单位
SCALE = 1_000_000

# 信用上限系数：任一积压组累计信用不超过 CAP_FACTOR 个配额周期
CAP_FACTOR = 2

# 饥饿判定系数：积压组连续 STARVE_K*W/q_g 个逻辑时刻（即 STARVE_K 个完整
# 配额周期）既无投递也无在途服务才判饥饿。权重越高、应得服务越频繁，
# 阈值越短；系数取 8 以容纳正常调度波动。
STARVE_K = 12

# enq_seq 移位位数（支持单批超过 1 万亿条序号）
SEQ_BITS = 40
SEQ_MASK = (1 << SEQ_BITS) - 1

# 事件类别（审阅资料提交 / 条目版本更新 / 卷宗归档）
CATEGORY_REVIEW = 1
CATEGORY_UPDATE = 2
CATEGORY_ARCHIVE = 3
CATEGORY_NAME = {
    CATEGORY_REVIEW: "REVIEW",
    CATEGORY_UPDATE: "UPDATE",
    CATEGORY_ARCHIVE: "ARCHIVE",
}
CATEGORY_CODE = {v: k for k, v in CATEGORY_NAME.items()}

PRIORITY_MIN = 1
PRIORITY_MAX = 3

# 消息状态机
STATE_QUEUED = 0
STATE_INFLIGHT = 1
STATE_DELIVERED = 2
STATE_PENDING = 3  # 审计模式下记录缺失，整批结束仍待投

STATE_NAME = {
    STATE_QUEUED: "QUEUED",
    STATE_INFLIGHT: "INFLIGHT",
    STATE_DELIVERED: "DELIVERED",
    STATE_PENDING: "PENDING",
}

# 输入文件
F_MESSAGES = "messages.csv"
F_GROUPS = "groups.csv"
F_CONFIG = "config.json"
F_CONFIG_EVENTS = "config_events.csv"
F_PREEMPT_DECL = "preemption_decl.csv"
F_REQUEUE_DECL = "requeue_decl.csv"
F_DELIVERY_EVENTS = "delivery_events.csv"

# 输出文件
F_DB = "adjudication.sqlite"
F_VERDICT = "verdict.json"

MESSAGES_HEADER = [
    "message_id",
    "category",
    "group_id",
    "priority",
    "arrival_tick",
    "payload_bytes",
]
GROUPS_HEADER = ["group_id", "quota_weight", "quota_tier"]
CONFIG_EVENTS_HEADER = ["tick", "group_id", "new_quota_weight"]
PREEMPT_HEADER = [
    "decl_id",
    "tick",
    "preemptor_id",
    "victim_id",
    "declared_reason",
]
REQUEUE_HEADER = ["decl_id", "decl_tick", "message_id", "preemptor_id"]
DELIVERY_HEADER = [
    "event_id",
    "tick",
    "message_id",
    "attempt_no",
    "outcome",
]


def message_id_to_index(message_id: str) -> int:
    """M0000001 -> 0。业务约定消息标识为 M 加定长数字。"""
    return int(message_id[1:]) - 1


def index_to_message_id(index: int) -> str:
    return f"M{index + 1:07d}"


def order_key(priority: int, enq_seq: int) -> int:
    """组内排序键：优先级降序、入队序号（等待时长）升序。"""
    return (-priority << SEQ_BITS) | enq_seq


def ensure_dir(path: str) -> None:
    os.makedirs(path, exist_ok=True)
