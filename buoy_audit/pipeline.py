"""Batch processing, artifact writing and reproducibility verification."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .evaluation import audit_statement_truth, evaluate_verdicts
from .extract import extract_statements
from .judge import judge_sentence
from .models import BusinessError, CHANNEL_LABELS, VERDICT_LABELS
from .readings import aggregate_window, validate_window


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise BusinessError(
                "E_INVALID_SAMPLE_FILE",
                f"{path.name} 第 {line_number} 行不是有效 JSON: {exc.msg}",
            ) from exc
        if not isinstance(row, dict):
            raise BusinessError(
                "E_INVALID_SAMPLE_FILE",
                f"{path.name} 第 {line_number} 行不是 JSON 对象",
            )
        rows.append(row)
    return rows


def load_samples(sample_dir: Path) -> tuple[
    list[dict[str, Any]], dict[str, Any], dict[str, dict[str, Any]]
]:
    logs = _read_jsonl(sample_dir / "log_sentences.jsonl")
    readings = json.loads(
        (sample_dir / "sensor_windows.json").read_text(encoding="utf-8")
    )
    annotations_rows = _read_jsonl(sample_dir / "annotations.jsonl")
    annotations = {
        row["sentence_id"]: row
        for row in annotations_rows
        if isinstance(row, dict) and "sentence_id" in row
    }
    return logs, readings, annotations


def _sentence_id(log_item: dict[str, Any], index: int) -> str:
    value = log_item.get("sentence_id", log_item.get("id"))
    return str(value) if value is not None else f"S{index + 1:03d}"


def _process_one(
    log_item: dict[str, Any],
    index: int,
    readings_doc: dict[str, Any],
) -> dict[str, Any]:
    sentence_id = _sentence_id(log_item, index)
    text = log_item.get("text", "")
    if not isinstance(text, str) or not text.strip():
        raise BusinessError("E_EMPTY_SENTENCE", "句子为空，无法抽取测值陈述")

    _start, _end, samples = validate_window(log_item, readings_doc)
    statements = extract_statements(text)
    evidence = aggregate_window(samples, [item.channel for item in statements])
    judgment = judge_sentence(statements, evidence)

    return {
        "sentence_id": sentence_id,
        "sentence_index": index,
        "text": text,
        "window_id": log_item.get("window_id"),
        "window_start": log_item.get("window_start"),
        "window_end": log_item.get("window_end"),
        "statements": [item.to_dict() for item in statements],
        "evidence": {
            channel: item.to_dict() for channel, item in evidence.items()
        },
        "verdict": judgment["verdict"],
        "confidence": judgment["confidence"],
        "reason": judgment["reason"],
        "scores": judgment["scores"],
        "claims": judgment["claims"],
        "conflicts": judgment["conflicts"],
        "truth": log_item.get("truth", {"claims": []}),
    }


def build_result(
    logs: list[dict[str, Any]],
    readings_doc: dict[str, Any],
    annotations: dict[str, dict[str, Any]],
    seed: int,
) -> dict[str, Any]:
    sentences: list[dict[str, Any]] = []
    contradictions: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    for index, log_item in enumerate(logs):
        sentence_id = _sentence_id(log_item, index)
        try:
            result = _process_one(log_item, index, readings_doc)
            sentences.append(result)
            if result["verdict"] == "contradiction":
                contradictions.append(
                    {
                        "sentence_id": result["sentence_id"],
                        "sentence_index": index,
                        "text": result["text"],
                        "evidence": result["conflicts"],
                    }
                )
        except BusinessError as exc:
            errors.append(
                {
                    "sentence_id": sentence_id,
                    "sentence_index": index,
                    **exc.to_dict(),
                }
            )

    evaluation = evaluate_verdicts(sentences, annotations)
    extraction_audit = audit_statement_truth(sentences)
    summary: dict[str, Any] = {
        "input_sentences": len(logs),
        "processed_sentences": len(sentences),
        "isolated_errors": len(errors),
        "verdict_counts": {
            label: sum(1 for item in sentences if item["verdict"] == label)
            for label in VERDICT_LABELS
        },
        "contradiction_sentences": len(contradictions),
        "contradiction_evidence_pairs": sum(
            len(item["evidence"]) for item in contradictions
        ),
        "annotation_mismatches": evaluation["mismatch_count"],
        "statement_truth_mismatches": extraction_audit["mismatch_count"],
        "channels": list(CHANNEL_LABELS),
    }
    return {
        "schema_version": "1.0",
        "seed": seed,
        "sentences": sentences,
        "contradictions": contradictions,
        "errors": errors,
        "evaluation": evaluation,
        "extraction_audit": extraction_audit,
        "summary": summary,
    }


def canonical_json(payload: Any) -> str:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def payload_sha256(payload: Any) -> str:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )


def write_artifacts(result: dict[str, Any], output_dir: Path) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    _write_json(output_dir / "result.json", result)
    _write_json(
        output_dir / "contradictions.json",
        {
            "count": len(result["contradictions"]),
            "sentences": result["contradictions"],
        },
    )
    _write_json(output_dir / "evaluation.json", result["evaluation"])
    _write_json(output_dir / "errors.json", result["errors"])
    _write_json(
        output_dir / "statements.json",
        [
            {
                "sentence_id": sentence["sentence_id"],
                "text": sentence["text"],
                "statements": sentence["statements"],
            }
            for sentence in result["sentences"]
        ],
    )
    _write_json(output_dir / "extraction_audit.json", result["extraction_audit"])
    return result


def verify_twice(
    logs: list[dict[str, Any]],
    readings_doc: dict[str, Any],
    annotations: dict[str, dict[str, Any]],
    seed: int,
    output_dir: Path,
) -> dict[str, Any]:
    first = build_result(logs, readings_doc, annotations, seed)
    second = build_result(logs, readings_doc, annotations, seed)
    sections = [
        "sentences",
        "contradictions",
        "errors",
        "evaluation",
        "extraction_audit",
        "summary",
    ]
    section_equal = {
        section: canonical_json(first.get(section))
        == canonical_json(second.get(section))
        for section in sections
    }
    first_sha = payload_sha256(first)
    second_sha = payload_sha256(second)
    identical = (
        first == second
        and first_sha == second_sha
        and all(section_equal.values())
    )
    verification = {
        "identical": identical,
        "runs": 2,
        "sha256_run_1": first_sha,
        "sha256_run_2": second_sha,
        "sections": section_equal,
        "checked_scope": [
            "逐句判决",
            "置信度",
            "结构化陈述",
            "时窗证据",
            "矛盾证据对",
            "业务错误隔离",
            "评估统计与混淆句清单",
        ],
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    _write_json(output_dir / "run_1.json", first)
    _write_json(output_dir / "run_2.json", second)
    _write_json(output_dir / "verification.json", verification)
    write_artifacts(first, output_dir)
    return verification
