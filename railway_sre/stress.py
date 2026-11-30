from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass, field
from typing import Any

from .util import lower_headers, parse_bool


@dataclass
class StressDecision:
    intent_load_test: bool
    expected: bool
    batch_id: str | None
    request_seq: int | None
    business_request_id: str | None
    provided_stress_id: str | None
    stress_id: str | None
    is_stress: bool
    id_valid: bool
    pending_review: bool
    pending_reason: str | None
    received_dye: dict[str, str] = field(default_factory=dict)
    missing_fields: list[str] = field(default_factory=list)
    invalid_reason: str | None = None


def _body_get(body: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in body and body[key] not in (None, ""):
            return body[key]
    dye = body.get("dye")
    if isinstance(dye, dict):
        for key in keys:
            if key in dye and dye[key] not in (None, ""):
                return dye[key]
    trace = body.get("trace")
    if isinstance(trace, dict):
        for key in keys:
            if key in trace and trace[key] not in (None, ""):
                return trace[key]
    return None


def _header_or_body(
    headers: dict[str, str],
    header_name: str,
    body: dict[str, Any],
    *body_keys: str,
) -> Any:
    header_value = headers.get(header_name.lower())
    if header_value not in (None, ""):
        return header_value
    return _body_get(body, *body_keys)


def make_stress_id(
    secret: str,
    prefix: str,
    batch_id: str,
    request_seq: int,
    business_request_id: str,
) -> str:
    material = f"{batch_id}|{request_seq:06d}|{business_request_id}".encode("utf-8")
    digest = hmac.new(secret.encode("utf-8"), material, hashlib.sha256).hexdigest()[:20].upper()
    return f"{prefix}-{batch_id}-{request_seq:06d}-{digest}"


def verify_stress_id(
    stress_id: str | None,
    secret: str,
    prefix: str,
    expected_batch: str | None = None,
    expected_seq: int | None = None,
    business_request_id: str | None = None,
) -> tuple[bool, str | None, str | None, int | None]:
    if not stress_id:
        return False, "missing_stress_id", None, None
    pattern = re.compile(
        rf"^{re.escape(prefix)}-(?P<batch>[A-Za-z0-9][A-Za-z0-9._-]{{0,47}})-"
        rf"(?P<seq>\d{{6,}})-(?P<digest>[0-9A-F]{{20}})$"
    )
    match = pattern.fullmatch(str(stress_id))
    if not match:
        return False, "malformed_stress_id", None, None
    batch_id = match.group("batch")
    request_seq = int(match.group("seq"))
    if expected_batch is not None and batch_id != expected_batch:
        return False, "stress_batch_mismatch", batch_id, request_seq
    if expected_seq is not None and request_seq != expected_seq:
        return False, "stress_seq_mismatch", batch_id, request_seq
    if business_request_id:
        expected = make_stress_id(secret, prefix, batch_id, request_seq, business_request_id)
        if not hmac.compare_digest(expected, str(stress_id)):
            return False, "stress_signature_mismatch", batch_id, request_seq
    return True, None, batch_id, request_seq


def _int_or_none(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def evaluate_request(
    config: dict[str, Any],
    headers: dict[str, str] | Any,
    body: dict[str, Any] | None,
) -> StressDecision:
    body = body if isinstance(body, dict) else {}
    headers = lower_headers(headers)
    stress_config = config["stress"]

    header_batch = stress_config["header_batch"].lower()
    header_id = stress_config["header_id"].lower()
    header_seq = stress_config["header_seq"].lower()
    header_expected = stress_config["header_expected"].lower()
    header_load_test = stress_config["header_load_test"].lower()
    header_business_id = stress_config["header_business_id"].lower()

    batch_value = _header_or_body(headers, header_batch, body, "stress_batch", "batch_id")
    seq_value = _header_or_body(headers, header_seq, body, "stress_seq", "request_seq")
    business_value = _header_or_body(
        headers,
        header_business_id,
        body,
        "business_request_id",
        "request_id",
    )
    provided_id = _header_or_body(headers, header_id, body, "stress_id")
    load_test = parse_bool(
        _header_or_body(headers, header_load_test, body, "load_test"),
        default=False,
    )
    expected_value = _header_or_body(headers, header_expected, body, "stress_expected")
    expected_explicit = expected_value not in (None, "")
    expected = parse_bool(expected_value, default=load_test)

    batch_id = str(batch_value).strip() if batch_value not in (None, "") else None
    request_seq = _int_or_none(seq_value)
    business_request_id = (
        str(business_value).strip() if business_value not in (None, "") else None
    )
    provided_stress_id = (
        str(provided_id).strip() if provided_id not in (None, "") else None
    )
    if not expected_explicit and batch_id and request_seq and not provided_stress_id:
        expected = True
    if not business_request_id and batch_id and request_seq:
        business_request_id = f"{batch_id}-{request_seq:06d}"

    received_dye = {
        stress_config["header_batch"]: batch_id or "",
        stress_config["header_id"]: provided_stress_id or "",
        stress_config["header_seq"]: str(request_seq) if request_seq else "",
        stress_config["header_expected"]: "1" if expected else "0",
        stress_config["header_business_id"]: business_request_id or "",
    }
    missing_fields = [
        stress_config["header_id"] if not provided_stress_id else "",
        stress_config["header_batch"] if not batch_id else "",
        stress_config["header_seq"] if not request_seq else "",
    ]
    missing_fields = [item for item in missing_fields if item]

    batch_pattern = re.compile(stress_config["batch_pattern"])
    if batch_id and not batch_pattern.fullmatch(batch_id):
        return StressDecision(
            intent_load_test=load_test,
            expected=expected,
            batch_id=batch_id,
            request_seq=request_seq,
            business_request_id=business_request_id,
            provided_stress_id=provided_stress_id,
            stress_id=None,
            is_stress=False,
            id_valid=False,
            pending_review=True,
            pending_reason="invalid_batch_id",
            received_dye=received_dye,
            missing_fields=missing_fields,
            invalid_reason="invalid_batch_id",
        )

    if provided_stress_id:
        valid, reason, parsed_batch, parsed_seq = verify_stress_id(
            provided_stress_id,
            stress_config["secret"],
            stress_config["id_prefix"],
            expected_batch=batch_id,
            expected_seq=request_seq,
            business_request_id=business_request_id,
        )
        if valid:
            if not business_request_id and (parsed_batch or batch_id) and (parsed_seq or request_seq):
                business_request_id = (
                    f"{parsed_batch or batch_id}-{(parsed_seq or request_seq):06d}"
                )
            normalized_batch = parsed_batch or batch_id
            normalized_seq = parsed_seq or request_seq
            received_dye[stress_config["header_id"]] = provided_stress_id
            if normalized_batch:
                received_dye[stress_config["header_batch"]] = normalized_batch
            if normalized_seq:
                received_dye[stress_config["header_seq"]] = str(normalized_seq)
            if business_request_id:
                received_dye[stress_config["header_business_id"]] = business_request_id
            return StressDecision(
                intent_load_test=load_test,
                expected=True,
                batch_id=normalized_batch,
                request_seq=normalized_seq,
                business_request_id=business_request_id,
                provided_stress_id=provided_stress_id,
                stress_id=provided_stress_id,
                is_stress=True,
                id_valid=True,
                pending_review=False,
                pending_reason=None,
                received_dye=received_dye,
                missing_fields=[],
            )
        return StressDecision(
            intent_load_test=load_test,
            expected=expected or bool(provided_stress_id),
            batch_id=batch_id,
            request_seq=request_seq,
            business_request_id=business_request_id,
            provided_stress_id=provided_stress_id,
            stress_id=None,
            is_stress=False,
            id_valid=False,
            pending_review=True,
            pending_reason=reason or "invalid_stress_id",
            received_dye=received_dye,
            missing_fields=missing_fields,
            invalid_reason=reason or "invalid_stress_id",
        )

    if load_test:
        if batch_id and request_seq and business_request_id:
            generated = make_stress_id(
                stress_config["secret"],
                stress_config["id_prefix"],
                batch_id,
                request_seq,
                business_request_id,
            )
            received_dye[stress_config["header_id"]] = generated
            return StressDecision(
                intent_load_test=True,
                expected=True,
                batch_id=batch_id,
                request_seq=request_seq,
                business_request_id=business_request_id,
                provided_stress_id=None,
                stress_id=generated,
                is_stress=True,
                id_valid=True,
                pending_review=False,
                pending_reason=None,
                received_dye=received_dye,
                missing_fields=[],
            )
        return StressDecision(
            intent_load_test=True,
            expected=True,
            batch_id=batch_id,
            request_seq=request_seq,
            business_request_id=business_request_id,
            provided_stress_id=None,
            stress_id=None,
            is_stress=False,
            id_valid=False,
            pending_review=True,
            pending_reason="missing_batch_or_sequence",
            received_dye=received_dye,
            missing_fields=missing_fields,
            invalid_reason="missing_batch_or_sequence",
        )

    pending_reason = None
    if expected and missing_fields:
        pending_reason = "missing_stress_id"
    return StressDecision(
        intent_load_test=False,
        expected=expected or bool(provided_stress_id),
        batch_id=batch_id,
        request_seq=request_seq,
        business_request_id=business_request_id,
        provided_stress_id=None,
        stress_id=None,
        is_stress=False,
        id_valid=False,
        pending_review=bool(pending_reason),
        pending_reason=pending_reason,
        received_dye=received_dye,
        missing_fields=missing_fields,
        invalid_reason="missing_stress_id" if pending_reason else None,
    )


def build_dye(
    config: dict[str, Any],
    stress_id: str | None,
    batch_id: str | None,
    request_seq: int | None,
    expected: bool,
    business_request_id: str | None,
) -> dict[str, str]:
    stress_config = config["stress"]
    dye = {
        stress_config["header_expected"]: "1" if expected else "0",
    }
    if stress_id:
        dye[stress_config["header_id"]] = stress_id
    if batch_id:
        dye[stress_config["header_batch"]] = batch_id
    if request_seq is not None:
        dye[stress_config["header_seq"]] = str(request_seq)
    if business_request_id:
        dye[stress_config["header_business_id"]] = business_request_id
    return dye


def required_dye_fields(config: dict[str, Any]) -> list[str]:
    stress_config = config["stress"]
    return [
        stress_config["header_id"],
        stress_config["header_batch"],
        stress_config["header_seq"],
    ]
