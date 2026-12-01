"""单次分析流水线：归一 -> 建图 -> 判定（供整批/增量/重估共用）。"""

from __future__ import annotations
from typing import Any, Dict, List, Optional

from .graph import build_graph
from .judge import judge_graph
from .normalize import normalize_events


def analyze(events: List[Dict[str, Any]], catalog: Dict[str, Any],
            decls: List[Dict[str, Any]], bias_records: Dict[str, Dict[str, Any]],
            delta_rows: Optional[Dict[str, List[Dict[str, Any]]]] = None) -> Dict[str, Any]:
    enriched, source_checks = normalize_events(events, bias_records)
    graph = build_graph(enriched, decls, catalog)
    judgment = judge_graph(graph, bias_records, delta_rows)
    return {
        "events": enriched,
        "source_checks": source_checks,
        "graph": graph,
        "judgment": judgment,
    }
