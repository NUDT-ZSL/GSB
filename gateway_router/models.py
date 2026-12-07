from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, Mapping, Optional, Tuple

PARSE_OK = "PARSED"
PARSE_REJECTED = "MALFORMED"

ROUTE_OK = "ROUTED"
ROUTE_REJECTED = "REJECTED"

MALFORMED_EXTENSION_HEADER = "MALFORMED_EXTENSION_HEADER"
MALFORMED_EXTENSION_LENGTH = "MALFORMED_EXTENSION_LENGTH"
MALFORMED_NO_SNI = "MALFORMED_NO_SNI"
MALFORMED_EXTENSION_SECTION_LENGTH = "MALFORMED_EXTENSION_SECTION_LENGTH"
MALFORMED_FRAME = "MALFORMED_FRAME"
MALFORMED_SNI = "MALFORMED_SNI"
MALFORMED_ALPN = "MALFORMED_ALPN"
MALFORMED_SUPPORTED_VERSIONS = "MALFORMED_SUPPORTED_VERSIONS"
MALFORMED_HEX = "MALFORMED_HEX"

MAPPING_MISSING = "MAPPING_MISSING"
NO_USABLE_CERTIFICATE = "NO_USABLE_CERTIFICATE"
BACKEND_DISABLED = "BACKEND_DISABLED"

CERT_EXPIRED = "CERTIFICATE_EXPIRED"
CERT_NOT_YET_VALID = "CERTIFICATE_NOT_YET_VALID"
CERT_DISABLED = "CERTIFICATE_DISABLED"
CERT_NONE = "CERTIFICATE_NONE"

ATTR_MALFORMED = "malformed"
ATTR_CERT_EXPIRED = "certificate_expired"
ATTR_BACKEND_DISABLED = "backend_disabled"
ATTR_MAPPING_MISSING = "mapping_missing"

# The first three entries preserve the precedence required by the task.
# Backend availability is a separate route check and is placed after
# certificate availability, but before an (impossible on one direct decision)
# mapping-missing hit.
ATTRIBUTION_PRIORITY: Tuple[str, ...] = (
    ATTR_MALFORMED,
    ATTR_CERT_EXPIRED,
    ATTR_BACKEND_DISABLED,
    ATTR_MAPPING_MISSING,
)


def _as_float(value: Any) -> float:
    if isinstance(value, bool):
        raise TypeError("a logical time must be numeric, not bool")
    return float(value)


@dataclass(frozen=True)
class HandshakeEvent:
    arrival_time: float
    connection_id: int
    client_hello_hex: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "arrival_time", _as_float(self.arrival_time))
        object.__setattr__(self, "connection_id", int(self.connection_id))

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "HandshakeEvent":
        return cls(
            arrival_time=value["arrival_time"],
            connection_id=value["connection_id"],
            client_hello_hex=value["client_hello_hex"],
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "arrival_time": self.arrival_time,
            "connection_id": self.connection_id,
            "client_hello_hex": self.client_hello_hex,
        }


@dataclass(frozen=True)
class Certificate:
    fingerprint: str
    valid_from: float
    valid_until: float
    enabled: bool = True

    def __post_init__(self) -> None:
        if not self.fingerprint:
            raise ValueError("certificate fingerprint must not be empty")
        object.__setattr__(self, "valid_from", _as_float(self.valid_from))
        object.__setattr__(self, "valid_until", _as_float(self.valid_until))
        if self.valid_until < self.valid_from:
            raise ValueError("certificate valid_until must be >= valid_from")
        object.__setattr__(self, "enabled", bool(self.enabled))

    def contains(self, logical_time: float) -> bool:
        return self.valid_from <= logical_time <= self.valid_until

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "Certificate":
        return cls(
            fingerprint=value["fingerprint"],
            valid_from=value["valid_from"],
            valid_until=value["valid_until"],
            enabled=value.get("enabled", True),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "fingerprint": self.fingerprint,
            "valid_from": self.valid_from,
            "valid_until": self.valid_until,
            "enabled": self.enabled,
        }


