from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

import numpy as np

from .errors import ErrorCode, Severity, diagnostic
from .models import Diagnostic


@dataclass(slots=True)
class ContextConfig:
    voyage_id: str = "LOCAL"
    tide_level: float = 0.0
    tide_baseline: float = 0.0
    tide_change: float = 0.0
    tide_alert: bool = False
    delayed: bool = False
    delay_minutes: int = 0
    berth_changed: bool = False
    old_berth: str = ""
    new_berth: str = ""
    window_min_ms: int = 800
    window_max_ms: int = 6000
    window_scope: str = "sentence"
    closure_tolerance_ms: float = 0.51
    sentence_windows: dict[str, tuple[int, int]] = field(default_factory=dict)
    duration_coefficients: list[float] = field(default_factory=list)
    diagnostics: list[Diagnostic] = field(default_factory=list)

    def window_for(self, sentence_id: str) -> tuple[int, int, str]:
        if sentence_id in self.sentence_windows:
            low, high = self.sentence_windows[sentence_id]
            return low, high, self.window_scope
        return self.window_min_ms, self.window_max_ms, self.window_scope

    def fingerprint(self) -> str:
        payload = {
            "voyage_id": self.voyage_id,
            "tide_level": self.tide_level,
            "tide_baseline": self.tide_baseline,
            "tide_change": self.tide_change,
            "tide_alert": self.tide_alert,
            "delayed": self.delayed,
            "delay_minutes": self.delay_minutes,
            "berth_changed": self.berth_changed,
            "old_berth": self.old_berth,
            "new_berth": self.new_berth,
            "window_min_ms": self.window_min_ms,
            "window_max_ms": self.window_max_ms,
            "window_scope": self.window_scope,
            "closure_tolerance_ms": self.closure_tolerance_ms,
            "sentence_windows": {
                key: list(value) for key, value in sorted(self.sentence_windows.items())
            },
            "duration_coefficients": self.duration_coefficients,
        }
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def feature_vector(
        self,
        *,
        pos: str,
        phrase_type: str,
        tone: str,
        stress: bool,
    ) -> np.ndarray:
        tide_magnitude = abs(self.tide_change)
        if self.tide_baseline:
            tide_magnitude = tide_magnitude / max(abs(self.tide_baseline), 0.1)
        tide_magnitude = min(tide_magnitude, 3.0)
        is_warning = 1.0 if phrase_type == "警示" else 0.0
        is_time = 1.0 if phrase_type == "时间列举" else 0.0
        is_boarding = 1.0 if phrase_type == "登船指示" else 0.0
        content = 1.0 if pos in {"N", "V", "A", "CD", "TIME", "FLIGHT", "NT"} else 0.0
        neutral_tone = 1.0 if tone == "5" else 0.0
        delayed = 1.0 if self.delayed else 0.0
        berth_changed = 1.0 if self.berth_changed else 0.0
        return np.asarray(
            [
                1.0,
                content,
                neutral_tone,
                is_warning,
                is_time,
                is_boarding,
                tide_magnitude * is_warning,
                delayed * is_warning,
                berth_changed * is_warning,
                tide_magnitude * is_time,
                delayed * is_time,
                berth_changed * is_time,
                1.0 if stress else 0.0,
            ],
            dtype=np.float64,
        )

    @property
    def coefficients(self) -> np.ndarray:
        default = np.asarray(
            [
                112.0,
                22.0,
                -18.0,
                6.0,
                10.0,
                3.0,
                34.0,
                38.0,
                9.0,
                8.0,
                27.0,
                30.0,
                7.0,
            ],
            dtype=np.float64,
        )
        if len(self.duration_coefficients) == len(default):
            return np.asarray(self.duration_coefficients, dtype=np.float64)
        return default


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "是", "已", "发生"}
    return default


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return default


