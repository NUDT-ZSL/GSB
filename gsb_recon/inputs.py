"""五类输入的装载、对齐与校验。

校验范围（业务要求 1）：
- 按 terminal_id 对齐终端能力清单 / 分层采样配置 / 测量事件日志；
- 层级标签必须在终端能力范围内；
- 采样率必须落在 (0,1]；
- 覆盖窗口起止不得倒置；
- 关键字段缺失；
- 终端标识未知。

所有越界/缺失记录产出带 terminal_id、level、field、code 的装载错误清单，
错误记录不进入规范化视图与后续内核计算。
"""
from __future__ import annotations

import csv
import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import config as C


@dataclass
class LoadError:
    source_file: str
    terminal_id: str
    level: str
    field_name: str
    code: str
    message: str
    raw: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"source_file": self.source_file, "terminal_id": self.terminal_id,
                "level": self.level, "field": self.field_name, "code": self.code,
                "message": self.message, "raw_row": self.raw}


@dataclass
class Dataset:
    data_dir: Path
    terminals: dict[str, dict[str, Any]]
    config_windows: list[dict[str, Any]]
    events: list[dict[str, Any]]
    link_samples: list[dict[str, Any]]
    topology_edges: list[dict[str, str]]
    neighbors: dict[str, list[str]]
    load_errors: list[LoadError]
    config_digest: str
    config_files: list[str]
    seed_config: dict[str, Any]

    @property
    def task_ids(self) -> list[str]:
        return sorted({w["task_id"] for w in self.config_windows})

    def windows_of(self, task_id: str) -> list[dict[str, Any]]:
        return sorted([w for w in self.config_windows if w["task_id"] == task_id],
                      key=lambda w: w["window_seq"])

    def levels_of(self, terminal_id: str) -> list[str]:
        return list(self.terminals[terminal_id]["supported_levels"])


def _read_csv(path: Path) -> list[dict[str, str]]:
    with open(path, "r", encoding="utf-8", newline="") as fh:
        return [dict(row) for row in csv.DictReader(fh)]


def compute_digest(file_paths: list[Path]) -> str:
    h = hashlib.sha256()
    for path in file_paths:
        h.update(path.name.encode("utf-8"))
        h.update(b"\0")
        h.update(path.read_bytes())
        h.update(b"\0")
    return "sha256:" + h.hexdigest()


def _parse_float(value: str) -> float | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _parse_int(value: str) -> int | None:
    f = _parse_float(value)
    return int(f) if f is not None else None


def load_terminals(data_dir: Path, errors: list[LoadError]) -> dict[str, dict[str, Any]]:
    terminals: dict[str, dict[str, Any]] = {}
    for row in _read_csv(data_dir / "terminals.csv"):
        tid = (row.get("terminal_id") or "").strip()
        if not tid:
            errors.append(LoadError("terminals.csv", "", "", "terminal_id", "missing_field",
                                    "终端能力清单存在缺少 terminal_id 的记录", row))
            continue
        levels = [x.strip() for x in (row.get("supported_levels") or "").split(";") if x.strip()]
        if not levels:
            errors.append(LoadError("terminals.csv", tid, "", "supported_levels",
                                    "missing_field", "终端能力清单缺少层级能力", row))
        terminals[tid] = {
            "terminal_id": tid,
            "terminal_name": (row.get("terminal_name") or "").strip(),
            "gateway_id": (row.get("gateway_id") or "").strip(),
            "supported_levels": levels,
            "capacity_units": _parse_int(row.get("capacity_units", "")) or 0,
            "max_tasks": _parse_int(row.get("max_tasks", "")) or 0,
            "report_duty": _parse_float(row.get("report_duty", "")) or 1.0,
            "backfill_capacity": _parse_int(row.get("backfill_capacity", "")) or 0,
            "activity_factor": _parse_float(row.get("activity_factor", "")) or 1.0,
        }
    return terminals


