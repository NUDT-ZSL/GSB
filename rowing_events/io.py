from __future__ import annotations

import csv
import gzip
import io
import json
import os
import re
from pathlib import Path
from typing import Any, Iterable

from .model import AnnotationEvent, Athlete, Record
from .textutil import (
    clean_space,
    date_key,
    int_to_cn,
    nfkc,
    normalize_digits,
    normalize_key,
    normalize_mode,
    number_to_int,
)


RECORD_ID_KEYS = (
    "record_id", "recordid", "rec_id", "utterance_id", "text_id", "sample_id",
    "id", "记录id", "记录编号", "记录标识", "文本编号", "语句编号", "编号",
)
SEQUENCE_KEYS = (
    "sequence_id", "sequenceid", "sequence", "seq_id", "seq", "session_id",
    "session", "batch_id", "训练序号", "训练批次", "训练编号", "序号", "场次", "批次", "轮次", "班次",
)
DATE_KEYS = ("date", "day", "training_date", "训练日期", "日期", "训练时间", "记录日期")
MODE_KEYS = (
    "mode", "record_mode", "record_type", "source_type", "channel",
    "方式", "记录方式", "录入方式", "来源",
)
TEXT_KEYS = (
    "text", "content", "record_text", "utterance", "transcript", "description",
    "sentence", "body", "raw_text", "record", "正文", "内容", "记录内容", "转写文本",
    "口述文本", "手写内容", "描述", "训练记录",
)
ATHLETE_KEYS = (
    "athlete_id", "athleteid", "athlete", "athlete_name", "athlete_label", "member_id",
    "member", "name", "队员id", "队员", "队员姓名", "姓名",
)
SEAT_KEYS = (
    "seat", "seat_id", "seatid", "seat_label", "position", "position_id",
    "艇位", "座位", "位置", "舷位", "艇位称谓",
)
TIME_KEYS = (
    "time_window", "timewindow", "time", "window", "time_period", "period",
    "time_slot", "时间窗", "时间段", "时段", "阶段", "训练段",
)
RATE_KEYS = (
    "rate_level", "ratelevel", "rate", "stroke_rate", "stroke_rate_level",
    "cadence", "frequency", "桨频", "桨频档", "频率",
)
SPEED_KEYS = (
    "speed", "boat_speed", "ship_speed", "speed_response", "船速", "速度",
    "船速响应",
)
CONTENT_KEYS = (
    "content_id", "contentid", "pair_id", "training_id", "item_id",
    "pair_key", "content_key", "training_content_id", "group_id",
    "段落id", "内容编号", "训练内容编号", "对照id", "对照编号", "内容组",
)
SPEAKER_KEYS = ("speaker", "recorder", "transcriber", "口述人", "记录员", "转写员")
ORDER_KEYS = ("order", "order_no", "ordinal", "logical_order", "顺序", "逻辑顺序")

ANNOTATION_ID_KEYS = (
    "annotation_id", "label_id", "event_id", "gold_id", "标注id", "事件id", "id",
)
ACTION_KEYS = (
    "action_type", "actiontype", "action", "event_type", "predicate_type",
    "event_label", "动作", "动作类型", "事件类型", "行为类型",
)
ANNOT_ATHLETE_KEYS = ATHLETE_KEYS + ("队员称谓", "人员")
ANNOT_SEAT_KEYS = SEAT_KEYS + ("艇位称谓",)
ANNOT_RATE_KEYS = RATE_KEYS + ("桨频档位",)
ANNOT_TIME_KEYS = TIME_KEYS + ("时间窗标签",)
SPAN_START_KEYS = (
    "span_start", "char_start", "start_char", "offset_start", "start_offset",
    "start", "起点", "起始位置", "字符起点",
)
SPAN_END_KEYS = (
    "span_end", "char_end", "end_char", "offset_end", "end_offset",
    "end", "终点", "结束位置", "字符终点",
)
PRED_START_KEYS = (
    "predicate_start", "action_start", "verb_start", "谓词起点", "动作起点",
)
PRED_END_KEYS = (
    "predicate_end", "action_end", "verb_end", "谓词终点", "动作终点",
)


