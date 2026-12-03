"""缓存新鲜度裁决内核。

职责：

- 按 ``(索引版本, 有序语种对, 规范化查询)`` 构造并查找缓存键；
- 缓存命中时累加命中次数、刷新最近命中时刻；未命中时调用与基准相同的
  ``retrieve`` 全量回源，并把结果、文献号集合、文献版本、索引版本写入
  缓存与依赖索引；
- 入库/重建事件沿依赖索引反查受影响键并精确失效，写失效清单；
- 容量超限时按命中次数与最近命中时刻淘汰，同步摘除依赖记录；
- 载入后校验缓存与依赖索引/文献元数据的吻合度，不一致即失效并回源重建。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from .config import path_of
from .dictionary import BilingualDictionary
from .normalize import normalize_query
from .retrieval import cache_key_for, pair_of, retrieve
from .storage import Database


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_documents_file(config: Dict[str, Any]) -> List[Dict[str, Any]]:
    import json

    path = path_of(config, "documents")
    doc = json.loads(path.read_text(encoding="utf-8"))
    return list(doc.get("documents", doc if isinstance(doc, list) else []))


def apply_event_to_world(
    world_documents: Dict[str, Dict[str, Any]],
    index_version: str,
    event: Dict[str, Any],
) -> Dict[str, Any]:
    """把事件效果应用到内存世界（全回源基准时间线使用，保证与内核同语义）。"""
    event_id = str(event.get("event_id", "UNKNOWN"))
    event_type = str(event.get("event_type", ""))
    at = str(event.get("occurred_at", ""))
    summary: Dict[str, Any] = {
        "event_id": event_id,
        "event_type": event_type,
        "occurred_at": at,
        "upserted_doc_ids": [],
        "index_from": index_version,
        "index_to": index_version,
    }
    if event_type == "document_ingest":
        for doc in event.get("documents", []) or []:
            world_documents[str(doc["doc_id"])] = dict(doc)
            summary["upserted_doc_ids"].append(str(doc["doc_id"]))
        return summary
    if event_type == "index_rebuild":
        target = event.get("to_index_version")
        if not target:
            raise ValueError(f"索引重建事件 {event_id} 缺少 to_index_version")
        summary["index_from"] = event.get("from_index_version", index_version)
        summary["index_to"] = str(target)
        return summary
    raise ValueError(f"未知事件类型: {event_type!r}（事件 {event_id}）")


def answer_query_with_world(
    query: Dict[str, Any],
    documents: Sequence[Dict[str, Any]],
    index_version: str,
    dictionary: Optional[BilingualDictionary],
    retrieval_config: Dict[str, Any],
    *,
    decision: str,
    source_reason: str,
) -> Dict[str, Any]:
    """不经过缓存的一次完整回答（全回源基准与回源重建共用）。"""
    src_lang = str(query["src_lang"])
    tgt_lang = str(query["tgt_lang"])
    norm = normalize_query(query.get("norm_query") or query.get("raw_query", ""))
    pair = pair_of(src_lang, tgt_lang)
    key = cache_key_for(src_lang, tgt_lang, norm, index_version)
    retrieval_result = retrieve(
        norm, src_lang, tgt_lang, documents, dictionary, retrieval_config
    )
    candidates = retrieval_result["candidates"]
    return {
        "seq": query.get("seq"),
        "query_id": str(query.get("query_id", "")),
        "queried_at": str(query.get("query_at", "")),
        "src_lang": src_lang,
        "tgt_lang": tgt_lang,
        "raw_query": str(query.get("raw_query", "")),
        "norm_query": norm,
        "pair": pair,
        "cache_key": key,
        "index_version": index_version,
        "decision": decision,
        "source_reason": source_reason,
        "hit_count_after": None,
        "translated_query": retrieval_result["translated_query"],
        "candidates": candidates,
        "candidate_doc_ids": retrieval_result["candidate_doc_ids"],
        "evicted_keys": [],
    }


class CacheKernel:
    """缓存新鲜度裁决内核（SQLite 持久化，可跨进程重启）。"""

    def __init__(self, config: Dict[str, Any], *, reset: bool = False, db: Optional[Database] = None):
        self.config = config
        self.seed = int(config.get("seed", 0))
        self.capacity = int(config.get("cache", {}).get("capacity", 16))
        self.retrieval_config = config.get("retrieval", {})
        self.initial_index_version = config.get("index", {}).get(
            "initial_version", "idx-v1"
        )
        self.dictionary = BilingualDictionary(path_of(config, "dictionary_dir"))
        if db is not None:
            self.db = db
            self._owns_db = False
        else:
            self.db = Database(path_of(config, "database"), reset=reset)
            self._owns_db = True
        self._seed_if_needed()

    def close(self) -> None:
        if self._owns_db:
            self.db.close()

    def __enter__(self) -> "CacheKernel":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _seed_if_needed(self) -> None:
        if not self.db.is_documents_seeded():
            documents = load_documents_file(self.config)
            self.db.seed_documents(documents)
            if self.db.get_state("index_version") is None:
                self.db.set_index_version(self.initial_index_version)

    # ------------------------------------------------------------- answering
    def answer_query(self, query: Dict[str, Any], run_id: str = "adhoc") -> Dict[str, Any]:
        src_lang = str(query["src_lang"])
        tgt_lang = str(query["tgt_lang"])
        norm = normalize_query(query.get("norm_query") or query.get("raw_query", ""))
        pair = pair_of(src_lang, tgt_lang)
        accessed_at = str(query.get("query_at") or now_iso())
        index_version = self.db.current_index_version(self.initial_index_version)
        key = cache_key_for(src_lang, tgt_lang, norm, index_version)

        entry = self.db.get_entry(key)
        if entry is not None and entry.get("status") == "active":
            hit_count_after = self.db.record_hit(key, accessed_at)
            result = entry["result"]
            record = self._build_record_from_result(
                query=query, norm=norm, pair=pair, key=key,
                index_version=index_version, result=result,
                decision="hit", source_reason="cache_hit",
                hit_count_after=hit_count_after, evicted=[],
            )
        else:
            documents = self.db.all_documents()
            retrieval_result = retrieve(
                norm, src_lang, tgt_lang, documents,
                self.dictionary, self.retrieval_config,
            )
            candidates = retrieval_result["candidates"]
            doc_versions = {item["doc_id"]: int(item["version"]) for item in candidates}
            result = {
                "norm_query": norm,
                "pair": pair,
                "src_lang": src_lang,
                "tgt_lang": tgt_lang,
                "index_version": index_version,
                "translated_query": retrieval_result["translated_query"],
                "candidates": candidates,
            }
            self.db.put_entry(
                cache_key=key, pair_src=src_lang, pair_tgt=tgt_lang, pair=pair,
                norm_query=norm, index_version=index_version, result=result,
                doc_versions=doc_versions, accessed_at=accessed_at,
            )
            removal = self.db.latest_removal_reason(key)
            source_reason = str(removal["kind"]) if removal else "cold_miss"
            victims = self.db.evict_to_capacity(self.capacity, accessed_at, run_id)
            evicted = [
                {
                    "cache_key": victim["cache_key"],
                    "pair": victim["pair"],
                    "hit_count": int(victim["hit_count"]),
                    "last_hit_at": victim["last_hit_at"],
                }
                for victim in victims
            ]
            record = self._build_record_from_result(
                query=query, norm=norm, pair=pair, key=key,
                index_version=index_version, result=result,
                decision="source", source_reason=source_reason,
                hit_count_after=None, evicted=evicted,
            )

        self.db.log_query(
            run_id=run_id,
            seq=int(query.get("seq", 0) or 0),
            query_id=str(query.get("query_id", "")),
            queried_at=accessed_at,
            pair=pair,
            cache_key=key,
            index_version=index_version,
            decision=record["decision"],
            source_reason=record["source_reason"],
            hit_count_after=record["hit_count_after"],
            candidate_count=len(record["candidates"]),
            candidate_doc_ids=record["candidate_doc_ids"],
            logged_at=accessed_at,
        )
        return record

    @staticmethod
    def _build_record_from_result(
        *, query: Dict[str, Any], norm: str, pair: str, key: str,
        index_version: str, result: Dict[str, Any], decision: str,
        source_reason: str, hit_count_after: Optional[int],
        evicted: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        candidates = list(result.get("candidates", []))
        return {
            "seq": query.get("seq"),
            "query_id": str(query.get("query_id", "")),
            "queried_at": str(query.get("query_at", "")),
            "src_lang": str(query["src_lang"]),
            "tgt_lang": str(query["tgt_lang"]),
            "raw_query": str(query.get("raw_query", "")),
            "norm_query": norm,
            "pair": pair,
            "cache_key": key,
            "index_version": index_version,
            "decision": decision,
            "source_reason": source_reason,
            "hit_count_after": hit_count_after,
            "translated_query": result.get("translated_query"),
            "candidates": candidates,
            "candidate_doc_ids": [item["doc_id"] for item in candidates],
            "evicted_keys": evicted,
        }

    # -------------------------------------------------------------- events
    def apply_event(self, event: Dict[str, Any], run_id: str = "event") -> Dict[str, Any]:
        """处理一个入库/重建事件：更新世界状态并沿依赖索引精确失效。"""
        event_id = str(event.get("event_id", "UNKNOWN"))
        event_type = str(event.get("event_type", ""))
        at = str(event.get("occurred_at") or now_iso())
        summary: Dict[str, Any] = {
            "event_id": event_id,
            "event_type": event_type,
            "occurred_at": at,
            "reason": str(event.get("reason", "")),
            "invalidated": [],
            "invalidated_keys": [],
            "pairs": [],
            "upserted_doc_ids": [],
            "index_from": self.db.current_index_version(self.initial_index_version),
            "index_to": self.db.current_index_version(self.initial_index_version),
        }

        if event_type == "document_ingest":
            trigger_doc_ids: List[str] = []
            for doc in event.get("documents", []) or []:
                self.db.upsert_document(doc)
                trigger_doc_ids.append(str(doc["doc_id"]))
            summary["upserted_doc_ids"] = trigger_doc_ids

            affected: Dict[str, Dict[str, Any]] = {}
            for doc_id in trigger_doc_ids:
                for ref in self.db.reverse_keys_by_doc(doc_id):
                    affected.setdefault(ref["cache_key"], ref)

            reason = event.get("reason") or (
                f"文献入库/修订事件 {event_id} 影响文献号 {', '.join(trigger_doc_ids)}"
            )
            for key in sorted(affected):
                ref = affected[key]
                self.db.delete_key_and_deps(key)
                self.db.log_invalidation(
                    invalidated_at=at, run_id=run_id, event_id=event_id,
                    event_type=event_type, reason=str(reason),
                    scope="document_ingest", cache_key=key, pair=ref["pair"],
                    pair_src=ref["pair_src"], pair_tgt=ref["pair_tgt"],
                    index_version=ref["index_version"],
                    trigger_doc_ids=trigger_doc_ids,
                )
                summary["invalidated"].append({
                    "cache_key": key, "pair": ref["pair"],
                    "index_version": ref["index_version"],
                })

        elif event_type == "index_rebuild":
            from_version = str(
                event.get("from_index_version")
                or self.db.current_index_version(self.initial_index_version)
            )
            to_version = event.get("to_index_version")
            if not to_version:
                raise ValueError(f"索引重建事件 {event_id} 缺少 to_index_version")
            refs = self.db.reverse_keys_by_index_version(from_version)
            reason = event.get("reason") or (
                f"索引重建事件 {event_id}：{from_version} -> {to_version}"
            )
            for ref in refs:
                key = ref["cache_key"]
                self.db.delete_key_and_deps(key)
                self.db.log_invalidation(
                    invalidated_at=at, run_id=run_id, event_id=event_id,
                    event_type=event_type, reason=str(reason),
                    scope="index_rebuild", cache_key=key, pair=ref["pair"],
                    pair_src=ref["pair_src"], pair_tgt=ref["pair_tgt"],
                    index_version=ref["index_version"], trigger_doc_ids=[],
                )
                summary["invalidated"].append({
                    "cache_key": key, "pair": ref["pair"],
                    "index_version": ref["index_version"],
                })
            self.db.set_index_version(str(to_version))
            summary["index_from"] = from_version
            summary["index_to"] = str(to_version)
        else:
            raise ValueError(f"未知事件类型: {event_type!r}（事件 {event_id}）")

        summary["invalidated_keys"] = [item["cache_key"] for item in summary["invalidated"]]
        summary["pairs"] = sorted({item["pair"] for item in summary["invalidated"]})
        return summary

    # ---------------------------------------------------------- reconcile
    def reconcile(self, *, checked_at: Optional[str] = None) -> Dict[str, Any]:
        """校验缓存与依赖索引/文献元数据的吻合度并修复不一致键。"""
        at = checked_at or now_iso()
        categories: Dict[str, Dict[str, Any]] = {
            "orphan_dependency": {
                "label": "依赖索引中存在而缓存已缺失的键",
                "count": 0, "first_key": None, "keys": [],
            },
            "unregistered_cache_key": {
                "label": "缓存中存在而依赖索引未登记的键",
                "count": 0, "first_key": None, "keys": [],
            },
            "missing_doc_dependency": {
                "label": "缓存结果含文献但依赖索引漏记文献号/版本",
                "count": 0, "first_key": None, "keys": [],
            },
            "doc_version_mismatch": {
                "label": "缓存记录的文献版本与当前文献元数据不符",
                "count": 0, "first_key": None, "keys": [],
            },
        }

        def note(category: str, key: str) -> None:
            bucket = categories[category]
            bucket["count"] += 1
            bucket["keys"].append(key)
            if bucket["first_key"] is None or key < bucket["first_key"]:
                bucket["first_key"] = key

        # 第一类：依赖索引里有、缓存表里没有（或非 active）的孤立项。
        for key in self.db.all_dep_keys():
            entry = self.db.get_entry(key)
            if entry is None or entry.get("status") != "active":
                note("orphan_dependency", key)
                self.db.purge_dep_rows_for_missing_key(key)

        current_versions = self.db.document_versions()
        active_keys = sorted(row["cache_key"] for row in self.db.list_active_entries())
        invalidated_keys: List[str] = []

        for key in active_keys:
            entry = self.db.get_entry(key)
            if entry is None:
                continue
            bad_categories: List[str] = []
            idx_version = entry["index_version"]
            if not self.db.has_index_dep(key, idx_version):
                bad_categories.append("unregistered_cache_key")
                note("unregistered_cache_key", key)

            recorded_versions: Dict[str, int] = dict(entry["doc_versions"])
            dep_versions = self.db.dep_doc_rows(key)
            for doc_id, version in recorded_versions.items():
                if doc_id not in dep_versions or int(dep_versions[doc_id]) != int(version):
                    bad_categories.append("missing_doc_dependency")
                    note("missing_doc_dependency", key)
                    break

            for doc_id, version in recorded_versions.items():
                current = current_versions.get(doc_id)
                if current is None or int(current) != int(version):
                    bad_categories.append("doc_version_mismatch")
                    note("doc_version_mismatch", key)
                    break

            if bad_categories:
                primary = bad_categories[0]
                self.db.delete_key_and_deps(key)
                self.db.log_invalidation(
                    invalidated_at=at, run_id="RECONCILE",
                    event_id="RECONCILE", event_type="reconcile",
                    reason=f"载入校验发现 {primary}，认定缓存失效并回源重建",
                    scope=f"reconcile:{primary}", cache_key=key,
                    pair=entry["pair"], pair_src=entry["pair_src"],
                    pair_tgt=entry["pair_tgt"], index_version=idx_version,
                    trigger_doc_ids=sorted(recorded_versions.keys()),
                )
                invalidated_keys.append(key)

        inconsistent_total = sum(bucket["count"] for bucket in categories.values())
        # 注意：同一键可能落入多个类别，inconsistent_key_count 以去重后的失效键为准，
        # 加上仅能清理的孤儿依赖键。
        orphan_keys = set(categories["orphan_dependency"]["keys"])
        report = {
            "checked_at": at,
            "cache_entries_checked": len(active_keys),
            "categories": categories,
            "inconsistent_occurrences": inconsistent_total,
            "invalidated_keys": sorted(set(invalidated_keys)),
            "orphan_dep_keys_cleaned": sorted(orphan_keys),
            "inconsistent_key_count": len(set(invalidated_keys) | orphan_keys),
            "passed": inconsistent_total == 0,
        }
        return report

    # ----------------------------------------------------------- lookups
    def reverse_lookup(
        self,
        *,
        doc_id: Optional[str] = None,
        index_version: Optional[str] = None,
        cache_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        if cache_key:
            return {"mode": "key", "result": self.db.reverse_lookup_all(cache_key)}
        if doc_id:
            return {
                "mode": "doc_id",
                "lookup": doc_id,
                "keys": self.db.reverse_keys_by_doc(doc_id),
            }
        if index_version:
            return {
                "mode": "index_version",
                "lookup": index_version,
                "keys": self.db.reverse_keys_by_index_version(index_version),
            }
        raise ValueError("reverse_lookup 需要 doc_id / index_version / cache_key 之一")

    def stats(self) -> Dict[str, Any]:
        return self.db.ledger_stats()
