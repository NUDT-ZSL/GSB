"""Shared schema constants."""

DIMENSIONS = ("connections", "message_rate", "command_rate")
LATENCY = "latency_ms"
ERROR_RATE = "error_rate"
METRICS = (LATENCY, ERROR_RATE)

DIMENSION_META = {
    "connections": {
        "load_key": "connection_count",
        "unit": "connections",
        "label_zh": "连接数",
    },
    "message_rate": {
        "load_key": "report_count",
        "unit": "messages/min",
        "label_zh": "消息速率",
    },
    "command_rate": {
        "load_key": "command_count",
        "unit": "commands/min",
        "label_zh": "指令下发速率",
    },
}

METRIC_META = {
    LATENCY: {
        "unit": "ms",
        "label_zh": "处理耗时",
        "higher_is_worse": True,
    },
    ERROR_RATE: {
        "unit": "ratio",
        "label_zh": "错误率",
        "higher_is_worse": True,
    },
}

