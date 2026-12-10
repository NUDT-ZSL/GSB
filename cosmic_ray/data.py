from __future__ import annotations

import csv
import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence

import numpy as np


_ALIASES = {
    "segment_id": (
        "segmentid",
        "segment",
        "id",
        "periodid",
        "period",
        "eventid",
        "观测时段编号",
        "时段编号",
    ),
    "event_count": (
        "eventcount",
        "events",
        "count",
        "nevents",
        "n",
        "事件计数",
    ),
    "exposure": (
        "exposure",
        "effectiveexposure",
        "validexposure",
        "exposureseconds",
        "exposuretime",
        "有效曝光时长",
        "曝光时长",
    ),
    "mask": (
        "mask",
        "qualitymask",
        "validmask",
        "goodmask",
        "quality",
        "掩码",
        "有效掩码",
    ),
    "duplicate": (
        "duplicate",
        "duplicateflag",
        "isduplicate",
        "retransmit",
        "retransmission",
        "repeat",
        "duplicated",
        "重复回传标记",
        "重复回传",
    ),
}

_NORMALIZED_ALIASES = {
    field: {re.sub(r"[\s_\-]+", "", alias.lower()) for alias in aliases}
    for field, aliases in _ALIASES.items()
}


def _normalize_key(key: Any) -> str:
    return re.sub(r"[\s_\-]+", "", str(key).strip().lower())


def _lookup(row: dict[str, Any], logical_name: str) -> Any:
    aliases = _NORMALIZED_ALIASES[logical_name]
    for key, value in row.items():
        if _normalize_key(key) in aliases:
            return value
    return None


def _parse_float(value: Any, field_name: str, errors: list[str]) -> float:
    if value is None or value == "":
        errors.append(f"missing_{field_name}")
        return float("nan")
    if isinstance(value, (int, float, np.integer, np.floating)):
        result = float(value)
    else:
        try:
            result = float(str(value).strip())
        except (TypeError, ValueError):
            errors.append(f"invalid_{field_name}")
            return float("nan")
    if not math.isfinite(result):
        errors.append(f"nonfinite_{field_name}")
    return result


def _parse_bool(value: Any) -> bool:
    if value is None or value == "":
        return False
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, float, np.integer, np.floating)):
        return bool(value)
    text = str(value).strip().lower()
    return text in {"1", "true", "yes", "y", "t", "dup", "duplicate", "重复", "是"}


def _mask_array(value: Any, errors: list[str]) -> np.ndarray:
    if value is None or (isinstance(value, str) and not value.strip()):
        return np.ones(1, dtype=np.float64)

    parsed: Any = value
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("[") or text.startswith("("):
            try:
                parsed = json.loads(text.replace("(", "[").replace(")", "]"))
            except json.JSONDecodeError:
                errors.append("invalid_mask")
                return np.zeros(0, dtype=np.float64)
        elif re.search(r"[,;|\s]", text):
            parsed = [item for item in re.split(r"[,;|\s]+", text) if item]
        elif re.fullmatch(r"[01]+", text):
            parsed = [int(char) for char in text]
        else:
            try:
                scalar = float(text)
            except ValueError:
                errors.append("invalid_mask")
                return np.zeros(0, dtype=np.float64)
            parsed = [scalar]

    try:
        array = np.asarray(parsed, dtype=np.float64).reshape(-1)
    except (TypeError, ValueError):
        errors.append("invalid_mask")
        return np.zeros(0, dtype=np.float64)
    if array.size == 0:
        errors.append("empty_mask")
        return array
    if not np.all(np.isfinite(array)):
        errors.append("nonfinite_mask")
        array = np.nan_to_num(array, nan=0.0, posinf=0.0, neginf=0.0)
    array = np.clip(array, 0.0, 1.0)
    return array


def _natural_key(value: str) -> tuple[tuple[int, Any], ...]:
    parts = re.split(r"(\d+)", str(value))
    key: list[tuple[int, Any]] = []
    for part in parts:
        if not part:
            continue
        if part.isdigit():
            key.append((0, int(part)))
        else:
            key.append((1, part.casefold()))
    return tuple(key)


