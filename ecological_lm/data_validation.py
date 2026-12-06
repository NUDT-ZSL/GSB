from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from .config import CATEGORY_FILES, CATEGORY_KEYS, CATEGORY_NAMES, read_json, write_json
from .tokenizer import DomainTokenizer


def _record_error(
    errors: list[dict],
    path: Path,
    line_number: int,
    sample_id: object,
    field: str,
    code: str,
    message: str,
    value: object = None,
) -> None:
    errors.append(
        {
            "file": str(path),
            "line": line_number,
            "sample_id": sample_id,
            "field": field,
            "code": code,
            "message": message,
            "value": value,
        }
    )


def validate_record(
    record: object,
    path: Path,
    line_number: int,
    schema: dict,
    errors: list[dict],
) -> str | None:
    if not isinstance(record, dict):
        _record_error(errors, path, line_number, None, "<record>", "not_object", "记录必须是 JSON 对象")
        return None

    sample_id = record.get("sample_id")
    record_type = record.get("record_type")
    if record_type not in schema["record_types"]:
        _record_error(
            errors,
            path,
            line_number,
            sample_id,
            "record_type",
            "invalid_record_type",
            "record_type 不在给定记录类型词表中",
            record_type,
        )
        return None

    type_schema = schema["record_types"][record_type]
    for field in type_schema["required_fields"]:
        if field not in record:
            _record_error(
                errors,
                path,
                line_number,
                sample_id,
                field,
                "missing_field",
                f"{CATEGORY_NAMES[record_type]}记录缺少必填字段 {field}",
            )

    if "plot_id" in record:
        plot_id = record["plot_id"]
        if not isinstance(plot_id, str) or not re.fullmatch(schema["plot_id_pattern"], plot_id):
            _record_error(
                errors,
                path,
                line_number,
                sample_id,
                "plot_id",
                "invalid_plot_id",
                "样地编号不符合 EP-四位数字格式或不在词表约束内",
                plot_id,
            )

    if "sample_id" in record and not isinstance(record["sample_id"], str):
        _record_error(
            errors, path, line_number, sample_id, "sample_id", "invalid_type", "sample_id 必须是字符串", record["sample_id"]
        )

    if "text" in record:
        text = record["text"]
        if not isinstance(text, str) or not text.strip():
            _record_error(
                errors,
                path,
                line_number,
                sample_id,
                "text",
                "invalid_text",
                "text 必须是非空字符串",
                text,
            )

    if "vegetation_terms" in record:
        terms = record["vegetation_terms"]
        if not isinstance(terms, list) or not terms:
            _record_error(
                errors,
                path,
                line_number,
                sample_id,
                "vegetation_terms",
                "invalid_terms",
                "vegetation_terms 必须是非空列表",
                terms,
            )
        else:
            allowed_terms = set(schema["vegetation_terms"])
            for index, term in enumerate(terms):
                if term not in allowed_terms:
                    _record_error(
                        errors,
                        path,
                        line_number,
                        sample_id,
                        f"vegetation_terms[{index}]",
                        "out_of_vocabulary",
                        "植被术语不在给定词表中",
                        term,
                    )
            if len(terms) != len(set(terms)):
                _record_error(
                    errors,
                    path,
                    line_number,
                    sample_id,
                    "vegetation_terms",
                    "duplicate_terms",
                    "植被术语列表存在重复项",
                    terms,
                )

    if "restoration_stage" in record:
        stage = record["restoration_stage"]
        if stage not in set(schema["restoration_stages"]):
            _record_error(
                errors,
                path,
                line_number,
                sample_id,
                "restoration_stage",
                "out_of_vocabulary",
                "恢复阶段不在给定词表中",
                stage,
            )

    return record_type


def load_valid_jsonl(
    path: Path,
    schema: dict,
    errors: list[dict],
) -> list[tuple[int, dict]]:
    valid: list[tuple[int, dict]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                _record_error(
                    errors,
                    path,
                    line_number,
                    None,
                    "<json>",
                    "invalid_json",
                    f"JSON 解析失败: {exc.msg}",
                )
                continue
            before = len(errors)
            record_type = validate_record(record, path, line_number, schema, errors)
            if record_type is not None and len(errors) == before:
                valid.append((line_number, record))
    return valid


def _summarize_records(
    records: list[tuple[int, dict]],
    category: str,
    tokenizer: DomainTokenizer,
    schema: dict,
) -> dict:
    token_count = 0
    term_counts: Counter[str] = Counter()
    stage_counts: Counter[str] = Counter()
    for _, record in records:
        token_count += len(tokenizer.tokenize(record["text"]))
        for term in record.get("vegetation_terms", []):
            if term in set(schema["vegetation_terms"]):
                term_counts[term] += 1
        stage = record.get("restoration_stage")
        if stage in set(schema["restoration_stages"]):
            stage_counts[stage] += 1
    return {
        "category": category,
        "label": CATEGORY_NAMES[category],
        "records": len(records),
        "token_count": token_count,
        "vegetation_term_occurrences": dict(sorted(term_counts.items())),
        "restoration_stage_occurrences": dict(sorted(stage_counts.items())),
    }


def validate_bundle(
    data_dir: str | Path,
    artifact_dir: str | Path,
    tokenizer_path: str | Path | None = None,
) -> dict:
    data_dir = Path(data_dir)
    artifact_dir = Path(artifact_dir)
    schema = read_json(data_dir / "configs" / "schema.json")
    tokenizer_file = Path(tokenizer_path) if tokenizer_path else data_dir / "configs" / "tokenizer_vocab.json"
    tokenizer = DomainTokenizer.load(tokenizer_file)

    errors: list[dict] = []
    corpus_by_type: dict[str, list[tuple[int, dict]]] = {}
    for category in CATEGORY_KEYS:
        corpus_by_type[category] = load_valid_jsonl(
            data_dir / "corpus" / CATEGORY_FILES[category],
            schema,
            errors,
        )
    validation_records = load_valid_jsonl(
        data_dir / "validation" / "domain_validation.jsonl",
        schema,
        errors,
    )

    categories: dict[str, dict] = {}
    total_tokens = 0
    total_records = 0
    for category in CATEGORY_KEYS:
        summary = _summarize_records(corpus_by_type[category], category, tokenizer, schema)
        categories[category] = summary
        total_tokens += summary["token_count"]
        total_records += summary["records"]

    validation_by_type = defaultdict(list)
    for item in validation_records:
        validation_by_type[item[1]["record_type"]].append(item)
    validation_summary = {
        category: _summarize_records(validation_by_type[category], category, tokenizer, schema)
        for category in CATEGORY_KEYS
    }

    report = {
        "status": "ok" if not errors else "error",
        "seed_schema": {
            "record_types": list(CATEGORY_KEYS),
            "vegetation_term_count": len(schema["vegetation_terms"]),
            "restoration_stage_count": len(schema["restoration_stages"]),
        },
        "error_count": len(errors),
        "errors": errors,
        "corpus": {
            "total_records": total_records,
            "total_tokens": total_tokens,
            "by_type": categories,
        },
        "validation": {
            "total_records": len(validation_records),
            "by_type": validation_summary,
        },
    }
    write_json(artifact_dir / "data_validation.json", report)
    write_json(
        artifact_dir / "load_errors.json",
        {"errors": errors, "error_count": len(errors)},
    )
    return report