def context_from_mapping(payload: Mapping[str, Any]) -> ContextConfig:
    diagnostics: list[Diagnostic] = []
    tide = payload.get("tide") or payload.get("潮位") or {}
    events = payload.get("events") or payload.get("登船事件") or {}
    if not isinstance(tide, Mapping):
        diagnostics.append(
            diagnostic(
                ErrorCode.INVALID_CONTEXT,
                Severity.WARNING,
                "tide 字段不是对象，已回退为默认潮位。",
                action="将 tide 配置为 JSON 对象。",
            )
        )
        tide = {}
    if not isinstance(events, Mapping):
        diagnostics.append(
            diagnostic(
                ErrorCode.INVALID_CONTEXT,
                Severity.WARNING,
                "events 字段不是对象，已回退为默认登船事件。",
                action="将 events 配置为 JSON 对象。",
            )
        )
        events = {}

    current_level = _as_float(
        tide.get("current_level", tide.get("level", tide.get("当前潮位", 0.0)))
    )
    baseline = _as_float(
        tide.get("baseline_level", tide.get("baseline", tide.get("基准潮位", 0.0)))
    )
    change_raw = tide.get("change", tide.get("变化幅度"))
    tide_change = (
        _as_float(change_raw, current_level - baseline)
        if change_raw is not None
        else current_level - baseline
    )
    tide_alert = _as_bool(
        tide.get("alert", tide.get("warning", tide.get("警戒", False)))
    )

    window = payload.get("window") or payload.get("播报窗口") or {}
    if not isinstance(window, Mapping):
        window = {}
    window_min = _as_int(
        window.get("min_ms", window.get("lower_ms", window.get("下界", 800))), 800
    )
    window_max = _as_int(
        window.get("max_ms", window.get("upper_ms", window.get("上界", 6000))), 6000
    )
    scope = str(window.get("scope", "sentence")).strip().lower()
    if scope not in {"sentence", "document"}:
        diagnostics.append(
            diagnostic(
                ErrorCode.INVALID_CONTEXT,
                Severity.WARNING,
                f"未知窗口作用域 {scope}，已回退为 sentence。",
                action="scope 仅支持 sentence 或 document。",
            )
        )
        scope = "sentence"
    elif scope == "document":
        diagnostics.append(
            diagnostic(
                ErrorCode.INVALID_CONTEXT,
                Severity.WARNING,
                "当前预测器按句独立闭合播报窗口，document 作用域已降级为 sentence。",
                action="若需整稿总时长约束，请在上层把所有逐句窗口之和限制在目标范围内。",
            )
        )
        scope = "sentence"

    sentence_windows: dict[str, tuple[int, int]] = {}
    raw_sentence_windows = (
        window.get("sentences")
        or payload.get("sentence_windows")
        or payload.get("逐句窗口")
        or {}
    )
    if isinstance(raw_sentence_windows, Mapping):
        for sentence_id, value in raw_sentence_windows.items():
            if isinstance(value, Mapping):
                low = _as_int(value.get("min_ms"), window_min)
                high = _as_int(value.get("max_ms"), window_max)
            elif isinstance(value, (list, tuple)) and len(value) >= 2:
                low = _as_int(value[0], window_min)
                high = _as_int(value[1], window_max)
            else:
                diagnostics.append(
                    diagnostic(
                        ErrorCode.INVALID_WINDOW,
                        Severity.WARNING,
                        f"句子 {sentence_id} 的窗口格式无效，已使用全局窗口。",
                        action="使用 [min_ms, max_ms] 或 {min_ms,max_ms}。",
                        sentence_id=str(sentence_id),
                    )
                )
                continue
            sentence_windows[str(sentence_id)] = (low, high)

    coefficients_raw = payload.get("duration_coefficients") or []
    coefficients = [
        _as_float(item) for item in coefficients_raw
        if isinstance(item, (int, float, str))
    ]

    return ContextConfig(
        voyage_id=str(payload.get("voyage_id", payload.get("航次", "LOCAL"))),
        tide_level=current_level,
        tide_baseline=baseline,
        tide_change=tide_change,
        tide_alert=tide_alert,
        delayed=_as_bool(events.get("delayed", events.get("延误", False))),
        delay_minutes=_as_int(
            events.get("delay_minutes", events.get("延误分钟", 0))
        ),
        berth_changed=_as_bool(
            events.get("berth_changed", events.get("更换泊位", False))
        ),
        old_berth=str(events.get("old_berth", events.get("原泊位", ""))),
        new_berth=str(events.get("new_berth", events.get("新泊位", ""))),
        window_min_ms=window_min,
        window_max_ms=window_max,
        window_scope=scope,
        closure_tolerance_ms=_as_float(
            window.get("closure_tolerance_ms", 0.51), 0.51
        ),
        sentence_windows=sentence_windows,
        duration_coefficients=coefficients,
        diagnostics=diagnostics,
    )


def load_context(path: str | Path) -> ContextConfig:
    source = Path(path)
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return ContextConfig(
            diagnostics=[
                diagnostic(
                    ErrorCode.INVALID_CONTEXT,
                    Severity.ERROR,
                    f"无法读取上下文配置 {source}: {exc}",
                    recoverable=False,
                    action="检查配置路径与 JSON 格式。",
                )
            ]
        )
    if not isinstance(payload, Mapping):
        return ContextConfig(
            diagnostics=[
                diagnostic(
                    ErrorCode.INVALID_CONTEXT,
                    Severity.ERROR,
                    "上下文配置顶层必须是 JSON 对象。",
                    recoverable=False,
                )
            ]
        )
    return context_from_mapping(payload)


def apply_cli_overrides(
    config: ContextConfig,
    *,
    window_min_ms: int | None = None,
    window_max_ms: int | None = None,
    delayed: bool | None = None,
    berth_changed: bool | None = None,
) -> ContextConfig:
    override_min = window_min_ms is not None
    override_max = window_max_ms is not None
    if window_min_ms is not None:
        config.window_min_ms = int(window_min_ms)
    if window_max_ms is not None:
        config.window_max_ms = int(window_max_ms)
    if override_min or override_max:
        config.sentence_windows = {
            sentence_id: (
                int(window_min_ms) if override_min else low,
                int(window_max_ms) if override_max else high,
            )
            for sentence_id, (low, high) in config.sentence_windows.items()
        }
    if delayed is not None:
        config.delayed = bool(delayed)
    if berth_changed is not None:
        config.berth_changed = bool(berth_changed)
    return config
