"""Streaming delivery kernel for concatenated book-repair record documents."""

from .generator import GeneratedCorpus, generate_corpus, generate_stream
from .kernel import (
    BackpressurePaused,
    DeliveryLedger,
    DocumentLedger,
    EventBoundary,
    FeedResult,
    PageEvent,
    StreamKernel,
    stream_events,
)
from .reference import ReferenceDocument, ReferenceEvent, parse_document_reference
from .splitters import SPLIT_MODES, split_stream

__all__ = [
    "BackpressurePaused",
    "DeliveryLedger",
    "DocumentLedger",
    "EventBoundary",
    "FeedResult",
    "GeneratedCorpus",
    "PageEvent",
    "ReferenceDocument",
    "ReferenceEvent",
    "SPLIT_MODES",
    "StreamKernel",
    "generate_corpus",
    "generate_stream",
    "parse_document_reference",
    "split_stream",
    "stream_events",
]
