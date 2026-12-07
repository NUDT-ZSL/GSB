from __future__ import annotations

import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple

from .models import (
    BACKEND_DISABLED,
    MALFORMED_EXTENSION_HEADER,
    MALFORMED_EXTENSION_LENGTH,
    MALFORMED_NO_SNI,
    MAPPING_MISSING,
    NO_USABLE_CERTIFICATE,
    ROUTE_OK,
    BackendState,
    Certificate,
    HandshakeEvent,
    SNIMapping,
)

SAMPLE_VALID = "valid"
SAMPLE_MALFORMED_EXTENSION_HEADER = "malformed_extension_header"
SAMPLE_MALFORMED_EXTENSION_LENGTH = "malformed_extension_length"
SAMPLE_NO_SNI = "no_sni"
SAMPLE_CERT_BOUNDARY_START = "certificate_boundary_start"
SAMPLE_CERT_BOUNDARY_END = "certificate_boundary_end"
SAMPLE_CERT_EXPIRED = "certificate_expired"
SAMPLE_MAPPING_MISSING = "mapping_missing"
SAMPLE_BACKEND_DISABLED = "backend_disabled"

SAMPLE_KINDS: Tuple[str, ...] = (
    SAMPLE_VALID,
    SAMPLE_MALFORMED_EXTENSION_HEADER,
    SAMPLE_MALFORMED_EXTENSION_LENGTH,
    SAMPLE_NO_SNI,
    SAMPLE_CERT_BOUNDARY_START,
    SAMPLE_CERT_BOUNDARY_END,
    SAMPLE_CERT_EXPIRED,
    SAMPLE_MAPPING_MISSING,
    SAMPLE_BACKEND_DISABLED,
)

DEFAULT_SEED = 20261208
DEFAULT_BASE_TIME = 1000.0


@dataclass(frozen=True)
class Scenario:
    events: Tuple[HandshakeEvent, ...]
    mappings: Mapping[str, SNIMapping]
    backend_states: Mapping[str, BackendState]
    mapping_version: int = 1

    def to_dict(self) -> Dict[str, Any]:
        certificate_states = [
            {
                "sni": sni,
                "backend": mapping.backend,
                **certificate.to_dict(),
            }
            for sni, mapping in self.mappings.items()
            for certificate in mapping.certificates
        ]
        return {
            "mapping_version": self.mapping_version,
            "events": [event.to_dict() for event in self.events],
            "mappings": {
                sni: mapping.to_dict() for sni, mapping in self.mappings.items()
            },
            "certificate_states": certificate_states,
            "backend_states": {
                backend: state.enabled
                for backend, state in self.backend_states.items()
            },
        }


@dataclass(frozen=True)
class SampleBundle:
    seed: int
    scenario: Scenario
    event_kinds: Mapping[int, str]
    expected_decisions: Mapping[int, Mapping[str, Optional[str]]]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "seed": self.seed,
            "scenario": self.scenario.to_dict(),
            "event_kinds": {
                str(connection_id): kind
                for connection_id, kind in self.event_kinds.items()
            },
            "expected_decisions": {
                str(connection_id): dict(expected)
                for connection_id, expected in self.expected_decisions.items()
            },
            "deterministic": True,
        }


def _random_bytes(rng: random.Random, count: int) -> bytes:
    return bytes(rng.getrandbits(8) for _ in range(count))


def _u16(value: int) -> bytes:
    if not 0 <= value <= 0xFFFF:
        raise ValueError(f"value {value} does not fit in 2 bytes")
    return value.to_bytes(2, "big")


def _extension(extension_type: int, payload: bytes) -> bytes:
    return _u16(extension_type) + _u16(len(payload)) + payload


def _sni_extension(sni: str) -> bytes:
    host = sni.encode("ascii")
    entry = b"\x00" + _u16(len(host)) + host
    payload = _u16(len(entry)) + entry
    return _extension(0, payload)


def _alpn_extension(protocols: Tuple[str, ...]) -> bytes:
    encoded = b"".join(
        bytes([len(protocol)]) + protocol.encode("ascii")
        for protocol in protocols
    )
    return _extension(16, _u16(len(encoded)) + encoded)


def _supported_versions_extension(versions: Tuple[int, ...]) -> bytes:
    encoded = b"".join(_u16(version) for version in versions)
    return _extension(43, bytes([len(encoded)]) + encoded)


