from __future__ import annotations

import csv
import io
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .models import Annotation, CatalogEntry, DictionaryEntry, Sense, TextRecord
from .textutil import split_list


def read_utf8(path: str) -> str:
    raw = Path(path).read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _first(mapping: Dict[str, Any], names: Sequence[str], default: Any = None) -> Any:
    for name in names:
        if name in mapping and mapping[name] is not None:
            return mapping[name]
    return default


def _read_json_or_jsonl(path: str) -> Any:
    text = read_utf8(path).strip()
    if not text:
        return []
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        rows = []
        for line_number, line in enumerate(text.splitlines(), start=1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_number}: invalid JSONL: {exc}") from exc
        return rows


def _looks_like_json_text(text: str, suffix: str) -> bool:
    stripped = text.lstrip()
    if not stripped:
        return False
    if suffix in (".json", ".jsonl", ".ndjson"):
        return True
    if stripped.startswith("{"):
        return True
    if stripped.startswith("["):
        try:
            json.loads(stripped)
            return True
        except json.JSONDecodeError:
            return False
    return False


def _delimiter_for(path: str, text: str) -> Optional[str]:
    suffix = Path(path).suffix.lower()
    if suffix == ".tsv":
        return "\t"
    if suffix == ".csv":
        return ","
    sample = "\n".join(text.splitlines()[:5])
    if "\t" in sample:
        return "\t"
    if "," in sample and re.search(r'"[^"]+,[^"]+"', sample):
        return ","
    return None


def _read_table(path: str) -> List[Dict[str, str]]:
    text = read_utf8(path)
    delimiter = _delimiter_for(path, text)
    if delimiter is None:
        return []
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    if not reader.fieldnames:
        return []
    return [{str(key).strip(): (value or "").strip() for key, value in row.items()} for row in reader]


def _payload_list(payload: Any, keys: Sequence[str]) -> List[Any]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in keys:
            value = payload.get(key)
            if isinstance(value, list):
                return value
            if isinstance(value, dict):
                return list(value.values())
        return [payload]
    return []


def _record_from_mapping(
    raw: Dict[str, Any],
    fallback_id: str,
    source: str,
) -> Optional[TextRecord]:
    record_id = _first(
        raw,
        ("record_id", "recordId", "id", "编号", "记录编号", "色片编号", "sample_id"),
        fallback_id,
    )
    text = _first(
        raw,
        ("text", "content", "正文", "记录", "记录文本", "note", "description", "body"),
        "",
    )
    if not str(text).strip():
        return None
    actual_source = str(_first(raw, ("source", "来源", "document", "doc_type"), source))
    return TextRecord(str(record_id).strip(), actual_source, str(text))


def _parse_plain_text_records(text: str, source: str) -> List[TextRecord]:
    lines = text.splitlines()
    header_re = re.compile(
        r"^\s*(?:#{1,6}\s*)?(?:\[([^\]]+)\]|([A-Za-z0-9][A-Za-z0-9._/-]*))\s*$"
    )
    labelled_re = re.compile(
        r"^\s*(?:记录编号|色片编号|编号|record[_ ]?id|id)\s*[:：]\s*([^\s]+)\s*$",
        re.IGNORECASE,
    )
    inline_re = re.compile(r"^\s*\[([^\]]+)\]\s*(.*)$")
    tab_re = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._/-]*)\s*[\t|]\s*(.*)$")

    records: List[TextRecord] = []
    current_id: Optional[str] = None
    current_lines: List[str] = []

    def flush() -> None:
        nonlocal current_id, current_lines
        if current_id is not None:
            body = "\n".join(current_lines).strip()
            if body:
                records.append(TextRecord(current_id, source, body))
        current_id = None
        current_lines = []

    for line_number, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped:
            if current_id is not None:
                current_lines.append("")
            continue

        match = inline_re.match(line)
        if match:
            flush()
            current_id = match.group(1).strip()
            if match.group(2).strip():
                current_lines.append(match.group(2).strip())
            continue

        match = header_re.match(line)
        if match:
            flush()
            current_id = (match.group(1) or match.group(2)).strip()
            continue

        match = labelled_re.match(line)
        if match:
            flush()
            current_id = match.group(1).strip()
            continue

        match = tab_re.match(line)
        if match:
            flush()
            records.append(TextRecord(match.group(1), source, match.group(2).strip()))
            continue

        if current_id is None:
            current_id = f"{source.upper()}-{line_number:04d}"
        current_lines.append(line.rstrip())

    flush()
    return records