def _float_signature(values: Iterable[float]) -> list[str]:
    return [float(value).hex() for value in values]


@dataclass
class RawRecord:
    segment_id: str
    event_count: float
    exposure: float
    mask: np.ndarray
    duplicate_flag: bool
    source_row: int
    parse_errors: list[str] = field(default_factory=list)

    @property
    def mask_fraction(self) -> float:
        if self.mask.size == 0:
            return 0.0
        return float(np.mean(self.mask, dtype=np.float64))

    @property
    def effective_exposure(self) -> float:
        return max(0.0, self.exposure * self.mask_fraction)

    @property
    def effective_events(self) -> float:
        return max(0.0, self.event_count * self.mask_fraction)

    def content_signature(self) -> str:
        payload = {
            "count": _float_signature([self.event_count]),
            "exposure": _float_signature([self.exposure]),
            "mask": _float_signature(self.mask.tolist()),
        }
        return json.dumps(payload, sort_keys=True, separators=(",", ":"))

    def content_hash(self) -> str:
        return hashlib.sha256(self.content_signature().encode("utf-8")).hexdigest()


@dataclass
class CanonicalSegment:
    segment_id: str
    event_count: float
    exposure: float
    mask: np.ndarray
    mask_fraction: float
    effective_exposure: float
    effective_events: float
    duplicate_flag: bool
    duplicate_rows_suppressed: int
    duplicate_content_consistent: bool
    source_rows: tuple[int, ...]
    content_hash: str
    invalid: bool
    invalid_reasons: tuple[str, ...]
    review_reasons: tuple[str, ...]
    canonical_index: int = -1

    @property
    def status(self) -> str:
        return "invalid" if self.invalid else "valid"

    @property
    def single_event(self) -> bool:
        return self.event_count == 1.0


@dataclass
class WindowPlan:
    window_id: int
    start_index: int
    stop_index: int
    segment_indices: tuple[int, ...]
    valid_indices: tuple[int, ...]
    invalid_indices: tuple[int, ...]
    segment_count: int
    valid_segment_count: int
    invalid_exposure_removed: int
    weighted_event_sum: float
    invalid_effective_exposure_seconds: float
    duplicate_returns_suppressed: int
    is_tail: bool
    first_segment_id: str | None
    last_segment_id: str | None


@dataclass
class PreparedData:
    records: tuple[CanonicalSegment, ...]
    windows: tuple[WindowPlan, ...]
    accum_window: int
    source_path: str
    source_sha256: str
    total_input_rows: int
    total_duplicate_rows_suppressed: int
    total_valid_segments: int
    total_invalid_segments: int
    total_weighted_events: float
    total_invalid_effective_exposure_seconds: float
    fingerprint: str
    _features: np.ndarray | None = field(default=None, repr=False, compare=False)
    _weighted_events: np.ndarray | None = field(
        default=None, repr=False, compare=False
    )
    _effective_exposures: np.ndarray | None = field(
        default=None, repr=False, compare=False
    )

    @property
    def features(self) -> np.ndarray:
        if self._features is None:
            self._features = build_features(self.records)
        return self._features

    @property
    def valid_array(self) -> np.ndarray:
        return np.asarray(
            [record.canonical_index for record in self.records if not record.invalid],
            dtype=np.int64,
        )

    @property
    def weighted_event_array(self) -> np.ndarray:
        if self._weighted_events is None:
            self._weighted_events = np.asarray(
                [record.effective_events for record in self.records],
                dtype=np.float64,
            )
        return self._weighted_events

    @property
    def effective_exposure_array(self) -> np.ndarray:
        if self._effective_exposures is None:
            self._effective_exposures = np.asarray(
                [record.effective_exposure for record in self.records],
                dtype=np.float64,
            )
        return self._effective_exposures

    def segment(self, segment_id: str) -> CanonicalSegment | None:
        for record in self.records:
            if record.segment_id == segment_id:
                return record
        return None


