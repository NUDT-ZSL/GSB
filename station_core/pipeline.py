"""端到端流水线编排：生成 -> 归一 -> 去重 -> 窗口 -> 分级 -> 门禁 -> 调度 -> 快照。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from .config import ThresholdConfig, resolve_config
from .generator import generate_sample, iter_raw_rows, PROJECT_NAMES, SEED_DEFAULT
from .normalize import normalize_sample
from .dedup import resolve_duplicates
from .windows import compute_all_windows
from .grading import grade_window_result, build_grade_series
from .gate import evaluate_gates, schedule_handover_requests, summarize_scheduling
from .storage import Storage
from .timeutil import CST
from .report import write_all_reports, write_json


@dataclass
class PipelineResult:
    sample: dict[str, Any]
    config: ThresholdConfig
    observations: list[Any]
    errors: list[Any]
    kept: list[Any]
    dropped: list[dict[str, Any]]
    groups: list[dict[str, Any]]
    windows: dict[str, list[dict[str, Any]]]
    grades: list[dict[str, Any]]
    grade_series: dict[str, list[dict[str, Any]]]
    decisions: list[dict[str, Any]]
    requests: list[dict[str, Any]]
    summary: dict[str, Any]
    snapshot: dict[str, Any]
    snapshot_version: int
    paths: dict[str, str] = field(default_factory=dict)
    storage_path: Optional[str] = None


def _now_iso() -> str:
    return datetime.now(tz=CST).isoformat(timespec="seconds")


def build_snapshot_payload(*, version: int, created_at: str, seed: int,
                           config: ThresholdConfig, sample: dict[str, Any],
                           grade_series: dict[str, list[dict[str, Any]]],
                           decisions: list[dict[str, Any]],
                           requests: list[dict[str, Any]],
                           summary: dict[str, Any]) -> dict[str, Any]:
    latest_grades = {
        instance_id: series[-1]["grade"] if series else None
        for instance_id, series in sorted(grade_series.items())
    }
    dependency_readiness = {
        dec["instance_id"]: [
            {
                "dep_id": dep["dep_id"],
                "dep_kind": dep["dep_kind"],
                "grade_at_start": dep["grade_at_start"],
                "grade_at_eval": dep["grade_at_eval"],
                "ready_time": dep["ready_time"],
                "ready_by_deadline": dep["ready_by_deadline"],
                "status": dep["status"],
            }
            for dep in dec["dependencies"]
        ]
        for dec in decisions
    }
    return {
        "snapshot_version": version,
        "created_at": created_at,
        "seed": seed,
        "config": config.to_dict(),
        "instances": sample["instances"],
        "grade_series": grade_series,
        "latest_grades": latest_grades,
        "dependency_readiness": dependency_readiness,
        "gate_decisions": decisions,
        "released_instances": list(summary["released_instances"]),
        "blocked_instances": list(summary["blocked_instances"]),
        "schedulable_instances": list(summary["schedulable_instances"]),
        "request_conclusion_counts": summary["request_conclusion_counts"],
        "handover_requests": requests,
    }


def validate_snapshot_invariants(payload: dict[str, Any]) -> list[str]:
    """恢复后必须满足的裁决不变量；返回问题列表（空表示一致）。"""
    issues: list[str] = []
    released = set(payload.get("released_instances", []))
    blocked = set(payload.get("blocked_instances", []))
    if released & blocked:
        issues.append(f"已放行与已拦截集合相交: {sorted(released & blocked)}")
    if set(payload.get("schedulable_instances", [])) != released:
        issues.append("可调度实例集合与已放行实例集合不一致")

    decisions = {d["instance_id"]: d for d in payload.get("gate_decisions", [])}
    for rid in released:
        dec = decisions.get(rid)
        if dec is None:
            issues.append(f"放行实例 {rid} 缺少门禁裁决")
            continue
        if dec["verdict"] != "released":
            issues.append(f"快照集合标记 {rid} 放行，但裁决为 {dec['verdict']}")
        if dec.get("released_at") is None or dec["released_at"] > dec["deadline"]:
            issues.append(f"放行实例 {rid} 放行时刻超出等待截止")
        for dep in dec["dependencies"]:
            if not dep["ready_by_deadline"]:
                issues.append(f"放行实例 {rid} 的依赖 {dep['dep_id']} 未在时限内就绪")
    for bid in blocked:
        dec = decisions.get(bid)
        if dec is None:
            issues.append(f"拦截实例 {bid} 缺少门禁裁决")
            continue
        if dec["verdict"] != "blocked":
            issues.append(f"快照集合标记 {bid} 拦截，但裁决为 {dec['verdict']}")
        if all(dep["ready_by_deadline"] for dep in dec["dependencies"]):
            issues.append(f"拦截实例 {bid} 的全部依赖均已按时就绪，不应拦截")

    for req in payload.get("handover_requests", []):
        target = req["target_instance"]
        if target in blocked and req["conclusion"] != "blocked":
            issues.append(f"请求 {req['request_id']} 指向拦截实例 {target} 但结论为 {req['conclusion']}")
        if target in released and req["conclusion"] == "blocked":
            issues.append(f"请求 {req['request_id']} 指向放行实例 {target} 却被拦截")
    if int(payload.get("snapshot_version", 0)) < 1:
        issues.append("快照版本号必须 >= 1")
    return issues


def decision_fingerprint(result: PipelineResult) -> dict[str, Any]:
    """两次运行逐字段比对用的确定性裁决指纹（不含墙上时间/版本号/路径）。"""
    return {
        "seed": result.sample["seed"],
        "config": result.config.to_dict(),
        "normalized_observations": [o.to_dict() for o in result.observations],
        "normalization_errors": [e.to_dict() for e in result.errors],
        "dropped_records": result.dropped,
        "dedup_groups": result.groups,
        "window_stats": result.windows,
        "grades": result.grades,
        "grade_series": result.grade_series,
        "gate_decisions": result.decisions,
        "handover_requests": result.requests,
        "summary": result.summary,
    }


def run_pipeline(*, seed: int = SEED_DEFAULT,
                 config: str | Path | dict[str, Any] | ThresholdConfig | None = None,
                 db_path: str | Path | None = None,
                 snapshot_path: str | Path | None = None,
                 outdir: str | Path | None = None,
                 created_at: str | None = None,
                 persist: bool = True) -> PipelineResult:
    cfg = resolve_config(config if config is not None else _default_config_path())
    sample = generate_sample(seed)

    observations, errors = normalize_sample(sample)
    kept, dropped, groups = resolve_duplicates(observations)
    windows = compute_all_windows(kept, cfg)
    grades = [
        grade_window_result(window_result, cfg)
        for instance_id in sorted(windows)
        for window_result in windows[instance_id]
    ]
    grade_series = build_grade_series(grades)
    decisions = evaluate_gates(sample, grade_series, cfg)
    requests = schedule_handover_requests(sample, decisions)
    summary = summarize_scheduling(requests, decisions)

    created_at = created_at or _now_iso()
    storage: Optional[Storage] = None
    snapshot_version = 1
    if persist and db_path is not None:
        storage = Storage(db_path)
        snapshot_version = storage.next_snapshot_version()

    snapshot = build_snapshot_payload(
        version=snapshot_version, created_at=created_at, seed=seed, config=cfg,
        sample=sample, grade_series=grade_series, decisions=decisions,
        requests=requests, summary=summary,
    )

    paths: dict[str, str] = {}
    if snapshot_path is not None:
        write_json(snapshot_path, snapshot)
        paths["snapshot"] = str(Path(snapshot_path).resolve())

    if storage is not None:
        _persist_to_sqlite(storage, sample, observations, errors, groups, dropped,
                           windows, grades, decisions, requests, snapshot, created_at,
                           cfg)
        paths["db"] = str(Path(db_path).resolve())  # type: ignore[arg-type]
        storage.close()

    result = PipelineResult(
        sample=sample, config=cfg, observations=observations, errors=errors,
        kept=kept, dropped=dropped, groups=groups, windows=windows, grades=grades,
        grade_series=grade_series, decisions=decisions, requests=requests,
        summary=summary, snapshot=snapshot, snapshot_version=snapshot_version,
        paths=paths, storage_path=str(db_path) if db_path else None,
    )

    if outdir is not None:
        paths.update(write_all_reports(result, outdir))
        result.paths = paths

    return result


def _default_config_path() -> Path:
    return Path(__file__).resolve().parent.parent / "config" / "thresholds.json"


def _persist_to_sqlite(storage: Storage, sample: dict[str, Any], observations: list[Any],
                       errors: list[Any], groups: list[dict[str, Any]],
                       dropped: list[dict[str, Any]], windows: dict[str, list[dict[str, Any]]],
                       grades: list[dict[str, Any]], decisions: list[dict[str, Any]],
                       requests: list[dict[str, Any]], snapshot: dict[str, Any],
                       created_at: str, config: ThresholdConfig) -> None:
    storage.reset_working_tables()
    for terminal in sample["terminals"]:
        storage.upsert_terminal(terminal, PROJECT_NAMES.get(terminal["project_id"], ""))
    for instance in sample["instances"]:
        storage.upsert_instance(instance)

    obs_by_row = {obs.row_no: obs for obs in observations}
    err_by_row = {err.row_no: err for err in errors}
    for batch_id, row_no, local_row, raw in iter_raw_rows(sample):
        if row_no in obs_by_row:
            obs = obs_by_row[row_no]
            storage.insert_raw_record(
                batch_id, row_no, local_row, "accepted", raw,
                terminal_id=obs.terminal_id, instance_id=obs.instance_id,
                logical_time=obs.logical_time,
            )
        elif row_no in err_by_row:
            err = err_by_row[row_no]
            storage.insert_raw_record(
                batch_id, row_no, local_row, "error", raw,
                detail="；".join(err.reasons), terminal_id=err.terminal_id,
                instance_id=err.instance_id,
            )

    for obs in observations:
        storage.insert_observation(obs)
    for err in errors:
        storage.insert_error(err)
    for group in groups:
        storage.upsert_dedup_group(group)
    for item in dropped:
        storage.insert_dropped(item)
    for window_list in windows.values():
        for window_result in window_list:
            storage.upsert_window(window_result)
    for grade in grades:
        storage.upsert_grade(grade)
    for decision in decisions:
        storage.upsert_gate_decision(decision, snapshot["snapshot_version"])
    for req in requests:
        storage.upsert_request(req)
    storage.save_snapshot(
        snapshot, created_at=created_at, seed=sample["seed"], config_source=config.source,
    )


def restore_latest(db_path: str | Path, snapshot_path: str | Path | None = None) -> dict[str, Any]:
    """从 SQLite 最新快照恢复裁决，并校验不变量与可选快照文件一致性。"""
    storage = Storage(db_path)
    try:
        payload = storage.latest_snapshot()
        versions = storage.snapshot_versions()
    finally:
        storage.close()
    if payload is None:
        raise FileNotFoundError(f"SQLite 中没有可用快照: {db_path}")

    issues = validate_snapshot_invariants(payload)
    file_match: Optional[bool] = None
    file_path: Optional[str] = None
    if snapshot_path is not None and Path(snapshot_path).exists():
        file_path = str(snapshot_path)
        on_disk = json.loads(Path(snapshot_path).read_text(encoding="utf-8"))
        file_match = on_disk == payload
        if not file_match:
            issues.append("快照 JSON 文件与 SQLite 最新快照内容逐字段不一致")
    return {
        "db_path": str(db_path),
        "versions": versions,
        "restored_version": payload["snapshot_version"],
        "payload": payload,
        "invariant_issues": issues,
        "snapshot_file": file_path,
        "snapshot_file_matches_db": file_match,
        "released_instances": payload["released_instances"],
        "blocked_instances": payload["blocked_instances"],
        "schedulable_instances": payload["schedulable_instances"],
    }


def diff_fingerprints(a: dict[str, Any], b: dict[str, Any], path: str = "$") -> list[str]:
    """递归比较两份指纹，返回前若干处字段差异路径。"""
    diffs: list[str] = []
    if type(a) is not type(b):
        # tuple/list 归一比较
        if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
            if len(a) != len(b):
                return [f"{path}: 长度 {len(a)} != {len(b)}"]
            for i, (x, y) in enumerate(zip(a, b)):
                diffs.extend(diff_fingerprints(x, y, f"{path}[{i}]"))
            return diffs
        return [f"{path}: 类型 {type(a).__name__} != {type(b).__name__}"]
    if isinstance(a, dict):
        keys = set(a) | set(b)
        for key in sorted(keys):
            if key not in a:
                diffs.append(f"{path}.{key}: 仅第二份存在")
            elif key not in b:
                diffs.append(f"{path}.{key}: 仅第一份存在")
            else:
                diffs.extend(diff_fingerprints(a[key], b[key], f"{path}.{key}"))
            if len(diffs) >= 20:
                return diffs
    elif isinstance(a, (list, tuple)):
        if len(a) != len(b):
            diffs.append(f"{path}: 长度 {len(a)} != {len(b)}")
        else:
            for i, (x, y) in enumerate(zip(a, b)):
                diffs.extend(diff_fingerprints(x, y, f"{path}[{i}]"))
                if len(diffs) >= 20:
                    break
    else:
        if a != b:
            diffs.append(f"{path}: {a!r} != {b!r}")
    return diffs