def _read_text(path: Path) -> str:
    if path.suffix.lower() == ".gz":
        with gzip.open(path, "rt", encoding="utf-8-sig", errors="replace") as fh:
            return fh.read()
    with path.open("r", encoding="utf-8-sig", errors="replace") as fh:
        return fh.read()


def read_any(path: str | Path) -> Any:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".gz":
        suffix = path.with_suffix("").suffix.lower()
    if suffix in (".json", ".jsonl", ".ndjson", ".jsonlines", ".txt", ".csv", ".tsv"):
        text = _read_text(path)
    else:
        raise ValueError(f"不支持的文件类型：{path}")
    if suffix in (".json", ".jsonl", ".ndjson", ".jsonlines"):
        stripped = text.strip()
        if not stripped:
            return []
        if suffix == ".json":
            try:
                return json.loads(stripped)
            except json.JSONDecodeError:
                pass
        rows = []
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            rows.append(json.loads(line))
        return rows
    if suffix in (".csv", ".tsv"):
        delimiter = "\t" if suffix == ".tsv" else ","
        reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
        return [dict(row) for row in reader]
    rows = []
    for idx, line in enumerate(text.splitlines()):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        rows.append({"record_id": f"T{idx + 1:06d}", "text": line})
    return rows


def _key_index(obj: dict[str, Any]) -> dict[str, Any]:
    return {normalize_key(k): v for k, v in obj.items()}


def pick(obj: dict[str, Any], aliases: Iterable[str], default: Any = "") -> Any:
    index = _key_index(obj)
    for alias in aliases:
        key = normalize_key(alias)
        if key in index and index[key] not in (None, ""):
            return index[key]
    return default


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return parsed
        except json.JSONDecodeError:
            pass
        return [x.strip() for x in re.split(r"[，,、;；|/\\]+", text) if x.strip()]
    return [value]


def _container_rows(obj: Any, preferred: Iterable[str] = ()) -> list[Any] | None:
    if isinstance(obj, list):
        return obj
    if not isinstance(obj, dict):
        return None
    index = _key_index(obj)
    for name in preferred:
        key = normalize_key(name)
        if key in index and isinstance(index[key], list):
            return index[key]
    for candidate in (
        "records", "record", "data", "items", "samples", "rows", "utterances",
        "训练记录", "记录", "语料", "文本",
    ):
        key = normalize_key(candidate)
        if key in index and isinstance(index[key], list):
            return index[key]
    return None


def _record_text(row: dict[str, Any]) -> str:
    value = pick(row, TEXT_KEYS)
    if isinstance(value, list):
        return "\n".join(clean_space(v) for v in value)
    return clean_space(value)


def _row_has_text(row: dict[str, Any]) -> bool:
    return bool(_record_text(row))


def _sequence_value(row: dict[str, Any], order: int) -> str:
    value = pick(row, SEQUENCE_KEYS)
    if value in (None, ""):
        return "ALL"
    if isinstance(value, (int, float)):
        return str(int(value)) if float(value).is_integer() else str(value)
    return clean_space(value)