def load_text_records(path: Optional[str], source: str) -> List[TextRecord]:
    if not path or not os.path.exists(path):
        return []
    suffix = Path(path).suffix.lower()
    text = read_utf8(path)
    if _looks_like_json_text(text, suffix):
        payload = _read_json_or_jsonl(path)
        records: List[TextRecord] = []
        if isinstance(payload, dict):
            for key in ("records", "items", "data", "记录", "repair_records", "drawing_notes"):
                candidate = payload.get(key)
                if isinstance(candidate, list):
                    payload = candidate
                    break
                if isinstance(candidate, dict):
                    payload = [
                        {"record_id": record_id, "text": record_text}
                        for record_id, record_text in candidate.items()
                    ]
                    break
            else:
                if _first(payload, ("record_id", "id", "text", "content", "正文")) is not None:
                    payload = [payload]
                else:
                    payload = [
                        {"record_id": record_id, "text": record_text}
                        for record_id, record_text in payload.items()
                    ]
        for idx, raw in enumerate(_payload_list(payload, ()), start=1):
            if isinstance(raw, str):
                raw = {"record_id": f"{source.upper()}-{idx:04d}", "text": raw}
            if isinstance(raw, dict):
                record = _record_from_mapping(raw, f"{source.upper()}-{idx:04d}", source)
                if record is not None:
                    records.append(record)
        return records

    rows = _read_table(path)
    if rows and any(
        key in rows[0]
        for key in ("record_id", "id", "编号", "记录编号", "text", "content", "正文")
    ):
        records = []
        for idx, row in enumerate(rows, start=1):
            record = _record_from_mapping(row, f"{source.upper()}-{idx:04d}", source)
            if record is not None:
                records.append(record)
        return records

    return _parse_plain_text_records(text, source)


def _sense_from_raw(raw: Any, entry_id: str, reference: str) -> Optional[Sense]:
    if isinstance(raw, str):
        raw = {"expansion": raw}
    if not isinstance(raw, dict):
        return None
    expansion = _first(
        raw,
        ("expansion", "full", "full_form", "canonical", "meaning", "展开", "规范全称", "全称"),
        "",
    )
    if not str(expansion).strip():
        return None
    domain = str(_first(raw, ("domain", "scope", "category", "语境", "领域", "用途"), "")).strip()
    context_terms = split_list(
        _first(
            raw,
            (
                "context_terms",
                "context_words",
                "cues",
                "keywords",
                "context_keywords",
                "上下文词",
                "语境词",
                "触发词",
            ),
            [],
        )
    )
    section_terms = split_list(
        _first(raw, ("section_terms", "section_words", "章节词", "段落词"), [])
    )
    prior_raw = _first(raw, ("prior", "weight", "score", "先验"), 1.0)
    try:
        prior = float(prior_raw)
    except (TypeError, ValueError):
        prior = 1.0
    catalog_ids = split_list(_first(raw, ("catalog_ids", "catalog_entry_ids", "目录编号"), []))
    sense_ref = str(_first(raw, ("reference", "evidence", "依据", "词典出处"), reference) or "")
    known_keys = {
        "expansion",
        "full",
        "full_form",
        "canonical",
        "meaning",
        "展开",
        "规范全称",
        "全称",
        "domain",
        "scope",
        "category",
        "语境",
        "领域",
        "用途",
        "context_terms",
        "context_words",
        "cues",
        "keywords",
        "context_keywords",
        "上下文词",
        "语境词",
        "触发词",
        "section_terms",
        "section_words",
        "章节词",
        "段落词",
        "prior",
        "weight",
        "score",
        "先验",
        "catalog_ids",
        "catalog_entry_ids",
        "目录编号",
        "reference",
        "evidence",
        "依据",
        "词典出处",
    }
    metadata = {key: value for key, value in raw.items() if key not in known_keys}
    return Sense(
        expansion=str(expansion).strip(),
        domain=domain,
        context_terms=context_terms,
        section_terms=section_terms,
        prior=prior,
        catalog_ids=catalog_ids,
        entry_id=entry_id,
        reference=sense_ref,
        metadata=metadata,
    )


