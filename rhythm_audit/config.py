"""容差与算法配置加载。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def load_config(path: str | Path) -> dict[str, Any]:
    """读取并校验容差配置文件。"""
    config_path = Path(path)
    with config_path.open("r", encoding="utf-8") as handle:
        config = json.load(handle)
    _validate_config(config)
    return config


def _validate_config(config: dict[str, Any]) -> None:
    required_sections = (
        "frame",
        "vad",
        "syllable",
        "pause",
        "word",
        "speech_rate",
        "bands",
    )
    missing = [section for section in required_sections if section not in config]
    if missing:
        raise ValueError(f"容差配置缺少必要段落: {', '.join(missing)}")
    if not config["bands"]:
        raise ValueError("讲评参考区间 bands 不能为空")
    if config["frame"]["hop_ms"] <= 0 or config["frame"]["length_ms"] <= 0:
        raise ValueError("帧长与帧移必须为正数")

