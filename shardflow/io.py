from __future__ import annotations

import csv
import gzip
import hashlib
import json
import math
import os
import re
from array import array
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .model import Capacity, ShardData, Stage
from .timeutil import infer_time_scale, parse_time_scalar


def _norm_key(key: Any) -> str:
    text = str(key).strip().lower()
    text = text.replace(" ", "").replace("_", "").replace("-", "")
    text = text.replace("（", "(").replace("）", ")").replace("：", "")
    return text


ALIASES: dict[str, str] = {}


def _register(canonical: str, *aliases: str) -> None:
    for alias in (canonical, *aliases):
        ALIASES[_norm_key(alias)] = canonical


_register("core_id", "core", "coreid", "coreno", "corename", "drillcoreid", "boreholeid", "borehole", "holeid", "sampleid", "岩芯编号", "岩芯号", "钻孔编号")
_register("shard_no", "shard", "shardno", "shardid", "fragmentno", "fragmentid", "chunkno", "chunkid", "partno", "partid", "part", "seq", "index", "分片号", "分片编号", "分片序号")
_register("shard_bytes", "bytes", "sizebytes", "bytesize", "shardbytes", "size", "length", "contentlength", "bytecount", "分片字节数", "字节数", "分片大小")
_register("upload_time", "time", "time_s", "time_seconds", "upload_time_s", "upload_time_seconds", "uploadts", "eventtime", "startts", "starttime", "initiatedat", "logicaltime", "logicalts", "arrivetime", "ts", "timestamp", "上传发起逻辑时刻", "发起时刻", "上传时刻", "到达时刻")
_register("terminal", "terminalid", "location", "terminallocation", "camp", "campid", "site", "siteid", "终端位置", "终端", "营地", "位置")
_register("retransmit", "retransmitted", "isretransmit", "retry", "retryflag", "duplicate", "重传标记", "重传", "是否重传")


def canonical_field(name: Any) -> str | None:
    return ALIASES.get(_norm_key(name))


def _as_bool(value: Any) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, numbers.Number):
        return int(value != 0)
    text = str(value).strip().lower()
    return int(text in {"1", "true", "yes", "y", "是", "重传", "retransmit", "duplicate", "dup"})


