"""Fixture truth verification against the current inference kernel."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .engine import analyze
from .errors import INVALID_INPUT, BusinessError
from .loader import load_config
from .serialization import sha256_json


def verify_reference(config_dir: str | Path) -> dict[str, Any]:
    path = Path(config_dir)
    truth_file = path / "truth.json"
    if not truth_file.exists():
        raise BusinessError(INVALID_INPUT, f"truth file not found: {truth_file}")
    with truth_file.open("r", encoding="utf-8") as handle:
        truth = json.load(handle)
    config = load_config(path)
    analysis = analyze(path)

    checks: dict[str, Any] = {}
    checks["config_sha256"] = _check(
        sha256_json(config),
        truth.get("config_sha256"),
        path="config_sha256",
    )
    visibility_actual = [
        {
            "step": item["step"],
            "visible": item["visible"],
            "reason": item["reason"],
            "blocker": item["blocker"],
            "degenerate": item["degenerate"],
            "ray": item["visibility"]["ray"],
        }
        for item in analysis["timeline"]
    ]
    checks["visibility"] = _check(
        visibility_actual,
        truth.get("visibility_reference", []),
        path="visibility_reference",
    )
    alert_actual = [
        {
            "step": item["step"],
            "alert": item["alert_value"],
            "alert_state": item["alert"]["alert_state"],
            "decay_applied": item["alert"]["decay_applied"],
            "bounded": item["alert"]["bounded"],
        }
        for item in analysis["timeline"]
    ]
    checks["alert"] = _check(
        alert_actual,
        truth.get("alert_reference", []),
        path="alert_reference",
    )
    prompt_actual = [
        {
            "step": item["step"],
            "memory_hits": item["memory_hits"],
            "prompt_scores": {
                score["target_id"]: score["prompt_score"]
                for score in item["prompt_scores"]
            },
            "hint_level": item["hint_level"],
            "delayed_candidates": item["delayed_candidates"],
        }
        for item in analysis["timeline"]
    ]
    checks["prompt"] = _check(
        prompt_actual,
        truth.get("prompt_reference", []),
        path="prompt_reference",
    )
    checks["hints"] = _check(
        analysis["hint_timeline"],
        truth.get("hint_timeline", []),
        path="hint_timeline",
    )
    ok = all(check["ok"] for check in checks.values())
    return {
        "ok": ok,
        "config_dir": str(path),
        "checks": checks,
        "first_failure": _first_failure(checks),
    }


def _check(actual: Any, expected: Any, path: str) -> dict[str, Any]:
    if actual == expected:
        return {"ok": True, "path": path, "first_difference": None}
    difference = _first_difference(actual, expected, path)
    return {
        "ok": False,
        "path": path,
        "first_difference": difference,
    }


def _first_failure(checks: dict[str, Any]) -> dict[str, Any] | None:
    for name, check in checks.items():
        if not check["ok"]:
            return {"check": name, **check["first_difference"]}
    return None


def _first_difference(actual: Any, expected: Any, path: str) -> dict[str, Any]:
    if isinstance(actual, dict) and isinstance(expected, dict):
        for key in sorted(set(actual) | set(expected)):
            child_path = f"{path}.{key}"
            if key not in actual:
                return {"path": child_path, "actual": "<missing>", "expected": expected[key]}
            if key not in expected:
                return {"path": child_path, "actual": actual[key], "expected": "<missing>"}
            if actual[key] != expected[key]:
                return _first_difference(actual[key], expected[key], child_path)
    elif isinstance(actual, list) and isinstance(expected, list):
        for index, (left, right) in enumerate(zip(actual, expected)):
            if left != right:
                return _first_difference(left, right, f"{path}[{index}]")
        if len(actual) != len(expected):
            return {"path": path, "actual": len(actual), "expected": len(expected)}
    return {"path": path, "actual": actual, "expected": expected}
