"""领域常量、状态码与业务码。"""

SCHEMA_SAMPLE = "ferry-dock-sample/v1"
SCHEMA_GRAPH = "ferry-dock-graph/v1"
SCHEMA_SNAPSHOT = "ferry-dock-snapshots/v1"
SCHEMA_ATTRIBUTION = "ferry-dock-attribution/v1"
SCHEMA_COMPARE = "ferry-dock-incremental-compare/v1"
SCHEMA_VERSION_DIFF = "ferry-dock-version-diff/v1"

DEFAULT_SEED = 20261205

TIDE_LEVELS = ("low", "mid", "high")
TIDE_RANK = {"low": 0, "mid": 1, "high": 2}
TIDE_LABELS = {"low": "低潮", "mid": "中潮", "high": "高潮"}

# 业务码
E_CONFLICT = "E_CONFLICT"

# 组件逐时刻状态
ST_ENABLED = "enabled"
ST_INELIGIBLE = "ineligible"
ST_DISABLED_DEFECT = "disabled_defect"
ST_MUTEX_SUPPRESSED = "mutex_suppressed"
ST_MUTEX_CONFLICT = "mutex_conflict"
ST_BLOCKED = "blocked"

STATE_LABELS = {
    ST_ENABLED: "已启用",
    ST_INELIGIBLE: "当前时刻不满足激活条件",
    ST_DISABLED_DEFECT: "依赖缺陷降级禁用",
    ST_MUTEX_SUPPRESSED: "互斥裁决落败抑制",
    ST_MUTEX_CONFLICT: "互斥无法裁决(E_CONFLICT)",
    ST_BLOCKED: "前置未启用而被阻挡",
}

# 归因原因码
RC_ENABLED = "ENABLED"
RC_SWITCH_OFF = "SWITCH_OFF"
RC_TIDE_MISMATCH = "TIDE_MISMATCH"
RC_AUTH_REVOKED = "AUTH_REVOKED"
RC_MISSING_PREREQ = "MISSING_PREREQUISITE"
RC_CYCLE = "CYCLE_DEPENDENCY"
RC_MUTEX_LOWER_PRIORITY = "MUTEX_LOWER_PRIORITY"
RC_MUTEX_TIE = "MUTEX_PRIORITY_TIE"
RC_BLOCKED = "PREREQUISITE_NOT_ENABLED"

REASON_LABELS = {
    RC_ENABLED: "全部前置已启用",
    RC_SWITCH_OFF: "调度员未切换该实体为启用态",
    RC_TIDE_MISMATCH: "潮位不在组件适用范围",
    RC_AUTH_REVOKED: "登船口授权未生效",
    RC_MISSING_PREREQ: "声明的前置组件未挂载（缺失前置）",
    RC_CYCLE: "依赖图存在循环依赖",
    RC_MUTEX_LOWER_PRIORITY: "互斥组内优先级低于胜出组件",
    RC_MUTEX_TIE: "互斥组件优先级相同且无法裁决",
    RC_BLOCKED: "依赖的前置组件在本时刻未启用",
}

# 互斥裁决结果
OUTCOME_SINGLE = "SINGLE_CANDIDATE"
OUTCOME_RESOLVED = "RESOLVED_PRIORITY"
OUTCOME_CONFLICT = "E_CONFLICT"
OUTCOME_IDLE = "IDLE"

# 每轮持久化的核心产物（复现校验按这些文件逐字节比对）
CORE_ARTIFACTS = [
    "sample.json",
    "assembly.json",
    "edges.json",
    "graph_diagnosis.json",
    "snapshots.json",
    "attribution.json",
    "incremental_compare.json",
    "version_diff.json",
    "report.md",
]

ENTITY_VIEW_DIR = "entity_views"
