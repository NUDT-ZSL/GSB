"""查询流/事件时间线编排。

两种模式共用同一份样本与同一条时间线（查询与事件按时刻稳定交错）：

- ``cached``：走 ``CacheKernel``（缓存命中/回源、依赖失效、淘汰、校验），
  结果写入 SQLite 并输出逐查询记录；
- ``baseline``：完全关闭缓存，每条查询都用当前世界状态直接调用唯一检索
  实现，产出独立基准结果。

这样基准与内核在每个查询时刻看到的文献版本与索引版本完全一致，
逐篇比对才有意义。
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .config import path_of
from .kernel import (
    CacheKernel,
    answer_query_with_world,
    apply_event_to_world,
    load_documents_file,
)
from .dictionary import BilingualDictionary


def parse_timestamp(value: str) -> datetime:
    text = str(value).strip().replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def load_query_stream(path: str | Path) -> List[Dict[str, Any]]:
    """读取 JSONL 查询流；也兼容含 ``queries`` 数组的 JSON 或纯数组 JSON。"""
    path = Path(path)
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return []
    if path.suffix.lower() == ".jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    stripped = text.lstrip()
    if stripped.startswith("{"):
        doc = json.loads(text)
        rows = doc.get("queries") or doc.get("records") or []
        return list(rows)
    if stripped.startswith("["):
        return list(json.loads(text))
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def load_event_file(path: str | Path) -> List[Dict[str, Any]]:
    path = Path(path)
    doc = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(doc, list):
        return list(doc)
    events = doc.get("events")
    if not isinstance(events, list):
        raise ValueError(f"事件文件 {path} 缺少 events 数组")
    return list(events)


def load_event_files(paths: Sequence[str | Path]) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = []
    for raw_path in paths:
        events.extend(load_event_file(raw_path))
    return events


def _build_timeline(
    queries: Sequence[Dict[str, Any]], events: Sequence[Dict[str, Any]]
) -> List[Tuple[datetime, int, str, Dict[str, Any]]]:
    """合并时间线；同一时刻事件先于查询（rank 0 < rank 1），保持稳定顺序。"""
    items: List[Tuple[datetime, int, str, Dict[str, Any]]] = []
    for query in queries:
        items.append((parse_timestamp(query["query_at"]), 1, "query", query))
    for event in events:
        items.append((parse_timestamp(event["occurred_at"]), 0, "event", event))
    items.sort(key=lambda item: (item[0], item[1]))
    return items


def _count_decisions(records: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    hits = sum(1 for r in records if r.get("decision") == "hit")
    sources = sum(1 for r in records if r.get("decision") == "source")
    reasons: Dict[str, int] = {}
    for record in records:
        reason = record.get("source_reason") or "unknown"
        reasons[reason] = reasons.get(reason, 0) + 1
    return {"hit": hits, "source": sources, "by_source_reason": reasons}


def _write_result(output_path: Optional[Path], result: Dict[str, Any]) -> None:
    if output_path is None:
        return
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def execute(
    config: Dict[str, Any],
    *,
    mode: str,
    timeline: bool = False,
    query_path: Optional[str | Path] = None,
    event_paths: Optional[Sequence[str | Path]] = None,
    reset_db: bool = False,
    output_path: Optional[str | Path] = None,
    run_id: Optional[str] = None,
) -> Dict[str, Any]:
    """执行一次查询流运行。``mode`` 为 ``cached`` 或 ``baseline``。"""
    if mode not in ("cached", "baseline"):
        raise ValueError(f"未知运行模式: {mode}")

    q_path = Path(query_path) if query_path else path_of(config, "queries")
    queries = load_query_stream(q_path)
    run_id = run_id or f"run-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}-{os.getpid()}"

    if event_paths is None and timeline:
        event_paths = [path_of(config, "events")]
    events = load_event_files(event_paths or []) if timeline else []

    result: Dict[str, Any] = {
        "run_id": run_id,
        "mode": mode,
        "timeline": bool(timeline),
        "seed": int(config.get("seed", 0)),
        "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "config_path": config.get("_config_path"),
        "query_file": str(q_path),
        "event_files": [str(Path(p)) for p in (event_paths or [])],
        "total_queries": len(queries),
        "records": [],
        "events_applied": [],
        "evictions": [],
        "reconcile": None,
    }

    if mode == "baseline":
        dictionary = BilingualDictionary(path_of(config, "dictionary_dir"))
        documents = load_documents_file(config)
        world_documents: Dict[str, Dict[str, Any]] = {
            str(doc["doc_id"]): dict(doc) for doc in documents
        }
        index_version = config.get("index", {}).get("initial_version", "idx-v1")
        records: List[Dict[str, Any]] = []
        for _, _, kind, payload in _build_timeline(queries, events):
            if kind == "event":
                summary = apply_event_to_world(world_documents, index_version, payload)
                index_version = summary["index_to"]
                result["events_applied"].append(summary)
            else:
                record = answer_query_with_world(
                    payload, list(world_documents.values()), index_version,
                    dictionary, config.get("retrieval", {}),
                    decision="source", source_reason="full_source_baseline",
                )
                records.append(record)
        records.sort(
            key=lambda r: (r.get("seq") is None, r.get("seq") or 0, r.get("query_id", ""))
        )
        result["records"] = records
        result["final_index_version"] = index_version
        result["counts"] = _count_decisions(records)
    else:
        kernel = CacheKernel(config, reset=reset_db)
        try:
            result["reconcile"] = kernel.reconcile()
            records = []
            if timeline:
                for _, _, kind, payload in _build_timeline(queries, events):
                    if kind == "event":
                        summary = kernel.apply_event(payload, run_id=run_id)
                        result["events_applied"].append(summary)
                    else:
                        record = kernel.answer_query(payload, run_id=run_id)
                        records.append(record)
                        result["evictions"].extend(record.get("evicted_keys", []))
            else:
                for query in queries:
                    record = kernel.answer_query(query, run_id=run_id)
                    records.append(record)
                    result["evictions"].extend(record.get("evicted_keys", []))
            records.sort(
                key=lambda r: (r.get("seq") is None, r.get("seq") or 0, r.get("query_id", ""))
            )
            result["records"] = records
            result["final_index_version"] = kernel.db.current_index_version(
                kernel.initial_index_version
            )
            result["db_path"] = str(kernel.db.path)
            result["counts"] = _count_decisions(records)
        finally:
            kernel.close()

    result["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    output = Path(output_path) if output_path else None
    result["output_path"] = str(output.resolve()) if output else None
    _write_result(output, result)
    return result
