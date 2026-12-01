"""端到端流水线：加载 -> 归一 -> 衔接图 -> 重排 -> 得分 -> 复核。"""

from __future__ import annotations
import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .graph import build_graph
from .io_utils import (
    build_surface_index,
    load_citations,
    load_fragments,
    load_terms,
)
from .preprocess import build_sentences
from .review import build_review_list
from .reorder import solve
from .scoring import baseline_report, confidence_report


def content_hash_of(fragment_data: dict) -> str:
    canonical = str(
        sorted(
            (str(f["sent_id"]), f["text"], str(f.get("item_no")))
            for f in fragment_data["fragments"]
        )
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def run_pipeline(
    fragment_path: str | Path,
    term_path: str | Path,
    citation_path: str | Path | None = None,
    *,
    strict_terms: bool = False,
) -> dict[str, Any]:
    fragment_data = load_fragments(fragment_path)
    term_table = load_terms(term_path)
    surface_index = build_surface_index(term_table)
    citations = load_citations(citation_path)

    sentences = build_sentences(
        fragment_data, surface_index, strict_terms=strict_terms
    )
    graph = build_graph(sentences, citations)
    reorder_result = solve(graph)
    order = reorder_result["order"]
    confidence, coherence = confidence_report(graph, order)
    baseline_confidence, baseline_coherence = baseline_report(graph)
    reviews = build_review_list(graph, order)

    return {
        "version_id": fragment_data["version_id"],
        "content_hash": content_hash_of(fragment_data),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input_path": str(fragment_path),
        "sentence_count": len(sentences),
        "sentences": [sentence.to_dict() for sentence in sentences],
        "clues": [clue.to_dict() for clue in graph.clues],
        "edges": [edge.to_dict() for edge in graph.edges],
        "unresolved_anchors": [anchor.to_dict() for anchor in graph.unresolved_anchors],
        "reorder": reorder_result,
        "confidence": confidence,
        "coherence": coherence,
        "baseline": {
            "coherence": baseline_coherence,
            "confidence": baseline_confidence,
        },
        "review_list": [item.to_dict() for item in reviews],
        "_graph": graph,
        "_fragment_data": fragment_data,
        "_surface_index": surface_index,
        "_citations": citations,
    }
