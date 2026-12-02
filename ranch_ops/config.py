"""Fixed analysis parameters.

Logical time is measured in integer ticks. One tick represents one minute.
All thresholds are intentionally constants so repeated analyses are identical.
"""

SCHEMA_VERSION = "1.0"
GENERATOR_VERSION = "1.0"
DEFAULT_SEED = 20261203

TICK_MINUTES = 1
PROBE_INTERVAL_TICKS = 5
TIMELINE_END_TICK = 240

EVENT_WINDOW_TICKS = 15
STATE_WINDOW_BUCKETS = 3
CONSECUTIVE_FAILURE_THRESHOLD = 3

LOSS_DEGRADED_PCT = 25.0
LOSS_DOWN_PCT = 80.0
LATENCY_DEGRADED_MS = 180.0
LATENCY_DOWN_MS = 450.0
BANDWIDTH_DEGRADED_MBPS = 8.0

HEARTBEAT_INTERVAL_TICKS = 5
HEARTBEAT_MISSING_THRESHOLD_TICKS = 15

NETWORK_FAULT = "NETWORK_INTERRUPTION"
DEVICE_FAULT = "DEVICE_FAILURE"
DATA_FAULT = "DATA_ANOMALY"
NO_FAULT = "NONE"

FAULT_LABELS = {
    NETWORK_FAULT: "网络中断/链路异常",
    DEVICE_FAULT: "设备故障/离线",
    DATA_FAULT: "识别数据异常",
    NO_FAULT: "未发现异常",
}

LINK_NORMAL = "normal"
LINK_DEGRADED = "degraded"
LINK_DOWN = "down"
LINK_UNKNOWN = "unknown"

ANALYSIS_PARAMETERS = (
    ("schema_version", SCHEMA_VERSION),
    ("generator_version", GENERATOR_VERSION),
    ("tick_minutes", str(TICK_MINUTES)),
    ("probe_interval_ticks", str(PROBE_INTERVAL_TICKS)),
    ("event_window_ticks", str(EVENT_WINDOW_TICKS)),
    ("state_window_buckets", str(STATE_WINDOW_BUCKETS)),
    ("consecutive_failure_threshold", str(CONSECUTIVE_FAILURE_THRESHOLD)),
    ("loss_degraded_pct", f"{LOSS_DEGRADED_PCT:.3f}"),
    ("loss_down_pct", f"{LOSS_DOWN_PCT:.3f}"),
    ("latency_degraded_ms", f"{LATENCY_DEGRADED_MS:.3f}"),
    ("latency_down_ms", f"{LATENCY_DOWN_MS:.3f}"),
    ("bandwidth_degraded_mbps", f"{BANDWIDTH_DEGRADED_MBPS:.3f}"),
    ("heartbeat_interval_ticks", str(HEARTBEAT_INTERVAL_TICKS)),
    ("heartbeat_missing_threshold_ticks", str(HEARTBEAT_MISSING_THRESHOLD_TICKS)),
)
