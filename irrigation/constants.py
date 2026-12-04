"""Shared labels and physical constants."""

STATE_LABELS = ("deficit", "suitable", "excess")
STATE_LABELS_ZH = {
    "deficit": "缺水",
    "suitable": "适宜",
    "excess": "过湿",
}
DEMAND_LEVELS = ("HIGH", "MEDIUM", "LOW")
DEMAND_LABELS_ZH = {
    "HIGH": "高",
    "MEDIUM": "中",
    "LOW": "低",
    "REVIEW": "需人工复核",
}
STATE_TO_DEMAND = {
    0: "HIGH",
    1: "MEDIUM",
    2: "LOW",
}
DEMAND_TO_STATE = {value: key for key, value in STATE_TO_DEMAND.items()}

SENSOR_VARIABLES = (
    "soil_moisture",
    "temperature",
    "precipitation",
    "evaporation",
)

# These are the default physical ranges used when a zone does not supply
# explicit ranges.  Soil moisture has a per-zone upper bound (saturation).
DEFAULT_PHYSICAL_RANGES = {
    "soil_moisture": (0.0, 0.60),
    "temperature": (-25.0, 60.0),
    "precipitation": (0.0, 300.0),
    "evaporation": (0.0, 25.0),
}