def _dict_entry_from_raw(raw: Dict[str, Any], index: int) -> Optional[DictionaryEntry]:
    abbreviation = _first(
        raw,
        ("abbreviation", "abbr", "short", "short_form", "缩写", "缩略语", "简称"),
        "",
    )
    if not str(abbreviation).strip():
        return None
    entry_id = str(
        _first(raw, ("entry_id", "id", "词典条目编号", "dict_id"), f"ABBR-{index:04d}")
    ).strip()
    aliases = split_list(_first(raw, ("aliases", "variants", "variant", "异体", "写法"), []))
    reference = str(
        _first(raw, ("reference", "evidence", "source", "词典出处", "依据"), "缩略语词典")
    )
    senses_raw = _first(
        raw,
        ("senses", "meanings", "expansions", "definitions", "释义", "展开式"),
        None,
    )
    if senses_raw is None and any(
        key in raw
        for key in ("expansion", "full", "full_form", "展开", "规范全称", "全称")
    ):
        senses_raw = [raw]
    if isinstance(senses_raw, dict):
        senses_raw = list(senses_raw.values())
    if not isinstance(senses_raw, list):
        senses_raw = []
    senses = [
        sense
        for sense in (_sense_from_raw(item, entry_id, reference) for item in senses_raw)
        if sense is not None
    ]
    if not senses:
        return None
    note = str(_first(raw, ("note", "notes", "说明", "备注"), ""))
    known_keys = {
        "abbreviation",
        "abbr",
        "short",
        "short_form",
        "缩写",
        "缩略语",
        "简称",
        "entry_id",
        "id",
        "词典条目编号",
        "dict_id",
        "aliases",
        "variants",
        "variant",
        "异体",
        "写法",
        "reference",
        "evidence",
        "source",
        "词典出处",
        "依据",
        "senses",
        "meanings",
        "expansions",
        "definitions",
        "释义",
        "展开式",
        "expansion",
        "full",
        "full_form",
        "展开",
        "规范全称",
        "全称",
        "note",
        "notes",
        "说明",
        "备注",
    }
    metadata = {key: value for key, value in raw.items() if key not in known_keys}
    metadata["reference"] = reference
    return DictionaryEntry(
        entry_id=entry_id,
        abbreviation=str(abbreviation).strip(),
        aliases=aliases,
        senses=senses,
        note=note,
        metadata=metadata,
    )


def load_dictionary(path: Optional[str]) -> List[DictionaryEntry]:
    if not path or not os.path.exists(path):
        return []
    suffix = Path(path).suffix.lower()
    text = read_utf8(path).strip()
    raws: List[Any] = []
    if _looks_like_json_text(text, suffix):
        payload = _read_json_or_jsonl(path)
        if isinstance(payload, dict) and not any(
            key in payload for key in ("abbreviation", "abbr", "缩写", "expansions")
        ):
            for key in ("entries", "abbreviations", "dictionary", "lexicon", "缩略语", "词典"):
                value = payload.get(key)
                if isinstance(value, list):
                    raws = value
                    break
                if isinstance(value, dict):
                    raws = [
                        (
                            dict(item, abbreviation=abbr_key)
                            if isinstance(item, dict)
                            else {"abbreviation": abbr_key, "expansion": item}
                        )
                        for abbr_key, item in value.items()
                    ]
                    break
            if not raws:
                mapping_like = all(isinstance(value, (dict, list, str)) for value in payload.values())
                if mapping_like:
                    for abbr_key, item in payload.items():
                        items = item if isinstance(item, list) else [item]
                        for subitem in items:
                            if isinstance(subitem, dict):
                                raws.append(dict(subitem, abbreviation=abbr_key))
                            else:
                                raws.append({"abbreviation": abbr_key, "expansion": subitem})
                else:
                    raws = [payload]
        else:
            raws = _payload_list(payload, ("entries", "abbreviations", "dictionary"))
    else:
        rows = _read_table(path)
        if rows:
            grouped: Dict[str, Dict[str, Any]] = {}
            for row in rows:
                abbreviation = _first(
                    row,
                    ("abbreviation", "abbr", "short", "缩写", "缩略语", "简称"),
                    "",
                )
                if not abbreviation:
                    continue
                key = str(abbreviation)
                target = grouped.setdefault(
                    key,
                    {
                        "abbreviation": key,
                        "entry_id": _first(row, ("entry_id", "id", "条目编号"), f"ABBR-{len(grouped)+1:04d}"),
                        "aliases": split_list(_first(row, ("aliases", "variants", "异体", "写法"), [])),
                        "senses": [],
                    },
                )
                sense = _sense_from_raw(row, str(target["entry_id"]), "缩略语词典")
                if sense is not None:
                    target["senses"].append(sense.to_dict())
            raws = list(grouped.values())
        else:
            raws = []
            for line in text.splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = re.split(r"\t|\s*\|\s*", line, maxsplit=5)
                if len(parts) >= 2:
                    raws.append(
                        {
                            "abbreviation": parts[0],
                            "expansion": parts[1],
                            "domain": parts[2] if len(parts) > 2 else "",
                            "context_terms": parts[3] if len(parts) > 3 else "",
                            "aliases": parts[4] if len(parts) > 4 else "",
                        }
                    )
    entries: List[DictionaryEntry] = []
    for index, raw in enumerate(raws, start=1):
        if not isinstance(raw, dict):
            continue
        entry = _dict_entry_from_raw(raw, index)
        if entry is not None:
            entries.append(entry)
    return entries