def load_records_from_object(obj: Any, source_name: str = "") -> list[Record]:
    rows = _container_rows(obj)
    if rows is None:
        if isinstance(obj, dict) and all(isinstance(v, dict) for v in obj.values()):
            rows = []
            for key, value in obj.items():
                value = dict(value)
                value.setdefault("record_id", key)
                rows.append(value)
        elif isinstance(obj, dict):
            rows = [obj]
        else:
            rows = []
    records: list[Record] = []
    used_ids: set[str] = set()
    for pos, raw in enumerate(rows):
        if not isinstance(raw, dict):
            raw = {"text": str(raw)}
        text = _record_text(raw)
        if not text:
            continue
        rid_raw = pick(raw, RECORD_ID_KEYS)
        rid = clean_space(rid_raw) if rid_raw not in (None, "") else f"{source_name or 'R'}{pos + 1:06d}"
        if rid in used_ids:
            rid = f"{rid}-{pos + 1}"
        used_ids.add(rid)
        raw_order = pick(raw, ORDER_KEYS)
        try:
            order = int(raw_order) if raw_order not in (None, "") else pos
        except (TypeError, ValueError):
            order = pos
        records.append(
            Record(
                record_id=rid,
                text=text,
                sequence_id=_sequence_value(raw, pos),
                date=date_key(pick(raw, DATE_KEYS, "UNKNOWN")),
                mode=normalize_mode(pick(raw, MODE_KEYS, "")),
                order=order if order != pos else pos,
                athlete_hint=clean_space(pick(raw, ATHLETE_KEYS)),
                seat_hint=clean_space(pick(raw, SEAT_KEYS)),
                time_hint=clean_space(pick(raw, TIME_KEYS)),
                rate_hint=clean_space(pick(raw, RATE_KEYS)),
                speed_hint=clean_space(pick(raw, SPEED_KEYS)),
                content_id=clean_space(pick(raw, CONTENT_KEYS)),
                speaker=clean_space(pick(raw, SPEAKER_KEYS)),
                raw={str(k): v for k, v in raw.items()},
            )
        )
    return records


def load_records(paths: Iterable[str | Path]) -> list[Record]:
    records: list[Record] = []
    for path in paths:
        obj = read_any(path)
        records.extend(load_records_from_object(obj, Path(path).stem))
    deduped: list[Record] = []
    seen: set[tuple[str, str, str, str]] = set()
    for record in records:
        key = (record.record_id, record.text, record.date, record.mode)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(record)
    return deduped


def _annotation_span(raw: dict[str, Any]) -> tuple[int | None, int | None]:
    start = pick(raw, SPAN_START_KEYS, None)
    end = pick(raw, SPAN_END_KEYS, None)
    try:
        a = int(start) if start is not None else None
    except (TypeError, ValueError):
        a = None
    try:
        b = int(end) if end is not None else None
    except (TypeError, ValueError):
        b = None
    if a is None or b is None:
        span = pick(raw, ("span", "char_span", "offset_span", "范围", "区间"), None)
        if isinstance(span, (list, tuple)) and len(span) >= 2:
            try:
                a, b = int(span[0]), int(span[1])
            except (TypeError, ValueError):
                pass
        elif isinstance(span, str):
            m = re.search(r"(\d+)\D+(\d+)", span)
            if m:
                a, b = int(m.group(1)), int(m.group(2))
    return a, b


def _annotation_predicate_span(raw: dict[str, Any]) -> tuple[int | None, int | None]:
    start = pick(raw, PRED_START_KEYS, None)
    end = pick(raw, PRED_END_KEYS, None)
    try:
        return (int(start) if start is not None else None,
                int(end) if end is not None else None)
    except (TypeError, ValueError):
        return None, None


