"""全局固定配置：种子、轮次、虚拟时钟与裁决阈值。

所有时间均为“轮次相对秒”：每轮原点为 t0，轮内时刻 = 相对 t0 的秒数；
第 r 轮的绝对虚拟时间为 r * ROUND_PERIOD_S + 轮内偏移。
"""

from pathlib import Path

SEED = 20261206
N_ROUNDS = 12
N_STATIONS = 10
VECTOR_DIM = 16

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
OUTPUT_DIR = ROOT_DIR / "outputs"

SCENARIO_PATH = DATA_DIR / "scenario.json"
EVENT_STREAM_PATH = DATA_DIR / "event_stream.jsonl"
DB_PATH = DATA_DIR / "ocean_fl.db"

ROUND_PERIOD_S = 1800.0

# 协调员在轮初派发上报窗口时的基准偏移与相邻窗口错开量（秒）。
PLAN_DISPATCH_BASE_S = 20.0
WINDOW_STAGGER_S = 8.0

# 聚合窗口在轮内 1200s 处关闭，内核此刻结算“准时到达”的更新。
AGG_CLOSE_OFFSET_S = 1200.0
# 容错裁决复核窗口在 1500s 处最终结算；晚于该时刻到达记为“窗口已结算”。
LATE_CUTOFF_OFFSET_S = 1500.0
# 迟到幅度不超过该值（秒）且站点历史纳入比例达标时，允许容错补入。
LATE_ADMIT_MAX_S = 180.0
# 容错补入要求的站点历史纳入比例下限。
HIST_INCLUSION_MIN = 0.5

# 独立核算与内核比对容差。
AGG_RTOL = 1e-9
AGG_ATOL = 1e-10
LEDGER_AMOUNT_TOL = 0

SCHEMA_VERSION = "ocean-fl-scenario/v1"

# 裁决归因代码（与任务要求的四类归因一一对应，另含两类纳入状态）。
DISP_ON_TIME = "on_time_included"
DISP_ADMITTED_LATE = "admitted_late"
DISP_LATE_BEYOND = "late_beyond_window"
DISP_PAYLOAD_MISSING = "payload_missing"
DISP_WINDOW_SETTLED = "window_settled"
DISP_BUDGET_REJECTED = "budget_rejected"

ATTRIBUTION_LABELS = {
    DISP_LATE_BEYOND: "迟到超窗",
    DISP_PAYLOAD_MISSING: "载荷缺失",
    DISP_WINDOW_SETTLED: "窗口已结算",
    DISP_BUDGET_REJECTED: "预算拒绝",
}

PLAN_REASON_INFEASIBLE = "infeasible"
PLAN_REASON_WINDOW = "window_out_of_bounds"
PLAN_REASON_BUDGET = "budget_insufficient"

PLAN_REASON_LABELS = {
    PLAN_REASON_INFEASIBLE: "本轮不可行",
    PLAN_REASON_WINDOW: "窗口越界",
    PLAN_REASON_BUDGET: "预算不足",
}
