"""Deterministic key/value document storage kernel for geothermal telemetry."""

from .core import (
    DocumentStore,
    StoreConfig,
    resolve_records,
    recover_store,
    restart_store,
    scan_directory,
)
from .generator import generate_scenario
from .model import (
    DIGEST_PREFIX,
    WriteRecord,
    canonical_json_bytes,
    compute_content_digest,
    make_document_key,
    parse_stream,
    sha256_digest,
)
from .verification import (
    compare_recovered_with_reference,
    independent_reference_replay,
    verify_segment_digests,
)

__all__ = [
    "DIGEST_PREFIX",
    "DocumentStore",
    "StoreConfig",
    "WriteRecord",
    "canonical_json_bytes",
    "compare_recovered_with_reference",
    "compute_content_digest",
    "generate_scenario",
    "independent_reference_replay",
    "make_document_key",
    "parse_stream",
    "recover_store",
    "resolve_records",
    "restart_store",
    "scan_directory",
    "sha256_digest",
    "verify_segment_digests",
]