def load_annotations_from_object(obj: Any) -> list[AnnotationEvent]:
    rows: list[Any]
    if isinstance(obj, dict):
        index = _key_index(obj)
        rows = []
        for name in ("annotations", "annotation", "labels", "gold", "events", "samples", "人工标注", "标注", "样本"):
            key = normalize_key(name)
            if key in index:
                value = index[key]
                if isinstance(value, list):
                    rows = value
                    break
        if not rows:
            # 支持 {record_id: [event, ...]} 或 {record_id: {event...}} 的映射。
            has_label_key = any(normalize_key(x) in index for x in ACTION_KEYS)
            if not has_label_key and obj and all(isinstance(v, (dict, list)) for v in obj.values()):
                rows = []
                for record_key, value in obj.items():
                    if isinstance(value, list):
                        for event in value:
                            if isinstance(event, dict):
                                merged = dict(event)
                                merged.setdefault("record_id", record_key)
                                rows.append(merged)
                    elif isinstance(value, dict):
                        merged = dict(value)
                        merged.setdefault("record_id", record_key)
                        rows.append(merged)
            if not rows:
                rows = [obj]
    elif isinstance(obj, list):
        rows = obj
    else:
        rows = []

    out: list[AnnotationEvent] = []
    for row_pos, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        merged_base = dict(row)
        for name in ("arguments", "args", "labels", "论元"):
            value = pick(row, (name,), None)
            if isinstance(value, dict):
                merged_base.update(value)
                break
        row = merged_base
        nested = None
        for name in ("events", "arguments", "labels", "action_events", "事件", "论元"):
            value = pick(row, (name,), None)
            if isinstance(value, list):
                nested = value
                break
        record_id = clean_space(pick(row, RECORD_ID_KEYS))
        if not record_id:
            record_id = clean_space(pick(row, ("text_id", "source_id", "所属记录", "来源记录")))
        base = dict(row)
        if nested is None:
            out.append(_make_annotation(base, record_id, row_pos, len([x for x in rows[:row_pos] if not isinstance(x, list)])))
        else:
            for idx, event in enumerate(nested):
                if not isinstance(event, dict):
                    event = {"action_type": str(event)}
                merged = dict(base)
                merged.update(event)
                merged.setdefault("record_id", record_id)
                out.append(_make_annotation(merged, record_id, idx, len(out)))
    return out


def _make_annotation(raw: dict[str, Any], record_id: str, idx: int, ordinal: int) -> AnnotationEvent:
    aid = clean_space(pick(raw, ANNOTATION_ID_KEYS))
    if not aid:
        aid = f"A{ordinal + 1:07d}"
    span_start, span_end = _annotation_span(raw)
    pred_start, pred_end = _annotation_predicate_span(raw)
    return AnnotationEvent(
        annotation_id=aid,
        record_id=record_id or f"UNKNOWN-{idx}",
        action_type=clean_space(pick(raw, ACTION_KEYS)),
        athlete=clean_space(pick(raw, ANNOT_ATHLETE_KEYS)),
        seat=clean_space(pick(raw, ANNOT_SEAT_KEYS)),
        rate_level=clean_space(pick(raw, ANNOT_RATE_KEYS)),
        time_window=clean_space(pick(raw, ANNOT_TIME_KEYS)),
        span_start=span_start,
        span_end=span_end,
        predicate_start=pred_start,
        predicate_end=pred_end,
        raw={str(k): v for k, v in raw.items()},
    )


def load_annotations(paths: Iterable[str | Path]) -> list[AnnotationEvent]:
    out: list[AnnotationEvent] = []
    for path in paths:
        out.extend(load_annotations_from_object(read_any(path)))
    return out


def _aliases_from_row(raw: dict[str, Any]) -> list[str]:
    aliases: list[str] = []
    for key in ("aliases", "alias", "别名", "称呼", "称谓", "别称"):
        aliases.extend(str(x).strip() for x in _as_list(pick(raw, (key,), [])))
    return [x for x in aliases if x]


def _seat_aliases_from_row(raw: dict[str, Any]) -> list[str]:
    aliases: list[str] = []
    for key in (
        "seat_aliases", "seat_alias", "position_aliases", "position_alias",
        "艇位别名", "艇位称谓", "位置称谓", "座位称谓",
    ):
        aliases.extend(str(x).strip() for x in _as_list(pick(raw, (key,), [])))
    return [x for x in aliases if x]


