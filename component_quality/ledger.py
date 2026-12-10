from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator

import numpy as np


_ID_KEYS = ("component_id", "component", "id", "构件编号", "构件标识")
_POSITION_KEYS = (
    "position",
    "original_position",
    "building_position",
    "原建筑位置",
)
_SEQUENCE_KEYS = ("sequence", "measurements", "values", "实测序列")
_MASK_KEYS = ("mask", "valid_mask", "validity_mask", "有效位置掩码")
_ACCEPTED_KEYS = (
    "accepted",
    "trusted",
    "adopted",
    "reliable",
    "采信",
    "采信标记",
)
_ARRIVAL_KEYS = ("arrival_seq", "arrival", "arrival_order", "到达序号")
_REPORTED_POSITION_KEYS = (
    "reported_position",
    "record_position",
    "claimed_position",
    "上报位置",
)


def _pick(mapping: dict[str, Any], keys: Iterable[str], default: Any = None) -> Any:
    for key in keys:
        if key in mapping:
            return mapping[key]
    return default


def _as_bool(value: Any, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() not in {"", "0", "false", "no", "n", "reject"}
    return bool(value)


def position_key(position: Any) -> str:
    """Return a stable, human-readable key without consulting record claims."""

    if isinstance(position, str):
        return position.strip()
    if isinstance(position, (int, np.integer)):
        return str(int(position))
    if isinstance(position, dict):
        return json.dumps(position, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if isinstance(position, (list, tuple)):
        return "|".join(str(part) for part in position)
    if position is None:
        return ""
    return str(position)


def _iter_rows(path: Path) -> Iterator[tuple[int, dict[str, Any]]]:
    suffix = path.suffix.lower()
    if suffix in {".jsonl", ".ndjson"}:
        with path.open("r", encoding="utf-8") as handle:
            for index, line in enumerate(handle):
                if line.strip():
                    yield index, json.loads(line)
        return

    text = path.read_text(encoding="utf-8")
    if not text.strip():
        return
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        for index, line in enumerate(text.splitlines()):
            if line.strip():
                yield index, json.loads(line)
        return

    if isinstance(payload, list):
        yield from enumerate(payload)
    elif isinstance(payload, dict):
        for key in ("records", "components", "entries", "rows", "台账", "构件"):
            if isinstance(payload.get(key), list):
                yield from enumerate(payload[key])
                return
        yield 0, payload
    else:
        raise ValueError(f"{path}: unsupported ledger/record payload")


def _expand_rows(
    rows: Iterable[tuple[int, dict[str, Any]]],
) -> Iterator[tuple[int, dict[str, Any]]]:
    for item in rows:
        if isinstance(item, tuple) and len(item) == 2:
            row_index, row = item
        else:
            row_index, row = 0, item
        if not isinstance(row, dict):
            continue
        nested = row.get("records")
        if isinstance(nested, list):
            for child in nested:
                if isinstance(child, dict):
                    merged = dict(row)
                    merged.pop("records", None)
                    merged.update(child)
                    yield row_index, merged
        else:
            yield row_index, row


def _load_external_array(value: Any, base_dir: Path) -> list[Any]:
    if not isinstance(value, str):
        return []
    path = Path(value)
    if not path.is_absolute():
        path = base_dir / path
    if path.suffix in {".npy", ".npz"}:
        loaded = np.load(path, allow_pickle=False)
        if isinstance(loaded, np.lib.npyio.NpzFile):
            key = next(iter(loaded.files))
            data = loaded[key]
        else:
            data = loaded
        return data.tolist()
    return []


def _parse_sequence(raw: Any, base_dir: Path) -> np.ndarray:
    if isinstance(raw, dict):
        for key in ("values", "sequence", "data", "实测序列"):
            if key in raw:
                return _parse_sequence(raw[key], base_dir)
        raise ValueError("sequence object has no values")
    if isinstance(raw, str):
        external = _load_external_array(raw, base_dir)
        if external:
            raw = external
        else:
            stripped = raw.strip()
            if stripped.startswith("["):
                raw = json.loads(stripped)
            else:
                raw = [part for part in stripped.replace(",", " ").split() if part]
    try:
        values = np.asarray(raw, dtype=np.float64).reshape(-1)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid measurement sequence: {exc}") from exc
    return values


def _parse_mask(raw: Any, length: int, base_dir: Path) -> tuple[np.ndarray, bool]:
    if raw is None:
        return np.ones(length, dtype=bool), False
    if isinstance(raw, str):
        external = _load_external_array(raw, base_dir)
        if external:
            raw = external
        else:
            stripped = raw.strip()
            if set(stripped) <= {"0", "1", " ", ","}:
                raw = [part for part in stripped.replace(",", " ").split() if part]
            elif stripped.startswith("["):
                raw = json.loads(stripped)
            else:
                raw = [part for part in stripped.replace(",", " ").split() if part]
    mask = np.asarray(raw).reshape(-1)
    if mask.dtype.kind in {"U", "S", "O"}:
        mask = np.asarray(
            [part.lower() not in {"0", "false", "no", "n", ""} for part in mask],
            dtype=bool,
        )
    else:
        mask = mask.astype(np.float64) > 0.5
    mismatch = mask.size != length
    if mismatch:
        fixed = np.zeros(length, dtype=bool)
        copied = min(length, mask.size)
        fixed[:copied] = mask[:copied]
        mask = fixed
    return mask, mismatch


def _record_digest(sequence: np.ndarray, mask: np.ndarray) -> str:
    digest = hashlib.sha256()
    digest.update(np.ascontiguousarray(sequence, dtype=np.float64).tobytes())
    digest.update(np.ascontiguousarray(mask, dtype=np.uint8).tobytes())
    return digest.hexdigest()


@dataclass(frozen=True)
class LedgerEntry:
    component_id: str
    position: Any
    key: str
    order: int


@dataclass(frozen=True)
class ComponentRecord:
    component_id: str
    sequence: np.ndarray
    mask: np.ndarray
    accepted: bool
    arrival_seq: int
    reported_position: Any
    source_index: int
    mask_mismatch: bool

    @property
    def length(self) -> int:
        return int(self.sequence.size)

    @property
    def semantic_valid_count(self) -> int:
        finite = np.isfinite(self.sequence)
        return int(np.count_nonzero(self.mask & finite))

    @property
    def digest(self) -> str:
        return _record_digest(self.sequence, self.mask)


@dataclass
class PreparedLedger:
    entries: dict[str, LedgerEntry]
    order: list[str]
    records: dict[str, list[ComponentRecord]]
    canonical: dict[str, ComponentRecord | None]
    duplicate_reports: list[dict[str, Any]]
    missing_components: list[dict[str, Any]]
    unexpected_records: list[dict[str, Any]]
    issues: list[dict[str, Any]] = field(default_factory=list)

    @property
    def unique_count(self) -> int:
        return len(self.order)

    def component_ids(self) -> list[str]:
        return list(self.order)

    def record_for(self, component_id: str) -> ComponentRecord | None:
        return self.canonical.get(component_id)

    def position_for(self, component_id: str) -> Any:
        return self.entries[component_id].position

    def key_for(self, component_id: str) -> str:
        return self.entries[component_id].key


def _parse_ledger_rows(
    rows: Iterable[tuple[int, dict[str, Any]]],
) -> tuple[dict[str, LedgerEntry], list[str], list[dict[str, Any]], list[ComponentRecord]]:
    entries: dict[str, LedgerEntry] = {}
    order: list[str] = []
    issues: list[dict[str, Any]] = []
    embedded: list[ComponentRecord] = []
    for row_index, row in _expand_rows(rows):
        raw_id = _pick(row, _ID_KEYS)
        if raw_id is None:
            issues.append({"code": "ledger_missing_id", "row": row_index})
            continue
        component_id = str(raw_id)
        raw_position = _pick(row, _POSITION_KEYS)
        if raw_position is None:
            issues.append(
                {"code": "ledger_missing_position", "row": row_index, "component_id": component_id}
            )
            raw_position = ""
        if component_id in entries:
            issues.append(
                {
                    "code": "duplicate_ledger_id",
                    "row": row_index,
                    "component_id": component_id,
                }
            )
            continue
        entries[component_id] = LedgerEntry(
            component_id=component_id,
            position=raw_position,
            key=position_key(raw_position),
            order=len(order),
        )
        order.append(component_id)
        sequence_raw = _pick(row, _SEQUENCE_KEYS)
        if sequence_raw is not None:
            embedded.append(
                _make_record(
                    row,
                    component_id,
                    row_index,
                    source_index=row_index,
                    base_dir=Path("."),
                )
            )
    return entries, order, issues, embedded


def _make_record(
    row: dict[str, Any],
    component_id: str,
    fallback_arrival: int,
    *,
    source_index: int,
    base_dir: Path,
) -> ComponentRecord:
    sequence = _parse_sequence(_pick(row, _SEQUENCE_KEYS), base_dir)
    mask, mask_mismatch = _parse_mask(
        _pick(row, _MASK_KEYS), int(sequence.size), base_dir
    )
    arrival_raw = _pick(row, _ARRIVAL_KEYS, fallback_arrival)
    try:
        arrival_seq = int(arrival_raw)
    except (TypeError, ValueError):
        arrival_seq = int(fallback_arrival)
    return ComponentRecord(
        component_id=component_id,
        sequence=sequence,
        mask=mask,
        accepted=_as_bool(_pick(row, _ACCEPTED_KEYS), True),
        arrival_seq=arrival_seq,
        reported_position=_pick(row, _REPORTED_POSITION_KEYS),
        source_index=int(source_index),
        mask_mismatch=mask_mismatch,
    )


def prepare_ledger(
    ledger_path: str | Path,
    records_path: str | Path | None = None,
) -> PreparedLedger:
    ledger_path = Path(ledger_path)
    records_path = Path(records_path) if records_path is not None else None
    entries, order, ledger_issues, embedded = _parse_ledger_rows(
        _iter_rows(ledger_path)
    )

    record_lists: dict[str, list[ComponentRecord]] = {component_id: [] for component_id in order}
    if records_path is not None:
        base_dir = records_path.parent
        for line_index, (row_index, row) in enumerate(
            _expand_rows(_iter_rows(records_path))
        ):
            raw_id = _pick(row, _ID_KEYS)
            if raw_id is None:
                ledger_issues.append({"code": "record_missing_id", "row": row_index})
                continue
            component_id = str(raw_id)
            sequence_raw = _pick(row, _SEQUENCE_KEYS)
            if sequence_raw is None:
                ledger_issues.append(
                    {
                        "code": "record_missing_sequence",
                        "row": row_index,
                        "component_id": component_id,
                    }
                )
                continue
            if component_id not in entries:
                ledger_issues.append(
                    {
                        "code": "record_unknown_component",
                        "row": row_index,
                        "component_id": component_id,
                    }
                )
                continue
            record_lists[component_id].append(
                _make_record(
                    row,
                    component_id,
                    line_index,
                    source_index=row_index,
                    base_dir=base_dir,
                )
            )
    else:
        for record in embedded:
            if record.component_id in record_lists:
                record_lists[record.component_id].append(record)
            else:
                ledger_issues.append(
                    {
                        "code": "embedded_record_unknown_component",
                        "component_id": record.component_id,
                    }
                )

    canonical: dict[str, ComponentRecord | None] = {}
    duplicate_reports: list[dict[str, Any]] = []
    missing_components: list[dict[str, Any]] = []
    unexpected_records: list[dict[str, Any]] = []

    for issue in ledger_issues:
        if issue.get("code") == "record_unknown_component":
            unexpected_records.append(dict(issue))

    for component_id in order:
        reports = record_lists.get(component_id, [])
        if not reports:
            canonical[component_id] = None
            missing_components.append(
                {
                    "component_id": component_id,
                    "position": entries[component_id].position,
                    "position_key": entries[component_id].key,
                }
            )
            continue

        def rank(record: ComponentRecord) -> tuple[int, int, int, str]:
            finite_count = record.semantic_valid_count
            return (
                int(record.accepted),
                finite_count,
                record.arrival_seq,
                record.digest,
            )

        chosen = max(reports, key=rank)
        canonical[component_id] = chosen
        if len(reports) > 1:
            digests = {report.digest for report in reports if report.accepted}
            if not digests:
                digests = {report.digest for report in reports}
            duplicate_reports.append(
                {
                    "component_id": component_id,
                    "position": entries[component_id].position,
                    "position_key": entries[component_id].key,
                    "report_count": len(reports),
                    "arrival_seq": sorted(report.arrival_seq for report in reports),
                    "chosen_arrival_seq": chosen.arrival_seq,
                    "inconsistent_payloads": len(digests) > 1,
                }
            )
        reported_position = chosen.reported_position
        if reported_position is not None:
            reported_key = position_key(reported_position)
            if reported_key != entries[component_id].key:
                ledger_issues.append(
                    {
                        "code": "record_position_corrected",
                        "component_id": component_id,
                        "ledger_position": entries[component_id].position,
                        "reported_position": reported_position,
                    }
                )

    if not order:
        raise ValueError(f"{ledger_path}: ledger contains no components")

    return PreparedLedger(
        entries=entries,
        order=order,
        records=record_lists,
        canonical=canonical,
        duplicate_reports=duplicate_reports,
        missing_components=missing_components,
        unexpected_records=unexpected_records,
        issues=ledger_issues,
    )


def sanitize_record(record: ComponentRecord) -> tuple[np.ndarray, np.ndarray, int, list[str]]:
    """Return finite values, effective mask, effective valid count and flags."""

    flags: list[str] = []
    if record.length == 0:
        flags.append("zero_length")
        return (
            np.zeros(0, dtype=np.float64),
            np.zeros(0, dtype=bool),
            0,
            flags,
        )
    finite = np.isfinite(record.sequence)
    if not bool(np.all(finite | ~record.mask)):
        flags.append("nonfinite_masked_as_invalid")
    invalid_nonfinite_count = int(np.count_nonzero(record.mask & ~finite))
    if invalid_nonfinite_count:
        flags.append("nonfinite_values")
    effective_mask = record.mask & finite
    valid_count = int(np.count_nonzero(effective_mask))
    if valid_count == 0:
        flags.append("all_invalid")
    elif valid_count == 1:
        flags.append("single_valid")
    if record.accepted:
        flags.append("adopted")
    else:
        flags.append("not_adopted")
    if record.mask_mismatch:
        flags.append("mask_length_mismatch")
    return record.sequence, effective_mask, valid_count, flags


def effective_padding(record: ComponentRecord) -> tuple[int, int]:
    _, mask, _, _ = sanitize_record(record)
    return int(record.length), int(np.count_nonzero(~mask))


__all__ = [
    "ComponentRecord",
    "LedgerEntry",
    "PreparedLedger",
    "position_key",
    "prepare_ledger",
    "sanitize_record",
]
