"""GSB 流动作业卡口异常级联筛选与分片重跑记账工具。"""

__version__ = "1.0.0"

CANONICAL_FIELDS = (
    "train_id",
    "stage",
    "checkpoint_id",
    "item",
    "value",
    "source",
)

CANONICAL_FIELD_LABELS = {
    "train_id": "列车号",
    "stage": "作业阶段",
    "checkpoint_id": "卡口编号",
    "item": "检测项",
    "value": "测量值",
    "source": "来源标记",
    "null_bitmap": "空值位图",
}

SOURCE_UNKNOWN = "UNK"
SOURCE_RT = "RT"
SOURCE_BF = "BF"
SOURCE_MN = "MN"

SOURCE_CANONICAL_CODES = {
    SOURCE_UNKNOWN: 0,
    SOURCE_RT: 1,
    SOURCE_BF: 2,
    SOURCE_MN: 3,
}

SOURCE_CODE_TO_CANONICAL = {code: name for name, code in SOURCE_CANONICAL_CODES.items()}

STAGE_LABELS = {
    "ARR": "到达检查",
    "DEP": "始发检查",
    "TURN": "折返巡检",
    "DEPOT": "库内检修",
}

BATCH_STATUS_EMPTY = "empty"
BATCH_STATUS_ALL = "all_selected"
BATCH_STATUS_NONE = "none_selected"
BATCH_STATUS_PARTIAL = "partial"
