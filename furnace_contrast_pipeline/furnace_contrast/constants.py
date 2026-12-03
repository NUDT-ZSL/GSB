from __future__ import annotations


SOURCE_ORDER = ("temperature", "texture", "pressure")

# Concatenated raw channel layout: temperature(1) + texture(4) + pressure(1).
SOURCE_CHANNEL_SLICES = {
    "temperature": (0, 1),
    "texture": (1, 5),
    "pressure": (5, 6),
}

SOURCE_IN_DIMS = {
    "temperature": 1,
    "texture": 4,
    "pressure": 1,
}

TOTAL_RAW_CHANNELS = 6

NORMAL_CODE = "NORMAL"
NORMAL_NAME = "正常片段"

ANOMALY_TYPE_LABELS = {
    "temperature_ramp": "升温过快",
    "surface_texture_fluctuation": "料面波动",
    "pressure_drop": "窑压骤降",
}
