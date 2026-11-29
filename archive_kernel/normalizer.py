"""Schema-specific declaration readers mapped to one material model."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .models import (
    SCHEMA_VERSIONS,
    CanonicalizationError,
    NormalizedMaterial,
    SourceRef,
    canonical_content_digest,
    canonical_formed_at,
    canonical_material_type,
    canonical_security_level,
    canonical_stage,
    canonical_version_no,
    normalize_parties,
    pick,
)


@dataclass
class NormalizationResult:
    materials: list[NormalizedMaterial] = field(default_factory=list)
    rejections: list[dict[str, Any]] = field(default_factory=list)
    files: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        by_schema: dict[str, int] = {}
        for material in self.materials:
            by_schema[material.source_schema_version] = (
                by_schema.get(material.source_schema_version, 0) + 1
            )
        return {
            "files": list(self.files),
            "material_count": len(self.materials),
            "count_by_schema": dict(sorted(by_schema.items())),
            "rejection_count": len(self.rejections),
            "rejections": list(self.rejections),
        }


def _canonical_schema_version(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, int):
        value = str(value)
    if not isinstance(value, str):
        return None
    key = value.strip().lower()
    if key.startswith("schema_"):
        key = key[len("schema_") :]
    if key.startswith("schema-"):
        key = key[len("schema-") :]
    if key in {"1", "1.0", "v1"} or key.endswith(".v1"):
        return "v1"
    if key in {"2", "2.0", "v2"} or key.endswith(".v2"):
        return "v2"
    if key in {"3", "3.0", "v3"} or key.endswith(".v3"):
        return "v3"
    return None


def _detect_schema_version(
    root: Any, source_file: str, override: str | None
) -> str | None:
    if override:
        return _canonical_schema_version(override)
    if isinstance(root, list):
        return "v1"
    if isinstance(root, dict):
        for key in ("schema_version", "schemaVersion", "schema", "version"):
            version = _canonical_schema_version(root.get(key))
            if version:
                return version
        if isinstance(root.get("records"), list):
            return "v1"
        if isinstance(root.get("dossiers"), list):
            return "v3"
        declarations = root.get("declarations")
        if isinstance(declarations, list):
            if any(
                isinstance(item, dict)
                and "case" in item
                and "material" in item
                for item in declarations
            ):
                return "v2"
    filename = os.path.basename(source_file).lower()
    for version in SCHEMA_VERSIONS:
        if version in filename:
            return version
    return None


def _path_value(mapping: Any, *keys: str) -> tuple[Any, list[str]]:
    if not isinstance(mapping, dict):
        return None, []
    for key in keys:
        if key in mapping:
            return mapping[key], [key]
    return None, []


def _nested_path(
    mapping: Any,
    keys: Iterable[str],
) -> tuple[Any, list[str]]:
    value = mapping
    path: list[str] = []
    for key in keys:
        if not isinstance(value, dict) or key not in value:
            return None, path + [key]
        value = value[key]
        path.append(key)
    return value, path


def _make_rejection(
    *,
    source_file: str,
    source_schema_version: str,
    row: int,
    column: str,
    code: str,
    reason: str,
) -> dict[str, Any]:
    return {
        "code": code,
        "reason": reason,
        "source_schema_version": source_schema_version,
        "source_ref": {
            "file": source_file,
            "row": row,
            "column": column,
            "json_path": column,
        },
    }


@dataclass
class _Candidate:
    raw: dict[str, Any]
    paths: dict[str, str]
    row: int
    base_path: str
    identity_path: str


def _v1_candidates(root: Any) -> tuple[list[_Candidate], list[str]]:
    problems: list[str] = []
    if isinstance(root, list):
        records = root
        base_prefix = "$"
    elif isinstance(root, dict):
        records = None
        base_prefix = "$.records"
        for key in ("records", "declarations", "materials", "rows"):
            if isinstance(root.get(key), list):
                records = root[key]
                base_prefix = f"$.{key}"
                break
    else:
        return [], ["v1 root must be an object or an array"]
    if not isinstance(records, list):
        return [], ["v1 requires a records/declarations array"]

    candidates: list[_Candidate] = []
    for index, record in enumerate(records):
        base = (
            f"{base_prefix}[{index}]"
            if base_prefix == "$"
            else f"{base_prefix}[{index}]"
        )
        if not isinstance(record, dict):
            candidates.append(
                _Candidate(
                    raw={},
                    paths={},
                    row=index + 1,
                    base_path=base,
                    identity_path=base,
                )
            )
            continue

        def field(*keys: str) -> tuple[Any, str]:
            value, path = _path_value(record, *keys)
            if path:
                return value, f"{base}.{path[0]}"
            return None, f"{base}.{keys[0]}"

        raw: dict[str, Any] = {}
        paths: dict[str, str] = {}
        raw["material_id"], paths["material_id"] = field(
            "material_id", "record_id", "id", "材料标识"
        )
        raw["case_no"], paths["case_no"] = field(
            "case_no", "caseNumber", "caseId", "案件编号"
        )
        raw["trial_stage"], paths["trial_stage"] = field(
            "trial_stage", "stage", "phase", "审判阶段"
        )
        raw["material_type"], paths["material_type"] = field(
            "material_type", "type", "category", "材料类型"
        )
        raw["security_level"], paths["security_level"] = field(
            "security_level", "classification", "secrecy", "密级"
        )
        raw["formed_at"], paths["formed_at"] = field(
            "formed_at", "formedAt", "created_at", "形成时刻"
        )
        raw["version_no"], paths["version_no"] = field(
            "version_no", "version", "revision", "材料版本号"
        )
        raw["content_digest"], paths["content_digest"] = field(
            "content_digest", "digest", "sha256", "内容摘要"
        )
        raw["parties"], paths["parties"] = field(
            "parties", "party_names", "people", "当事人"
        )
        raw["declared_predecessor_id"], paths["predecessor"] = field(
            "predecessor_id", "replaces", "supersedes", "previous_material_id"
        )

        identity = paths.get("material_id")
        if not identity or identity == base:
            identity = f"{base}.material_id"
        candidates.append(
            _Candidate(
                raw=raw,
                paths=paths,
                row=index + 1,
                base_path=base,
                identity_path=identity,
            )
        )
    return candidates, problems


def _v2_candidates(root: Any) -> tuple[list[_Candidate], list[str]]:
    if not isinstance(root, dict):
        return [], ["v2 root must be an object"]
    declarations = pick(root, ("declarations", "records", "cases"))
    if not isinstance(declarations, list):
        return [], ["v2 requires a declarations/records array"]

    candidates: list[_Candidate] = []
    for index, declaration in enumerate(declarations):
        base = f"$.declarations[{index}]"
        if not isinstance(declaration, dict):
            candidates.append(
                _Candidate({}, {}, index + 1, base, base)
            )
            continue
        case = declaration.get("case")
        material = declaration.get("material")
        if not isinstance(case, dict):
            case = {}
        if not isinstance(material, dict):
            material = {}

        case_no, case_path = _nested_path(case, ("number",))
        if case_no is None:
            case_no, case_path = _nested_path(case, ("caseNumber",))
        stage, stage_path = _nested_path(case, ("stage", "code"))
        if stage is None:
            stage, stage_path = _nested_path(case, ("phase",))
        material_id, id_path = _nested_path(material, ("id",))
        material_type, type_path = _nested_path(material, ("type",))
        if material_type is None:
            material_type, type_path = _nested_path(material, ("category",))
        version_no, version_path = _nested_path(material, ("version", "number"))
        if version_no is None:
            version_no, version_path = _nested_path(material, ("revision",))
        formed_at, formed_path = _nested_path(material, ("formedAt",))
        digest, digest_path = _nested_path(material, ("digest",))
        security_level, security_path = _nested_path(material, ("level",))
        if security_level is None:
            security_level, security_path = _nested_path(
                material, ("classification", "level")
            )
        security_from_declaration = False
        if security_level is None:
            security_level, security_path = _nested_path(
                declaration, ("security_level",)
            )
            if security_path:
                security_from_declaration = True
        parties, parties_path = _nested_path(material, ("people",))
        if parties is None:
            parties, parties_path = _nested_path(material, ("parties",))
        predecessor, predecessor_path = _nested_path(material, ("replaces",))
        if predecessor is None:
            predecessor, predecessor_path = _nested_path(
                material, ("supersedes",)
            )

        def path_for(parts: list[str], fallback: str) -> str:
            if parts:
                return f"{base}.material." + ".".join(parts)
            return fallback

        material_base = f"{base}.material"
        paths = {
            "material_id": path_for(id_path, material_base),
            "case_no": (
                f"{base}.case." + ".".join(case_path)
                if case_path
                else f"{base}.case"
            ),
            "trial_stage": (
                f"{base}.case." + ".".join(stage_path)
                if stage_path
                else f"{base}.case"
            ),
            "material_type": path_for(type_path, material_base),
            "security_level": (
                f"{base}.security_level"
                if security_from_declaration
                else path_for(security_path, material_base)
            ),
            "formed_at": path_for(formed_path, material_base),
            "version_no": path_for(version_path, material_base),
            "content_digest": path_for(digest_path, material_base),
            "parties": path_for(parties_path, material_base),
            "predecessor": path_for(predecessor_path, material_base),
        }
        raw = {
            "material_id": material_id,
            "case_no": case_no,
            "trial_stage": stage,
            "material_type": material_type,
            "security_level": security_level,
            "formed_at": formed_at,
            "version_no": version_no,
            "content_digest": digest,
            "parties": parties,
            "declared_predecessor_id": predecessor,
        }
        candidates.append(
            _Candidate(
                raw=raw,
                paths=paths,
                row=index + 1,
                base_path=base,
                identity_path=paths["material_id"],
            )
        )
    return candidates, []


def _v3_candidates(root: Any) -> tuple[list[_Candidate], list[str]]:
    if not isinstance(root, dict):
        return [], ["v3 root must be an object"]
    dossiers = pick(root, ("dossiers", "records", "cases"))
    if not isinstance(dossiers, list):
        return [], ["v3 requires a dossiers array"]

    candidates: list[_Candidate] = []
    row = 0
    for dossier_index, dossier in enumerate(dossiers):
        dossier_base = f"$.dossiers[{dossier_index}]"
        if not isinstance(dossier, dict):
            row += 1
            candidates.append(
                _Candidate({}, {}, row, dossier_base, dossier_base)
            )
            continue
        case = dossier.get("case") if isinstance(dossier.get("case"), dict) else {}
        documents = dossier.get("documents")
        if not isinstance(documents, list):
            row += 1
            candidates.append(
                _Candidate({}, {}, row, dossier_base, dossier_base)
            )
            continue
        for document_index, entry in enumerate(documents):
            row += 1
            base = f"{dossier_base}.documents[{document_index}]"
            if not isinstance(entry, dict):
                candidates.append(_Candidate({}, {}, row, base, base))
                continue
            document = (
                entry.get("document")
                if isinstance(entry.get("document"), dict)
                else {}
            )
            secrecy = (
                entry.get("secrecy")
                if isinstance(entry.get("secrecy"), dict)
                else {}
            )
            timeline = (
                entry.get("timeline")
                if isinstance(entry.get("timeline"), dict)
                else {}
            )
            integrity = (
                entry.get("integrity")
                if isinstance(entry.get("integrity"), dict)
                else {}
            )

            case_no, case_path = _nested_path(case, ("identifier",))
            stage, stage_path = _nested_path(case, ("phase",))
            material_id, id_path = _nested_path(document, ("id",))
            material_type, type_path = _nested_path(document, ("category",))
            if material_type is None:
                material_type, type_path = _nested_path(document, ("type",))
            version_no, version_path = _nested_path(document, ("revision",))
            if version_no is None:
                version_no, version_path = _nested_path(
                    document, ("version", "number")
                )
            formed_at, formed_path = _nested_path(timeline, ("formed_at",))
            digest, digest_path = _nested_path(integrity, ("sha256",))
            security_level, security_path = _nested_path(secrecy, ("level",))
            predecessor, predecessor_path = _nested_path(
                entry, ("previous_version_id",)
            )
            if predecessor is None:
                predecessor, predecessor_path = _nested_path(
                    document, ("replaces",)
                )

            def rooted(prefix: str, path: list[str], fallback: str) -> str:
                return f"{base}.{prefix}." + ".".join(path) if path else fallback

            paths = {
                "material_id": rooted("document", id_path, f"{base}.document"),
                "case_no": (
                    f"{dossier_base}.case." + ".".join(case_path)
                    if case_path
                    else f"{dossier_base}.case"
                ),
                "trial_stage": (
                    f"{dossier_base}.case." + ".".join(stage_path)
                    if stage_path
                    else f"{dossier_base}.case"
                ),
                "material_type": rooted(
                    "document", type_path, f"{base}.document"
                ),
                "security_level": rooted(
                    "secrecy", security_path, f"{base}.secrecy"
                ),
                "formed_at": rooted(
                    "timeline", formed_path, f"{base}.timeline"
                ),
                "version_no": rooted(
                    "document", version_path, f"{base}.document"
                ),
                "content_digest": rooted(
                    "integrity", digest_path, f"{base}.integrity"
                ),
                "parties": f"{base}.participants",
                "predecessor": (
                    f"{base}." + ".".join(predecessor_path)
                    if predecessor_path
                    else base
                ),
            }
            raw = {
                "material_id": material_id,
                "case_no": case_no,
                "trial_stage": stage,
                "material_type": material_type,
                "security_level": security_level,
                "formed_at": formed_at,
                "version_no": version_no,
                "content_digest": digest,
                "parties": entry.get("participants"),
                "declared_predecessor_id": predecessor,
            }
            candidates.append(
                _Candidate(
                    raw=raw,
                    paths=paths,
                    row=row,
                    base_path=base,
                    identity_path=paths["material_id"],
                )
            )
    return candidates, []


def _normalize_candidate(
    candidate: _Candidate,
    source_file: str,
    schema_version: str,
) -> tuple[NormalizedMaterial | None, dict[str, Any] | None]:
    raw = candidate.raw
    if not raw:
        return None, _make_rejection(
            source_file=source_file,
            source_schema_version=schema_version,
            row=candidate.row,
            column=candidate.base_path,
            code="E_NORMALIZE_RECORD",
            reason="declaration record must be an object",
        )

    def required(field_name: str, label: str) -> Any:
        value = raw.get(field_name)
        if value is None or (isinstance(value, str) and not value.strip()):
            raise _FieldError(
                field_name,
                f"missing required field {label}",
            )
        return value

    try:
        case_no_value = required("case_no", "case_no")
        stage_value = required("trial_stage", "trial_stage")
        type_value = required("material_type", "material_type")
        security_value = required("security_level", "security_level")
        formed_value = required("formed_at", "formed_at")
        version_value = required("version_no", "version_no")
        digest_value = required("content_digest", "content_digest")

        if isinstance(case_no_value, int) and not isinstance(
            case_no_value, bool
        ):
            case_no_value = str(case_no_value)
        if not isinstance(case_no_value, str) or not case_no_value.strip():
            raise _FieldError("case_no", "case_no must be a non-empty string")
        case_no = case_no_value.strip()
        try:
            trial_stage = canonical_stage(stage_value)
        except CanonicalizationError as exc:
            raise _FieldError("trial_stage", str(exc)) from exc
        try:
            material_type = canonical_material_type(type_value)
        except CanonicalizationError as exc:
            raise _FieldError("material_type", str(exc)) from exc
        try:
            security_level = canonical_security_level(security_value)
        except CanonicalizationError as exc:
            raise _FieldError("security_level", str(exc)) from exc
        try:
            formed_at = canonical_formed_at(formed_value)
        except CanonicalizationError as exc:
            raise _FieldError("formed_at", str(exc)) from exc
        try:
            version_no = canonical_version_no(version_value)
        except CanonicalizationError as exc:
            raise _FieldError("version_no", str(exc)) from exc
        try:
            content_digest = canonical_content_digest(digest_value)
        except CanonicalizationError as exc:
            raise _FieldError("content_digest", str(exc)) from exc

        try:
            parties = normalize_parties(raw.get("parties"))
        except CanonicalizationError as exc:
            raise _FieldError("parties", str(exc)) from exc

        material_id_value = raw.get("material_id")
        if material_id_value is None or (
            isinstance(material_id_value, str) and not material_id_value.strip()
        ):
            material_id = (
                f"{case_no}:{trial_stage}:{material_type}:v{version_no}"
            )
        elif isinstance(material_id_value, int) and not isinstance(
            material_id_value, bool
        ):
            material_id = str(material_id_value)
        elif not isinstance(material_id_value, str):
            raise _FieldError(
                "material_id", "material_id must be a string"
            )
        else:
            material_id = material_id_value.strip()

        predecessor = raw.get("declared_predecessor_id")
        if predecessor is not None:
            if isinstance(predecessor, int) and not isinstance(
                predecessor, bool
            ):
                predecessor = str(predecessor)
            if not isinstance(predecessor, str) or not predecessor.strip():
                raise _FieldError(
                    "predecessor",
                    "predecessor material id must be a non-empty string",
                )
            predecessor = predecessor.strip()

        source_ref = SourceRef(
            source_file=source_file,
            row=candidate.row,
            column=candidate.identity_path,
            json_path=candidate.base_path,
        )
        material = NormalizedMaterial(
            material_id=material_id,
            case_no=case_no,
            trial_stage=trial_stage,
            material_type=material_type,
            security_level=security_level,
            formed_at=formed_at,
            version_no=version_no,
            content_digest=content_digest,
            parties=parties,
            source_schema_version=schema_version,
            source_ref=source_ref,
            declared_predecessor_id=predecessor,
        )
        return material, None
    except _FieldError as exc:
        return None, _make_rejection(
            source_file=source_file,
            source_schema_version=schema_version,
            row=candidate.row,
            column=candidate.paths.get(exc.field, candidate.base_path),
            code="E_NORMALIZE_FIELD",
            reason=str(exc),
        )
    except CanonicalizationError as exc:
        return None, _make_rejection(
            source_file=source_file,
            source_schema_version=schema_version,
            row=candidate.row,
            column=candidate.base_path,
            code="E_NORMALIZE_FIELD",
            reason=str(exc),
        )


class _FieldError(CanonicalizationError):
    def __init__(self, field_name: str, message: str):
        super().__init__(message)
        self.field = field_name


def normalize_declaration_text(
    text: str,
    source_file: str,
    schema_version: str | None = None,
) -> NormalizationResult:
    try:
        root = json.loads(text)
    except json.JSONDecodeError as exc:
        return NormalizationResult(
            files=[source_file],
            rejections=[
                _make_rejection(
                    source_file=source_file,
                    source_schema_version=schema_version or "unknown",
                    row=exc.lineno,
                    column=f"line {exc.lineno}, column {exc.colno}",
                    code="E_JSON_PARSE",
                    reason=f"invalid JSON: {exc.msg}",
                )
            ],
        )

    detected = _detect_schema_version(root, source_file, schema_version)
    if detected is None:
        return NormalizationResult(
            files=[source_file],
            rejections=[
                _make_rejection(
                    source_file=source_file,
                    source_schema_version="unknown",
                    row=1,
                    column="$",
                    code="E_SCHEMA_VERSION",
                    reason="cannot determine declaration schema version",
                )
            ],
        )

    adapters = {
        "v1": _v1_candidates,
        "v2": _v2_candidates,
        "v3": _v3_candidates,
    }
    candidates, root_problems = adapters[detected](root)
    rejections: list[dict[str, Any]] = []
    for problem in root_problems:
        rejections.append(
            _make_rejection(
                source_file=source_file,
                source_schema_version=detected,
                row=1,
                column="$",
                code="E_SCHEMA_SHAPE",
                reason=problem,
            )
        )

    materials: list[NormalizedMaterial] = []
    for candidate in candidates:
        material, rejection = _normalize_candidate(
            candidate, source_file, detected
        )
        if material is not None:
            materials.append(material)
        if rejection is not None:
            rejections.append(rejection)
    return NormalizationResult(
        materials=materials,
        rejections=rejections,
        files=[source_file],
    )


def normalize_declaration_file(
    path: str | os.PathLike[str],
    schema_version: str | None = None,
) -> NormalizationResult:
    source_file = str(Path(path).resolve())
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        return NormalizationResult(
            files=[source_file],
            rejections=[
                _make_rejection(
                    source_file=source_file,
                    source_schema_version=schema_version or "unknown",
                    row=0,
                    column="$",
                    code="E_SOURCE_FILE",
                    reason=f"cannot read declaration file: {exc}",
                )
            ],
        )
    return normalize_declaration_text(text, source_file, schema_version)


def normalize_declaration_files(
    paths: Iterable[str | os.PathLike[str]],
    schema_version: str | None = None,
) -> NormalizationResult:
    combined = NormalizationResult()
    seen: dict[str, NormalizedMaterial] = {}
    for path in paths:
        result = normalize_declaration_file(path, schema_version)
        combined.files.extend(result.files)
        combined.rejections.extend(result.rejections)
        for material in result.materials:
            previous = seen.get(material.material_id)
            if previous is not None:
                combined.rejections.append(
                    {
                        "code": "E_DUPLICATE_MATERIAL_ID",
                        "reason": (
                            "duplicate material_id "
                            f"{material.material_id!r}; first declared at "
                            f"{previous.source_ref.source_file}:"
                            f"{previous.source_ref.row}"
                        ),
                        "source_schema_version": material.source_schema_version,
                        "source_ref": material.source_ref.to_dict(),
                    }
                )
                continue
            seen[material.material_id] = material
            combined.materials.append(material)
    combined.materials.sort(
        key=lambda item: (
            item.case_no,
            item.trial_stage,
            item.material_type,
            item.version_no,
            item.formed_at,
            item.material_id,
        )
    )
    return combined