def _as_int(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    if isinstance(value, (int, np.integer)):
        return int(value)
    text = str(value).strip().replace(",", "")
    try:
        return int(float(text))
    except ValueError:
        match = re.search(r"[-+]?\d+(?:\.\d+)?", text)
        if not match:
            return default
        return int(float(match.group(0)))


def _as_float(value: Any, default: float = 0.0) -> float:
    if value is None or value == "":
        return default
    if isinstance(value, (int, float, np.floating, np.integer)):
        return float(value)
    text = str(value).strip().replace(",", "")
    multiplier = 1.0
    lower = text.lower()
    if lower.endswith("mib"):
        multiplier = 1024.0 * 1024.0
        text = text[:-3]
    elif lower.endswith("mb"):
        multiplier = 1_000_000.0
        text = text[:-2]
    elif lower.endswith("gib"):
        multiplier = 1024.0**3
        text = text[:-3]
    elif lower.endswith("gb"):
        multiplier = 1_000_000_000.0
        text = text[:-2]
    try:
        return float(text) * multiplier
    except ValueError:
        match = re.search(r"[-+]?\d+(?:\.\d+)?", text)
        if not match:
            return default
        return float(match.group(0)) * multiplier


import numbers  # noqa: E402  (kept after helper definitions for readability)


@dataclass
class DiscoveredInput:
    root: Path
    shard_files: list[Path]
    capacity_file: Path | None
    manifest: dict[str, Any] | None = None


def _find_manifest(root: Path) -> dict[str, Any] | None:
    for name in ("manifest.json", "inputs.json", "dataset.json"):
        path = root / name
        if path.is_file():
            try:
                value = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(value, dict):
                    return value
            except Exception:
                return None
    return None


def _resolve_path(root: Path, value: Any) -> Path | None:
    if not value:
        return None
    path = Path(str(value))
    if not path.is_absolute():
        path = root / path
    return path if path.exists() else None


def discover_inputs(root: Path) -> DiscoveredInput:
    root = root.resolve()
    manifest = _find_manifest(root)
    shard_files: list[Path] = []
    capacity_file: Path | None = None
    if manifest:
        for key in ("shards", "shard_files", "fragments", "uploads", "arrivals", "records", "data"):
            value = manifest.get(key)
            if isinstance(value, list):
                for item in value:
                    path = _resolve_path(root, item)
                    if path:
                        shard_files.append(path)
            else:
                path = _resolve_path(root, value)
                if path:
                    shard_files.append(path)
            if shard_files:
                break
        for key in ("capacity", "capacity_file", "declaration", "entry", "config", "spec"):
            path = _resolve_path(root, manifest.get(key))
            if path:
                capacity_file = path
                break

    files = [
        p
        for p in sorted(root.rglob("*"))
        if p.is_file()
        and not any(part.startswith(".") for part in p.relative_to(root).parts)
        and not any(part in {"output", "out", "__pycache__"} for part in p.relative_to(root).parts)
    ]
    if not shard_files:
        capacity_words = ("capacity", "capacities", "declaration", "spec", "tier", "config", "能力", "声明", "额度")
        data_suffixes = {".csv", ".tsv", ".jsonl", ".ndjson", ".json", ".npz", ".txt"}
        for path in files:
            if path.suffix.lower() not in data_suffixes:
                continue
            low = path.name.lower()
            if any(word in low for word in capacity_words):
                if capacity_file is None:
                    capacity_file = path
                continue
            if path.name.lower() in {"manifest.json", "inputs.json", "dataset.json"}:
                continue
            if path.name.lower().endswith(".json"):
                try:
                    value = json.loads(path.read_text(encoding="utf-8"))
                except Exception:
                    value = None
                if isinstance(value, dict) and any(
                    k in value for k in ("capacity", "declaration", "service_time", "concurrency_levels", "queue_capacity")
                ) and not any(k in value for k in ("shards", "records", "fragments", "uploads")):
                    if capacity_file is None:
                        capacity_file = path
                    continue
            shard_files.append(path)
    if not shard_files:
        raise FileNotFoundError(f"no shard list found under {root}")
    if capacity_file is None:
        # A combined JSON/JSONL input may carry both shard rows and the
        # capacity declaration.  Use the same file as the declaration source.
        for path in shard_files:
            if path.suffix.lower() != ".json":
                continue
            try:
                value = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if isinstance(value, dict) and any(
                key in value
                for key in (
                    "capacity",
                    "declaration",
                    "service_time",
                    "concurrency_levels",
                    "queue_capacity",
                    "admission",
                )
            ):
                capacity_file = path
                break
    if capacity_file is None:
        for path in files:
            if path.suffix.lower() in {".json", ".txt"} and path not in shard_files:
                try:
                    text = path.read_text(encoding="utf-8")[:20000].lower()
                except Exception:
                    continue
                if any(k in text for k in ("concurrency", "并发", "queue_capacity", "排队容量", "service_time", "处理时长")):
                    capacity_file = path
                    break
    return DiscoveredInput(root=root, shard_files=shard_files, capacity_file=capacity_file, manifest=manifest)


def _read_text(path: Path) -> str:
    if path.suffix.lower() == ".gz":
        with gzip.open(path, "rt", encoding="utf-8-sig", newline="") as handle:
            return handle.read()
    return path.read_text(encoding="utf-8-sig")


@contextmanager
def _open_text(path: Path):
    if path.suffix.lower() == ".gz":
        with gzip.open(path, "rt", encoding="utf-8-sig", newline="") as handle:
            yield handle
    else:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            yield handle


def _extract_rows(value: Any) -> list[Any] | None:
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        for key in (
            "shards",
            "fragments",
            "uploads",
            "arrivals",
            "records",
            "items",
            "entries",
            "events",
            "rows",
            "data",
        ):
            item = value.get(key)
            if isinstance(item, list):
                return item
            if isinstance(item, dict) and isinstance(item.get("records"), list):
                return item["records"]
    return None


def _rows_from_json(path: Path) -> list[Any]:
    text = _read_text(path)
    stripped = text.lstrip()
    if not stripped:
        return []
    if stripped[0] in "[{":
        try:
            value = json.loads(text)
            rows = _extract_rows(value)
            if rows is not None:
                return rows
            if isinstance(value, dict):
                return [value]
        except json.JSONDecodeError:
            pass
    rows: list[Any] = []
    for line in text.splitlines():
        line = line.strip().rstrip(",")
        if not line or line in {"[", "]"}:
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, list):
            rows.extend(value)
        elif isinstance(value, dict):
            rows.append(value)
    return rows


