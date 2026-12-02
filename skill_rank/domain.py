from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

STATE_VERSION = "rank-state-v2"
_BATCH_SEQUENCE_RE = re.compile(r"(?:^|[_-])(?:batch|批次)[_-]?(\d+)$", re.IGNORECASE)


class BatchFormatError(ValueError):
    """Raised when a batch file does not follow the documented shape."""


@dataclass(frozen=True)
class SkillObservation:
    batch_seq: int
    record_index: int
    job_id: str
    category: str
    skill_name: str
    heat: int
    logical_time: str


@dataclass(frozen=True)
class BatchPayload:
    batch_id: str
    batch_seq: int
    logical_time: str
    checksum: str
    source_path: str
    observations: tuple[SkillObservation, ...]
    record_count: int

    @property
    def categories(self) -> tuple[str, ...]:
        return tuple(sorted({item.category for item in self.observations}))

    def totals_by_category(self) -> dict[str, dict[str, int]]:
        totals: dict[str, dict[str, int]] = {}
        for item in self.observations:
            category_totals = totals.setdefault(item.category, {})
            category_totals[item.skill_name] = (
                category_totals.get(item.skill_name, 0) + item.heat
            )
        return totals


@dataclass(frozen=True)
class Settings:
    categories: tuple[str, ...]
    window_width: int
    quantile: float
    merge_policy: str
    seed: int
    batch_count: int
    state_version: str = STATE_VERSION

    def __post_init__(self) -> None:
        if self.window_width < 1:
            raise ValueError("window_width must be >= 1")
        if not 0.0 <= self.quantile <= 1.0:
            raise ValueError("quantile must be in [0, 1]")
        if self.merge_policy not in {"sum", "replace"}:
            raise ValueError("merge_policy must be 'sum' or 'replace'")

    @property
    def signature(self) -> str:
        payload = {
            "merge_policy": self.merge_policy,
            "quantile": self.quantile,
            "state_version": self.state_version,
            "window_width": self.window_width,
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def load_settings(path: str | Path) -> Settings:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    categories = tuple(str(item) for item in raw["categories"])
    if len(categories) != len(set(categories)):
        raise ValueError("config categories must be unique")
    return Settings(
        categories=categories,
        window_width=int(raw.get("window_width", 4)),
        quantile=float(raw.get("quantile", 0.5)),
        merge_policy=str(raw.get("merge_policy", "sum")),
        seed=int(raw.get("seed", 20261203)),
        batch_count=int(raw.get("batch_count", 8)),
        state_version=str(raw.get("state_version", STATE_VERSION)),
    )


def load_vocabulary(path: str | Path) -> set[str]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    entries = raw.get("skills", raw) if isinstance(raw, dict) else raw
    names: set[str] = set()
    for entry in entries:
        name = entry.get("name") if isinstance(entry, dict) else entry
        if not name:
            raise ValueError("each vocabulary entry must have a non-empty name")
        name = str(name)
        if name in names:
            raise ValueError(f"duplicate skill in vocabulary: {name}")
        names.add(name)
    return names


def _canonical_timestamp(value: Any) -> str:
    text = str(value).strip()
    if not text:
        raise BatchFormatError("logical time must not be empty")
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise BatchFormatError(f"invalid ISO-8601 logical time: {text!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _as_heat(value: Any, context: str) -> int:
    if isinstance(value, bool):
        raise BatchFormatError(f"{context}: heat must be an integer, not a boolean")
    if isinstance(value, float) and not value.is_integer():
        raise BatchFormatError(f"{context}: heat must be an integer")
    try:
        heat = int(value)
    except (TypeError, ValueError) as exc:
        raise BatchFormatError(f"{context}: heat must be an integer") from exc
    if heat < 0:
        raise BatchFormatError(f"{context}: heat must be non-negative")
    return heat


def _parallel_heat_counts(
    skill_names: Sequence[str], counts: Any, context: str
) -> list[int]:
    if isinstance(counts, Mapping):
        missing = [name for name in skill_names if name not in counts]
        if missing:
            raise BatchFormatError(f"{context}: missing heat counts for {missing}")
        return [_as_heat(counts[name], f"{context}.{name}") for name in skill_names]
    if not isinstance(counts, Sequence) or isinstance(counts, (str, bytes)):
        raise BatchFormatError(f"{context}: heat_counts must be a list or mapping")
    if len(counts) != len(skill_names):
        raise BatchFormatError(
            f"{context}: skill_names and heat_counts have different lengths"
        )
    return [_as_heat(value, f"{context}.{name}") for name, value in zip(skill_names, counts)]


def _skill_pairs(record: Mapping[str, Any], context: str) -> list[tuple[str, int]]:
    skills = record.get("skills")
    skill_names = record.get("skill_names")
    scalar_skill = record.get("skill_name", record.get("skill"))
    counts = record.get("heat_counts", record.get("heat"))

    if skill_names is not None:
        if isinstance(skill_names, (str, bytes)) or not isinstance(skill_names, Sequence):
            raise BatchFormatError(f"{context}: skill_names must be a list")
        names = [str(name).strip() for name in skill_names]
        if any(not name for name in names):
            raise BatchFormatError(f"{context}: skill names must not be empty")
        if counts is None:
            raise BatchFormatError(f"{context}: heat_counts is required with skill_names")
        return list(zip(names, _parallel_heat_counts(names, counts, context)))

    if skills is not None:
        if isinstance(skills, Mapping):
            return [
                (str(name).strip(), _as_heat(value, f"{context}.{name}"))
                for name, value in skills.items()
            ]
        if not isinstance(skills, Sequence) or isinstance(skills, (str, bytes)):
            raise BatchFormatError(f"{context}: skills must be a list or mapping")
        pairs: list[tuple[str, int]] = []
        for index, item in enumerate(skills):
            item_context = f"{context}.skills[{index}]"
            if isinstance(item, Mapping):
                name = item.get("name", item.get("skill_name", item.get("skill")))
                if name is None:
                    raise BatchFormatError(f"{item_context}: missing skill name")
                item_heat = item.get("heat", item.get("heat_count", item.get("count")))
                if item_heat is None:
                    raise BatchFormatError(f"{item_context}: missing heat")
                pairs.append((str(name).strip(), _as_heat(item_heat, item_context)))
            elif (
                isinstance(item, Sequence)
                and not isinstance(item, (str, bytes))
                and len(item) == 2
            ):
                pairs.append((str(item[0]).strip(), _as_heat(item[1], item_context)))
            elif isinstance(item, str):
                name = item.strip()
                if counts is None:
                    raise BatchFormatError(f"{item_context}: heat is required")
                if isinstance(counts, Mapping):
                    if name not in counts:
                        raise BatchFormatError(f"{item_context}: missing heat for {name!r}")
                    heat = _as_heat(counts[name], item_context)
                elif isinstance(counts, Sequence) and not isinstance(counts, (str, bytes)):
                    if index >= len(counts):
                        raise BatchFormatError(f"{item_context}: missing heat")
                    heat = _as_heat(counts[index], item_context)
                else:
                    raise BatchFormatError(f"{item_context}: unsupported heat_counts")
                pairs.append((name, heat))
            else:
                raise BatchFormatError(f"{item_context}: unsupported skill entry")
        if any(not name for name, _ in pairs):
            raise BatchFormatError(f"{context}: skill names must not be empty")
        return pairs

    if scalar_skill is not None:
        if counts is None:
            raise BatchFormatError(f"{context}: heat is required with skill")
        return [(str(scalar_skill).strip(), _as_heat(counts, context))]

    raise BatchFormatError(f"{context}: no skill field found")


def _record_value(record: Mapping[str, Any], names: Sequence[str], field_name: str) -> Any:
    for name in names:
        if name in record and record[name] is not None:
            return record[name]
    raise BatchFormatError(f"record is missing {field_name}")


def _read_records(path: Path) -> list[Mapping[str, Any]]:
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        raise BatchFormatError(f"{path}: empty batch file")
    try:
        decoded = json.loads(text)
    except json.JSONDecodeError:
        decoded = None
    if isinstance(decoded, list):
        records = decoded
    elif isinstance(decoded, dict) and isinstance(decoded.get("records"), list):
        records = decoded["records"]
    elif isinstance(decoded, dict):
        records = [decoded]
    else:
        records = None
    if records is not None:
        if not all(isinstance(item, dict) for item in records):
            raise BatchFormatError(f"{path}: every record must be a JSON object")
        return records

    records = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise BatchFormatError(f"{path}:{line_number}: invalid JSON") from exc
        if not isinstance(record, dict):
            raise BatchFormatError(f"{path}:{line_number}: record must be a JSON object")
        records.append(record)
    return records


def _batch_sequence(path: Path, explicit: int | None) -> int:
    if explicit is not None:
        seq = int(explicit)
    else:
        match = _BATCH_SEQUENCE_RE.search(path.stem)
        if not match:
            raise BatchFormatError(
                f"cannot infer batch sequence from {path.name}; pass batch_seq explicitly"
            )
        seq = int(match.group(1))
    if seq < 1:
        raise BatchFormatError("batch_seq must be >= 1")
    return seq


def parse_batch_file(
    path: str | Path,
    *,
    batch_seq: int | None = None,
    vocabulary: Iterable[str] | None = None,
    allow_unknown_skills: bool = False,
) -> BatchPayload:
    batch_path = Path(path)
    raw_bytes = batch_path.read_bytes()
    checksum = hashlib.sha256(raw_bytes).hexdigest()
    seq = _batch_sequence(batch_path, batch_seq)
    records = _read_records(batch_path)
    if not records:
        raise BatchFormatError(f"{batch_path}: batch has no records")
    vocabulary_set = set(vocabulary) if vocabulary is not None else None

    observations: list[SkillObservation] = []
    logical_times: list[str] = []
    for record_index, record in enumerate(records, start=1):
        context = f"{batch_path.name}:record[{record_index}]"
        job_id = str(
            _record_value(record, ("job_id", "position_id", "职位编号"), "job_id")
        ).strip()
        category = str(
            _record_value(record, ("category", "job_category", "职位类别"), "category")
        ).strip()
        if not job_id or not category:
            raise BatchFormatError(f"{context}: job_id and category must not be empty")
        logical_time = _canonical_timestamp(
            _record_value(
                record,
                ("updated_at", "logical_time", "updated_logic_time", "更新逻辑时刻"),
                "logical time",
            )
        )
        logical_times.append(logical_time)

        aggregated: dict[str, int] = {}
        for skill_name, heat in _skill_pairs(record, context):
            if not skill_name:
                raise BatchFormatError(f"{context}: skill name must not be empty")
            if vocabulary_set is not None and skill_name not in vocabulary_set and not allow_unknown_skills:
                raise BatchFormatError(f"{context}: unknown skill {skill_name!r}")
            aggregated[skill_name] = aggregated.get(skill_name, 0) + heat
        if not aggregated:
            raise BatchFormatError(f"{context}: record has no skills")
        for skill_name, heat in aggregated.items():
            observations.append(
                SkillObservation(
                    batch_seq=seq,
                    record_index=record_index,
                    job_id=job_id,
                    category=category,
                    skill_name=skill_name,
                    heat=heat,
                    logical_time=logical_time,
                )
            )

    return BatchPayload(
        batch_id=batch_path.stem,
        batch_seq=seq,
        logical_time=max(logical_times),
        checksum=checksum,
        source_path=str(batch_path.resolve()),
        observations=tuple(observations),
        record_count=len(records),
    )