@dataclass(frozen=True)
class SNIMapping:
    sni: str
    backend: str
    certificates: Tuple[Certificate, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not self.sni:
            raise ValueError("mapping SNI must not be empty")
        if not self.backend:
            raise ValueError("mapping backend must not be empty")
        object.__setattr__(self, "certificates", tuple(self.certificates))

    @classmethod
    def from_mapping(cls, sni: str, value: Mapping[str, Any]) -> "SNIMapping":
        return cls(
            sni=sni,
            backend=value["backend"],
            certificates=tuple(
                Certificate.from_mapping(cert)
                for cert in value.get("certificates", ())
            ),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "sni": self.sni,
            "backend": self.backend,
            "certificates": [cert.to_dict() for cert in self.certificates],
        }

    def with_certificates(
        self, certificates: Iterable[Certificate]
    ) -> "SNIMapping":
        return SNIMapping(self.sni, self.backend, tuple(certificates))


@dataclass(frozen=True)
class BackendState:
    backend: str
    enabled: bool = True

    def __post_init__(self) -> None:
        if not self.backend:
            raise ValueError("backend identifier must not be empty")
        object.__setattr__(self, "enabled", bool(self.enabled))

    @classmethod
    def coerce(
        cls, backend: str, value: "BackendState | bool | Mapping[str, Any]"
    ) -> "BackendState":
        if isinstance(value, cls):
            if value.backend != backend:
                return cls(backend, value.enabled)
            return value
        if isinstance(value, bool):
            return cls(backend, value)
        if isinstance(value, Mapping):
            enabled = value.get("enabled", value.get("available", True))
            return cls(backend, enabled)
        raise TypeError(f"unsupported backend state for {backend!r}: {value!r}")

    def to_dict(self) -> Dict[str, Any]:
        return {"backend": self.backend, "enabled": self.enabled}


@dataclass(frozen=True)
class ParseResult:
    connection_id: int
    arrival_time: float
    parse_status: str
    framing: str
    sni: Optional[str] = None
    alpn: Tuple[str, ...] = ()
    supported_versions: Tuple[int, ...] = ()
    rejection_code: Optional[str] = None
    error_offset: Optional[int] = None
    field_path: str = "client_hello"
    detail: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.parse_status == PARSE_OK

    def to_dict(self) -> Dict[str, Any]:
        return {
            "connection_id": self.connection_id,
            "arrival_time": self.arrival_time,
            "parse_status": self.parse_status,
            "framing": self.framing,
            "sni": self.sni,
            "alpn": list(self.alpn),
            "supported_versions": list(self.supported_versions),
            "supported_version_names": [
                version_name(version) for version in self.supported_versions
            ],
            "rejection_code": self.rejection_code,
            "error_offset": self.error_offset,
            "field_path": self.field_path,
            "detail": self.detail,
        }


def version_name(version: int) -> str:
    names = {
        0x0300: "SSL3.0",
        0x0301: "TLS1.0",
        0x0302: "TLS1.1",
        0x0303: "TLS1.2",
        0x0304: "TLS1.3",
    }
    return names.get(version, f"0x{version:04x}")


@dataclass(frozen=True)
class ConnectionDecision:
    connection_id: int
    arrival_time: float
    parse_status: str
    status: str
    sni: Optional[str]
    alpn: Tuple[str, ...]
    supported_versions: Tuple[int, ...]
    route_target: Optional[str]
    backend: Optional[str]
    certificate_fingerprint: Optional[str]
    certificate_valid_from: Optional[float]
    certificate_valid_until: Optional[float]
    mapping_version: int
    rejection_code: Optional[str]
    error_offset: Optional[int]
    field_path: str
    primary_attribution: Optional[str]
    secondary_attributions: Tuple[str, ...] = ()
    reason_codes: Tuple[str, ...] = ()
    detail: Optional[str] = None

    @property
    def routed(self) -> bool:
        return self.status == ROUTE_OK

    def comparison_fields(self) -> Dict[str, Any]:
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
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "connection_id": self.connection_id,
            "arrival_time": self.arrival_time,
            "parse_status": self.parse_status,
            "status": self.status,
            "sni": self.sni,
            "alpn": list(self.alpn),
            "supported_versions": list(self.supported_versions),
            "supported_version_names": [
                version_name(version) for version in self.supported_versions
            ],
            "route_target": self.route_target,
            "backend": self.backend,
            "certificate": {
                "fingerprint": self.certificate_fingerprint,
                "valid_from": self.certificate_valid_from,
                "valid_until": self.certificate_valid_until,
            },
            "mapping_version": self.mapping_version,
            "rejection_code": self.rejection_code,
            "error_offset": self.error_offset,
            "field_path": self.field_path,
            "primary_attribution": self.primary_attribution,
            "secondary_attributions": list(self.secondary_attributions),
            "reason_codes": list(self.reason_codes),
            "detail": self.detail,
        }


