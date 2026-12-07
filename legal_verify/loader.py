"""Load the fixed local sample set (version registry, relations, citations)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REGISTRY_NAMES = ("version_registry.json", "versions.json", "version_register.json")
RELATIONS_NAMES = ("citation_relations.json", "relations.json", "citations_relations.json")
ANSWERS_NAMES = ("answer_citations.json", "answers.json", "retrieval_citations.json")


class SampleLoadError(RuntimeError):
    pass


def _read_json(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError as exc:
        raise SampleLoadError(f"样本文件不存在：{path}") from exc
    except json.JSONDecodeError as exc:
        raise SampleLoadError(f"样本 JSON 解析失败：{path}（{exc}）") from exc


def _find_file(directory: Path, candidates: tuple[str, ...], explicit: str | None) -> Path:
    if explicit:
        path = Path(explicit)
        if not path.is_absolute():
            path = directory / path
        if not path.exists():
            raise SampleLoadError(f"指定的样本文件不存在：{path}")
        return path
    for name in candidates:
        path = directory / name
        if path.exists():
            return path
    raise SampleLoadError(
        f"在样本目录 {directory} 下未找到样本文件，候选名：{', '.join(candidates)}"
    )


def _records(payload: dict[str, Any], *keys: str) -> list[dict[str, Any]]:
    for key in keys:
        value = payload.get(key)
        if isinstance(value, list):
            return value
    if isinstance(payload, list):
        return payload
    raise SampleLoadError(f"样本中缺少记录列表字段（尝试键：{', '.join(keys)}）")


@dataclass
class SampleSet:
    samples_dir: Path
    registry_path: Path
    relations_path: Path
    answers_path: Path
    registry_payload: dict[str, Any]
    relations_payload: dict[str, Any]
    answers_payload: dict[str, Any]
    versions: list[dict[str, Any]]
    relations: list[dict[str, Any]]
    answers: list[dict[str, Any]]
    citations: list[dict[str, Any]]

    def answer_by_id(self) -> dict[str, dict[str, Any]]:
        return {str(item["answer_id"]): item for item in self.answers}


def load_samples(
    samples_dir: str | Path,
    registry_file: str | None = None,
    relations_file: str | None = None,
    answers_file: str | None = None,
) -> SampleSet:
    directory = Path(samples_dir).expanduser().resolve()
    if not directory.is_dir():
        raise SampleLoadError(f"样本路径不是目录：{directory}")
    registry_path = _find_file(directory, REGISTRY_NAMES, registry_file)
    relations_path = _find_file(directory, RELATIONS_NAMES, relations_file)
    answers_path = _find_file(directory, ANSWERS_NAMES, answers_file)
    registry_payload = _read_json(registry_path)
    relations_payload = _read_json(relations_path)
    answers_payload = _read_json(answers_path)
    versions = _records(registry_payload, "records", "versions")
    relations = _records(relations_payload, "records", "relations")
    answers = _records(answers_payload, "answers")
    citations = _records(answers_payload, "citations", "records")
    _validate(versions, relations, citations)
    return SampleSet(
        samples_dir=directory,
        registry_path=registry_path,
        relations_path=relations_path,
        answers_path=answers_path,
        registry_payload=registry_payload,
        relations_payload=relations_payload,
        answers_payload=answers_payload,
        versions=versions,
        relations=relations,
        answers=answers,
        citations=citations,
    )


def _require(record: dict[str, Any], fields: tuple[str, ...], label: str) -> None:
    missing = [field for field in fields if record.get(field) in (None, "")]
    if missing:
        raise SampleLoadError(f"{label} 缺少必填字段 {missing}：{record}")


def _validate(
    versions: list[dict[str, Any]],
    relations: list[dict[str, Any]],
    citations: list[dict[str, Any]],
) -> None:
    for record in versions:
        _require(record, ("doc_id", "version_no", "effective_from"), "版本登记记录")
    version_keys = {
        (str(item["doc_id"]), str(item["version_no"])) for item in versions
    }
    for relation in relations:
        _require(relation, ("rel_id", "citing_doc_id", "cited_doc_id", "citation_time"), "引用关系记录")
    rel_ids = [str(item["rel_id"]) for item in relations]
    if len(rel_ids) != len(set(rel_ids)):
        raise SampleLoadError("引用关系记录 rel_id 存在重复")
    for citation in citations:
        _require(
            citation,
            ("citation_id", "target_doc_id", "doc_id", "answer_version", "cited_position", "claim"),
            "检索回答引证",
        )
        key = (str(citation["doc_id"]), str(citation["answer_version"]))
        if key not in version_keys and citation.get("expected_gap_cause") != "doc_not_found":
            raise SampleLoadError(
                f"引证 {citation['citation_id']} 给出的版本 {key} 在版本登记中不存在，"
                "请通过 expected_gap_cause=doc_not_found 显式标注文献缺失场景"
            )