def _seat_variants(label: str) -> list[str]:
    label = clean_space(label)
    if not label:
        return []
    variants = [label]
    norm = normalize_digits(label).replace(" ", "")
    variants.append(norm)
    m = re.fullmatch(r"(左|右)(?:舷)?(\d+)(?:号位?)?", norm)
    if m:
        side, num_s = m.groups()
        num = int(num_s)
        cn = int_to_cn(num)
        variants.extend(
            [
                f"{side}{num_s}", f"{side}{cn}", f"{side}{num_s}号位",
                f"{side}{cn}号位", f"{side}{num_s}号", f"{side}{cn}号",
                f"{side}舷{num_s}", f"{side}舷{cn}",
                f"{side}舷{num_s}号", f"{side}舷{cn}号",
            ]
        )
    m = re.fullmatch(r"(\d+)号位?", norm)
    if m:
        num = int(m.group(1))
        cn = int_to_cn(num)
        variants.extend([f"{num}号位", f"{cn}号位", f"{num}位", f"第{num}位", f"{num}号", f"{cn}号"])
    m = re.fullmatch(r"(\d+)", norm)
    if m and 1 <= int(m.group(1)) <= 30:
        num = int(m.group(1))
        cn = int_to_cn(num)
        variants.extend([f"{num}号位", f"{cn}号位", f"{num}号", f"{cn}号"])
    return [v for v in dict.fromkeys(variants) if len(v) >= 2 or v.isdigit()]


def load_roster(paths: Iterable[str | Path] = (), position_paths: Iterable[str | Path] = ()) -> list[Athlete]:
    athletes: list[Athlete] = []
    position_maps: list[Any] = []
    for path in paths:
        obj = read_any(path)
        if isinstance(obj, dict):
            index = _key_index(obj)
            found = False
            for name in ("athletes", "roster", "members", "people", "队员", "名册", "人员"):
                key = normalize_key(name)
                if key in index:
                    obj = index[key]
                    found = True
                    break
            if not found:
                for name in ("seat_map", "position_map", "seats", "positions", "艇位", "称谓"):
                    key = normalize_key(name)
                    if key in index:
                        position_maps.append(index[key])
        if isinstance(obj, list):
            athletes.extend(_parse_roster_list(obj))
        elif isinstance(obj, dict):
            athletes.extend(_parse_roster_mapping(obj))
    for path in position_paths:
        position_maps.append(read_any(path))
    for mapping in position_maps:
        _merge_position_map(athletes, mapping)
    return _dedupe_athletes(athletes)


def _parse_roster_list(rows: list[Any]) -> list[Athlete]:
    out: list[Athlete] = []
    for pos, raw in enumerate(rows):
        if not isinstance(raw, dict):
            continue
        out.append(_athlete_from_row(raw, pos))
    return out


def _athlete_from_row(raw: dict[str, Any], pos: int) -> Athlete:
    name = clean_space(pick(raw, ("name", "athlete_name", "姓名", "队员姓名", "队员", "member_name")))
    aid = clean_space(pick(raw, ("athlete_id", "athleteid", "id", "member_id", "编号", "队员编号", "队员id")))
    if not aid:
        aid = name or f"ATH{pos + 1:03d}"
    if not name:
        name = clean_space(pick(raw, ("name", "姓名"), aid))
    seat = clean_space(pick(raw, ("seat", "seat_label", "position", "艇位", "位置", "座位")))
    seat_id = clean_space(pick(raw, ("seat_id", "seatid", "position_id", "code", "艇位编号", "位置编号")))
    if not seat_id:
        seat_id = seat
    aliases = [name, aid] + _aliases_from_row(raw)
    seat_aliases = _seat_variants(seat) + _seat_aliases_from_row(raw)
    if seat_id:
        seat_aliases.extend(_seat_variants(seat_id))
    return Athlete(
        athlete_id=aid,
        name=name or aid,
        seat=seat or None,
        seat_id=seat_id or None,
        aliases=[x for x in dict.fromkeys(aliases) if x],
        seat_aliases=[x for x in dict.fromkeys(seat_aliases) if x],
        raw={str(k): v for k, v in raw.items()},
    )


def _parse_roster_mapping(obj: dict[str, Any]) -> list[Athlete]:
    out: list[Athlete] = []
    # {"阿海": {"id": "A01", "seat": "右二"}} 或 {"阿海": "A01"}
    for pos, (key, value) in enumerate(obj.items()):
        if isinstance(value, dict):
            raw = dict(value)
            raw.setdefault("name", key)
            out.append(_athlete_from_row(raw, pos))
        elif isinstance(value, str):
            raw = {"name": key, "id": value}
            out.append(_athlete_from_row(raw, pos))
        elif isinstance(value, list):
            raw = {"name": key, "aliases": value}
            out.append(_athlete_from_row(raw, pos))
    return out


