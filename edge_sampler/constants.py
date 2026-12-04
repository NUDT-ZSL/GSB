"""业务常量、错误码与事件类型目录。"""

SCHEMA_EVENT_STREAM = "edge-event-stream/v1"
SCHEMA_MANIFEST = "edge-stream-manifest/v1"
SCHEMA_SITES = "edge-site-registry/v1"
SCHEMA_CONFIG = "edge-sampling-config/v1"
SCHEMA_REPORT = "edge-sampling-report/v1"
SCHEMA_VIEW = "edge-diagnostic-view/v1"
SCHEMA_SNAPSHOT = "edge-snapshot/v1"

# 任务要求的五类业务码
E_SITE = "E_SITE"        # 站点编号重复 / 链路父引用缺失等登记表冲突
E_BUDGET = "E_BUDGET"    # 站点采样预算耗尽，类型被迫降档
E_ARB = "E_ARB"          # 层级冲突无法仲裁（环 / 无上游粒度可继承）
E_DIAG = "E_DIAG"        # 回查后无可行调整的站点
E_VER = "E_VER"          # 快照版本号相同而内容变化

# 事件类型目录（稳定顺序；输出排序另行按类型字典序）
EVENT_TYPES = [
    "MEASURE",
    "LINK_STATE",
    "LINK_QOS",
    "FAULT",
    "HEARTBEAT",
]

EVENT_TYPE_LABELS = {
    "MEASURE": "测量事件",
    "LINK_STATE": "链路状态事件",
    "LINK_QOS": "链路质量事件",
    "FAULT": "故障事件",
    "HEARTBEAT": "心跳保活事件",
}

# 整数采样率阶梯（每多少个事件保留一条，k 越大越粗）
DEFAULT_STRIDE_LADDER = [1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 20, 24, 32, 40, 48, 64]

# 触发条件标识
TRIGGER_SURGE_CRITICAL = "SURGE_CRITICAL"       # 窗口/基线速率突变 >= surge_critical
TRIGGER_SURGE_HIGH = "SURGE_HIGH"
TRIGGER_SURGE_MID = "SURGE_MID"
TRIGGER_SURGE_BASELINE_ZERO = "SURGE_BASELINE_ZERO"  # 基线时段零到达但窗口有突发
TRIGGER_ERROR_CRITICAL = "ERROR_DENSITY_CRITICAL"
TRIGGER_ERROR_HIGH = "ERROR_DENSITY_HIGH"
TRIGGER_ERROR_MID = "ERROR_DENSITY_MID"
TRIGGER_ZERO_WINDOW = "ZERO_WINDOW_SAMPLE"      # 近时段窗口无到达：零样本
TRIGGER_DEFAULT = "BASELINE_DEFAULT"            # 无显著触发，按默认粗粒度

# 仲裁方向
ARB_DOWNSTREAM_INHERITS = "DOWNSTREAM_INHERITS_UPSTREAM"
ARB_UNRESOLVED = "UNRESOLVED"


def event_type_label(event_type: str) -> str:
    return EVENT_TYPE_LABELS.get(event_type, event_type)
