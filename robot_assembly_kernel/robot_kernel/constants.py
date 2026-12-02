"""业务码与模式常量；报告中的分组顺序以此处元组为准。"""

KERNEL_NAME = "robot-assembly-kernel"
KERNEL_VERSION = "1.0.0"

RESULT_SCHEMA = "robot-arm-kernel-result/v1"
LEVEL_SCHEMA = "robot-arm-level/v1"
COMMANDS_SCHEMA = "robot-arm-commands/v1"
NETWORK_SCHEMA = "robot-arm-network/v1"
SNAPSHOTS_SCHEMA = "robot-arm-snapshots/v1"
MANIFEST_SCHEMA = "robot-arm-scenario-manifest/v1"

# 装载阶段的指令拒绝业务码（顺序即报告中固定分组顺序）。
CODE_DUP = "E_DUP"
CODE_ORDER = "E_ORDER"
CODE_TICK = "E_TICK"
CODE_ANGLE = "E_ANGLE"
REJECTION_CODES = (CODE_DUP, CODE_ORDER, CODE_TICK, CODE_ANGLE)

# 回滚重演与权威快照偏差超限时的业务码。
CODE_REPLAY = "E_REPLAY"

# 预测轨迹快照模式。
MODE_NORMAL = "normal"
MODE_GAP_WAIT = "gap_wait"
MODE_GAP_FILL = "gap_fill"
MODE_GAP_DOWNGRADED = "gap_downgraded_wait"

# 空洞处置结果。
HOLE_WAITING = "waiting"
HOLE_FILLED = "filled_hold_last"
HOLE_DOWNGRADED = "downgraded_wait"
FILL_SOURCE_HOLD_LAST = "hold_last_target"

# 判定侧位置。
SIDE_INSIDE = "inside"
SIDE_BELOW = "below_lower"
SIDE_ABOVE = "above_upper"

INPUT_FILES = ("level.json", "commands.json", "network.json", "snapshots.json")
