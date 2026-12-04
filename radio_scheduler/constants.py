"""全局常量与状态枚举。"""

STATE_VERSION = "radio-scheduler-state/v1"
INPUT_VERSION = "radio-input/v1"

STATUS_PENDING = "pending"
STATUS_RUNNING = "running"
STATUS_RECOMPUTING = "recomputing"
STATUS_COMPLETED = "completed"
STATUS_BLOCKED = "blocked"

EVENT_PREEMPTION = "preemption"
EVENT_FAILURE = "failure"

MODE_LOCAL = "local"
MODE_FULL = "full"
