"""Filesystem orchestration for generation, replay, and diagnostics."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .engine import EngineResult, SessionData, run_engine
from .errors import GuideError
from .io_utils import load_json, sha256_file, write_json, write_jsonl
from .model import GUIDE_VERSION, MODEL_SPEC
from .reports import build_failure_payload, build_report, build_timeline


def load_session(data_dir: str | Path, interactions_path: str | Path | None = None) -> SessionData:
    root = Path(data_dir)
    catalog = load_json(root / "catalog.json")
    positions = load_json(root / "positions.json")
    interactions = load_json(root / ("interactions.json" if interactions_path is None else interactions_path))
    return SessionData(catalog, positions, interactions)


def _manifest(
    *,
    command: str,
    input_paths: list[str | Path],
    output_paths: list[str | Path],
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = {
        "schema_version": 1,
        "guide_version": GUIDE_VERSION,
        "command": command,
        "model": MODEL_SPEC,
        "inputs": {
            str(path): sha256_file(path)
            for path in sorted({Path(item) for item in input_paths}, key=lambda item: str(item))
            if path.exists()
        },
        "outputs": {
            str(path): sha256_file(path)
            for path in sorted({Path(item) for item in output_paths}, key=lambda item: str(item))
        },
    }
    if extra:
        payload.update(extra)
    return payload


def write_run_success(
    output_dir: str | Path,
    session: SessionData,
    result: EngineResult,
    *,
    input_paths: list[str | Path],
) -> dict[str, Any]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    report = build_report(result, session)
    timeline = build_timeline(result, report)
    paths = [
        write_json(output / "timeline.json", timeline),
        write_jsonl(output / "diagnostics.jsonl", result.steps),
        write_json(output / "report.json", report),
    ]
    manifest = _manifest(
        command="run",
        input_paths=input_paths,
        output_paths=paths,
        extra={"summary": report["summary"]},
    )
    write_json(output / "manifest.json", manifest)
    return report


def write_failure(
    output_dir: str | Path,
    error: GuideError,
    *,
    session: SessionData | None = None,
    input_paths: list[str | Path] | None = None,
) -> dict[str, Any]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    partial = error.partial or {}
    payload = build_failure_payload(
        error,
        partial,
        session=None if session is None else session.public_session,
    )
    payload["message_zh"] = {
        "E_MISSING_MEMBERSHIP": "恒星星座归属缺失",
        "E_TIME_OUT_OF_RANGE": "观测时刻超出位置表范围",
        "E_UNKNOWN_CONSTELLATION": "交互引用了不存在的星座",
        "E_TIME_REVERSED": "交互逻辑时间倒序",
        "E_INVALID_INPUT": "输入格式或取值无效",
        "E_IO": "输入输出失败",
        "E_INCREMENTAL_MISMATCH": "增量结果与全量重算不一致",
        "E_INTERNAL": "未预期的内部错误",
    }.get(error.code, error.code)
    paths = [
        write_json(output / "timeline.json", payload),
        write_jsonl(output / "diagnostics.jsonl", payload["steps"]),
        write_json(
            output / "report.json",
            {
                "schema_version": 1,
                "ok": False,
                "error": error.as_dict(),
                "processed_steps": payload["processed_steps"],
                "diagnostics_preserved": True,
            },
        ),
        write_json(output / "error.json", payload),
    ]
    manifest = _manifest(
        command="failure",
        input_paths=input_paths or [],
        output_paths=paths,
        extra={
            "ok": False,
            "business_code": error.code,
            "exit_code": error.exit_code,
        },
    )
    write_json(output / "manifest.json", manifest)
    return payload


def execute_run(
    data_dir: str | Path,
    output_dir: str | Path,
    *,
    interactions_path: str | Path | None = None,
) -> tuple[int, dict[str, Any]]:
    session: SessionData | None = None
    input_paths = [
        Path(data_dir) / "catalog.json",
        Path(data_dir) / "positions.json",
        Path(data_dir) / ("interactions.json" if interactions_path is None else interactions_path),
    ]
    try:
        session = load_session(data_dir, interactions_path)
        result = run_engine(session)
        report = write_run_success(
            output_dir, session, result, input_paths=input_paths
        )
        return 0, {
            "ok": True,
            "output_dir": str(output_dir),
            "summary": report["summary"],
        }
    except GuideError as exc:
        write_failure(output_dir, exc, session=session, input_paths=input_paths)
        return exc.exit_code, {
            "ok": False,
            "output_dir": str(output_dir),
            "business_code": exc.code,
            "exit_code": exc.exit_code,
            "message": exc.message,
            "processed_steps": len((exc.partial or {}).get("steps", [])),
        }