def _iter_json_values(path: Path):
    """Stream JSONL or a top-level JSON array without materialising all rows."""

    with _open_text(path) as handle:
        first = ""
        for line in handle:
            if line.strip():
                first = line.lstrip()
                break
        if first.startswith("["):
            # Re-open and stream raw JSON values from the array.
            text = _read_text(path)
            decoder = json.JSONDecoder()
            idx = 0
            n = len(text)
            while idx < n and text[idx].isspace():
                idx += 1
            if idx < n and text[idx] == "[":
                idx += 1
            while idx < n:
                while idx < n and (text[idx].isspace() or text[idx] == ","):
                    idx += 1
                if idx >= n or text[idx] == "]":
                    break
                value, end = decoder.raw_decode(text, idx)
                idx = end
                yield value
            return
        # JSONL / NDJSON, including a single pretty-printed object is treated
        # as one row if the whole text parses.
        if first.startswith("{"):
            # Try one object per line first; fall back to a single object.
            handle.seek(0)
            yielded = False
            for line in handle:
                text = line.strip().rstrip(",")
                if not text:
                    continue
                try:
                    value = json.loads(text)
                except json.JSONDecodeError:
                    continue
                if isinstance(value, list):
                    for item in value:
                        yielded = True
                        yield item
                elif isinstance(value, dict):
                    rows = _extract_rows(value)
                    if rows is not None:
                        yielded = True
                        yield from rows
                    else:
                        yielded = True
                        yield value
            if not yielded:
                value = json.loads(_read_text(path))
                rows = _extract_rows(value)
                if rows is not None:
                    yield from rows
                elif isinstance(value, dict):
                    yield value


def _iter_delimited(path: Path):
    with _open_text(path) as handle:
        nonempty = []
        for line in handle:
            if line.strip() and not line.lstrip().startswith("#"):
                nonempty.append(line)
                if len(nonempty) >= 2:
                    break
        if not nonempty:
            return
        delimiter = _detect_delimiter(nonempty[0])
        if delimiter == "," and nonempty[0].count(",") == 0:
            delimiter = None
        handle.seek(0)
        header_map: dict[int, str] = {}
        first_data = True
        positional = ["core_id", "shard_no", "shard_bytes", "upload_time", "terminal", "retransmit"]
        reader_iter = csv.reader(handle, delimiter=delimiter) if delimiter else None
        if reader_iter is not None:
            for raw in reader_iter:
                if not raw or all(not str(c).strip() for c in raw):
                    continue
                if first_data:
                    for idx, cell in enumerate(raw):
                        field = canonical_field(cell)
                        if field:
                            header_map[idx] = field
                    first_data = False
                    if len(set(header_map.values())) >= 3:
                        continue
                    header_map = {}
                if header_map:
                    row = {header_map[i]: raw[i] for i in header_map if i < len(raw)}
                else:
                    row = {positional[i]: raw[i] for i in range(min(len(raw), len(positional)))}
                if row:
                    yield row
        else:
            for line in handle:
                stripped = line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                raw = re.split(r"\s+", stripped)
                if first_data:
                    for idx, cell in enumerate(raw):
                        field = canonical_field(cell)
                        if field:
                            header_map[idx] = field
                    first_data = False
                    if len(set(header_map.values())) >= 3:
                        continue
                    header_map = {}
                if header_map:
                    row = {header_map[i]: raw[i] for i in header_map if i < len(raw)}
                else:
                    row = {positional[i]: raw[i] for i in range(min(len(raw), len(positional)))}
                if row:
                    yield row


def _detect_delimiter(first_line: str) -> str:
    best = ","
    best_count = first_line.count(",")
    for candidate in ("\t", ";", "|"):
        count = first_line.count(candidate)
        if count > best_count:
            best, best_count = candidate, count
    return best


def _rows_from_delimited(path: Path) -> list[dict[str, Any]]:
    text = _read_text(path)
    lines = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    if not lines:
        return []
    delimiter = _detect_delimiter(lines[0])
    if delimiter == "," and lines[0].count(",") == 0:
        delimiter = None
    parsed: list[list[str]] = []
    if delimiter:
        parsed = list(csv.reader(lines, delimiter=delimiter))
    else:
        parsed = [re.split(r"\s+", line.strip()) for line in lines]
    if not parsed:
        return []
    header_map: dict[int, str] = {}
    for idx, cell in enumerate(parsed[0]):
        field = canonical_field(cell)
        if field:
            header_map[idx] = field
    if len(set(header_map.values())) >= 3:
        rows: list[dict[str, Any]] = []
        for raw in parsed[1:]:
            if not raw:
                continue
            row = {header_map[i]: raw[i] for i in header_map if i < len(raw)}
            if row:
                rows.append(row)
        return rows
    positional = ["core_id", "shard_no", "shard_bytes", "upload_time", "terminal", "retransmit"]
    rows = []
    for raw in parsed:
        if not raw:
            continue
        row = {positional[i]: raw[i] for i in range(min(len(raw), len(positional)))}
        if row:
            rows.append(row)
    return rows


def _rows_from_npz(path: Path) -> list[dict[str, Any]]:
    with np.load(path, allow_pickle=False) as archive:
        mapping: dict[str, str] = {}
        for key in archive.files:
            field = canonical_field(key)
            if field:
                mapping[field] = key
        if len(mapping) < 3:
            return []
        n = len(archive[mapping["core_id"]])
        rows: list[dict[str, Any]] = []
        arrays = {field: archive[key] for field, key in mapping.items()}
        for i in range(n):
            rows.append({field: arr[i] for field, arr in arrays.items()})
        return rows