def _catalog_entry_from_raw(raw: Dict[str, Any], index: int) -> Optional[CatalogEntry]:
    code = _first(
        raw,
        ("code", "chip_code", "color_chip_id", "id", "编号", "色片编号", "代号"),
        "",
    )
    canonical = _first(
        raw,
        ("canonical_name", "name", "full_name", "title", "釉色", "色片名称", "规范名称"),
        "",
    )
    if not str(code).strip() and not str(canonical).strip():
        return None
    if not str(canonical).strip():
        canonical = code
    if not str(code).strip():
        code = canonical
    entry_id = str(
        _first(raw, ("entry_id", "catalog_id", "目录条目编号"), f"CAT-{index:04d}")
    ).strip()
    aliases = split_list(_first(raw, ("aliases", "variants", "异体", "写法", "别名"), []))
    terms = split_list(
        _first(raw, ("terms", "keywords", "context_terms", "工艺术语", "术语"), [])
    )
    record_ids = split_list(filter_values(raw, ("record_ids", "records", "related_record_ids", "关联记录编号")))
    known = {
        "code",
        "chip_code",
        "color_chip_id",
        "id",
        "编号",
        "色片编号",
        "代号",
        "canonical_name",
        "name",
        "full_name",
        "title",
        "釉色",
        "色片名称",
        "规范名称",
        "entry_id",
        "catalog_id",
        "目录条目编号",
        "aliases",
        "variants",
        "异体",
        "写法",
        "别名",
        "terms",
        "keywords",
        "context_terms",
        "工艺术语",
        "术语",
        "record_ids",
        "records",
        "related_record_ids",
        "关联记录编号",
    }
    metadata = {key: value for key, value in raw.items() if key not in known}
    return CatalogEntry(
        entry_id=entry_id,
        code=str(code).strip(),
        canonical_name=str(canonical).strip(),
        aliases=aliases,
        terms=terms,
        record_ids=record_ids,
        metadata=metadata,
    )


def filter_values(mapping: Dict[str, Any], names: Sequence[str]) -> Any:
    return _first(mapping, names, [])


