"""Independent, pure-function reference path for routing comparisons.

This module deliberately does not import the production parser or engine.
Only the shared data contract in :mod:`gateway_router.models` is used.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .models import (
    ATTR_BACKEND_DISABLED,
    ATTR_CERT_EXPIRED,
    ATTR_MALFORMED,
    ATTR_MAPPING_MISSING,
    ATTRIBUTION_PRIORITY,
    BACKEND_DISABLED,
    CERT_DISABLED,
    CERT_EXPIRED,
    CERT_NONE,
    CERT_NOT_YET_VALID,
    MALFORMED_ALPN,
    MALFORMED_EXTENSION_HEADER,
    MALFORMED_EXTENSION_LENGTH,
    MALFORMED_EXTENSION_SECTION_LENGTH,
    MALFORMED_FRAME,
    MALFORMED_HEX,
    MALFORMED_NO_SNI,
    MALFORMED_SNI,
    MALFORMED_SUPPORTED_VERSIONS,
    MAPPING_MISSING,
    NO_USABLE_CERTIFICATE,
    PARSE_OK,
    PARSE_REJECTED,
    ROUTE_OK,
    ROUTE_REJECTED,
    BackendState,
    Certificate,
    HandshakeEvent,
    SNIMapping,
)


@dataclass(frozen=True)
class ReferenceDecision:
    connection_id: int
    parse_status: str
    status: str
    sni: Optional[str]
    alpn: Tuple[str, ...]
    supported_versions: Tuple[int, ...]
    route_target: Optional[str]
    backend: Optional[str]
    certificate_fingerprint: Optional[str]
    rejection_code: Optional[str]
    primary_attribution: Optional[str]
    secondary_attributions: Tuple[str, ...]
    error_offset: Optional[int]
    field_path: str

    def fields(self) -> Dict[str, Any]:
        return {
            "parse_status": self.parse_status,
            "status": self.status,
            "sni": self.sni,
            "alpn": self.alpn,
            "supported_versions": self.supported_versions,
            "route_target": self.route_target,
            "backend": self.backend,
            "certificate_fingerprint": self.certificate_fingerprint,
            "rejection_code": self.rejection_code,
            "primary_attribution": self.primary_attribution,
            "secondary_attributions": self.secondary_attributions,
            "error_offset": self.error_offset,
            "field_path": self.field_path,
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "connection_id": self.connection_id,
            **self.fields(),
            "secondary_attributions": list(self.secondary_attributions),
        }


@dataclass(frozen=True)
class ReferenceDifference:
    connection_id: int
    field: str
    main_value: Any
    reference_value: Any

    def to_dict(self) -> Dict[str, Any]:
        return {
            "connection_id": self.connection_id,
            "field": self.field,
            "main_value": self.main_value,
            "reference_value": self.reference_value,
        }


@dataclass(frozen=True)
class ReferenceComparison:
    equal: bool
    connection_count: int
    differences: Tuple[ReferenceDifference, ...]
    first_difference: Optional[ReferenceDifference]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "equal": self.equal,
            "connection_count": self.connection_count,
            "differences": [difference.to_dict() for difference in self.differences],
            "first_difference": (
                self.first_difference.to_dict()
                if self.first_difference is not None
                else None
            ),
        }


class _RefFailure(Exception):
    def __init__(
        self, code: str, offset: int, field_path: str, detail: str
    ) -> None:
        super().__init__(detail)
        self.code = code
        self.offset = offset
        self.field_path = field_path
        self.detail = detail


def _hex_bytes(text: str) -> bytes:
    value = "".join(
        character
        for character in text.strip()
        if character not in " \t\r\n:_-"
    )
    if value.lower().startswith("0x"):
        value = value[2:]
    if len(value) % 2:
        raise _RefFailure(
            MALFORMED_HEX, 0, "client_hello.hex", "odd-length hexadecimal input"
        )
    try:
        return bytes.fromhex(value)
    except ValueError as exc:
        raise _RefFailure(
            MALFORMED_HEX, 0, "client_hello.hex", str(exc)
        ) from exc


def _ref_parse(connection_id: int, text: str) -> Dict[str, Any]:
    try:
        raw = _hex_bytes(text)
        body, base = _ref_body_location(raw)
        sni, alpn, versions = _ref_body(body, base)
    except _RefFailure as failure:
        return {
            "parse_status": PARSE_REJECTED,
            "sni": None,
            "alpn": (),
            "supported_versions": (),
            "rejection_code": failure.code,
            "error_offset": failure.offset,
            "field_path": failure.field_path,
        }
    return {
        "parse_status": PARSE_OK,
        "sni": sni,
        "alpn": tuple(alpn),
        "supported_versions": tuple(versions),
        "rejection_code": None,
        "error_offset": None,
        "field_path": "client_hello",
    }


def _ref_body_location(raw: bytes) -> Tuple[bytes, int]:
    if not raw:
        raise _RefFailure(MALFORMED_FRAME, 0, "client_hello", "empty input")
    if raw[0] == 22:
        if len(raw) < 5:
            raise _RefFailure(
                MALFORMED_FRAME, len(raw), "tls_record.header", "short record header"
            )
        declared_end = 5 + int.from_bytes(raw[3:5], "big")
        if declared_end > len(raw):
            raise _RefFailure(
                MALFORMED_FRAME, 3, "tls_record.length", "record length overflow"
            )
        content, base = raw[5:declared_end], 5
    else:
        content, base = raw, 0
    if not content:
        raise _RefFailure(
            MALFORMED_FRAME, base, "client_hello", "empty record payload"
        )
    if content[0] != 1:
        return content, base
    if len(content) < 4:
        raise _RefFailure(
            MALFORMED_FRAME,
            base + len(content),
            "handshake.header",
            "short handshake header",
        )
    declared_end = 4 + int.from_bytes(content[1:4], "big")
    if declared_end > len(content):
        raise _RefFailure(
            MALFORMED_FRAME,
            base + 1,
            "handshake.length",
            "ClientHello length overflow",
        )
    return content[4:declared_end], base + 4


def _ref_body(body: bytes, base: int) -> Tuple[str, List[str], List[int]]:
    if len(body) < 34:
        raise _RefFailure(
            MALFORMED_FRAME, base + len(body), "client_hello", "short ClientHello"
        )
    cursor = 34
    if cursor >= len(body):
        raise _RefFailure(
            MALFORMED_FRAME, base + cursor, "client_hello.session_id", "missing session id"
        )
    session_length = body[cursor]
    cursor += 1
    cursor += session_length
    if cursor + 2 > len(body):
        raise _RefFailure(
            MALFORMED_FRAME,
            base + len(body),
            "client_hello.cipher_suites",
            "missing cipher suite length",
        )
    cipher_length = int.from_bytes(body[cursor : cursor + 2], "big")
    cursor += 2
    cursor += cipher_length
    if cursor >= len(body):
        raise _RefFailure(
            MALFORMED_FRAME,
            base + len(body),
            "client_hello.compression_methods",
            "missing compression method length",
        )
    compression_length = body[cursor]
    cursor += 1
    cursor += compression_length
    if cursor > len(body):
        raise _RefFailure(
            MALFORMED_FRAME,
            base + len(body),
            "client_hello.compression_methods",
            "compression methods overflow",
        )
    if cursor == len(body):
        raise _RefFailure(
            MALFORMED_NO_SNI,
            base + cursor,
            "client_hello.extensions.sni",
            "no extensions section",
        )
    if cursor + 2 > len(body):
        raise _RefFailure(
            MALFORMED_FRAME,
            base + cursor,
            "client_hello.extensions.length",
            "missing extensions length",
        )
    section_length = int.from_bytes(body[cursor : cursor + 2], "big")
    section_length_offset = cursor
    cursor += 2
    section_end = cursor + section_length
    if section_end > len(body):
        raise _RefFailure(
            MALFORMED_EXTENSION_SECTION_LENGTH,
            base + section_length_offset,
            "client_hello.extensions.length",
            "extensions section length overflow",
        )

    sni: Optional[str] = None
    alpn: List[str] = []
    versions: List[int] = []
    extension_number = 0
    while cursor < section_end:
        if section_end - cursor < 4:
            raise _RefFailure(
                MALFORMED_EXTENSION_HEADER,
                base + cursor,
                "client_hello.extensions[]",
                "extension header is shorter than 4 bytes",
            )
        extension_type = int.from_bytes(body[cursor : cursor + 2], "big")
        length_offset = cursor + 2
        extension_length = int.from_bytes(body[length_offset : length_offset + 2], "big")
        payload_start = cursor + 4
        available = section_end - payload_start
        prefix = f"client_hello.extensions[{extension_number}]"
        if extension_length > available:
            raise _RefFailure(
                MALFORMED_EXTENSION_LENGTH,
                base + length_offset,
                f"{prefix}.length",
                "extension payload length overflow",
            )
        payload_end = payload_start + extension_length
        payload = body[payload_start:payload_end]
        if extension_type == 0:
            sni = _ref_parse_sni(payload, base + payload_start, prefix)
        elif extension_type == 16:
            alpn = _ref_parse_alpn(payload, base + payload_start, prefix)
        elif extension_type == 43:
            versions = _ref_parse_versions(payload, base + payload_start, prefix)
        cursor = payload_end
        extension_number += 1
    if sni is None:
        raise _RefFailure(
            MALFORMED_NO_SNI,
            base + section_end,
            "client_hello.extensions.sni",
            "SNI host_name is absent",
        )
    return sni, alpn, versions


def _ref_parse_sni(
    payload: bytes, base: int, prefix: str
) -> Optional[str]:
    if len(payload) < 2:
        if not payload:
            return None
        raise _RefFailure(
            MALFORMED_SNI,
            base,
            f"{prefix}.server_name_list_length",
            "short SNI list length",
        )
    list_end = 2 + int.from_bytes(payload[:2], "big")
    if list_end > len(payload):
        raise _RefFailure(
            MALFORMED_SNI,
            base,
            f"{prefix}.server_name_list_length",
            "SNI list overflow",
        )
    cursor = 2
    while cursor < list_end:
        if cursor + 3 > len(payload):
            raise _RefFailure(
                MALFORMED_SNI,
                base + cursor,
                f"{prefix}.server_name",
                "short server name header",
            )
        name_type = payload[cursor]
        name_length = int.from_bytes(payload[cursor + 1 : cursor + 3], "big")
        cursor += 3
        if cursor + name_length > len(payload):
            raise _RefFailure(
                MALFORMED_SNI,
                base + cursor,
                f"{prefix}.server_name.length",
                "server name overflow",
            )
        if name_type == 0:
            try:
                return payload[cursor : cursor + name_length].decode("ascii")
            except UnicodeDecodeError as exc:
                raise _RefFailure(
                    MALFORMED_SNI,
                    base + cursor,
                    f"{prefix}.host_name",
                    f"non-ASCII host name: {exc}",
                ) from exc
        cursor += name_length
    return None


def _ref_parse_alpn(
    payload: bytes, base: int, prefix: str
) -> List[str]:
    if len(payload) < 2:
        if not payload:
            return []
        raise _RefFailure(
            MALFORMED_ALPN,
            base,
            f"{prefix}.protocol_name_list_length",
            "short ALPN list length",
        )
    list_end = 2 + int.from_bytes(payload[:2], "big")
    if list_end > len(payload):
        raise _RefFailure(
            MALFORMED_ALPN,
            base,
            f"{prefix}.protocol_name_list_length",
            "ALPN list overflow",
        )
    cursor = 2
    protocols: List[str] = []
    while cursor < list_end:
        if cursor >= len(payload):
            raise _RefFailure(
                MALFORMED_ALPN,
                base + cursor,
                f"{prefix}.protocol_name",
                "missing protocol length",
            )
        protocol_length = payload[cursor]
        cursor += 1
        if cursor + protocol_length > len(payload):
            raise _RefFailure(
                MALFORMED_ALPN,
                base + cursor,
                f"{prefix}.protocol_name.length",
                "protocol name overflow",
            )
        try:
            protocols.append(
                payload[cursor : cursor + protocol_length].decode("ascii")
            )
        except UnicodeDecodeError as exc:
            raise _RefFailure(
                MALFORMED_ALPN,
                base + cursor,
                f"{prefix}.protocol_name",
                f"non-ASCII ALPN protocol: {exc}",
            ) from exc
        cursor += protocol_length
    return protocols


def _ref_parse_versions(
    payload: bytes, base: int, prefix: str
) -> List[int]:
    if not payload:
        return []
    declared = payload[0]
    if declared % 2 or 1 + declared > len(payload):
        raise _RefFailure(
            MALFORMED_SUPPORTED_VERSIONS,
            base,
            f"{prefix}.versions_length",
            "supported versions length is invalid",
        )
    return [
        int.from_bytes(payload[index : index + 2], "big")
        for index in range(1, 1 + declared, 2)
    ]


def _ref_mapping(sni: str, value: Any) -> SNIMapping:
    if isinstance(value, SNIMapping):
        if value.sni == sni:
            return value
        return SNIMapping(sni, value.backend, value.certificates)
    return SNIMapping.from_mapping(sni, value)


def _ref_backend_state(backend: str, value: Any) -> BackendState:
    if isinstance(value, BackendState):
        return BackendState(backend, value.enabled)
    return BackendState.coerce(backend, value)


def _ref_certificate(
    certificates: Sequence[Certificate], logical_time: float
) -> Tuple[Optional[Certificate], List[str]]:
    candidates = [
        certificate
        for certificate in certificates
        if certificate.enabled and certificate.valid_from <= logical_time <= certificate.valid_until
    ]
    reasons: List[str] = []
    if not certificates:
        reasons.append(CERT_NONE)
    for certificate in certificates:
        if not certificate.enabled:
            reasons.append(CERT_DISABLED)
        if logical_time < certificate.valid_from:
            reasons.append(CERT_NOT_YET_VALID)
        elif logical_time > certificate.valid_until:
            reasons.append(CERT_EXPIRED)
    if not candidates:
        return None, list(dict.fromkeys(reasons or [CERT_NONE]))
    candidates.sort(key=lambda certificate: (certificate.valid_from, certificate.fingerprint), reverse=True)
    return candidates[0], list(dict.fromkeys(reasons))


def _priority(categories: Iterable[str]) -> Tuple[str, ...]:
    present = set(categories)
    return tuple(item for item in ATTRIBUTION_PRIORITY if item in present)


def _ref_decide(
    event: HandshakeEvent,
    parsed: Mapping[str, Any],
    mappings: Mapping[str, SNIMapping],
    backend_states: Mapping[str, BackendState],
) -> ReferenceDecision:
    if parsed["parse_status"] != PARSE_OK:
        return ReferenceDecision(
            connection_id=event.connection_id,
            parse_status=parsed["parse_status"],
            status=ROUTE_REJECTED,
            sni=None,
            alpn=parsed["alpn"],
            supported_versions=parsed["supported_versions"],
            route_target=None,
            backend=None,
            certificate_fingerprint=None,
            rejection_code=parsed["rejection_code"],
            primary_attribution=ATTR_MALFORMED,
            secondary_attributions=(),
            error_offset=parsed["error_offset"],
            field_path=parsed["field_path"],
        )

    sni = parsed["sni"]
    mapping = mappings.get(sni)
    if mapping is None:
        return ReferenceDecision(
            connection_id=event.connection_id,
            parse_status=parsed["parse_status"],
            status=ROUTE_REJECTED,
            sni=sni,
            alpn=parsed["alpn"],
            supported_versions=parsed["supported_versions"],
            route_target=None,
            backend=None,
            certificate_fingerprint=None,
            rejection_code=MAPPING_MISSING,
            primary_attribution=ATTR_MAPPING_MISSING,
            secondary_attributions=(),
            error_offset=None,
            field_path=f"mapping[{sni}]",
        )

    certificate, certificate_reasons = _ref_certificate(
        mapping.certificates, event.arrival_time
    )
    backend_state = backend_states.get(
        mapping.backend, BackendState(mapping.backend, True)
    )
    category_hits = set()
    rejection_code: Optional[str] = None
    field_path = f"mapping[{sni}]"
    reasons: List[str] = []
    if certificate is None:
        category_hits.add(ATTR_CERT_EXPIRED)
        rejection_code = NO_USABLE_CERTIFICATE
        field_path = f"mapping[{sni}].certificates"
        reasons.extend(certificate_reasons)
    if not backend_state.enabled:
        category_hits.add(ATTR_BACKEND_DISABLED)
        reasons.append(BACKEND_DISABLED)
        if rejection_code is None:
            rejection_code = BACKEND_DISABLED
            field_path = f"backend_states[{mapping.backend}].enabled"
    ordered = _priority(category_hits)
    if rejection_code is not None:
        return ReferenceDecision(
            connection_id=event.connection_id,
            parse_status=parsed["parse_status"],
            status=ROUTE_REJECTED,
            sni=sni,
            alpn=parsed["alpn"],
            supported_versions=parsed["supported_versions"],
            route_target=None,
            backend=mapping.backend,
            certificate_fingerprint=None,
            rejection_code=rejection_code,
            primary_attribution=ordered[0] if ordered else None,
            secondary_attributions=ordered[1:],
            error_offset=None,
            field_path=field_path,
        )
    assert certificate is not None
    return ReferenceDecision(
        connection_id=event.connection_id,
        parse_status=parsed["parse_status"],
        status=ROUTE_OK,
        sni=sni,
        alpn=parsed["alpn"],
        supported_versions=parsed["supported_versions"],
        route_target=mapping.backend,
        backend=mapping.backend,
        certificate_fingerprint=certificate.fingerprint,
        rejection_code=None,
        primary_attribution=None,
        secondary_attributions=(),
        error_offset=None,
        field_path=f"mapping[{sni}].certificates[{certificate.fingerprint}]",
    )


def reference_adjudicate(
    events: Iterable[HandshakeEvent | Mapping[str, Any]],
    mappings: Mapping[str, SNIMapping | Mapping[str, Any]],
    backend_states: Optional[Mapping[str, Any]] = None,
) -> Dict[int, ReferenceDecision]:
    """Recompute every connection with a separate parser and router."""

    normalized_events = sorted(
        (
            event
            if isinstance(event, HandshakeEvent)
            else HandshakeEvent.from_mapping(event)
            for event in events
        ),
        key=lambda event: (event.arrival_time, event.connection_id),
    )
    normalized_mappings = {
        sni: _ref_mapping(sni, mapping)
        for sni, mapping in mappings.items()
    }
    normalized_backends = {
        backend: _ref_backend_state(backend, state)
        for backend, state in (backend_states or {}).items()
    }
    result: Dict[int, ReferenceDecision] = {}
    for event in normalized_events:
        parsed = _ref_parse(event.connection_id, event.client_hello_hex)
        result[event.connection_id] = _ref_decide(
            event, parsed, normalized_mappings, normalized_backends
        )
    return result


def compare_with_reference(router: Any) -> ReferenceComparison:
    """Compare a GatewayRouter with the independent reference implementation."""

    reference = reference_adjudicate(
        router.events,
        router.mappings,
        router.backend_states,
    )
    main = router.decisions
    differences: List[ReferenceDifference] = []
    field_order = (
        "parse_status",
        "status",
        "sni",
        "alpn",
        "supported_versions",
        "route_target",
        "backend",
        "certificate_fingerprint",
        "rejection_code",
        "primary_attribution",
        "secondary_attributions",
        "error_offset",
        "field_path",
    )
    connection_ids = sorted(set(main) | set(reference))
    for connection_id in connection_ids:
        if connection_id not in main:
            differences.append(
                ReferenceDifference(
                    connection_id, "__connection__", "missing", "present"
                )
            )
            continue
        if connection_id not in reference:
            differences.append(
                ReferenceDifference(
                    connection_id, "__connection__", "present", "missing"
                )
            )
            continue
        main_fields = main[connection_id].comparison_fields()
        main_fields.update(
            {
                "secondary_attributions": main[connection_id].secondary_attributions,
                "error_offset": main[connection_id].error_offset,
                "field_path": main[connection_id].field_path,
            }
        )
        reference_fields = reference[connection_id].fields()
        for field in field_order:
            if main_fields.get(field) != reference_fields.get(field):
                differences.append(
                    ReferenceDifference(
                        connection_id=connection_id,
                        field=field,
                        main_value=main_fields.get(field),
                        reference_value=reference_fields.get(field),
                    )
                )
    first = differences[0] if differences else None
    return ReferenceComparison(
        equal=not differences,
        connection_count=len(connection_ids),
        differences=tuple(differences),
        first_difference=first,
    )
