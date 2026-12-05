"""Deterministic hash primitives for routing and mirror sampling."""

from __future__ import annotations

import hashlib

from . import ROUTING_MODULUS


def sha256_integer(material: str) -> int:
    """Return the full SHA-256 digest as a non-negative integer."""
    digest = hashlib.sha256(material.encode("utf-8")).digest()
    return int.from_bytes(digest, byteorder="big", signed=False)


def routing_bucket(terminal_id: str, config_digest: str) -> int:
    """Map the literal ``terminal_id + config_digest`` concatenation to 0..99."""
    material = f"{terminal_id}{config_digest}"
    return sha256_integer(material) % ROUTING_MODULUS


def mirror_sample_value(
    mirror_rule_id: str,
    sample_salt: str,
    logical_epoch_ms: int,
) -> int:
    """Derive a stable 0..99 sample from mirror configuration and logical time."""
    material = f"{mirror_rule_id}\u001f{sample_salt}\u001f{logical_epoch_ms}"
    return sha256_integer(material) % ROUTING_MODULUS


def independent_routing_bucket(terminal_id: str, config_digest: str) -> int:
    """Reference calculation used by acceptance checks.

    This intentionally recomputes the whole hexadecimal digest modulo 100,
    rather than calling :func:`routing_bucket`.
    """
    hex_digest = hashlib.sha256(
        f"{terminal_id}{config_digest}".encode("utf-8")
    ).hexdigest()
    return int(hex_digest, 16) % ROUTING_MODULUS
