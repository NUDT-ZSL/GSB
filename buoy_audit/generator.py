"""Fixed-seed buoy log, readings and manually curated label generation."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from .lexicon import CHANNEL_SPECS
from .models import CHANNELS


@dataclass(frozen=True)
class Scenario:
    key: str
    text: str
    label: str
    reason: str
    claims: tuple[dict[str, Any], ...]
    profiles: dict[str, tuple[float, float]] = field(default_factory=dict)
    missing_channels: tuple[str, ...] = ()
    missing_indices: dict[str, tuple[int, ...]] = field(default_factory=dict)


def _claim(
    channel: str,
    direction: str,
    magnitude: str = "none",
    negated: bool = False,
    sustained: bool = False,
) -> dict[str, Any]:
    return {
        "channel": channel,
        "direction": direction,
        "magnitude": magnitude,
        "negated": negated,
        "sustained": sustained,
    }


SCENARIOS: tuple[Scenario, ...] = (
    Scenario(
        "E01",
        "风浪明显加大。",
        "entailment",
        "风速与浪高均达到显著上升，支持日志结论。",
        (
            _claim("wind_speed", "up", "strong"),
            _claim("wave_height", "up", "strong"),
        ),
        {"wind_speed": (6.5, 10.3), "wave_height": (1.0, 1.95)},
    ),
    Scenario(
        "E02",
        "能见度略有下降。",
        "entailment",
        "能见度时窗由 8.5 km 降至 7.75 km，方向和量级均相容。",
        (_claim("visibility", "down", "mild"),),
        {"visibility": (8.5, 7.75)},
    ),
    Scenario(
        "E03",
        "传感器读数稳定。",
        "entailment",
        "传感器状态通道首末变化仅 0.1 分，低于稳定阈值。",
        (_claim("sensor_status", "steady"),),
        {"sensor_status": (96.0, 95.9)},
    ),
    Scenario(
        "E04",
        "风浪无明显变化。",
        "entailment",
        "否定作用域内的“明显”被识别为稳态结论，风速与浪高均未越过方向阈值。",
        (
            _claim("wind_speed", "steady", "strong", negated=True),
            _claim("wave_height", "steady", "strong", negated=True),
        ),
        {"wind_speed": (6.6, 6.63), "wave_height": (1.1, 1.11)},
    ),
    Scenario(
        "E05",
        "能见度未明显下降。",
        "entailment",
        "读数保持基本稳定，支持“未明显下降”的否定表述。",
        (_claim("visibility", "down", "strong", negated=True),),
        {"visibility": (8.0, 8.25)},
    ),
    Scenario(
        "E06",
        "传感器读数无异常波动。",
        "entailment",
        "“无异常波动”归入否定极性，状态通道读数稳定，不应反转为变化。",
        (_claim("sensor_status", "down", "none", negated=True),),
        {"sensor_status": (96.0, 96.1)},
    ),
    Scenario(
        "E07",
        "风速持续上升。",
        "entailment",
        "风速从 6.0 单调升至 9.6 m/s，支持持续上升。",
        (_claim("wind_speed", "up", sustained=True),),
        {"wind_speed": (6.0, 9.6)},
    ),
    Scenario(
        "E08",
        "风速和浪高均有所上升。",
        "entailment",
        "风速与浪高均出现小幅同向上升。",
        (
            _claim("wind_speed", "up", "mild"),
            _claim("wave_height", "up", "mild"),
        ),
        {"wind_speed": (6.4, 7.1), "wave_height": (1.1, 1.42)},
    ),
    Scenario(
        "E09",
        "能见度略有上升，浪高小幅下降。",
        "entailment",
        "两个分句分别对应能见度小幅上升与浪高小幅下降。",
        (
            _claim("visibility", "up", "mild"),
            _claim("wave_height", "down", "mild"),
        ),
        {"visibility": (7.8, 8.55), "wave_height": (1.6, 1.27)},
    ),
    Scenario(
        "E10",
        "传感器读数稳定，风浪明显加大。",
        "entailment",
        "传感器稳定且风浪显著上升，多通道均支持。",
        (
            _claim("sensor_status", "steady"),
            _claim("wind_speed", "up", "strong"),
            _claim("wave_height", "up", "strong"),
        ),
        {
            "sensor_status": (95.9, 95.85),
            "wind_speed": (6.2, 9.2),
            "wave_height": (1.0, 1.72),
        },
    ),
    Scenario(
        "E11",
        "浪高持续走低。",
        "entailment",
        "浪高由 1.8 m 持续降至 1.22 m，方向与持续修饰均成立。",
        (_claim("wave_height", "down", sustained=True),),
        {"wave_height": (1.8, 1.22)},
    ),
    Scenario(
        "C01",
        "风浪明显加大。",
        "contradiction",
        "日志称显著加大，但风速和浪高时窗实际均显著下降。",
        (
            _claim("wind_speed", "up", "strong"),
            _claim("wave_height", "up", "strong"),
        ),
        {"wind_speed": (8.2, 5.1), "wave_height": (1.8, 1.12)},
    ),
    Scenario(
        "C02",
        "能见度略有下降。",
        "contradiction",
        "能见度实际由 8.4 km 升至 9.3 km，方向与日志相反。",
        (_claim("visibility", "down", "mild"),),
        {"visibility": (8.4, 9.3)},
    ),
    Scenario(
        "C03",
        "传感器读数稳定。",
        "contradiction",
        "状态通道从 96 分降至 68 分，显著变化与稳定结论冲突。",
        (_claim("sensor_status", "steady"),),
        {"sensor_status": (96.0, 68.0)},
    ),
    Scenario(
        "C04",
        "风速持续上升。",
        "contradiction",
        "风速实际从 8.2 m/s 降至 5.2 m/s。",
        (_claim("wind_speed", "up", sustained=True),),
        {"wind_speed": (8.2, 5.2)},
    ),
    Scenario(
        "C05",
        "风浪无明显变化。",
        "contradiction",
        "风速稳定但浪高从 1.15 m 升至 2.15 m，否定稳态结论被强反证击穿。",
        (
            _claim("wind_speed", "steady", "strong", negated=True),
            _claim("wave_height", "steady", "strong", negated=True),
        ),
        {"wind_speed": (6.6, 6.65), "wave_height": (1.15, 2.15)},
    ),
    Scenario(
        "C06",
        "能见度未明显下降。",
        "contradiction",
        "能见度从 8.4 km 降至 6.2 km，实际出现显著下降。",
        (_claim("visibility", "down", "strong", negated=True),),
        {"visibility": (8.4, 6.2)},
    ),
    Scenario(
        "C07",
        "传感器读数无异常波动。",
        "contradiction",
        "状态通道出现 16 分的显著下降，与“无异常波动”相反。",
        (_claim("sensor_status", "down", "none", negated=True),),
        {"sensor_status": (96.0, 80.0)},
    ),
    Scenario(
        "C08",
        "风速略有下降，浪高明显上升。",
        "contradiction",
        "风速实际显著上升、浪高实际显著下降，两个方向均相反。",
        (
            _claim("wind_speed", "down", "mild"),
            _claim("wave_height", "up", "strong"),
        ),
        {"wind_speed": (6.2, 9.4), "wave_height": (1.8, 1.15)},
    ),
    Scenario(
        "C09",
        "能见度显著下降。",
        "contradiction",
        "能见度仅下降 0.55 km，方向虽同但未达到显著量级。",
        (_claim("visibility", "down", "strong"),),
        {"visibility": (8.4, 7.85)},
    ),
    Scenario(
        "C10",
        "风速明显下降，浪高略有上升。",
        "contradiction",
        "风速实际显著上升、浪高实际显著下降，分句结论均与读数相反。",
        (
            _claim("wind_speed", "down", "strong"),
            _claim("wave_height", "up", "mild"),
        ),
        {"wind_speed": (5.2, 8.3), "wave_height": (2.0, 1.2)},
    ),
    Scenario(
        "N01",
        "风速可能继续加大。",
        "neutral",
        "“可能”表示推测，不能作为可直接核验的确定结论。",
        (_claim("wind_speed", "up", sustained=True),),
        {"wind_speed": (6.5, 9.7)},
    ),
    Scenario(
        "N02",
        "风浪有所加大。",
        "neutral",
        "浪高通道时窗缺失，只有风速可比较，证据不足以判为蕴含。",
        (
            _claim("wind_speed", "up", "mild"),
            _claim("wave_height", "up", "mild"),
        ),
        {"wind_speed": (6.4, 7.1)},
        missing_channels=("wave_height",),
    ),
    Scenario(
        "N03",
        "能见度与历史同期相当。",
        "neutral",
        "结论依赖历史同期参照，当前时窗不能独立判定。",
        (_claim("visibility", "steady"),),
        {"visibility": (8.0, 8.02)},
    ),
    Scenario(
        "N04",
        "传感器状态需进一步观察。",
        "neutral",
        "句子提及传感器但未给出方向或量级断言。",
        (),
    ),
    Scenario(
        "N05",
        "海况总体平稳。",
        "neutral",
        "“海况”是泛化描述，未落到四个可比较测值通道。",
        (),
    ),
    Scenario(
        "N06",
        "风速稳定。",
        "neutral",
        "风速有小幅上升，但不足以将稳定结论直接判为矛盾。",
        (_claim("wind_speed", "steady"),),
        {"wind_speed": (6.5, 7.05)},
    ),
    Scenario(
        "N07",
        "能见度略偏下降。",
        "neutral",
        "能见度基本持平，小幅下降断言缺少足够变化证据。",
        (_claim("visibility", "down", "mild"),),
        {"visibility": (8.4, 8.32)},
    ),
    Scenario(
        "N08",
        "传感器读数稳定。",
        "neutral",
        "状态通道缺测 3/9 个采样点，覆盖不足，显式标记不可比较。",
        (_claim("sensor_status", "steady"),),
        {"sensor_status": (96.0, 96.05)},
        missing_indices={"sensor_status": (3, 4, 5)},
    ),
)


INVALID_CASES: tuple[dict[str, Any], ...] = (
    {
        "sentence_id": "ERR_EMPTY",
        "text": "   ",
        "window_id": "WERR_EMPTY",
        "window_start": "2026-01-10T00:00:00+08:00",
        "window_end": "2026-01-10T04:00:00+08:00",
    },
    {
        "sentence_id": "ERR_WINDOW_ORDER",
        "text": "风速明显上升。",
        "window_id": "WERR_ORDER",
        "window_start": "2026-01-10T12:00:00+08:00",
        "window_end": "2026-01-10T11:00:00+08:00",
    },
    {
        "sentence_id": "ERR_WINDOW_MISSING",
        "text": "能见度下降。",
        "window_id": "WERR_MISSING",
        "window_start": "2026-01-10T12:00:00+08:00",
        "window_end": "2026-01-10T16:00:00+08:00",
    },
)


def _series(
    start_value: float,
    end_value: float,
    channel: str,
    rng: np.random.Generator,
) -> list[float]:
    n = 9
    noise = float(CHANNEL_SPECS[channel]["noise"])
    values: list[float] = []
    for index in range(n):
        if index < 2:
            fraction = 0.0
        elif index >= n - 2:
            fraction = 1.0
        else:
            fraction = (index - 1) / (n - 3)
        value = start_value + (end_value - start_value) * fraction
        value += float(rng.normal(0.0, noise))
        values.append(round(value, 2))
    return values


def _window_samples(
    start: datetime,
    scenario: Scenario,
    rng: np.random.Generator,
) -> list[dict[str, Any]]:
    defaults: dict[str, tuple[float, float]] = {
        "wind_speed": (7.0, 7.0),
        "wave_height": (1.2, 1.2),
        "visibility": (10.0, 10.0),
        "sensor_status": (96.0, 96.0),
    }
    series: dict[str, list[float]] = {}
    for channel in CHANNELS:
        if channel in scenario.missing_channels:
            continue
        begin, finish = scenario.profiles.get(channel, defaults[channel])
        series[channel] = _series(begin, finish, channel, rng)

    rows: list[dict[str, Any]] = []
    for index in range(9):
        row: dict[str, Any] = {
            "timestamp": (start + timedelta(minutes=30 * index)).isoformat()
        }
        for channel in CHANNELS:
            if channel not in series:
                row[channel] = None
            elif index in scenario.missing_indices.get(channel, ()):
                row[channel] = None
            else:
                row[channel] = series[channel][index]
        rows.append(row)
    return rows


def _log_item(
    scenario: Scenario,
    index: int,
    start: datetime,
    end: datetime,
) -> dict[str, Any]:
    return {
        "sentence_id": scenario.key,
        "sentence_index": index,
        "text": scenario.text,
        "window_id": f"W{scenario.key}",
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "truth": {"claims": [dict(claim) for claim in scenario.claims]},
    }


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    content = "\n".join(
        json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        for row in rows
    )
    path.write_text(content + "\n", encoding="utf-8")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


def prepare_samples(
    sample_dir: Path,
    seed: int = 42,
) -> dict[str, Any]:
    """Create all local sample and annotation files deterministically."""
    sample_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)
    base = datetime.fromisoformat("2026-01-01T00:00:00+08:00")

    logs: list[dict[str, Any]] = []
    windows: dict[str, Any] = {}
    annotations: list[dict[str, Any]] = []

    for index, scenario in enumerate(SCENARIOS):
        start = base + timedelta(hours=6 * index)
        end = start + timedelta(hours=4)
        window_id = f"W{scenario.key}"
        logs.append(_log_item(scenario, index, start, end))
        windows[window_id] = {
            "window_id": window_id,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "samples": _window_samples(start, scenario, rng),
        }
        annotations.append(
            {
                "sentence_id": scenario.key,
                "label": scenario.label,
                "reason": scenario.reason,
                "reviewer": "manual-curated",
            }
        )

    for offset, invalid in enumerate(INVALID_CASES):
        index = len(SCENARIOS) + offset
        logs.append(
            {
                **invalid,
                "sentence_index": index,
                "truth": {"claims": []},
            }
        )
        if invalid["sentence_id"] == "ERR_EMPTY":
            start = datetime.fromisoformat(invalid["window_start"])
            windows[invalid["window_id"]] = {
                "window_id": invalid["window_id"],
                "start": invalid["window_start"],
                "end": invalid["window_end"],
                "samples": _window_samples(
                    start,
                    Scenario(
                        "ERR_EMPTY",
                        "",
                        "neutral",
                        "",
                        (),
                    ),
                    rng,
                ),
            }
        elif invalid["sentence_id"] == "ERR_WINDOW_ORDER":
            start = datetime.fromisoformat(invalid["window_start"])
            windows[invalid["window_id"]] = {
                "window_id": invalid["window_id"],
                "start": invalid["window_start"],
                "end": invalid["window_end"],
                "samples": _window_samples(
                    start,
                    Scenario(
                        "ERR_ORDER",
                        "",
                        "neutral",
                        "",
                        (),
                    ),
                    rng,
                ),
            }

    logs_path = sample_dir / "log_sentences.jsonl"
    readings_path = sample_dir / "sensor_windows.json"
    annotations_path = sample_dir / "annotations.jsonl"
    _write_jsonl(logs_path, logs)
    _write_json(
        readings_path,
        {
            "seed": seed,
            "sampling_interval_minutes": 30,
            "channels": list(CHANNELS),
            "windows": windows,
        },
    )
    _write_jsonl(annotations_path, annotations)
    manifest = {
        "seed": seed,
        "valid_sentences": len(SCENARIOS),
        "invalid_sentences": len(INVALID_CASES),
        "annotation_classes": {
            label: sum(1 for row in annotations if row["label"] == label)
            for label in ("entailment", "neutral", "contradiction")
        },
        "files": {
            "log_sentences.jsonl": _sha256(logs_path),
            "sensor_windows.json": _sha256(readings_path),
            "annotations.jsonl": _sha256(annotations_path),
        },
        "note": "所有文本、读数与标注均由固定种子场景集确定性生成。",
    }
    _write_json(sample_dir / "manifest.json", manifest)
    return manifest