def _iter_rows(path: Path) -> Iterator[dict[str, Any]]:
    suffix = path.suffix.lower()
    if suffix in {".csv", ".tsv", ".txt"}:
        delimiter = "\t" if suffix == ".tsv" else ","
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            yield from csv.DictReader(handle, delimiter=delimiter)
        return
    if suffix in {".jsonl", ".ndjson"}:
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    yield json.loads(line)
        return
    if suffix == ".json":
        with path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
        if isinstance(payload, dict):
            payload = payload.get("records", payload.get("data"))
        if not isinstance(payload, list):
            raise ValueError(f"{path} must contain a JSON list of records")
        yield from payload
        return
    if suffix == ".npz":
        with np.load(path, allow_pickle=True) as archive:
            names = set(archive.files)
            required = {
                "segment_id": {"segment_id", "id", "period_id"},
                "event_count": {"event_count", "count", "events"},
                "exposure": {"exposure", "effective_exposure", "exposure_seconds"},
            }
            mapping: dict[str, str] = {}
            for logical, candidates in required.items():
                match = next((name for name in candidates if name in names), None)
                if match is None:
                    raise ValueError(f"{path}: missing {logical} field")
                mapping[logical] = match
            mask_name = next(
                (name for name in ("mask", "quality_mask", "valid_mask") if name in names),
                None,
            )
            duplicate_name = next(
                (
                    name
                    for name in ("duplicate", "duplicate_flag", "retransmit")
                    if name in names
                ),
                None,
            )
            count = len(archive[mapping["segment_id"]])
            for index in range(count):
                row = {
                    "segment_id": archive[mapping["segment_id"]][index],
                    "event_count": archive[mapping["event_count"]][index],
                    "exposure": archive[mapping["exposure"]][index],
                }
                if mask_name is not None:
                    row["mask"] = archive[mask_name][index]
                if duplicate_name is not None:
                    row["duplicate"] = archive[duplicate_name][index]
                yield row
        return
    raise ValueError(f"unsupported input format: {path.suffix}")


