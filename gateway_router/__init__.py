"""Deterministic TLS ClientHello routing kernel for gateway triage."""

from .engine import GatewayRouter, RoutingSnapshot
from .models import (
    BackendState,
    Certificate,
    HandshakeEvent,
    SNIMapping,
)
from .reference import compare_with_reference, reference_adjudicate
from .samples import (
    SampleBundle,
    Scenario,
    build_sample_bundle,
    build_sample_scenario,
)
from .tls import parse_client_hello, parse_client_hello_hex

__all__ = [
    "BackendState",
    "Certificate",
    "GatewayRouter",
    "HandshakeEvent",
    "RoutingSnapshot",
    "SNIMapping",
    "SampleBundle",
    "Scenario",
    "build_sample_bundle",
    "build_sample_scenario",
    "compare_with_reference",
    "parse_client_hello",
    "parse_client_hello_hex",
    "reference_adjudicate",
]
