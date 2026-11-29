"""Shared domain models and canonicalisation helpers."""

from __future__ import annotations

import hashlib
import json
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable


SCHEMA_VERSIONS = ("v1", "v2", "v3")

STAGES = ("first_instance", "second_instance", "retrial")
STAGE_ALIASES = {
    "first_instance": "first_instance",
    "first-instance": "first_instance",
    "first": "first_instance",
    "一审": "first_instance",
    "first_instance_trial": "first_instance",
    "second_instance": "second_instance",
    "second-instance": "second_instance",
    "second": "second_instance",
    "appeal": "second_instance",
    "二审": "second_instance",
    "retrial": "retrial",
    "re_trial": "retrial",
    "再审": "retrial",
}

MATERIAL_TYPES = (
    "complaint",
    "appeal_petition",
    "retrial_application",
    "evidence",
    "hearing_record",
    "judgment",
    "service_proof",
)
MATERIAL_TYPE_ALIASES = {
    "complaint": "complaint",
    "起诉状": "complaint",
    "suit": "complaint",
    "appeal_petition": "appeal_petition",
    "appeal": "appeal_petition",
    "上诉状": "appeal_petition",
    "retrial_application": "retrial_application",
    "retrial_petition": "retrial_application",
    "再审申请书": "retrial_application",
    "evidence": "evidence",
    "证据": "evidence",
    "exhibit": "evidence",
    "hearing_record": "hearing_record",
    "hearing-record": "hearing_record",
    "庭审笔录": "hearing_record",
    "transcript": "hearing_record",
    "judgment": "judgment",
    "ruling": "judgment",
    "裁判文书": "judgment",
    "service_proof": "service_proof",
    "service-proof": "service_proof",
    "送达回证": "service_proof",
}

SECURITY_LEVELS = ("public", "internal", "secret", "confidential", "top_secret")
SECURITY_RANK = {
    "public": 0,
    "internal": 1,
    "secret": 2,
    "confidential": 3,
    "top_secret": 4,
}
SECURITY_ALIASES = {
    "public": "public",
    "公开": "public",
    "internal": "internal",
    "内部": "internal",
    "secret": "secret",
    "秘密": "secret",
    "confidential": "confidential",
    "机密": "confidential",
    "top_secret": "top_secret",
    "top-secret": "top_secret",
    "绝密": "top_secret",
}

REQUIRED_MATERIALS = {
    "first_instance": ("complaint", "evidence", "hearing_record", "judgment"),
    "second_instance": (
        "appeal_petition",
        "evidence",
        "hearing_record",
        "judgment",
    ),
    "retrial": (
        "retrial_application",
        "evidence",
        "hearing_record",
        "judgment",
    ),
}

EVENT_TYPE_ALIASES = {
    "archive": "archive",
    "归档": "archive",
    "replace": "replace",
    "replacement": "replace",
    "correct": "replace",
    "补正": "replace",
    "替换": "replace",
    "withdraw": "withdraw",
    "withdrawal": "withdraw",
    "撤回": "withdraw",
    "retrial_append": "retrial_append",
    "retrial": "retrial_append",
    "append_retrial": "retrial_append",
    "再审追加": "retrial_append",
}

STATUS_DECLARED = "declared"
STATUS_ACTIVE = "active"
STATUS_EFFECTIVE = "effective"
STATUS_SUPERSEDED = "superseded"
STATUS_REPLACED = "replaced"
STATUS_WITHDRAWN = "withdrawn"
STATUS_PENDING_MANUAL = "pending_manual"
ACTIVE_STATUSES = {
    STATUS_ACTIVE,
    STATUS_EFFECTIVE,
    STATUS_PENDING_MANUAL,
}

TYPE_COMPLETE = "complete"
TYPE_MISSING = "missing"
TYPE_BLOCKED = "blocked"
TYPE_CONFLICT = "conflict"
TYPE_NOT_REQUIRED = "not_required"

