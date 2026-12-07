"""路径、固定参数与时间工具。"""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
RESULTS_DIR = ROOT / "results"
CONFIG_PATH = DATA_DIR / "seed_config.json"

TERMINALS_CSV = DATA_DIR / "terminals.csv"
SAMPLING_CSV = DATA_DIR / "sampling_config.csv"
EVENTS_CSV = DATA_DIR / "events.csv"
LINK_CSV = DATA_DIR / "link_samples.csv"
TOPO_CSV = DATA_DIR / "topology.csv"
TRUTH_JSON = DATA_DIR / "ground_truth.json"

DB_PATH = RESULTS_DIR / "gsb_accounts.sqlite3"

SEED = 20261208
BASE_TS = "2026-06-15 00:00:00"
BASE_DT = datetime.strptime(BASE_TS, "%Y-%m-%d %H:%M:%S")

HORIZON_MIN = 1440          # 观测窗口：24 小时
GRID_MIN = 10               # 链路状态采样间隔（分钟）
WINDOW_MIN = 360            # 覆盖窗口长度（6 小时），全天 4 个窗口
N_WINDOWS = HORIZON_MIN // WINDOW_MIN

LEVELS = ["L1", "L2", "L3", "L4"]
LEVEL_INTENSITY = {"L1": 1.05, "L2": 0.72, "L3": 0.45, "L4": 0.28}  # 次/分钟/活跃终端
LEVEL_LOAD = {"L1": 6, "L2": 5, "L3": 4, "L4": 3}                    # 任务承载单位
RATE_BASE = {"L1": 0.85, "L2": 0.70, "L3": 0.55, "L4": 0.40}
WINDOW_RATE_MULT = [1.00, 0.80, 1.00, 0.90]

Z95 = 1.959964
Z99 = 2.575829
CI_MAX_REL_WIDTH = 0.25     # 置信区间相对半宽超过该值视为估计不充分
MIN_OBSERVED_SAMPLES = 30  # 单任务合成样本量下限

LINK_STATES = ("available", "intermittent", "lost")
LINK_STATE_CN = {
    "available": "可用",
    "intermittent": "断续",
    "lost": "失联",
}

DECISION_RETAIN = "retain"
DECISION_MIGRATE = "migrate"
DECISION_DEFER = "defer"
DECISION_CN = {
    DECISION_RETAIN: "保留原终端",
    DECISION_MIGRATE: "迁移",
    DECISION_DEFER: "暂缓执行",
}


def ts_to_min(ts: str) -> int:
    """'YYYY-MM-DD HH:MM:SS' -> 相对基准的分钟整数。"""
    dt = datetime.strptime(ts.strip(), "%Y-%m-%d %H:%M:%S")
    return int((dt - BASE_DT).total_seconds() // 60)


def min_to_ts(t_min: int) -> str:
    """相对基准分钟 -> 'YYYY-MM-DD HH:MM:SS'（秒固定为 0）。"""
    return (BASE_DT + timedelta(minutes=int(t_min))).strftime("%Y-%m-%d %H:%M:%S")


def window_bounds(seq: int) -> tuple[int, int]:
    """覆盖窗口序号（1-based）的 [start_min, end_min)。"""
    start = (seq - 1) * WINDOW_MIN
    return start, start + WINDOW_MIN


def window_seq_at(t_min: int) -> int:
    """时刻所属覆盖窗口序号（1..N_WINDOWS），越界钳制。"""
    seq = int(t_min // WINDOW_MIN) + 1
    return max(1, min(N_WINDOWS, seq))


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