@dataclass(frozen=True)
class LedgerEntry:
    connection_id: int
    revision: int
    connection_revision: int
    adjudicated_at: float
    mapping_version: int
    sni: Optional[str]
    status: str
    route_target: Optional[str]
    backend: Optional[str]
    certificate_fingerprint: Optional[str]
    certificate_valid_from: Optional[float]
    certificate_valid_until: Optional[float]
    rejection_code: Optional[str]
    field_path: str
    primary_attribution: Optional[str]
    secondary_attributions: Tuple[str, ...]
    reason_codes: Tuple[str, ...]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "connection_id": self.connection_id,
            "revision": self.revision,
            "connection_revision": self.connection_revision,
            "adjudicated_at": self.adjudicated_at,
            "mapping_version": self.mapping_version,
            "sni": self.sni,
            "status": self.status,
            "route_target": self.route_target,
            "backend": self.backend,
            "certificate": {
                "fingerprint": self.certificate_fingerprint,
                "valid_from": self.certificate_valid_from,
                "valid_until": self.certificate_valid_until,
            },
            "rejection_code": self.rejection_code,
            "field_path": self.field_path,
            "primary_attribution": self.primary_attribution,
            "secondary_attributions": list(self.secondary_attributions),
            "reason_codes": list(self.reason_codes),
        }


@dataclass(frozen=True)
class RouteChange:
    connection_id: int
    sni: Optional[str]
    old_status: str
    new_status: str
    old_route_target: Optional[str]
    new_route_target: Optional[str]
    old_rejection_code: Optional[str]
    new_rejection_code: Optional[str]
    old_certificate_fingerprint: Optional[str]
    new_certificate_fingerprint: Optional[str]
    source: str
    sources: Tuple[str, ...]
    detail: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "connection_id": self.connection_id,
            "sni": self.sni,
            "old_status": self.old_status,
            "new_status": self.new_status,
            "old_route_target": self.old_route_target,
            "new_route_target": self.new_route_target,
            "old_rejection_code": self.old_rejection_code,
            "new_rejection_code": self.new_rejection_code,
            "old_certificate_fingerprint": self.old_certificate_fingerprint,
            "new_certificate_fingerprint": self.new_certificate_fingerprint,
            "source": self.source,
            "sources": list(self.sources),
            "detail": self.detail,
        }


@dataclass(frozen=True)
class UpdateResult:
    map_version: int
    affected_snis: Tuple[str, ...]
    recomputed_connection_ids: Tuple[int, ...]
    changes: Tuple[RouteChange, ...]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "map_version": self.map_version,
            "affected_snis": list(self.affected_snis),
            "recomputed_connection_ids": list(self.recomputed_connection_ids),
            "changes": [change.to_dict() for change in self.changes],
        }


@dataclass(frozen=True)
class AggregateBucket:
    dimension: str
    key: str
    routed_success: int
    rejection_total: int
    rejections_by_category: Mapping[str, int]
    secondary_attribution_counts: Mapping[str, int]
    all_attribution_counts: Mapping[str, int]
    rejection_codes: Mapping[str, int]
    primary_attribution: Optional[str]
    secondary_attributions: Tuple[str, ...]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "dimension": self.dimension,
            "key": self.key,
            "routed_success": self.routed_success,
            "rejection_total": self.rejection_total,
            "rejections_by_category": dict(self.rejections_by_category),
            "secondary_attribution_counts": dict(
                self.secondary_attribution_counts
            ),
            "all_attribution_counts": dict(self.all_attribution_counts),
            "rejection_codes": dict(self.rejection_codes),
            "primary_attribution": self.primary_attribution,
            "secondary_attributions": list(self.secondary_attributions),
        }


@dataclass(frozen=True)
class AggregateLedger:
    by_sni: Mapping[str, AggregateBucket]
    by_backend: Mapping[str, AggregateBucket]
    routed_success: int
    rejection_total: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "routed_success": self.routed_success,
            "rejection_total": self.rejection_total,
            "by_sni": {
                key: bucket.to_dict() for key, bucket in self.by_sni.items()
            },
            "by_backend": {
                key: bucket.to_dict() for key, bucket in self.by_backend.items()
            },
        }