E_VERSION_CHAIN = "E_VERSION_CHAIN"


class CanonicalizationError(ValueError):
    """A declaration contains a value that cannot be canonicalised."""


def _collapse_whitespace(value: str) -> str:
    return " ".join(value.strip().split())


def normalize_party(value: Any) -> str:
    """Normalize a party name for comparisons and search."""
    if not isinstance(value, str):
        raise CanonicalizationError("party name must be a string")
    normalized = unicodedata.normalize("NFKC", value)
    normalized = _collapse_whitespace(normalized)
    if not normalized:
        raise CanonicalizationError("party name must not be empty")
    return normalized


def normalize_parties(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, dict) and not any(
        key in value for key in ("name", "姓名", "party_name", "partyName")
    ):
        grouped: list[Any] = []
        for key in (
            "plaintiffs",
            "defendants",
            "parties",
            "people",
            "applicants",
            "respondents",
            "原告",
            "被告",
            "当事人",
        ):
            grouped_value = value.get(key)
            if isinstance(grouped_value, (list, tuple)):
                grouped.extend(grouped_value)
            elif isinstance(grouped_value, str):
                grouped.append(grouped_value)
        if grouped:
            value = grouped
    if isinstance(value, (str, dict)):
        values: Iterable[Any] = [value]
    elif isinstance(value, (list, tuple)):
        values = value
    else:
        raise CanonicalizationError("parties must be a string, object, or array")

    result: list[str] = []
    seen: set[str] = set()
    for entry in values:
        if isinstance(entry, dict):
            entry = _first_present(
                entry,
                ("name", "姓名", "party_name", "partyName", "title"),
            )
            if entry is None:
                raise CanonicalizationError("party object has no name")
        name = normalize_party(entry)
        if name not in seen:
            result.append(name)
            seen.add(name)
    return tuple(result)


def canonical_stage(value: Any) -> str:
    if not isinstance(value, str):
        raise CanonicalizationError("trial stage must be a string")
    key = unicodedata.normalize("NFKC", value).strip().lower()
    try:
        return STAGE_ALIASES[key]
    except KeyError as exc:
        raise CanonicalizationError(f"unsupported trial stage: {value!r}") from exc


def canonical_material_type(value: Any) -> str:
    if not isinstance(value, str):
        raise CanonicalizationError("material type must be a string")
    key = unicodedata.normalize("NFKC", value).strip().lower()
    try:
        return MATERIAL_TYPE_ALIASES[key]
    except KeyError as exc:
        raise CanonicalizationError(f"unsupported material type: {value!r}") from exc


def canonical_security_level(value: Any) -> str:
    numeric_levels = {
        0: "public",
        1: "internal",
        2: "secret",
        3: "confidential",
        4: "top_secret",
    }
    if isinstance(value, bool):
        raise CanonicalizationError("security level must not be boolean")
    if isinstance(value, int):
        try:
            return numeric_levels[value]
        except KeyError as exc:
            raise CanonicalizationError(
                f"unsupported numeric security level: {value!r}"
            ) from exc
    if not isinstance(value, str):
        raise CanonicalizationError("security level must be a string")
    key = unicodedata.normalize("NFKC", value).strip().lower()
    if key.isdigit():
        try:
            return numeric_levels[int(key)]
        except KeyError as exc:
            raise CanonicalizationError(
                f"unsupported numeric security level: {value!r}"
            ) from exc
    try:
        return SECURITY_ALIASES[key]
    except KeyError as exc:
        raise CanonicalizationError(f"unsupported security level: {value!r}") from exc


def canonical_event_type(value: Any) -> str:
    if not isinstance(value, str):
        raise CanonicalizationError("event type must be a string")
    key = unicodedata.normalize("NFKC", value).strip().lower()
    try:
        return EVENT_TYPE_ALIASES[key]
    except KeyError as exc:
        raise CanonicalizationError(f"unsupported event type: {value!r}") from exc