def _normalise_row(row: Any) -> dict[str, Any] | None:
    if isinstance(row, dict):
        out: dict[str, Any] = {}
        for key, value in row.items():
            field = canonical_field(key)
            if field:
                out[field] = value
        if "core_id" not in out and "core" in row:
            out["core_id"] = row["core"]
        return out if "core_id" in out else None
    if isinstance(row, (list, tuple)) and len(row) >= 4:
        return {
            "core_id": row[0],
            "shard_no": row[1],
            "shard_bytes": row[2],
            "upload_time": row[3],
            "terminal": row[4] if len(row) > 4 else "",
            "retransmit": row[5] if len(row) > 5 else 0,
        }
    return None


def iter_shard_rows(paths: Iterable[Path]):
    for path in paths:
        suffix = path.suffix.lower()
        if suffix in {".jsonl", ".ndjson"}:
            yield from _iter_json_values(path)
        elif suffix == ".json":
            yield from _iter_json_values(path)
        elif suffix == ".npz":
            for row in _rows_from_npz(path):
                yield row
        else:
            yield from _iter_delimited(path)


def read_shard_rows(paths: Iterable[Path]) -> list[dict[str, Any]]:
    return list(iter_shard_rows(paths))


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            block = handle.read(1024 * 1024)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def fingerprint_files(paths: Iterable[Path], root: Path) -> str:
    parts = []
    for path in sorted(paths):
        try:
            rel = str(path.resolve().relative_to(root.resolve()))
        except Exception:
            rel = str(path)
        parts.append(f"{rel}:{_file_hash(path)}")
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


def _dedup_rows(rows: Iterable[dict[str, Any]]) -> tuple[list[str], list[str], np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, int, int]:
    core_to_code: dict[str, int] = {}
    terminal_to_code: dict[str, int] = {}
    core_codes = array("i")
    terminal_codes = array("i")
    shard_nos = array("q")
    sizes = array("q")
    times = array("d")
    retrans = array("b")
    any_iso = False
    numeric_min = math.inf
    numeric_max = -math.inf
    report_bytes = 0
    report_count = 0

    for row in rows:
        norm = _normalise_row(row)
        if not norm:
            continue
        core = str(norm.get("core_id", "")).strip()
        if not core:
            continue
        try:
            shard_no = _as_int(norm.get("shard_no"), -1)
            size = _as_int(norm.get("shard_bytes"), -1)
            time_value, was_iso = parse_time_scalar(norm.get("upload_time"))
        except Exception:
            continue
        if shard_no < 0 or size < 0 or time_value < 0:
            continue
        terminal = str(norm.get("terminal", "") or "").strip()
        core_code = core_to_code.setdefault(core, len(core_to_code))
        terminal_code = terminal_to_code.setdefault(terminal, len(terminal_to_code))
        core_codes.append(core_code)
        terminal_codes.append(terminal_code)
        shard_nos.append(shard_no)
        sizes.append(size)
        times.append(time_value)
        any_iso = any_iso or was_iso
        if not was_iso:
            numeric_min = min(numeric_min, time_value)
            numeric_max = max(numeric_max, time_value)
        retrans.append(_as_bool(norm.get("retransmit", 0)))
        report_bytes += size
        report_count += 1

    if not times:
        raise ValueError("shard list contains no valid rows")

    if any_iso:
        divisor, _unit = 1.0, "epoch_seconds"
    else:
        divisor, _unit = infer_time_scale([numeric_min, numeric_max], [False, False])
    if divisor != 1.0:
        times = array("d", (value / divisor for value in times))

    core_arr = np.frombuffer(core_codes, dtype=np.int32).copy()
    shard_arr = np.frombuffer(shard_nos, dtype=np.int64).copy()
    size_arr = np.frombuffer(sizes, dtype=np.int64).copy()
    time_arr = np.frombuffer(times, dtype=np.float64).copy()
    retrans_arr = np.frombuffer(retrans, dtype=np.int8).copy()
    terminal_arr = np.frombuffer(terminal_codes, dtype=np.int32).copy()
    row_idx = np.arange(time_arr.size, dtype=np.int64)

    order = np.lexsort((row_idx, time_arr, shard_arr, core_arr))
    core_s = core_arr[order]
    shard_s = shard_arr[order]
    time_s = time_arr[order]
    size_s = size_arr[order]
    retrans_s = retrans_arr[order]
    terminal_s = terminal_arr[order]

    n = core_s.size
    new_group = np.empty(n, dtype=bool)
    new_group[0] = True
    new_group[1:] = (core_s[1:] != core_s[:-1]) | (shard_s[1:] != shard_s[:-1])
    starts = np.flatnonzero(new_group)
    ends = np.r_[starts[1:], n]
    last = ends - 1
    counts = (ends - starts).astype(np.int32)

    # Keep the last initiated report for every (core, shard).
    core_d = core_s[last]
    shard_d = shard_s[last]
    time_d = time_s[last]
    size_d = size_s[last]
    retrans_d = retrans_s[last]
    terminal_d = terminal_s[last]
    dup_d = counts - 1
    first_d = np.minimum.reduceat(time_s, starts)
    retrans_count_d = np.add.reduceat(retrans_s.astype(np.int32), starts).astype(np.int32)

    order2 = np.lexsort((shard_d, core_d, time_d))
    core_d = core_d[order2]
    shard_d = shard_d[order2]
    time_d = time_d[order2]
    size_d = size_d[order2]
    retrans_d = retrans_d[order2]
    terminal_d = terminal_d[order2]
    dup_d = dup_d[order2]
    first_d = first_d[order2]
    retrans_count_d = retrans_count_d[order2]

    core_ids = [None] * len(core_to_code)
    for name, code in core_to_code.items():
        core_ids[code] = name
    terminal_ids = [None] * len(terminal_to_code)
    for name, code in terminal_to_code.items():
        terminal_ids[code] = name

    # Canonicalise identifier codes by lexicographic identifier so output
    # grouping and summaries do not depend on the input row order.
    core_order = sorted(range(len(core_ids)), key=lambda i: core_ids[i])
    core_remap = np.empty(len(core_ids), dtype=np.int32)
    core_remap[np.asarray(core_order, dtype=np.int64)] = np.arange(len(core_ids), dtype=np.int32)
    core_d = core_remap[core_d]
    core_ids = [core_ids[i] for i in core_order]
    terminal_order = sorted(range(len(terminal_ids)), key=lambda i: terminal_ids[i])
    terminal_remap = np.empty(len(terminal_ids), dtype=np.int32)
    terminal_remap[np.asarray(terminal_order, dtype=np.int64)] = np.arange(
        len(terminal_ids), dtype=np.int32
    )
    terminal_d = terminal_remap[terminal_d]
    terminal_ids = [terminal_ids[i] for i in terminal_order]
    return (
        core_ids,
        terminal_ids,
        core_d,
        shard_d,
        size_d,
        time_d,
        terminal_d,
        retrans_d,
        dup_d,
        retrans_count_d,
        first_d,
        report_count,
        report_bytes,
    )