def _merge_position_map(athletes: list[Athlete], mapping: Any) -> None:
    if not mapping:
        return
    by_id = {a.athlete_id: a for a in athletes}
    by_name = {a.name: a for a in athletes}
    items: list[tuple[Any, Any]]
    if isinstance(mapping, dict):
        index = _key_index(mapping)
        # 包装在 athletes/seats/positions 等键下。
        for name in ("seat_map", "position_map", "seats", "positions", "aliases", "map", "艇位", "称谓"):
            key = normalize_key(name)
            if key in index and isinstance(index[key], dict):
                mapping = index[key]
                break
        items = list(mapping.items())
    elif isinstance(mapping, list):
        items = []
        for row in mapping:
            if not isinstance(row, dict):
                continue
            alias = clean_space(pick(row, ("alias", "seat", "position", "称谓", "艇位", "位置", "label")))
            target = clean_space(pick(row, ("athlete_id", "athlete", "id", "队员", "队员id", "name")))
            seat = clean_space(pick(row, ("seat_id", "seat", "position", "艇位", "位置")))
            items.append((alias, {"athlete_id": target, "seat": seat or alias}))
    else:
        return
    for alias, target in items:
        alias_s = clean_space(alias)
        athlete_id = ""
        seat = ""
        extra_aliases: list[str] = []
        if isinstance(target, dict):
            athlete_id = clean_space(pick(target, ("athlete_id", "athlete", "id", "队员", "队员id", "name")))
            seat = clean_space(pick(target, ("seat", "seat_id", "position", "艇位", "位置", "label")))
            extra_aliases = _as_list(pick(target, ("aliases", "alias", "别名"), []))
        else:
            athlete_id = clean_space(target)
        athlete = by_id.get(athlete_id) or by_name.get(athlete_id)
        if athlete is None and athlete_id:
            athlete = Athlete(athlete_id=athlete_id, name=athlete_id, seat=seat or None, seat_id=seat or None)
            athletes.append(athlete)
            by_id[athlete_id] = athlete
            by_name[athlete.name] = athlete
        if athlete is None:
            # 可能是 {"右二": "阿海"}。
            athlete = by_id.get(alias_s) or by_name.get(alias_s)
            if athlete is None:
                athlete = Athlete(athlete_id=alias_s, name=alias_s, seat=alias_s, seat_id=alias_s)
                athletes.append(athlete)
                by_id[alias_s] = athlete
                by_name[alias_s] = athlete
            athlete.seat_aliases.append(alias_s)
            continue
        if seat:
            athlete.seat = athlete.seat or seat
            athlete.seat_id = athlete.seat_id or seat
        athlete.seat_aliases.extend(_seat_variants(alias_s))
        for extra in extra_aliases:
            if clean_space(extra):
                athlete.seat_aliases.append(clean_space(extra))


def _dedupe_athletes(athletes: list[Athlete]) -> list[Athlete]:
    merged: dict[str, Athlete] = {}
    for athlete in athletes:
        key = athlete.athlete_id
        if key not in merged:
            merged[key] = athlete
            continue
        target = merged[key]
        target.seat = target.seat or athlete.seat
        target.seat_id = target.seat_id or athlete.seat_id
        target.aliases = list(dict.fromkeys(target.aliases + athlete.aliases))
        target.seat_aliases = list(dict.fromkeys(target.seat_aliases + athlete.seat_aliases))
    return list(merged.values())


def resolve_manifest_path(base: Path, value: Any) -> list[Path]:
    if isinstance(value, list):
        return [resolve_manifest_path(base, v)[0] for v in value if v]
    text = clean_space(value)
    if not text:
        return []
    path = Path(text)
    if not path.is_absolute():
        path = base / path
    return [path]