def load_catalog(path: Optional[str]) -> List[CatalogEntry]:
    if not path or not os.path.exists(path):
        return []
    suffix = Path(path).suffix.lower()
    text = read_utf8(path).strip()
    raws: List[Any] = []
    if _looks_like_json_text(text, suffix):
        payload = _read_json_or_jsonl(path)
        if isinstance(payload, dict):
            for key in ("entries", "catalog", "color_chips", "glazes", "目录", "色片目录"):
                value = payload.get(key)
                if isinstance(value, list):
                    raws = value
                    break
                if isinstance(value, dict):
                    raws = [
                        (
                            dict(item, code=code_key)
                            if isinstance(item, dict)
                            else {"code": code_key, "name": item}
                        )
                        for code_key, item in value.items()
                    ]
                    break
            if not raws:
                if any(key in payload for key in ("code", "name", "canonical_name", "编号")):
                    raws = [payload]
                else:
                    raws = [
                        (
                            dict(item, code=code_key)
                            if isinstance(item, dict)
                            else {"code": code_key, "name": item}
                        )
                        for code_key, item in payload.items()
                    ]
        else:
            raws = _payload_list(payload, ("entries", "catalog", "color_chips"))
    else:
        rows = _read_table(path)
        raws = rows
        if not rows:
            split_rows: List[Dict[str, str]] = []
            for line in text.splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = re.split(r"\t|\s*\|\s*", line, maxsplit=3)
                if len(parts) >= 2:
                    split_rows.append(
                        {
                            "code": parts[0],
                            "name": parts[1],
                            "terms": parts[2] if len(parts) > 2 else "",
                            "record_ids": parts[3] if len(parts) > 3 else "",
                        }
                    )
            raws = split_rows
    entries: List[CatalogEntry] = []
    for index, raw in enumerate(raws, start=1):
        if not isinstance(raw, dict):
            continue
        entry = _catalog_entry_from_raw(raw, index)
        if entry is not None:
            entries.append(entry)
    return entries


def load_annotations(path: Optional[str]) -> List[Annotation]:
    if not path or not os.path.exists(path):
        return []
    suffix = Path(path).suffix.lower()
    text = read_utf8(path).strip()
    raws: List[Any] = []
    if _looks_like_json_text(text, suffix):
        payload = _read_json_or_jsonl(path)
        if isinstance(payload, dict):
            for key in ("annotations", "samples", "gold", "标注", "样本"):
                value = payload.get(key)
                if isinstance(value, list):
                    raws = value
                    break
            if not raws and any(
                key in payload
                for key in ("record_id", "abbreviation", "correct_expansion", "expected", "正确展开")
            ):
                raws = [payload]
        else:
            raws = _payload_list(payload, ("annotations", "samples", "gold"))
    else:
        raws = _read_table(path)
        if not raws:
            for line in text.splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = re.split(r"\t|\s*\|\s*", line, maxsplit=5)
                if len(parts) >= 4:
                    raws.append(
                        {
                            "record_id": parts[0],
                            "source": parts[1],
                            "abbreviation": parts[2],
                            "correct_expansion": parts[3],
                            "start": parts[4] if len(parts) > 4 else "",
                            "context": parts[5] if len(parts) > 5 else "",
                        }
                    )

    annotations: List[Annotation] = []
    for index, raw in enumerate(raws, start=1):
        if not isinstance(raw, dict):
            continue
        record_id = _first(raw, ("record_id", "recordId", "id", "记录编号", "色片编号"), "")
        abbreviation = _first(
            raw,
            ("abbreviation", "abbr", "surface", "缩写", "缩略语", "原始写法"),
            "",
        )
        correct = _first(
            raw,
            (
                "correct_expansion",
                "gold_expansion",
                "expected",
                "correct",
                "正确展开",
                "展开",
                "规范全称",
            ),
            "",
        )
        if not record_id or not abbreviation or not correct:
            continue
        start_raw = _first(raw, ("start", "start_offset", "char_start", "起始偏移"), None)
        end_raw = _first(raw, ("end", "end_offset", "char_end", "结束偏移"), None)
        occurrence_raw = _first(raw, ("occurrence_index", "occurrence", "出现序号"), None)
        try:
            start = int(start_raw) if start_raw not in (None, "") else None
        except (TypeError, ValueError):
            start = None
        try:
            end = int(end_raw) if end_raw not in (None, "") else None
        except (TypeError, ValueError):
            end = None
        try:
            occurrence_index = (
                int(occurrence_raw) if occurrence_raw not in (None, "") else None
            )
        except (TypeError, ValueError):
            occurrence_index = None
        source = _first(raw, ("source", "来源", "document"), None)
        annotations.append(
            Annotation(
                annotation_id=str(
                    _first(raw, ("annotation_id", "id", "标注编号"), f"ANN-{index:04d}")
                ),
                record_id=str(record_id),
                abbreviation=str(abbreviation),
                correct_expansion=str(correct),
                source=str(source) if source is not None else None,
                start=start,
                end=end,
                occurrence_index=occurrence_index,
                context=str(_first(raw, ("context", "语境", "片段", "snippet"), "")),
                metadata=dict(raw),
            )
        )
    return annotations