def canonical_formed_at(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CanonicalizationError("formed_at must be a non-empty ISO-8601 string")
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise CanonicalizationError(f"invalid formed_at: {value!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def formed_at_datetime(value: str) -> datetime:
    canonical = canonical_formed_at(value)
    return datetime.fromisoformat(canonical.replace("Z", "+00:00"))


def logical_sort_key(logical_time: str, sequence: Any = 0, event_id: str = ""):
    try:
        seq = int(sequence)
    except (TypeError, ValueError) as exc:
        raise CanonicalizationError("event sequence must be an integer") from exc
    return (formed_at_datetime(logical_time), seq, str(event_id))


def canonical_version_no(value: Any) -> int:
    if isinstance(value, bool):
        raise CanonicalizationError("version number must be a positive integer")
    if isinstance(value, str):
        value = value.strip()
        if value.lower().startswith("v"):
            value = value[1:]
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise CanonicalizationError(
            "version number must be a positive integer"
        ) from exc
    if number <= 0:
        raise CanonicalizationError("version number must be a positive integer")
    return number


def canonical_content_digest(value: Any) -> str:
    if isinstance(value, dict):
        algorithm = (
            value.get("algorithm")
            or value.get("algo")
            or value.get("算法")
            or "sha256"
        )
        digest = value.get("value") or value.get("digest") or value.get("摘要")
        if not isinstance(algorithm, str) or not isinstance(digest, str):
            raise CanonicalizationError("digest object needs algorithm and value")
        text = f"{algorithm.strip().lower()}:{digest.strip()}"
    elif isinstance(value, str):
        text = value.strip()
    else:
        raise CanonicalizationError("content digest must be a string or object")
    if not text:
        raise CanonicalizationError("content digest must not be empty")
    if ":" in text:
        algorithm, digest_value = text.split(":", 1)
        if not algorithm.strip() or not digest_value.strip():
            raise CanonicalizationError(
                "content digest must use '<algorithm>:<value>' form"
            )
        return f"{algorithm.strip().lower()}:{digest_value.strip()}"
    return text


def stable_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def event_hash(event: dict[str, Any]) -> str:
    return hashlib.sha256(stable_json(event).encode("utf-8")).hexdigest()


def _first_present(mapping: dict[str, Any], keys: Iterable[str]) -> Any:
    for key in keys:
        if key in mapping:
            return mapping[key]
    return None


def pick(mapping: Any, keys: Iterable[str]) -> Any:
    if not isinstance(mapping, dict):
        return None
    return _first_present(mapping, keys)


@dataclass(frozen=True)
class SourceRef:
    source_file: str
    row: int
    column: str
    json_path: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.source_file,
            "row": self.row,
            "column": self.column,
            "json_path": self.json_path,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "SourceRef":
        return cls(
            source_file=str(value["file"]),
            row=int(value["row"]),
            column=str(value["column"]),
            json_path=str(value["json_path"]),
        )


@dataclass(frozen=True)
class NormalizedMaterial:
    material_id: str
    case_no: str
    trial_stage: str
    material_type: str
    security_level: str
    formed_at: str
    version_no: int
    content_digest: str
    parties: tuple[str, ...]
    source_schema_version: str
    source_ref: SourceRef
    declared_predecessor_id: str | None = None

    @property
    def security_rank(self) -> int:
        return SECURITY_RANK[self.security_level]

    @property
    def partition_key(self) -> str:
        return f"{self.case_no}|{self.trial_stage}"

    @property
    def version_key(self) -> str:
        return f"{self.material_type}:v{self.version_no}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "material_id": self.material_id,
            "partition_key": self.partition_key,
            "case_no": self.case_no,
            "trial_stage": self.trial_stage,
            "material_type": self.material_type,
            "version_key": self.version_key,
            "security_level": self.security_level,
            "security_rank": self.security_rank,
            "formed_at": self.formed_at,
            "version_no": self.version_no,
            "content_digest": self.content_digest,
            "parties": list(self.parties),
            "source_schema_version": self.source_schema_version,
            "source_ref": self.source_ref.to_dict(),
            "declared_predecessor_id": self.declared_predecessor_id,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "NormalizedMaterial":
        return cls(
            material_id=str(value["material_id"]),
            case_no=str(value["case_no"]),
            trial_stage=str(value["trial_stage"]),
            material_type=str(value["material_type"]),
            security_level=str(value["security_level"]),
            formed_at=str(value["formed_at"]),
            version_no=int(value["version_no"]),
            content_digest=str(value["content_digest"]),
            parties=tuple(str(item) for item in value.get("parties", ())),
            source_schema_version=str(value["source_schema_version"]),
            source_ref=SourceRef.from_dict(value["source_ref"]),
            declared_predecessor_id=value.get("declared_predecessor_id"),
        )


@dataclass
class MaterialState:
    material_id: str
    status: str = STATUS_DECLARED
    archived_at: str | None = None
    predecessor_id: str | None = None
    replaced_by: str | None = None
    withdrawn_at: str | None = None
    conflict_reason: str | None = None
    updated_by_event_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "material_id": self.material_id,
            "status": self.status,
            "archived_at": self.archived_at,
            "predecessor_id": self.predecessor_id,
            "replaced_by": self.replaced_by,
            "withdrawn_at": self.withdrawn_at,
            "conflict_reason": self.conflict_reason,
            "updated_by_event_id": self.updated_by_event_id,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "MaterialState":
        return cls(
            material_id=str(value["material_id"]),
            status=str(value.get("status", STATUS_DECLARED)),
            archived_at=value.get("archived_at"),
            predecessor_id=value.get("predecessor_id"),
            replaced_by=value.get("replaced_by"),
            withdrawn_at=value.get("withdrawn_at"),
            conflict_reason=value.get("conflict_reason"),
            updated_by_event_id=value.get("updated_by_event_id"),
        )


@dataclass(frozen=True)
class ChainInfo:
    material_id: str
    valid: bool
    trace_chain: tuple[str, ...] = ()
    origin_id: str | None = None
    error_code: str | None = None
    message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "material_id": self.material_id,
            "valid": self.valid,
            "trace_chain": list(self.trace_chain),
            "origin_id": self.origin_id,
            "error_code": self.error_code,
            "message": self.message,
        }


@dataclass
class TypeConclusion:
    case_no: str
    trial_stage: str
    material_type: str
    required: bool
    state: str
    complete: bool
    missing: bool
    blocked: bool
    reasons: list[str] = field(default_factory=list)
    effective: dict[str, Any] | None = None
    active_candidate_ids: list[str] = field(default_factory=list)
    revision: int = 1
    updated_by_event_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_no": self.case_no,
            "trial_stage": self.trial_stage,
            "material_type": self.material_type,
            "required": self.required,
            "state": self.state,
            "complete": self.complete,
            "missing": self.missing,
            "blocked": self.blocked,
            "reasons": list(self.reasons),
            "effective": self.effective,
            "active_candidate_ids": list(self.active_candidate_ids),
            "revision": self.revision,
            "updated_by_event_id": self.updated_by_event_id,
        }

    def semantic_dict(self) -> dict[str, Any]:
        value = self.to_dict()
        value.pop("revision", None)
        value.pop("updated_by_event_id", None)
        return value

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "TypeConclusion":
        return cls(
            case_no=str(value["case_no"]),
            trial_stage=str(value["trial_stage"]),
            material_type=str(value["material_type"]),
            required=bool(value["required"]),
            state=str(value["state"]),
            complete=bool(value["complete"]),
            missing=bool(value["missing"]),
            blocked=bool(value["blocked"]),
            reasons=list(value.get("reasons", ())),
            effective=value.get("effective"),
            active_candidate_ids=list(value.get("active_candidate_ids", ())),
            revision=int(value.get("revision", 1)),
            updated_by_event_id=value.get("updated_by_event_id"),
        )