def _validate_config_row(row: dict[str, str], terminals: dict[str, dict[str, Any]],
                        errors: list[LoadError]) -> dict[str, Any] | None:
    source = "sampling_config.csv"
    tid = (row.get("terminal_id") or "").strip()
    level = (row.get("level") or "").strip()
    task_id = (row.get("task_id") or "").strip()
    errors_before = len(errors)

    def err(field_name: str, code: str, msg: str) -> None:
        errors.append(LoadError(source, tid, level, field_name, code, msg, dict(row)))

    for field_name in ("task_id", "terminal_id", "level", "window_seq", "window_start",
                       "window_end", "sample_rate", "load_units"):
        if (row.get(field_name) or "").strip() == "":
            err(field_name, "missing_field", f"采样配置缺少字段 {field_name}")
    if not tid:
        return None
    if tid not in terminals:
        err("terminal_id", "terminal_unknown", f"采样配置引用了能力清单中不存在的终端 {tid}")
        return None
    term = terminals[tid]
    if level and level not in term["supported_levels"]:
        err("level", "level_not_capable",
            f"终端 {tid} 能力层级 {term['supported_levels']} 不覆盖 {level}")
    rate = _parse_float(row.get("sample_rate", ""))
    if (row.get("sample_rate") or "").strip() != "":
        if rate is None:
            err("sample_rate", "bad_number", f"采样率无法解析: {row.get('sample_rate')!r}")
        elif not (0.0 < rate <= 1.0):
            err("sample_rate", "rate_out_of_range", f"采样率 {rate} 不在 (0,1] 区间")
    seq = _parse_int(row.get("window_seq", ""))
    if (row.get("window_seq") or "").strip() != "" and seq is None:
        err("window_seq", "bad_number", f"窗口序号无法解析: {row.get('window_seq')!r}")
    start_min = end_min = None
    start_ts = (row.get("window_start") or "").strip()
    end_ts = (row.get("window_end") or "").strip()
    if start_ts:
        try:
            start_min = C.ts_to_min(start_ts)
        except ValueError:
            err("window_start", "bad_timestamp", f"窗口起始时间无法解析: {start_ts!r}")
    if end_ts:
        try:
            end_min = C.ts_to_min(end_ts)
        except ValueError:
            err("window_end", "bad_timestamp", f"窗口结束时间无法解析: {end_ts!r}")
    if start_min is not None and end_min is not None and start_min >= end_min:
        err("window_start", "window_inverted",
            f"覆盖窗口起止倒置: {start_ts} -> {end_ts}（{start_min}>={end_min} 分钟）")
    load = _parse_int(row.get("load_units", ""))
    if (row.get("load_units") or "").strip() != "" and (load is None or load <= 0):
        err("load_units", "bad_number", f"承载权重必须为正整数: {row.get('load_units')!r}")

    if len(errors) > errors_before:
        # 该行存在任意校验错误 -> 不进入规范化配置
        return None
    return {
        "task_id": task_id or f"{tid}:{level}",
        "terminal_id": tid,
        "level": level,
        "window_seq": seq if seq is not None else 0,
        "window_start_ts": start_ts,
        "window_end_ts": end_ts,
        "window_start_min": start_min,
        "window_end_min": end_min,
        "sample_rate": rate if rate is not None else None,
        "load_units": load if load is not None else C.LEVEL_LOAD.get(level, 1),
    }


def _validate_event_row(row: dict[str, str], terminals: dict[str, dict[str, Any]],
                        errors: list[LoadError]) -> dict[str, Any] | None:
    source = "events.csv"
    tid = (row.get("terminal_id") or "").strip()
    level = (row.get("level") or "").strip()
    errors_before = len(errors)

    def err(field_name: str, code: str, msg: str) -> None:
        errors.append(LoadError(source, tid, level, field_name, code, msg, dict(row)))

    for field_name in ("event_id", "terminal_id", "level", "event_time", "arrival_time"):
        if (row.get(field_name) or "").strip() == "":
            err(field_name, "missing_field", f"事件日志缺少字段 {field_name}")
    if not tid:
        return None
    if tid not in terminals:
        err("terminal_id", "terminal_unknown", f"事件引用了能力清单中不存在的终端 {tid}")
        return None
    term = terminals[tid]
    if level and level not in term["supported_levels"]:
        err("level", "level_not_capable", f"终端 {tid} 能力不覆盖事件层级 {level}")
    event_min = arrival_min = None
    event_ts = (row.get("event_time") or "").strip()
    arrival_ts = (row.get("arrival_time") or "").strip()
    if event_ts:
        try:
            event_min = C.ts_to_min(event_ts)
        except ValueError:
            err("event_time", "bad_timestamp", f"事件时间无法解析: {event_ts!r}")
    if arrival_ts:
        try:
            arrival_min = C.ts_to_min(arrival_ts)
        except ValueError:
            err("arrival_time", "bad_timestamp", f"到达时间无法解析: {arrival_ts!r}")
    if len(errors) > errors_before:
        return None
    return {"event_id": (row.get("event_id") or "").strip(), "terminal_id": tid,
            "level": level, "event_ts": event_ts, "arrival_ts": arrival_ts,
            "event_min": event_min, "arrival_min": arrival_min}


