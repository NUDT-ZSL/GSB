"""Adjudication core and independent audit review."""

from __future__ import annotations

import hashlib
import hmac
import math
from pathlib import Path
import time
from typing import Any, Callable, Mapping

from .canonical import (
    CanonicalRequest,
    RequestValidationError,
    TIMESTAMP_RE,
    canonicalize_query,
    canonicalize_request,
    compute_hmac_sha256,
    verify_hmac_sha256,
)
from .config import ConfigManager, ConfigSnapshot
from .storage import (
    Database,
    EmergencyAuditLog,
    GENESIS_HASH,
    StorageUnavailable,
    compute_record_hash,
)


ALLOW = "ALLOW"
REJECT = "REJECT"
DUPLICATE = "DUPLICATE"


class AdjudicationCore:
    """Reusable, thread-safe adjudication kernel.

    Construct one instance per gateway process. The HTTP layer and test scripts
    both call ``adjudicate()``; no HTTP-specific state is held here.
    """

    def __init__(
        self,
        config_path: str | Path,
        db_path: str | Path,
        *,
        clock: Callable[[], float] | None = None,
        clock_offset_override: int = 0,
        busy_timeout_seconds: float = 0.5,
        retry_seconds: float = 2.0,
    ) -> None:
        self.config = ConfigManager(
            config_path, clock_offset_override=clock_offset_override
        )
        self.db_path = Path(db_path)
        self.db = Database(
            self.db_path,
            busy_timeout_seconds=busy_timeout_seconds,
            retry_seconds=retry_seconds,
        )
        self.emergency = EmergencyAuditLog(
            str(self.db_path) + ".emergency-audit.jsonl"
        )
        self.clock = clock or time.time
        self._db_ready = False
        self._startup_storage_error: str | None = None
        try:
            self.db.initialize()
            self._db_ready = True
        except Exception as exc:
            self._startup_storage_error = str(exc)
        self._flush_emergency()

    # ------------------------------------------------------------------
    # Public adjudication API
    # ------------------------------------------------------------------
    def adjudicate(
        self, payload: Any, *, base_time: float | int | None = None
    ) -> dict[str, Any]:
        """Adjudicate one envelope. This method never raises for bad input."""

        try:
            return self._adjudicate(payload, base_time=base_time)
        except Exception as exc:
            # Last-resort guard. The HTTP process must stay alive and expose a
            # deterministic business rejection even for an unexpected fault.
            snapshot = self.config.snapshot()
            logical_now = self._logical_time(snapshot, base_time)
            fields = self._empty_audit_fields(
                snapshot, logical_now, "INTERNAL_ERROR", str(exc)
            )
            return self._reject_with_audit(fields, detail="internal adjudication error")

    def _adjudicate(self, payload: Any, *, base_time: float | int | None) -> dict[str, Any]:
        if not isinstance(payload, Mapping):
            snapshot = self.config.snapshot()
            logical_now = self._logical_time(snapshot, base_time)
            fields = self._empty_audit_fields(
                snapshot,
                logical_now,
                "INVALID_REQUEST",
                "request JSON must be an object",
            )
            return self._reject_with_audit(fields, detail="request JSON must be an object")

        snapshot = self.config.snapshot()
        logical_now = self._logical_time(snapshot, base_time)
        self._flush_emergency()

        try:
            request = canonicalize_request(payload)
        except RequestValidationError as exc:
            fields = self._empty_audit_fields(
                snapshot, logical_now, exc.code, exc.message, payload
            )
            return self._reject_with_audit(fields, detail=exc.message)

        fields = self._audit_fields_for(request, snapshot, logical_now)

        if request.timestamp is None:
            fields.update(
                window_valid=False,
                timestamp_delta=None,
                window_reason="TIMESTAMP_INVALID",
            )
        else:
            delta = logical_now - request.timestamp
            window_valid = abs(delta) <= snapshot.window_seconds
            if window_valid:
                window_reason = "WITHIN_WINDOW"
            elif delta > snapshot.window_seconds:
                window_reason = "TOO_OLD"
            else:
                window_reason = "TOO_NEW"
            fields.update(
                window_valid=window_valid,
                timestamp_delta=delta,
                window_reason=window_reason,
            )

        if not snapshot.usable:
            fields.update(
                reason_code="CONFIG_INVALID",
                detail=snapshot.error or "no usable configuration",
            )
            return self._reject_with_audit(fields)

        secret = snapshot.keys.get(request.key_id)
        if secret is None:
            fields.update(
                signature_valid=False,
                reason_code="UNKNOWN_KEY_ID",
                detail="the supplied key identifier is not configured",
            )
            return self._reject_with_audit(fields)

        signature_valid = verify_hmac_sha256(
            secret, request.canonical_string, request.signature
        )
        fields["signature_valid"] = signature_valid
        if not signature_valid:
            fields.update(
                reason_code="SIGNATURE_MISMATCH",
                detail="HMAC-SHA256 signature does not match the canonical request",
            )
            return self._reject_with_audit(fields)

        if request.timestamp is None:
            fields.update(
                reason_code="INVALID_TIMESTAMP",
                detail="timestamp is not a valid non-negative epoch second",
            )
            return self._reject_with_audit(fields)

        if not window_valid:
            fields.update(
                reason_code="TIMESTAMP_OUT_OF_WINDOW",
                detail=(
                    f"timestamp is outside the ±{snapshot.window_seconds}s "
                    "allowed window"
                ),
            )
            return self._reject_with_audit(fields)

        fields.update(
            nonce_unique=None,
            nonce_check="NOT_EVALUATED",
            final_decision=ALLOW,
            reason_code="OK",
            competition_result="NONCE_REGISTERED",
        )
        return self._reserve_and_respond(request, fields, logical_now, snapshot)

    # ------------------------------------------------------------------
    # Audit persistence and response construction
    # ------------------------------------------------------------------
    def _reject_with_audit(
        self, fields: dict[str, Any], *, detail: str | None = None
    ) -> dict[str, Any]:
        fields.update(
            final_decision=REJECT,
            nonce_unique=None,
            nonce_check="NOT_EVALUATED",
        )
        if detail is not None:
            fields["detail"] = detail
        return self._append_and_respond(fields)

    def _reserve_and_respond(
        self,
        request: CanonicalRequest,
        fields: dict[str, Any],
        logical_now: int,
        snapshot: ConfigSnapshot,
    ) -> dict[str, Any]:
        if request.timestamp is None:
            fields.update(
                final_decision=REJECT,
                reason_code="INVALID_TIMESTAMP",
            )
            return self._append_and_respond(fields)

        try:
            self._ensure_database()
            audit = self.db.reserve_nonce_and_append(
                fields,
                key_id=request.key_id,
                nonce=request.nonce,
                request_timestamp=request.timestamp,
                logical_now=logical_now,
                window_seconds=snapshot.window_seconds,
            )
            return self._response_from_audit(audit)
        except Exception as exc:
            # Any failure means we cannot prove first use. Never allow.
            failed = dict(fields)
            failed.update(
                final_decision=REJECT,
                nonce_unique=None,
                nonce_check="STORE_UNAVAILABLE",
                reason_code="STORAGE_BUSY",
                competition_result="STORAGE_UNAVAILABLE",
                detail=(
                    "SQLite nonce registration unavailable; request was not "
                    f"allowed ({type(exc).__name__})"
                ),
            )
            return self._emergency_response(failed)

    def _append_and_respond(self, fields: dict[str, Any]) -> dict[str, Any]:
        try:
            self._ensure_database()
            audit = self.db.append_audit(fields)
            return self._response_from_audit(audit)
        except Exception:
            failed = dict(fields)
            original_reason = failed.get("reason_code")
            failed.update(
                final_decision=REJECT,
                nonce_unique=None,
                nonce_check="STORE_UNAVAILABLE",
                reason_code="STORAGE_BUSY",
                competition_result="STORAGE_UNAVAILABLE",
                detail=(
                    "audit ledger and nonce store unavailable; request was not "
                    f"allowed (original reason: {original_reason})"
                ),
            )
            return self._emergency_response(failed)

    def _emergency_response(self, fields: dict[str, Any]) -> dict[str, Any]:
        emergency_id: str | None = None
        emergency_error: str | None = None
        try:
            emergency_id = self.emergency.append(fields)
        except Exception as exc:
            emergency_error = f"emergency audit write failed: {type(exc).__name__}"
        response = self._base_response(
            fields,
            audit_id=emergency_id,
            record_hash=None,
            sequence=None,
            audit_pending=emergency_id is not None,
        )
        if emergency_error:
            response["checks"]["audit_error"] = emergency_error
            response["reason_code"] = "AUDIT_UNAVAILABLE"
        return response

    def _response_from_audit(self, audit: Mapping[str, Any]) -> dict[str, Any]:
        payload = audit["payload"]
        fields = self._fields_from_payload(payload)
        return self._base_response(
            fields,
            audit_id=audit.get("audit_id"),
            record_hash=audit.get("record_hash"),
            sequence=audit.get("sequence"),
            audit_pending=False,
        )

    def _base_response(
        self,
        fields: Mapping[str, Any],
        *,
        audit_id: str | None,
        record_hash: str | None,
        sequence: int | None,
        audit_pending: bool,
    ) -> dict[str, Any]:
        final_decision = str(fields.get("final_decision", REJECT))
        return {
            "decision": final_decision,
            "allowed": final_decision == ALLOW,
            "reason_code": fields.get("reason_code", "REJECTED"),
            "audit_id": audit_id,
            "audit_pending": audit_pending,
            "audit_sequence": sequence,
            "audit_record_hash": record_hash,
            "logical_time": fields.get("logical_time"),
            "canonical_string": fields.get("canonical_string", ""),
            "request": {
                "method": fields.get("method"),
                "path": fields.get("path"),
                "query": fields.get("raw_query"),
                "canonical_query": fields.get("canonical_query"),
                "body_sha256": fields.get("body_sha256"),
                "timestamp": fields.get("timestamp_raw"),
                "nonce": fields.get("nonce"),
                "key_id": fields.get("key_id"),
            },
            "checks": {
                "canonical_valid": bool(fields.get("canonical_valid")),
                "signature_valid": bool(fields.get("signature_valid")),
                "timestamp_valid": fields.get("timestamp_parsed") is not None,
                "window_valid": bool(fields.get("window_valid")),
                "window_seconds": fields.get("window_seconds"),
                "timestamp_delta": fields.get("timestamp_delta"),
                "window_reason": fields.get("window_reason"),
                "nonce_unique": fields.get("nonce_unique"),
                "nonce_check": fields.get("nonce_check", "NOT_EVALUATED"),
                "competition_result": fields.get(
                    "competition_result", "NOT_REACHED"
                ),
                "config_status": fields.get("config_status"),
                "config_version": fields.get("config_version"),
                "config_error": fields.get("config_error"),
            },
            "detail": fields.get("detail"),
        }

    # ------------------------------------------------------------------
    # Audit review
    # ------------------------------------------------------------------
    def review_audit(self, audit_id: str) -> dict[str, Any]:
        """Re-run canonicalization and HMAC verification from ledger data."""

        try:
            record = self.db.get_audit(audit_id)
        except Exception as exc:
            return {
                "audit_id": audit_id,
                "consistent": False,
                "status": "AUDIT_STORAGE_UNAVAILABLE",
                "error": type(exc).__name__,
            }
        if record is None:
            return {
                "audit_id": audit_id,
                "consistent": False,
                "status": "NOT_FOUND",
            }

        payload = record["payload"]
        request = payload.get("request") or {}
        snapshot = self.config.snapshot()
        key = snapshot.keys.get(request.get("key_id"))
        checks: dict[str, Any] = {}

        canonical_string = ""
        canonical_query = ""
        canonical_error: str | None = None
        try:
            reconstructed = {
                "method": request.get("method"),
                "path": request.get("path"),
                "query": request.get("raw_query") or "",
                "body_sha256": request.get("body_sha256"),
                "timestamp": request.get("timestamp"),
                "nonce": request.get("nonce"),
                "key_id": request.get("key_id"),
                "signature": request.get("signature"),
            }
            normalized = canonicalize_request(
                reconstructed, require_signature=True
            )
            canonical_string = normalized.canonical_string
            canonical_query = normalized.canonical_query
        except Exception as exc:
            canonical_error = str(exc)

        if canonical_error is None:
            canonical_consistent = (
                canonical_string == payload.get("canonical_string")
                and canonical_query
                == (request.get("canonical_query") or canonical_query)
                and payload.get("canonical_valid") is True
            )
            canonical_reexecuted = True
        else:
            # Some rejected envelopes never had enough valid fields to form a
            # canonical string. Such a record is internally consistent when it
            # explicitly says canonical_valid=false and stores no fake string.
            canonical_consistent = (
                payload.get("canonical_valid") is False
                and payload.get("canonical_string") == ""
            )
            canonical_reexecuted = False

        signature_recomputed = False
        signature_recomputable = key is not None and canonical_error is None
        if signature_recomputable:
            expected = compute_hmac_sha256(key, canonical_string)
            signature_recomputed = hmac.compare_digest(
                expected, str(request.get("signature", "")).lower()
            )
        reason_code = payload.get("reason_code")
        stored_signature_valid = bool(payload.get("signature_valid"))
        signature_not_evaluated = (
            stored_signature_valid is False
            and reason_code in {
                "CONFIG_INVALID",
                "INVALID_REQUEST",
                "INVALID_BODY_DIGEST",
                "INTERNAL_ERROR",
                "AUDIT_UNAVAILABLE",
            }
        )
        if signature_not_evaluated:
            signature_consistent = True
        elif signature_recomputable:
            signature_consistent = signature_recomputed == stored_signature_valid
        elif (
            key is None
            and stored_signature_valid is False
            and reason_code == "UNKNOWN_KEY_ID"
        ):
            # The current key configuration still proves that this key id was
            # absent when the ledger explicitly recorded that rejection.
            signature_consistent = True
        else:
            signature_consistent = False

        timestamp_raw = str(request.get("timestamp", ""))
        timestamp_parsed = (
            int(timestamp_raw) if TIMESTAMP_RE.fullmatch(timestamp_raw) else None
        )
        stored_window = payload.get("window_seconds")
        logical_time = int(payload.get("logged_at", 0))
        if timestamp_parsed is not None and isinstance(stored_window, int):
            expected_window_valid = abs(logical_time - timestamp_parsed) <= stored_window
        else:
            expected_window_valid = False
        if (
            canonical_error is not None
            and payload.get("window_valid") is False
            and payload.get("window_reason") == "NOT_EVALUATED"
        ):
            window_consistent = True
        else:
            window_consistent = (
                expected_window_valid == bool(payload.get("window_valid"))
            )

        stored_final = payload.get("final_decision")
        if not bool(payload.get("canonical_valid")):
            expected_final = REJECT
        elif not signature_consistent:
            expected_final = REJECT
        elif not expected_window_valid:
            expected_final = REJECT
        elif payload.get("nonce_unique") is False:
            expected_final = DUPLICATE
        elif payload.get("nonce_unique") is True:
            expected_final = ALLOW
        else:
            expected_final = stored_final
        decision_consistent = expected_final == stored_final

        recomputed_hash = compute_record_hash(
            str(payload.get("previous_hash", "")), record["payload_json"]
        )
        hash_consistent = hmac.compare_digest(
            recomputed_hash, str(record.get("record_hash", ""))
        )
        chain_linked = record.get("previous_hash") == payload.get(
            "previous_hash"
        )
        if int(record.get("sequence", 0)) > 1:
            try:
                previous = self.db.get_audit_by_sequence(
                    int(record["sequence"]) - 1
                )
            except Exception:
                previous = None
            chain_linked = (
                chain_linked
                and previous is not None
                and previous.get("record_hash") == record.get("previous_hash")
            )
        elif record.get("previous_hash") != GENESIS_HASH:
            chain_linked = False

        checks.update(
            {
                "canonical": canonical_consistent,
                "signature_recomputable": signature_recomputable,
                "signature": signature_consistent,
                "window": window_consistent,
                "decision": decision_consistent,
                "record_hash": hash_consistent,
                "chain_link": chain_linked,
            }
        )
        consistent = all(
            value
            for name, value in checks.items()
            if name != "signature_recomputable"
        )
        return {
            "audit_id": audit_id,
            "status": "CONSISTENT" if consistent else "INCONSISTENT",
            "consistent": consistent,
            "checks": checks,
            "recomputed": {
                "canonical_reexecuted": canonical_reexecuted,
                "canonical_string": canonical_string,
                "canonical_query": canonical_query,
                "signature_valid": signature_recomputed
                if signature_recomputable
                else None,
                "window_valid": expected_window_valid,
                "final_decision": expected_final,
            },
            "stored": {
                "canonical_string": payload.get("canonical_string"),
                "signature_valid": payload.get("signature_valid"),
                "window_valid": payload.get("window_valid"),
                "nonce_unique": payload.get("nonce_unique"),
                "final_decision": stored_final,
                "reason_code": payload.get("reason_code"),
                "logical_time": logical_time,
                "window_seconds": stored_window,
            },
            "chain": {
                "sequence": record.get("sequence"),
                "previous_hash": record.get("previous_hash"),
                "record_hash": record.get("record_hash"),
            },
            "error": canonical_error,
        }

    def verify_ledger(self) -> dict[str, Any]:
        """Verify the entire hash chain and re-review every audit record."""

        try:
            records = self.db.all_audits()
        except Exception as exc:
            return {
                "consistent": False,
                "status": "AUDIT_STORAGE_UNAVAILABLE",
                "error": type(exc).__name__,
            }
        previous = GENESIS_HASH
        sequence = 1
        broken: list[str] = []
        for record in records:
            payload = record["payload"]
            expected_hash = compute_record_hash(
                previous, record["payload_json"]
            )
            link_ok = (
                record["sequence"] == sequence
                and record["previous_hash"] == previous
                and hmac.compare_digest(
                    expected_hash, str(record["record_hash"])
                )
            )
            if not link_ok:
                broken.append(record["audit_id"])
            review = self.review_audit(record["audit_id"])
            if not review.get("consistent"):
                broken.append(record["audit_id"])
            previous = record["record_hash"]
            sequence += 1
        return {
            "status": "CONSISTENT" if not broken else "INCONSISTENT",
            "consistent": not broken,
            "record_count": len(records),
            "broken_audit_ids": sorted(set(broken)),
            "head_hash": previous,
        }

    # ------------------------------------------------------------------
    # Operational helpers
    # ------------------------------------------------------------------
    def get_audit(self, audit_id: str) -> dict[str, Any] | None:
        self._ensure_database()
        return self.db.get_audit(audit_id)

    def list_audits(
        self, *, limit: int = 100, offset: int = 0
    ) -> list[dict[str, Any]]:
        self._ensure_database()
        return self.db.list_audits(limit=limit, offset=offset)

    def health(self) -> dict[str, Any]:
        snapshot = self.config.snapshot()
        database_ok = True
        database_error = None
        try:
            self._ensure_database()
            self.db.get_audit_by_sequence(0)
        except Exception as exc:
            database_ok = False
            database_error = type(exc).__name__
        return {
            "status": "ok" if snapshot.usable and database_ok else "degraded",
            "config_status": snapshot.status,
            "config_error": snapshot.error,
            "config_warnings": list(snapshot.warnings),
            "window_seconds": snapshot.window_seconds,
            "database_ok": database_ok,
            "database_error": database_error,
            "startup_storage_error": self._startup_storage_error,
            "db_path": str(self.db_path),
        }

    def _ensure_database(self) -> None:
        if self._db_ready:
            return
        self.db.initialize()
        self._db_ready = True
        self._startup_storage_error = None

    def _flush_emergency(self) -> None:
        try:
            self._ensure_database()
            self.emergency.flush_into(self.db.append_audit)
        except Exception:
            # A pending emergency record must not prevent an explicit
            # STORAGE_BUSY response for the current request.
            pass

    def _logical_time(
        self, snapshot: ConfigSnapshot, base_time: float | int | None
    ) -> int:
        base = self.clock() if base_time is None else float(base_time)
        return int(math.floor(base)) + int(snapshot.clock_offset_seconds)

    def _audit_fields_for(
        self,
        request: CanonicalRequest,
        snapshot: ConfigSnapshot,
        logical_now: int,
    ) -> dict[str, Any]:
        return {
            "method": request.method,
            "path": request.path,
            "raw_query": request.raw_query,
            "canonical_query": request.canonical_query,
            "body_sha256": request.body_sha256,
            "timestamp_raw": request.timestamp_raw,
            "timestamp_parsed": request.timestamp,
            "nonce": request.nonce,
            "key_id": request.key_id,
            "signature": request.signature,
            "canonical_string": request.canonical_string,
            "canonical_valid": True,
            "signature_valid": False,
            "window_valid": False,
            "timestamp_delta": None,
            "window_reason": "NOT_EVALUATED",
            "nonce_unique": None,
            "nonce_check": "NOT_EVALUATED",
            "final_decision": REJECT,
            "reason_code": "REJECTED",
            "logical_time": logical_now,
            "window_seconds": snapshot.window_seconds,
            "config_version": snapshot.version,
            "config_status": snapshot.status,
            "config_error": snapshot.error,
            "competition_result": "NOT_REACHED",
            "detail": None,
        }

    def _empty_audit_fields(
        self,
        snapshot: ConfigSnapshot,
        logical_now: int,
        reason_code: str,
        detail: str,
        payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload = payload or {}

        def safe_text(name: str, limit: int = 512) -> str | None:
            value = payload.get(name)
            return value[:limit] if isinstance(value, str) else None

        return {
            "method": safe_text("method"),
            "path": safe_text("path"),
            "raw_query": safe_text("query"),
            "canonical_query": "",
            "body_sha256": safe_text("body_sha256"),
            "timestamp_raw": safe_text("timestamp"),
            "timestamp_parsed": None,
            "nonce": safe_text("nonce"),
            "key_id": safe_text("key_id"),
            "signature": safe_text("signature"),
            "canonical_string": "",
            "canonical_valid": False,
            "signature_valid": False,
            "window_valid": False,
            "timestamp_delta": None,
            "window_reason": "NOT_EVALUATED",
            "nonce_unique": None,
            "nonce_check": "NOT_EVALUATED",
            "final_decision": REJECT,
            "reason_code": reason_code,
            "logical_time": logical_now,
            "window_seconds": snapshot.window_seconds,
            "config_version": snapshot.version,
            "config_status": snapshot.status,
            "config_error": snapshot.error,
            "competition_result": "NOT_REACHED",
            "detail": detail,
        }

    @staticmethod
    def _fields_from_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
        request = payload.get("request") or {}
        return {
            "method": request.get("method"),
            "path": request.get("path"),
            "raw_query": request.get("raw_query"),
            "canonical_query": request.get("canonical_query"),
            "body_sha256": request.get("body_sha256"),
            "timestamp_raw": request.get("timestamp"),
            "timestamp_parsed": payload.get("timestamp_parsed"),
            "nonce": request.get("nonce"),
            "key_id": request.get("key_id"),
            "signature": request.get("signature"),
            "canonical_string": payload.get("canonical_string"),
            "canonical_valid": payload.get("canonical_valid"),
            "signature_valid": payload.get("signature_valid"),
            "window_valid": payload.get("window_valid"),
            "timestamp_delta": payload.get("timestamp_delta"),
            "window_reason": payload.get("window_reason"),
            "nonce_unique": payload.get("nonce_unique"),
            "nonce_check": payload.get("nonce_check"),
            "final_decision": payload.get("final_decision"),
            "reason_code": payload.get("reason_code"),
            "logical_time": payload.get("logged_at"),
            "window_seconds": payload.get("window_seconds"),
            "config_version": payload.get("config_version"),
            "config_status": payload.get("config_status"),
            "config_error": payload.get("config_error"),
            "competition_result": payload.get("competition_result"),
            "detail": payload.get("detail"),
        }


def canonical_string_from_fields(
    method: str,
    path: str,
    raw_query: str,
    body_sha256: str,
    timestamp: str,
    nonce: str,
) -> str:
    """Small convenience helper used by examples and tests."""

    canonical_query, _ = canonicalize_query(query=raw_query)
    return "\n".join(
        [
            method.upper(),
            path,
            canonical_query,
            body_sha256,
            timestamp,
            nonce,
        ]
    )


def request_fingerprint(canonical_string: str) -> str:
    return hashlib.sha256(canonical_string.encode("utf-8")).hexdigest()


def adjudicate(
    request: Any,
    *,
    config_path: str | Path,
    db_path: str | Path,
    clock: Callable[[], float] | None = None,
    clock_offset_override: int = 0,
    busy_timeout_seconds: float = 0.5,
    retry_seconds: float = 2.0,
) -> dict[str, Any]:
    """Standalone one-request adjudication helper.

    Long-running gateway processes should construct one ``AdjudicationCore``
    and reuse it; this function is convenient for scripts and library callers.
    """

    core = AdjudicationCore(
        config_path,
        db_path,
        clock=clock,
        clock_offset_override=clock_offset_override,
        busy_timeout_seconds=busy_timeout_seconds,
        retry_seconds=retry_seconds,
    )
    return core.adjudicate(request)