def discover_inputs(input_dir: str | Path, explicit_records: Iterable[str] = (),
                    explicit_annotations: Iterable[str] = (), explicit_roster: Iterable[str] = (),
                    explicit_positions: Iterable[str] = ()) -> dict[str, list[Path]]:
    base = Path(input_dir)
    result: dict[str, list[Path]] = {
        "records": [Path(p) for p in explicit_records],
        "annotations": [Path(p) for p in explicit_annotations],
        "roster": [Path(p) for p in explicit_roster],
        "positions": [Path(p) for p in explicit_positions],
    }
    manifest_path = base / "manifest.json"
    if manifest_path.exists():
        manifest = read_any(manifest_path)
        if isinstance(manifest, dict):
            index = _key_index(manifest)
            aliases = {
                "records": ("records", "record", "训练记录", "记录"),
                "annotations": ("annotations", "annotation", "labels", "gold", "人工标注", "标注"),
                "roster": ("roster", "athletes", "members", "名册", "队员", "人员"),
                "positions": ("positions", "seat_map", "seat_aliases", "艇位", "称谓"),
            }
            for kind, names in aliases.items():
                if result[kind]:
                    continue
                for name in names:
                    key = normalize_key(name)
                    if key in index:
                        result[kind] = resolve_manifest_path(base, index[key])
                        break
    if not any(result.values()):
        candidates = [
            p for p in base.iterdir()
            if p.is_file() and p.name not in {"manifest.json"} and p.suffix.lower() not in {".db", ".sqlite3", ".sqlite"}
        ]
    else:
        candidates = []
    # 已显式给出 records 时也允许其余类型自动发现。
    if result["records"] and not (result["annotations"] or result["roster"] or result["positions"]):
        candidates = [
            p for p in base.iterdir()
            if p.is_file() and p.name not in {"manifest.json"} and p.suffix.lower() not in {".db", ".sqlite3", ".sqlite"}
        ]
    for path in candidates:
        name = normalize_key(path.name)
        if result["annotations"] and path in result["annotations"]:
            continue
        if any(x in name for x in ("annotat", "label", "gold", "标注", "人工", "样本")):
            result["annotations"].append(path)
        elif any(x in name for x in ("roster", "athlet", "member", "名册", "队员", "人员")):
            if any(x in name for x in ("position", "seat", "艇位", "称谓")):
                result["positions"].append(path)
            else:
                result["roster"].append(path)
        elif any(x in name for x in ("position", "seat", "艇位", "称谓")):
            result["positions"].append(path)
        else:
            try:
                obj = read_any(path)
                rows = _container_rows(obj)
                if rows and any(isinstance(r, dict) and _row_has_text(r) for r in rows[:10]):
                    result["records"].append(path)
            except Exception:
                continue
    if not result["records"]:
        # 无文件名线索时，挑最大的含文本文件作为记录集。
        for path in candidates:
            try:
                obj = read_any(path)
                rows = _container_rows(obj)
                if rows and any(isinstance(r, dict) and _row_has_text(r) for r in rows[:20]):
                    result["records"].append(path)
            except Exception:
                continue
    for key in result:
        result[key] = list(dict.fromkeys(result[key]))
    return result


def load_dataset(input_dir: str | Path, records_paths: Iterable[str] = (),
                 annotation_paths: Iterable[str] = (), roster_paths: Iterable[str] = (),
                 position_paths: Iterable[str] = ()) -> tuple[list[Record], list[AnnotationEvent], list[Athlete], dict[str, list[Path]]]:
    paths = discover_inputs(input_dir, records_paths, annotation_paths, roster_paths, position_paths)
    if not paths["records"]:
        raise FileNotFoundError(f"在 {input_dir} 中没有找到训练记录文件")
    records = load_records(paths["records"])
    annotations = load_annotations(paths["annotations"]) if paths["annotations"] else []
    athletes = load_roster(paths["roster"], paths["positions"]) if (paths["roster"] or paths["positions"]) else []
    return records, annotations, athletes, paths

