"""Input loading, validation and feature extraction."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import re
from typing import Any

from .formula import FormulaResult, analyze_formula
from .text import normalize_text, split_steps, tokenize_text


class InputError(ValueError):
    pass


@dataclass
class StepRecord:
    step_id: str
    paragraph_id: str
    index: int
    text: str
    tokens: list[str]
    formulas: list["FormulaRecord"] = field(default_factory=list)
    anomalies: list[dict[str, str]] = field(default_factory=list)

    @property
    def signatures(self) -> set[str]:
        return {formula.result.signature for formula in self.formulas
                if formula.result.parse_status != "empty"}

    @property
    def shape_signatures(self) -> set[str]:
        return {formula.result.shape_signature for formula in self.formulas
                if formula.result.parse_status != "empty"}


@dataclass
class FormulaRecord:
    formula_id: str
    paragraph_id: str
    version_id: str
    lecture_id: str
    order_no: int
    source_latex: str
    step_index: int
    result: FormulaResult


@dataclass
class ParagraphRecord:
    paragraph_id: str
    lecture_id: str
    version_id: str
    order_no: int
    text: str
    normalized_text: str
    tokens: list[str]
    token_set: set[str]
    steps: list[StepRecord]
    formulas: list[FormulaRecord]
    anomalies: list[dict[str, str]] = field(default_factory=list)

    @property
    def signature_values(self) -> set[str]:
        return {formula.result.signature for formula in self.formulas
                if formula.result.parse_status != "empty"}


@dataclass
class VersionRecord:
    version_id: str
    revision_no: int
    label: str
    paragraphs: list[ParagraphRecord]


@dataclass
class LectureRecord:
    lecture_id: str
    title: str
    versions: list[VersionRecord]

    def paragraphs(self) -> list[ParagraphRecord]:
        return [
            paragraph
            for version in self.versions
            for paragraph in version.paragraphs
        ]

    def paragraph_by_id(self) -> dict[str, ParagraphRecord]:
        return {paragraph.paragraph_id: paragraph for paragraph in self.paragraphs()}

    def version_by_id(self) -> dict[str, VersionRecord]:
        return {version.version_id: version for version in self.versions}


@dataclass
class Correspondence:
    left: str
    right: str | None
    variant: str
    note: str = ""


@dataclass
class AnnotationSet:
    lecture_id: str
    correspondences: list[Correspondence] = field(default_factory=list)
    expected_groups: list[dict[str, Any]] = field(default_factory=list)
    source_path: str | None = None


@dataclass
class Dataset:
    lectures: list[LectureRecord]
    annotations: list[AnnotationSet]
    source_paths: list[str]
    input_hash: str

    def lecture_by_id(self) -> dict[str, LectureRecord]:
        return {lecture.lecture_id: lecture for lecture in self.lectures}

    def annotation_by_lecture(self) -> dict[str, AnnotationSet]:
        return {item.lecture_id: item for item in self.annotations}


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InputError(f"cannot read {path}: {exc}") from exc


def _is_annotation_document(document: Any) -> bool:
    return isinstance(document, dict) and (
        "paragraph_correspondences" in document
        or "expected_groups" in document
        or "correspondences" in document
    )


def _as_list(value: Any, field_name: str) -> list[Any]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise InputError(f"{field_name} must be a list")
    return value


def _extract_inline_formulas(text: str) -> tuple[str, list[str]]:
    formulas: list[str] = []
    pieces: list[str] = []
    cursor = 0
    pattern = re.compile(r"\$([^$]+)\$")
    for match in pattern.finditer(text):
        pieces.append(text[cursor:match.start()])
        formulas.append(match.group(1))
        pieces.append(f"[[F{len(formulas)}]]")
        cursor = match.end()
    pieces.append(text[cursor:])
    return "".join(pieces), formulas


def _load_formula(
    item: str | dict[str, Any],
    *,
    formula_id: str,
    paragraph_id: str,
    version_id: str,
    lecture_id: str,
    order_no: int,
    default_step: int,
) -> FormulaRecord:
    if isinstance(item, str):
        source = item
        step_index = default_step
    elif isinstance(item, dict):
        source = str(item.get("latex", item.get("formula", "")))
        raw_step = item.get("step_index", item.get("step"))
        step_index = default_step if raw_step is None else int(raw_step)
        formula_id = str(item.get("formula_id", formula_id))
    else:
        raise InputError(f"formula in {paragraph_id} must be a string or object")
    return FormulaRecord(
        formula_id=formula_id,
        paragraph_id=paragraph_id,
        version_id=version_id,
        lecture_id=lecture_id,
        order_no=order_no,
        source_latex=source,
        step_index=max(0, step_index),
        result=analyze_formula(source),
    )


def _load_paragraph(
    item: dict[str, Any],
    *,
    lecture_id: str,
    version_id: str,
    default_order: int,
) -> ParagraphRecord:
    if not isinstance(item, dict):
        raise InputError("paragraph must be an object")
    paragraph_id = str(item.get("paragraph_id") or item.get("id") or "")
    if not paragraph_id:
        raise InputError(f"paragraph {default_order} in {version_id} lacks paragraph_id")
    order_no = int(item.get("order", item.get("order_no", default_order)))
    source_text = str(item.get("text", item.get("body", "")))
    text, inline_formulas = _extract_inline_formulas(source_text)
    normalized = normalize_text(text)
    tokens, token_anomalies = tokenize_text(text)

    raw_steps = item.get("steps")
    step_texts: list[str] = []
    raw_step_formula_ids: list[list[str]] = []
    if raw_steps is not None:
        for step_item in _as_list(raw_steps, f"{paragraph_id}.steps"):
            if isinstance(step_item, str):
                step_texts.append(step_item)
                raw_step_formula_ids.append([])
            elif isinstance(step_item, dict):
                step_texts.append(str(step_item.get("text", "")))
                raw_step_formula_ids.append(
                    [str(value) for value in _as_list(
                        step_item.get("formula_ids"), f"{paragraph_id}.formula_ids"
                    )]
                )
            else:
                raise InputError(f"invalid step in {paragraph_id}")
    if not step_texts:
        step_texts = split_steps(text)
    if not step_texts:
        step_texts = [""]

    formula_items: list[Any] = list(_as_list(item.get("formulas"), f"{paragraph_id}.formulas"))
    for index, latex in enumerate(inline_formulas, start=1):
        formula_items.append({
            "formula_id": f"{paragraph_id}-f{index}",
            "latex": latex,
            "inline_placeholder": f"F{index}",
        })

    formulas: list[FormulaRecord] = []
    for index, formula_item in enumerate(formula_items, start=1):
        default_step = min(
            int((index - 1) * len(step_texts) / max(1, len(formula_items))),
            len(step_texts) - 1,
        )
        formula = _load_formula(
            formula_item,
            formula_id=f"{paragraph_id}-f{index}",
            paragraph_id=paragraph_id,
            version_id=version_id,
            lecture_id=lecture_id,
            order_no=index,
            default_step=default_step,
        )
        if formula.step_index >= len(step_texts):
            formula.step_index = len(step_texts) - 1
        formulas.append(formula)

    # Explicit step formula IDs take precedence over the numeric fallback.
    if raw_steps is not None:
        formula_by_id = {formula.formula_id: formula for formula in formulas}
        for step_index, formula_ids in enumerate(raw_step_formula_ids):
            for formula_id in formula_ids:
                if formula_id in formula_by_id:
                    formula_by_id[formula_id].step_index = step_index
                else:
                    token_anomalies.append(
                        {"type": "missing_formula_reference", "value": formula_id}
                    )

    steps: list[StepRecord] = []
    for step_index, step_text in enumerate(step_texts):
        step_tokens, step_anomalies = tokenize_text(step_text)
        attached = [
            formula for formula in formulas if formula.step_index == step_index
        ]
        step = StepRecord(
            step_id=f"{paragraph_id}-s{step_index + 1}",
            paragraph_id=paragraph_id,
            index=step_index,
            text=step_text,
            tokens=step_tokens,
            formulas=attached,
            anomalies=step_anomalies,
        )
        if not step_tokens:
            step.anomalies.append({"type": "unalignable_step", "value": step_text})
        steps.append(step)

    anomalies = token_anomalies
    for formula in formulas:
        for anomaly in formula.result.anomalies:
            anomalies.append({
                "type": anomaly["type"],
                "value": anomaly.get("value", ""),
                "formula_id": formula.formula_id,
            })
    return ParagraphRecord(
        paragraph_id=paragraph_id,
        lecture_id=lecture_id,
        version_id=version_id,
        order_no=order_no,
        text=text,
        normalized_text=normalized,
        tokens=tokens,
        token_set=set(tokens),
        steps=steps,
        formulas=formulas,
        anomalies=anomalies,
    )


def _load_lecture(document: dict[str, Any]) -> LectureRecord:
    lecture_id = str(document.get("lecture_id") or document.get("id") or "")
    if not lecture_id:
        raise InputError("lecture_id is required")
    versions_raw = _as_list(document.get("versions"), "versions")
    if not versions_raw:
        raise InputError(f"lecture {lecture_id} has no versions")
    versions: list[VersionRecord] = []
    for version_default, item in enumerate(versions_raw):
        if not isinstance(item, dict):
            raise InputError("version must be an object")
        version_id = str(item.get("version_id") or item.get("version") or "")
        if not version_id:
            raise InputError(f"version {version_default + 1} lacks version_id")
        revision_no = int(item.get("revision_no", item.get("revision", version_default)))
        paragraphs_raw = _as_list(item.get("paragraphs"), f"{version_id}.paragraphs")
        paragraphs = []
        for order, paragraph in enumerate(paragraphs_raw, start=1):
            paragraphs.append(_load_paragraph(
                paragraph,
                lecture_id=lecture_id,
                version_id=version_id,
                default_order=order,
            ))
        paragraphs.sort(key=lambda record: record.order_no)
        versions.append(VersionRecord(
            version_id=version_id,
            revision_no=revision_no,
            label=str(item.get("label", version_id)),
            paragraphs=paragraphs,
        ))
    versions.sort(key=lambda record: (record.revision_no, record.version_id))

    all_ids: set[str] = set()
    for version in versions:
        for paragraph in version.paragraphs:
            if paragraph.paragraph_id in all_ids:
                raise InputError(f"duplicate paragraph_id {paragraph.paragraph_id}")
            all_ids.add(paragraph.paragraph_id)
    return LectureRecord(
        lecture_id=lecture_id,
        title=str(document.get("title", lecture_id)),
        versions=versions,
    )


def _load_annotations(document: dict[str, Any], source_path: str) -> AnnotationSet:
    lecture_id = str(document.get("lecture_id") or "")
    if not lecture_id:
        raise InputError(f"annotation file {source_path} lacks lecture_id")
    raw_pairs = (
        document.get("paragraph_correspondences")
        or document.get("correspondences")
        or []
    )
    correspondences: list[Correspondence] = []
    for item in _as_list(raw_pairs, "paragraph_correspondences"):
        if not isinstance(item, dict):
            raise InputError("correspondence must be an object")
        left = str(item.get("left") or item.get("source") or "")
        right_value = item.get("right") or item.get("target")
        right = str(right_value) if right_value else None
        variant = str(item.get("variant", item.get("type", "unknown"))).lower()
        correspondences.append(Correspondence(
            left=left, right=right, variant=variant,
            note=str(item.get("note", item.get("reason", ""))),
        ))
    expected_groups: list[dict[str, Any]] = []
    for item in _as_list(document.get("expected_groups"), "expected_groups"):
        if isinstance(item, list):
            expected_groups.append({"paragraph_ids": [str(value) for value in item]})
        elif isinstance(item, dict):
            expected_groups.append({
                **item,
                "paragraph_ids": [
                    str(value) for value in _as_list(
                        item.get("paragraph_ids", item.get("members")),
                        "expected_groups.paragraph_ids",
                    )
                ],
            })
    return AnnotationSet(
        lecture_id=lecture_id,
        correspondences=correspondences,
        expected_groups=expected_groups,
        source_path=source_path,
    )


def _iter_documents(path: Path) -> list[tuple[Path, Any]]:
    files = sorted(path.glob("*.json")) if path.is_dir() else [path]
    documents: list[tuple[Path, Any]] = []
    for file_path in files:
        if file_path.name.startswith("."):
            continue
        document = _read_json(file_path)
        documents.append((file_path, document))
    if not documents:
        raise InputError(f"no JSON input found under {path}")
    return documents


def load_dataset(path: str | Path, annotation_path: str | None = None) -> Dataset:
    input_path = Path(path)
    if not input_path.exists():
        raise InputError(f"input path does not exist: {input_path}")
    raw_documents = _iter_documents(input_path)
    lecture_documents: list[dict[str, Any]] = []
    annotation_documents: list[tuple[str, dict[str, Any]]] = []
    source_paths: list[str] = []
    for file_path, document in raw_documents:
        source_paths.append(str(file_path))
        if _is_annotation_document(document):
            annotation_documents.append((str(file_path), document))
            continue
        if isinstance(document, dict) and isinstance(document.get("lectures"), list):
            for lecture in document["lectures"]:
                if not isinstance(lecture, dict):
                    raise InputError(f"invalid lecture in {file_path}")
                lecture_documents.append(lecture)
        elif isinstance(document, dict):
            lecture_documents.append(document)
        else:
            raise InputError(f"unsupported input structure in {file_path}")

    if annotation_path:
        annotation_file = Path(annotation_path)
        annotation_doc = _read_json(annotation_file)
        annotation_documents = [(str(annotation_file), annotation_doc)]
        source_paths.append(str(annotation_file))

    if not lecture_documents:
        raise InputError("no lecture document found")
    lectures = [_load_lecture(document) for document in lecture_documents]
    annotation_sets = [
        _load_annotations(document, file_path)
        for file_path, document in annotation_documents
    ]
    known_lectures = {lecture.lecture_id for lecture in lectures}
    for annotation in annotation_sets:
        if annotation.lecture_id not in known_lectures:
            raise InputError(
                f"annotations refer to unknown lecture {annotation.lecture_id}"
            )

    hash_payload = json.dumps(
        [(str(path), _read_json(Path(path))) for path in source_paths],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return Dataset(
        lectures=lectures,
        annotations=annotation_sets,
        source_paths=source_paths,
        input_hash=hashlib.sha256(hash_payload.encode("utf-8")).hexdigest(),
    )