def load_shards(paths: list[Path], root: Path) -> ShardData:
    (
        core_ids,
        terminal_ids,
        core_d,
        shard_d,
        size_d,
        time_d,
        terminal_d,
        retrans_d,
        dup_d,
        retrans_count_d,
        first_d,
        report_count,
        report_bytes,
    ) = _dedup_rows(iter_shard_rows(paths))
    fingerprint = fingerprint_files(paths, root)
    origin_s = float(time_d.min()) if time_d.size else 0.0
    times_rel = time_d - origin_s
    return ShardData(
        core_ids=core_ids,
        core_code=core_d,
        shard_no=shard_d,
        shard_bytes=size_d,
        arrival_s=times_rel,
        terminal_ids=terminal_ids,
        terminal_code=terminal_d,
        retransmit=retrans_d,
        duplicate_reports=dup_d,
        retransmit_reports=retrans_count_d,
        first_upload_s=first_d - origin_s,
        last_upload_s=time_d - origin_s,
        report_count=report_count,
        report_bytes=report_bytes,
        fingerprint=fingerprint,
        source_files=[str(p) for p in paths],
        origin_s=origin_s,
    )


def _maybe_parse_numbers(value: Any) -> Any:
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("[") and text.endswith("]"):
            try:
                return json.loads(text)
            except Exception:
                pass
    return value