def _build_client_hello(
    rng: random.Random,
    extensions: bytes,
    legacy_version: int = 0x0303,
    include_extensions: bool = True,
) -> bytes:
    random_field = _random_bytes(rng, 32)
    session_id = _random_bytes(rng, rng.choice((0, 16, 32)))
    cipher_suites = _random_bytes(rng, 2 * rng.choice((4, 6, 8)))
    body = (
        _u16(legacy_version)
        + random_field
        + bytes([len(session_id)])
        + session_id
        + _u16(len(cipher_suites))
        + cipher_suites
        + b"\x01\x00"
    )
    if include_extensions:
        body += _u16(len(extensions)) + extensions
    handshake = b"\x01" + len(body).to_bytes(3, "big") + body
    record = b"\x16\x03\x01" + _u16(len(handshake)) + handshake
    return record


def encode_client_hello(
    seed: int,
    sni: str,
    alpn: Tuple[str, ...] = ("h2", "http/1.1"),
    versions: Tuple[int, ...] = (0x0304, 0x0303),
) -> bytes:
    """Build one deterministic TLS-record-framed ClientHello."""

    rng = random.Random(seed)
    extensions = (
        _sni_extension(sni)
        + _alpn_extension(alpn)
        + _supported_versions_extension(versions)
    )
    return _build_client_hello(rng, extensions)


def _event(
    arrival_time: float, connection_id: int, data: bytes
) -> HandshakeEvent:
    return HandshakeEvent(arrival_time, connection_id, data.hex())


def build_sample_scenario(
    seed: int = DEFAULT_SEED,
    base_time: float = DEFAULT_BASE_TIME,
) -> Scenario:
    """Construct all deterministic parser and routing branches.

    The same ``seed`` and ``base_time`` produce byte-for-byte identical
    ClientHello values. The bundle intentionally includes both malformed
    forms called out by the task and boundary/expired certificate cases.
    """

    base = float(base_time)
    sni_growth = "seedling.monitor.local"
    sni_boundary = "boundary.monitor.local"
    sni_sterilizer = "sterilizer.monitor.local"
    sni_expired = "expired.monitor.local"
    sni_missing = "missing.monitor.local"

    valid_hello = encode_client_hello(seed + 1, sni_growth)
    second_hello = encode_client_hello(seed + 2, sni_growth)
    boundary_start_hello = encode_client_hello(seed + 3, sni_boundary)
    boundary_end_hello = encode_client_hello(seed + 4, sni_boundary)
    expired_hello = encode_client_hello(seed + 5, sni_expired)
    missing_hello = encode_client_hello(seed + 6, sni_missing)
    sterilizer_hello = encode_client_hello(seed + 7, sni_sterilizer)

    header_rng = random.Random(seed + 8)
    truncated_extension_header = _build_client_hello(
        header_rng, b"\x00\x00"
    )
    length_rng = random.Random(seed + 9)
    bad_length_extensions = _extension(0, b"\x00\x00")[:6]
    declared_overflow = (
        bad_length_extensions[:2] + _u16(10) + bad_length_extensions[4:]
    )
    extension_length_overflow = _build_client_hello(
        length_rng, declared_overflow
    )
    no_sni_rng = random.Random(seed + 10)
    no_sni_extensions = (
        _alpn_extension(("h2",)) + _supported_versions_extension((0x0304,))
    )
    no_sni_hello = _build_client_hello(no_sni_rng, no_sni_extensions)

    events = tuple(
        sorted(
            (
                _event(base, 7001, valid_hello),
                _event(base + 10.0, 7002, second_hello),
                _event(base, 7003, boundary_start_hello),
                _event(base + 100.0, 7004, boundary_end_hello),
                _event(base, 7005, truncated_extension_header),
                _event(base, 7006, extension_length_overflow),
                _event(base, 7007, no_sni_hello),
                _event(base, 7008, expired_hello),
                _event(base, 7009, missing_hello),
                _event(base, 7010, sterilizer_hello),
            ),
            key=lambda event: (event.arrival_time, event.connection_id),
        )
    )

    mappings = {
        sni_growth: SNIMapping(
            sni_growth,
            "collector-monitor",
            (
                Certificate(
                    "cert-seedling-v1",
                    base,
                    base + 200.0,
                    True,
                ),
            ),
        ),
        sni_boundary: SNIMapping(
            sni_boundary,
            "collector-boundary",
            (
                Certificate(
                    "cert-boundary-open",
                    base,
                    base,
                    True,
                ),
                Certificate(
                    "cert-boundary-close",
                    base + 100.0,
                    base + 100.0,
                    True,
                ),
            ),
        ),
        sni_expired: SNIMapping(
            sni_expired,
            "collector-expired",
            (
                Certificate(
                    "cert-expired-v0",
                    base - 100.0,
                    base - 1.0,
                    True,
                ),
            ),
        ),
        sni_sterilizer: SNIMapping(
            sni_sterilizer,
            "collector-sanitizer",
            (
                Certificate(
                    "cert-sanitizer-v1",
                    base,
                    base + 200.0,
                    True,
                ),
            ),
        ),
    }
    backend_states = {
        "collector-monitor": BackendState("collector-monitor", True),
        "collector-boundary": BackendState("collector-boundary", True),
        "collector-expired": BackendState("collector-expired", True),
        "collector-sanitizer": BackendState("collector-sanitizer", False),
    }
    return Scenario(
        events=events,
        mappings=mappings,
        backend_states=backend_states,
        mapping_version=1,
    )