def load_records(path: str | Path) -> tuple[list[RawRecord], str]:
    path = Path(path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    records: list[RawRecord] = []
    for source_row, row in enumerate(_iter_rows(path), start=1):
        errors: list[str] = []
        segment_value = _lookup(row, "segment_id")
        if segment_value is None or str(segment_value).strip() == "":
            errors.append("missing_segment_id")
            segment_id = f"__missing__{source_row:09d}"
        else:
            segment_id = str(segment_value).strip()
        event_count = _parse_float(_lookup(row, "event_count"), "event_count", errors)
        exposure = _parse_float(_lookup(row, "exposure"), "exposure", errors)
        mask = _mask_array(_lookup(row, "mask"), errors)
        duplicate_flag = _parse_bool(_lookup(row, "duplicate"))
        records.append(
            RawRecord(
                segment_id=segment_id,
                event_count=event_count,
                exposure=exposure,
                mask=mask,
                duplicate_flag=duplicate_flag,
                source_row=source_row,
                parse_errors=errors,
            )
        )
    if not records:
        raise ValueError(f"{path} contains no records")
    return records, digest


def _classify_invalid(record: RawRecord, mask_fraction: float) -> tuple[str, ...]:
    reasons: list[str] = []
    if record.parse_errors:
        reasons.extend(record.parse_errors)
    if not math.isfinite(record.event_count) or record.event_count < 0:
        reasons.append("invalid_event_count")
    if not math.isfinite(record.exposure) or record.exposure <= 0:
        reasons.append("nonpositive_exposure")
    if mask_fraction <= 0:
        reasons.append("zero_valid_mask")
    if record.exposure * mask_fraction <= np.finfo(np.float64).tiny:
        reasons.append("zero_effective_exposure")
    return tuple(dict.fromkeys(reasons))


def _review_reasons(
    record: RawRecord,
    invalid_reasons: Sequence[str],
    duplicate_rows: int,
    content_consistent: bool,
) -> tuple[str, ...]:
    reasons: list[str] = []
    if invalid_reasons:
        reasons.append("whole_invalid_exposure")
    if record.event_count == 1.0:
        reasons.append("single_event")
    if record.duplicate_flag or duplicate_rows > 1:
        reasons.append("duplicate_return")
    if not content_consistent:
        reasons.append("duplicate_conflict")
    if 0.0 < record.mask_fraction < 0.5:
        reasons.append("heavily_masked")
    return tuple(reasons)


def canonicalize(records: Sequence[RawRecord]) -> list[CanonicalSegment]:
    groups: dict[str, list[RawRecord]] = {}
    for record in records:
        groups.setdefault(record.segment_id, []).append(record)

    canonical: list[CanonicalSegment] = []
    for segment_id in sorted(groups, key=_natural_key):
        group = groups[segment_id]
        signatures = {record.content_signature() for record in group}
        content_consistent = len(signatures) == 1
        if content_consistent:
            chosen = min(
                group,
                key=lambda item: (
                    len(item.parse_errors),
                    item.source_row,
                    item.content_signature(),
                ),
            )
        else:
            chosen = min(
                group,
                key=lambda item: (
                    len(item.parse_errors) > 0,
                    -item.effective_exposure,
                    -item.effective_events,
                    item.content_signature(),
                    item.source_row,
                ),
            )

        mask_fraction = chosen.mask_fraction
        invalid_reasons = _classify_invalid(chosen, mask_fraction)
        effective_exposure = max(0.0, chosen.exposure * mask_fraction)
        effective_events = max(0.0, chosen.event_count * mask_fraction)
        duplicate_rows_excluding_chosen = max(0, len(group) - 1)
        review_reasons = _review_reasons(
            chosen, invalid_reasons, len(group), content_consistent
        )
        canonical.append(
            CanonicalSegment(
                segment_id=segment_id,
                event_count=chosen.event_count,
                exposure=chosen.exposure,
                mask=chosen.mask.copy(),
                mask_fraction=mask_fraction,
                effective_exposure=effective_exposure,
                effective_events=effective_events,
                duplicate_flag=chosen.duplicate_flag
                or any(record.duplicate_flag for record in group),
                duplicate_rows_suppressed=duplicate_rows_excluding_chosen,
                duplicate_content_consistent=content_consistent,
                source_rows=tuple(sorted(record.source_row for record in group)),
                content_hash=chosen.content_hash(),
                invalid=bool(invalid_reasons),
                invalid_reasons=invalid_reasons,
                review_reasons=review_reasons,
            )
        )
    return canonical


def build_features(records: Sequence[CanonicalSegment]) -> np.ndarray:
    features = np.empty((len(records), 16), dtype=np.float64)
    denominator = max(1, len(records) - 1)
    for index, record in enumerate(records):
        phase = index / denominator
        angle = 2.0 * math.pi * phase
        id_digest = hashlib.sha256(record.segment_id.encode("utf-8")).digest()
        id_phase = int.from_bytes(id_digest[:8], "little") / float(2**64)
        features[index] = (
            1.0,
            math.log1p(max(0.0, record.effective_exposure)) / 10.0,
            math.log1p(max(0.0, record.exposure)) / 10.0,
            record.mask_fraction,
            1.0 - record.mask_fraction,
            float(record.duplicate_flag),
            float(record.event_count == 1.0),
            phase,
            math.sin(angle),
            math.cos(angle),
            math.sin(2.0 * angle),
            math.cos(2.0 * angle),
            math.sin(3.0 * angle),
            math.cos(3.0 * angle),
            math.sin(2.0 * math.pi * id_phase),
            math.cos(2.0 * math.pi * id_phase),
        )
    return features


def _build_windows(
    records: Sequence[CanonicalSegment], accum_window: int
) -> tuple[WindowPlan, ...]:
    windows: list[WindowPlan] = []
    for window_id, start in enumerate(range(0, len(records), accum_window)):
        stop = min(start + accum_window, len(records))
        indices = tuple(range(start, stop))
        valid_indices = tuple(index for index in indices if not records[index].invalid)
        invalid_indices = tuple(index for index in indices if records[index].invalid)
        invalid_records = [records[index] for index in invalid_indices]
        segment_records = [records[index] for index in indices]
        windows.append(
            WindowPlan(
                window_id=window_id,
                start_index=start,
                stop_index=stop,
                segment_indices=indices,
                valid_indices=valid_indices,
                invalid_indices=invalid_indices,
                segment_count=len(indices),
                valid_segment_count=len(valid_indices),
                invalid_exposure_removed=len(invalid_indices),
                weighted_event_sum=math.fsum(
                    records[index].effective_events for index in valid_indices
                ),
                invalid_effective_exposure_seconds=math.fsum(
                    record.effective_exposure for record in invalid_records
                ),
                duplicate_returns_suppressed=sum(
                    record.duplicate_rows_suppressed for record in segment_records
                ),
                is_tail=len(indices) < accum_window,
                first_segment_id=records[start].segment_id,
                last_segment_id=records[stop - 1].segment_id,
            )
        )
    return tuple(windows)


def prepare_dataset(
    path: str | Path,
    accum_window: int = 512,
    order: str = "id",
) -> PreparedData:
    if accum_window <= 0:
        raise ValueError("accum_window must be positive")
    if order not in {"id", "input"}:
        raise ValueError("order must be 'id' or 'input'")
    raw_records, source_digest = load_records(path)
    records = canonicalize(raw_records)
    if order == "id":
        records.sort(key=lambda record: _natural_key(record.segment_id))
    for index, record in enumerate(records):
        record.canonical_index = index
    windows = _build_windows(records, accum_window)
    digest_payload = {
        "source": source_digest,
        "accum_window": accum_window,
        "order": order,
        "records": [
            (
                record.segment_id,
                record.content_hash,
                record.invalid,
                record.canonical_index,
            )
            for record in records
        ],
    }
    fingerprint = hashlib.sha256(
        json.dumps(digest_payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    ).hexdigest()
    return PreparedData(
        records=tuple(records),
        windows=windows,
        accum_window=accum_window,
        source_path=str(Path(path).resolve()),
        source_sha256=source_digest,
        total_input_rows=len(raw_records),
        total_duplicate_rows_suppressed=sum(
            max(0, group_size - 1)
            for group_size in _group_sizes(raw_records).values()
        ),
        total_valid_segments=sum(not record.invalid for record in records),
        total_invalid_segments=sum(record.invalid for record in records),
        total_weighted_events=math.fsum(
            record.effective_events for record in records if not record.invalid
        ),
        total_invalid_effective_exposure_seconds=math.fsum(
            record.effective_exposure for record in records if record.invalid
        ),
        fingerprint=fingerprint,
    )


def _group_sizes(records: Sequence[RawRecord]) -> dict[str, int]:
    sizes: dict[str, int] = {}
    for record in records:
        sizes[record.segment_id] = sizes.get(record.segment_id, 0) + 1
    return sizes


def prepared_summary(data: PreparedData) -> dict[str, Any]:
    return {
        "source_path": data.source_path,
        "source_sha256": data.source_sha256,
        "fingerprint": data.fingerprint,
        "accum_window": data.accum_window,
        "input_rows": data.total_input_rows,
        "canonical_segments": len(data.records),
        "valid_segments": data.total_valid_segments,
        "invalid_segments": data.total_invalid_segments,
        "duplicate_rows_suppressed": data.total_duplicate_rows_suppressed,
        "weighted_event_sum": data.total_weighted_events,
        "invalid_effective_exposure_seconds": (
            data.total_invalid_effective_exposure_seconds
        ),
        "window_count": len(data.windows),
        "tail_window_count": sum(window.is_tail for window in data.windows),
    }