def _parse_capacity_text(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8-sig")
    try:
        value = json.loads(text)
        if isinstance(value, dict):
            return value
    except Exception:
        pass
    result: dict[str, Any] = {}
    size_points: list[list[float]] = []
    conc_points: list[list[float]] = []
    levels: list[int] = []
    stages: list[dict[str, Any]] = []
    lines = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    if lines:
        delimiter = _detect_delimiter(lines[0])
        if delimiter == "," and lines[0].count(",") == 0:
            delimiter = None
        if delimiter:
            parsed = list(csv.reader(lines, delimiter=delimiter))
            if parsed:
                header = [_norm_key(cell) for cell in parsed[0]]
                byte_idx = next((i for i, h in enumerate(header) if "byte" in h or "字节" in h), None)
                sec_idx = next((i for i, h in enumerate(header) if "second" in h or "duration" in h or "时长" in h or "处理" in h), None)
                if byte_idx is not None and sec_idx is not None:
                    for row in parsed[1:]:
                        if max(byte_idx, sec_idx) < len(row):
                            size_points.append([_as_float(row[byte_idx]), _as_float(row[sec_idx])])
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        pairs = re.findall(r"([\w\u4e00-\u9fff ()/.-]+?)\s*[:=]\s*([^,;]+)", line)
        if not pairs:
            continue
        for key, val in pairs:
            k = _norm_key(key)
            v = _maybe_parse_numbers(val.strip())
            if any(word in k for word in ("deadlineoffset", "限期秒", "夜间限期", "deadlineafter")):
                result["deadline_offset_s"] = _as_float(v)
            elif any(word in k for word in ("queuecapacity", "排队容量", "队列容量")):
                result["queue_capacity"] = _as_int(v)
            elif any(word in k for word in ("maxconcurrency", "最大并发", "并发上限")):
                result["max_concurrency"] = _as_int(v)
            elif any(word in k for word in ("concurrencylevels", "并发档", "并发额度集合")):
                if isinstance(v, list):
                    levels = [_as_int(x) for x in v]
                else:
                    levels = [_as_int(x) for x in re.findall(r"\d+", str(v))]
            elif any(word in k for word in ("admissionrate", "准入速率", "限流速率")):
                result.setdefault("admission", {})["max_rate_per_s"] = _as_float(v)
            elif any(word in k for word in ("admissionburst", "准入突发", "限流突发")):
                result.setdefault("admission", {})["max_burst"] = _as_int(v)
            elif any(word in k for word in ("stage", "阶段")):
                stages.append({"name": str(key), "capacity": _as_float(v)})
        # Compact curve rows: bytes=..., seconds=... or bytes=..., duration=...
        if re.search(r"bytes?\s*[:=]", line, re.I) and re.search(r"(seconds?|duration|时长)\s*[:=]", line, re.I):
            b = re.search(r"(?:bytes?|size|字节数)\s*[:=]\s*([\d.]+)", line, re.I)
            s = re.search(r"(?:seconds?|duration|时长|处理时长)\s*[:=]\s*([\d.]+)", line, re.I)
            if b and s:
                size_points.append([_as_float(b.group(1)), _as_float(s.group(1))])
        if re.search(r"(concurrency|并发)\s*[:=]", line, re.I) and re.search(r"(multiplier|slowdown|倍率|系数)\s*[:=]", line, re.I):
            c = re.search(r"(?:concurrency|并发)\s*[:=]\s*([\d.]+)", line, re.I)
            m = re.search(r"(?:multiplier|slowdown|倍率|系数)\s*[:=]\s*([\d.]+)", line, re.I)
            if c and m:
                conc_points.append([_as_float(c.group(1)), _as_float(m.group(1))])
    if size_points:
        result.setdefault("service_time", {})["size_curve"] = size_points
    if conc_points:
        result.setdefault("service_time", {})["concurrency_curve"] = conc_points
    if levels:
        result["concurrency_levels"] = levels
    if stages:
        result["stages"] = stages
    return result


def _find_key_deep(value: Any, names: Iterable[str]) -> Any:
    name_list = list(names)
    if isinstance(value, dict):
        for name in name_list:
            target = _norm_key(name)
            for key, item in value.items():
                if _norm_key(key) == target:
                    return item
        for item in value.values():
            found = _find_key_deep(item, names)
            if found is not None:
                return found
    elif isinstance(value, list):
        for item in value:
            found = _find_key_deep(item, names)
            if found is not None:
                return found
    return None


def _curve_pairs(value: Any) -> tuple[np.ndarray, np.ndarray]:
    if value is None:
        return np.array([]), np.array([])
    points: list[tuple[float, float]] = []
    if isinstance(value, dict):
        for key, item in value.items():
            try:
                points.append((_as_float(key), _as_float(item)))
            except Exception:
                continue
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                x = _find_key_deep(item, ["bytes", "size", "shard_bytes", "byte_size", "concurrency", "c", "额度", "字节数", "分片字节数"])
                y = _find_key_deep(item, ["seconds", "duration", "duration_s", "time", "multiplier", "factor", "时长", "处理时长", "倍率"])
                if x is not None and y is not None:
                    points.append((_as_float(x), _as_float(y)))
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                points.append((_as_float(item[0]), _as_float(item[1])))
    if not points:
        return np.array([]), np.array([])
    points.sort()
    x = np.asarray([p[0] for p in points], dtype=np.float64)
    y = np.asarray([p[1] for p in points], dtype=np.float64)
    keep = x > 0
    return x[keep], y[keep]


def load_capacity(path: Path | None, data: ShardData) -> Capacity:
    raw: dict[str, Any] = {}
    if path is not None:
        if path.suffix.lower() == ".json":
            try:
                value = json.loads(path.read_text(encoding="utf-8"))
                raw = value if isinstance(value, dict) else {"value": value}
            except Exception:
                raw = _parse_capacity_text(path)
        else:
            raw = _parse_capacity_text(path)

    deadline_offset = _find_key_deep(raw, ["deadline_offset_s", "deadline_s", "deadline_after_start_s", "deadline_seconds", "deadline_at_s", "delivery_deadline_s", "night_deadline_s", "限期秒数", "夜间限期"])
    window = _find_key_deep(raw, ["night_window", "window", "夜间窗口"])
    deadline_iso = _find_key_deep(raw, ["deadline", "deadline_at", "delivery_deadline", "交付期限", "限期"])
    start_iso = None
    if isinstance(window, dict):
        start_iso = _find_key_deep(window, ["start", "start_at", "open", "开始"])
        if deadline_offset is None:
            deadline_offset = _find_key_deep(window, ["deadline_offset_s", "duration_s", "hours", "窗口时长"])
            if deadline_offset is not None and _norm_key("hours") in {_norm_key(k) for k in window}:
                deadline_offset = _as_float(deadline_offset) * 3600.0
    if deadline_offset is None:
        hours = _find_key_deep(raw, ["window_hours", "night_hours", "hours", "窗口小时数"])
        if hours is not None:
            deadline_offset = _as_float(hours) * 3600.0
    if deadline_offset is None and deadline_iso is not None:
        try:
            deadline_ts, _ = parse_time_scalar(deadline_iso)
            if start_iso is not None:
                start_ts, _ = parse_time_scalar(start_iso)
                deadline_offset = deadline_ts - start_ts
            else:
                deadline_offset = deadline_ts - (data.origin_s + data.arrival_s.min())
        except Exception:
            deadline_offset = None
    if deadline_offset is None:
        deadline_offset = max(data.upload_span_s + 3600.0, 3600.0)
    deadline_offset = max(0.0, float(deadline_offset))

    queue_capacity = _find_key_deep(raw, ["queue_capacity", "queue", "max_queue", "queue_limit", "backlog_capacity", "backlog_limit", "排队容量", "队列容量"])
    if isinstance(queue_capacity, dict):
        queue_capacity = _find_key_deep(queue_capacity, ["capacity", "limit", "size", "容量"])
    queue_capacity = max(1, _as_int(queue_capacity, 200_000))

    admission = _find_key_deep(raw, ["admission", "rate_limit", "admission_qps", "token_bucket", "准入", "限流"])
    max_rate = 1_000_000.0
    max_burst = 1_000_000
    if isinstance(admission, dict):
        max_rate = _as_float(_find_key_deep(admission, ["max_rate_per_s", "rate_per_s", "rate", "qps", "速率"]), max_rate)
        max_burst = max(1, _as_int(_find_key_deep(admission, ["max_burst", "burst", "突发"]), max_burst))
    elif admission is not None and not isinstance(admission, (list, tuple)):
        max_rate = _as_float(admission, max_rate)
    max_rate = max(max_rate, 1.0)
    max_burst = max(max_burst, 1)

    levels_value = _find_key_deep(raw, ["concurrency_levels", "concurrency", "parallelism", "workers", "并发额度", "并发档位"])
    if isinstance(levels_value, dict):
        nested = levels_value.get("levels") or levels_value.get("values")
        if isinstance(nested, list):
            levels = [_as_int(x) for x in nested]
        else:
            levels = [_as_int(k) for k in levels_value.keys()]
    elif isinstance(levels_value, list):
        levels = [_as_int(x) for x in levels_value]
    elif levels_value is None:
        levels = []
    else:
        levels = [_as_int(x) for x in re.findall(r"\d+", str(levels_value))]
    max_concurrency = _as_int(
        _find_key_deep(raw, ["max_concurrency", "concurrency_ceiling", "max_workers", "max_parallelism", "最大并发", "并发上限"]),
        max(levels) if levels else 128,
    )
    max_concurrency = max(max_concurrency, 1)
    levels = sorted({c for c in levels if 1 <= c <= max_concurrency})
    if not levels:
        levels = [c for c in (4, 8, 12, 16, 24, 32, 48, 64, 96, 128, 160, 192, 256) if c <= max_concurrency]
    if max_concurrency not in levels:
        levels.append(max_concurrency)
        levels.sort()

    service = _find_key_deep(raw, ["service_time", "processing_time", "processing_seconds", "throughput_curve", "byte_service", "service_curve", "service", "处理时长", "处理时间"])
    size_curve_value = None
    conc_curve_value = None
    seconds_per_mib = None
    jitter = 0.10
    if isinstance(service, dict):
        size_curve_value = _find_key_deep(service, ["size_curve", "byte_curve", "bytes_curve", "points", "curve", "字节时长曲线"])
        conc_curve_value = _find_key_deep(service, ["concurrency_curve", "concurrency_multiplier", "multiplier", "slowdown", "并发倍率"])
        seconds_per_mib = _find_key_deep(service, ["seconds_per_mib", "sec_per_mib", "per_mib_seconds", "每MiB秒数"])
        jitter = _as_float(_find_key_deep(service, ["jitter", "jitter_fraction", "抖动"]), 0.10)
    elif isinstance(service, list):
        size_curve_value = service
    elif service is not None and not isinstance(service, dict):
        fixed = _as_float(service, 0.0)
        if fixed > 0:
            size_curve_value = [[1.0, fixed], [1024.0 * 1024.0, fixed]]
    if conc_curve_value is None:
        conc_curve_value = _find_key_deep(raw, ["concurrency_curve", "concurrency_multiplier", "slowdown", "并发倍率"])
    if seconds_per_mib is None:
        seconds_per_mib = _find_key_deep(raw, ["seconds_per_mib", "service_seconds_per_mib", "每MiB秒数", "单MiB处理时长"])
    sx, sy = _curve_pairs(size_curve_value)
    if sx.size < 2:
        rate = _as_float(seconds_per_mib, 0.05)
        sx = np.array([1.0, 1024.0 * 1024.0], dtype=np.float64)
        sy = np.array([rate / (1024.0 * 1024.0), rate], dtype=np.float64)
    cx, cy = _curve_pairs(conc_curve_value)
    if cx.size < 2:
        # Gentle contention curve: a 1.5x quota increase costs ~5-6%.
        alpha = 0.15
        base = max(1.0, min(levels))
        cx = np.asarray([1.0, float(max_concurrency)], dtype=np.float64)
        cy = np.asarray(
            [
                1.0,
                1.0 + alpha * math.log2(max(1.0, max_concurrency / base)),
            ],
            dtype=np.float64,
        )
    if cy.size and float(cy[0]) <= 0:
        cy = np.maximum(cy, 1e-6)

    stages: list[Stage] = []
    stages_value = _find_key_deep(raw, ["stages", "stage_resources", "阶段资源"])
    if isinstance(stages_value, list):
        for item in stages_value:
            if not isinstance(item, dict):
                continue
            name = str(_find_key_deep(item, ["name", "stage", "名称"]) or f"stage-{len(stages) + 1}")
            unit = str(_find_key_deep(item, ["unit", "单位"]) or "")
            cap = _as_float(_find_key_deep(item, ["capacity", "limit", "资源量", "容量"]), 0.0)
            stages.append(Stage(name=name, capacity=cap, unit=unit))
    elif isinstance(stages_value, dict):
        for name, item in stages_value.items():
            if isinstance(item, dict):
                cap = _as_float(_find_key_deep(item, ["capacity", "limit", "资源量", "容量"]), 0.0)
                unit = str(_find_key_deep(item, ["unit", "单位"]) or "")
            else:
                cap, unit = _as_float(item), ""
            stages.append(Stage(name=str(name), capacity=cap, unit=unit))

    bucket_s = _as_float(_find_key_deep(raw, ["bucket_s", "bucket_seconds", "时段秒数", "分桶秒数"]), 60.0)
    bucket_s = max(1.0, bucket_s)
    entry_id = str(_find_key_deep(raw, ["entry_id", "gateway_id", "入口标识", "汇聚入口"]) or "central-ingest")
    return Capacity(
        raw=raw,
        deadline_offset_s=deadline_offset,
        queue_capacity=queue_capacity,
        admission_max_rate=max_rate,
        admission_max_burst=max_burst,
        concurrency_levels=levels,
        max_concurrency=max_concurrency,
        size_points_bytes=sx,
        size_points_seconds=sy,
        concurrency_points=cx,
        concurrency_multipliers=cy,
        jitter_fraction=max(0.0, min(0.5, jitter)),
        stages=stages,
        entry_id=entry_id,
        bucket_s=bucket_s,
        source_files=[str(path)] if path is not None else [],
    )


def load_dataset(input_dir: Path) -> tuple[ShardData, Capacity, DiscoveredInput]:
    discovered = discover_inputs(input_dir)
    data = load_shards(discovered.shard_files, discovered.root)
    capacity = load_capacity(discovered.capacity_file, data)
    data.input_scale = f"{data.n}-shards"
    return data, capacity, discovered