def build_sample_bundle(
    seed: int = DEFAULT_SEED,
    base_time: float = DEFAULT_BASE_TIME,
) -> SampleBundle:
    scenario = build_sample_scenario(seed=seed, base_time=base_time)
    kinds = {
        7001: SAMPLE_VALID,
        7002: SAMPLE_VALID,
        7003: SAMPLE_CERT_BOUNDARY_START,
        7004: SAMPLE_CERT_BOUNDARY_END,
        7005: SAMPLE_MALFORMED_EXTENSION_HEADER,
        7006: SAMPLE_MALFORMED_EXTENSION_LENGTH,
        7007: SAMPLE_NO_SNI,
        7008: SAMPLE_CERT_EXPIRED,
        7009: SAMPLE_MAPPING_MISSING,
        7010: SAMPLE_BACKEND_DISABLED,
    }
    expected = {
        7001: {"status": ROUTE_OK, "rejection_code": None},
        7002: {"status": ROUTE_OK, "rejection_code": None},
        7003: {"status": ROUTE_OK, "rejection_code": None},
        7004: {"status": ROUTE_OK, "rejection_code": None},
        7005: {
            "status": "REJECTED",
            "rejection_code": MALFORMED_EXTENSION_HEADER,
        },
        7006: {
            "status": "REJECTED",
            "rejection_code": MALFORMED_EXTENSION_LENGTH,
        },
        7007: {"status": "REJECTED", "rejection_code": MALFORMED_NO_SNI},
        7008: {
            "status": "REJECTED",
            "rejection_code": NO_USABLE_CERTIFICATE,
        },
        7009: {"status": "REJECTED", "rejection_code": MAPPING_MISSING},
        7010: {"status": "REJECTED", "rejection_code": BACKEND_DISABLED},
    }
    return SampleBundle(
        seed=int(seed),
        scenario=scenario,
        event_kinds=kinds,
        expected_decisions=expected,
    )


def write_sample_files(
    bundle: SampleBundle, output_directory: str | Path
) -> Dict[str, Path]:
    """Write deterministic JSON fixtures and return their paths."""

    output = Path(output_directory)
    output.mkdir(parents=True, exist_ok=True)
    scenario_payload = bundle.scenario.to_dict()
    files = {
        "events": output / "events.json",
        "mappings": output / "mappings.json",
        "certificate_states": output / "certificate_states.json",
        "backend_states": output / "backend_states.json",
        "expected": output / "expected.json",
    }
    files["events"].write_text(
        json.dumps(scenario_payload["events"], indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    files["mappings"].write_text(
        json.dumps(
            {
                "mapping_version": scenario_payload["mapping_version"],
                "mappings": scenario_payload["mappings"],
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    files["certificate_states"].write_text(
        json.dumps(
            scenario_payload["certificate_states"],
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    files["backend_states"].write_text(
        json.dumps(
            scenario_payload["backend_states"], indent=2, sort_keys=True
        )
        + "\n",
        encoding="utf-8",
    )
    files["expected"].write_text(
        json.dumps(
            {
                "seed": bundle.seed,
                "event_kinds": {
                    str(connection_id): kind
                    for connection_id, kind in bundle.event_kinds.items()
                },
                "expected_decisions": {
                    str(connection_id): dict(expected)
                    for connection_id, expected in bundle.expected_decisions.items()
                },
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    return files


def scenario_from_dict(value: Mapping[str, Any]) -> Scenario:
    events = tuple(
        HandshakeEvent.from_mapping(event)
        for event in value["events"]
    )
    mappings = {
        sni: SNIMapping.from_mapping(sni, mapping)
        for sni, mapping in value["mappings"].items()
    }
    backend_states = {
        backend: BackendState.coerce(backend, state)
        for backend, state in value.get("backend_states", {}).items()
    }
    return Scenario(
        events=events,
        mappings=mappings,
        backend_states=backend_states,
        mapping_version=int(value.get("mapping_version", 1)),
    )