def load_topology(data_dir: Path, terminals: dict[str, dict[str, Any]],
                  errors: list[LoadError]) -> tuple[list[dict[str, str]], dict[str, list[str]]]:
    edges: list[dict[str, str]] = []
    neighbors: dict[str, list[str]] = {tid: [] for tid in terminals}
    for row in _read_csv(data_dir / "topology.csv"):
        a = (row.get("terminal_a") or "").strip()
        b = (row.get("terminal_b") or "").strip()
        eid = (row.get("edge_id") or "").strip()
        if not a or not b:
            errors.append(LoadError("topology.csv", a, "", "terminal_a", "missing_field",
                                    "拓扑边缺少端点", row))
            continue
        if a not in terminals or b not in terminals:
            errors.append(LoadError("topology.csv", a if a in terminals else b, "",
                                    "terminal_a", "terminal_unknown",
                                    f"拓扑边引用未知终端 {a}-{b}", row))
            continue
        edges.append({"edge_id": eid, "terminal_a": a, "terminal_b": b,
                      "edge_type": (row.get("edge_type") or "mesh").strip()})
        neighbors[a].append(b)
        neighbors[b].append(a)
    for tid in neighbors:
        neighbors[tid] = sorted(set(neighbors[tid]))
    return edges, neighbors


def load_link_samples(data_dir: Path, errors: list[LoadError]) -> list[dict[str, Any]]:
    samples: list[dict[str, Any]] = []
    for row in _read_csv(data_dir / "link_samples.csv"):
        tid = (row.get("terminal_id") or "").strip()
        state = (row.get("link_state") or "").strip()
        ts = (row.get("sample_ts") or "").strip()
        try:
            t_min = C.ts_to_min(ts)
        except ValueError:
            errors.append(LoadError("link_samples.csv", tid, "", "sample_ts", "bad_timestamp",
                                    f"链路采样时间无法解析: {ts!r}", row))
            continue
        if state not in C.LINK_STATES:
            errors.append(LoadError("link_samples.csv", tid, "", "link_state",
                                    "bad_state", f"未知链路状态 {state!r}", row))
            continue
        samples.append({"terminal_id": tid, "sample_ts": ts, "t_min": t_min,
                        "link_state": state, "rtt_ms": row.get("rtt_ms", ""),
                        "signal_dbm": row.get("signal_dbm", "")})
    samples.sort(key=lambda s: (s["terminal_id"], s["t_min"]))
    return samples


def load_dataset(data_dir: str | Path | None = None,
                 sampling_file: str = "sampling_config.csv") -> Dataset:
    """装载并校验全部输入。``sampling_file`` 可指向配置变更版本以演示摘要失效。"""
    data_dir = Path(data_dir) if data_dir else C.DATA_DIR
    errors: list[LoadError] = []

    seed_config = {}
    cfg_json = data_dir / "seed_config.json"
    if cfg_json.exists():
        import json
        seed_config = json.loads(cfg_json.read_text(encoding="utf-8"))

    terminals = load_terminals(data_dir, errors)

    config_windows: list[dict[str, Any]] = []
    config_path = data_dir / sampling_file
    for row in _read_csv(config_path):
        rec = _validate_config_row(row, terminals, errors)
        if rec is not None:
            config_windows.append(rec)

    events: list[dict[str, Any]] = []
    for row in _read_csv(data_dir / "events.csv"):
        rec = _validate_event_row(row, terminals, errors)
        if rec is not None:
            events.append(rec)
    events.sort(key=lambda e: (e["event_min"] if e["event_min"] is not None else -1,
                               e["terminal_id"], e["level"], e["event_id"]))

    link_samples = load_link_samples(data_dir, errors)
    topology_edges, neighbors = load_topology(data_dir, terminals, errors)

    digest_files = [data_dir / "terminals.csv", config_path, data_dir / "topology.csv"]
    digest = compute_digest(digest_files)

    return Dataset(data_dir=data_dir, terminals=terminals, config_windows=config_windows,
                   events=events, link_samples=link_samples, topology_edges=topology_edges,
                   neighbors=neighbors, load_errors=errors, config_digest=digest,
                   config_files=["terminals.csv", sampling_file, "topology.csv"],
                   seed_config=seed_config)


def config_rate_index(ds: Dataset) -> dict[str, dict[int, float]]:
    """task_id -> {window_seq: 配置采样率}，供账目读取时校验存储采样率。"""
    index: dict[str, dict[int, float]] = {}
    for w in ds.config_windows:
        index.setdefault(w["task_id"], {})[w["window_seq"]] = w["sample_rate"]
    return index
