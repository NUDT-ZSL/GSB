from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable

from .errors import KernelError
from .util import canonical_json, row_bytes, sha256_json


class ExchangeLedger:
    """Append-only exchange ledger.

    Every event carries the delivered payload.  `row_bytes` is the UTF-8 length
    of its canonical JSON encoding, so each ledger byte can be recomputed from
    the row data alone.
    """

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def add(
        self,
        *,
        version: str,
        query_id: str,
        join_id: str,
        stage: str,
        mode: str,
        table: str,
        source_node: int,
        target_node: int,
        row_id: str,
        payload: dict[str, Any],
    ) -> None:
        byte_count = row_bytes(payload)
        self.events.append(
            {
                "version": version,
                "query_id": query_id,
                "join_id": join_id,
                "stage": stage,
                "mode": mode,
                "table": table,
                "source_node": source_node,
                "target_node": target_node,
                "row_id": row_id,
                "row_bytes": byte_count,
                "row_sha256": sha256_json(payload),
                "local_delivery": source_node == target_node,
                "payload": payload,
            }
        )

    def select(self, version: str | None = None) -> list[dict[str, Any]]:
        if version is None:
            return list(self.events)
        return [event for event in self.events if event["version"] == version]

    def verify(self, version: str | None = None) -> dict[str, Any]:
        events = self.select(version)
        byte_sum = 0
        for event in events:
            recomputed_bytes = row_bytes(event["payload"])
            recomputed_hash = sha256_json(event["payload"])
            if recomputed_bytes != event["row_bytes"] or recomputed_hash != event["row_sha256"]:
                raise KernelError(
                    "E_LEDGER",
                    f"exchange ledger row '{event['row_id']}' does not match its payload",
                    query=event["query_id"],
                    field=f"{event['table']}.{event['row_id']}",
                    details={"stage": event["stage"]},
                )
            byte_sum += recomputed_bytes
        return {
            "row_count": len(events),
            "row_bytes_sum": byte_sum,
            "consistent": True,
            "rows_sha256": sha256_json(
                [
                    [
                        event["query_id"],
                        event["stage"],
                        event["table"],
                        event["source_node"],
                        event["target_node"],
                        event["row_id"],
                        event["row_bytes"],
                        event["row_sha256"],
                    ]
                    for event in events
                ]
            ),
        }

    def aggregate_entries(
        self,
        version: str | None = None,
    ) -> list[dict[str, Any]]:
        grouped: dict[tuple[Any, ...], dict[str, Any]] = {}
        for event in self.select(version):
            key = (
                event["version"],
                event["query_id"],
                event["join_id"],
                event["stage"],
                event["mode"],
                event["table"],
                event["source_node"],
                event["target_node"],
            )
            entry = grouped.get(key)
            if entry is None:
                entry = {
                    "version": event["version"],
                    "query_id": event["query_id"],
                    "join_id": event["join_id"],
                    "stage": event["stage"],
                    "mode": event["mode"],
                    "table": event["table"],
                    "source_node": event["source_node"],
                    "target_node": event["target_node"],
                    "row_count": 0,
                    "bytes": 0,
                    "local_delivery": event["local_delivery"],
                    "row_ids": [],
                }
                grouped[key] = entry
            entry["row_count"] += 1
            entry["bytes"] += event["row_bytes"]
            entry["row_ids"].append(event["row_id"])
        return [grouped[key] for key in sorted(grouped)]

    def summary(
        self,
        version: str | None = None,
        *,
        query_ids: Iterable[str] | None = None,
        node_count: int | None = None,
    ) -> dict[str, Any]:
        events = self.select(version)
        verification = self.verify(version)
        entries = self.aggregate_entries(version)

        total_bytes = sum(event["row_bytes"] for event in events)
        bytes_by_mode: dict[str, int] = defaultdict(int)
        rows_by_mode: dict[str, int] = defaultdict(int)
        for event in events:
            bytes_by_mode[event["mode"]] += event["row_bytes"]
            rows_by_mode[event["mode"]] += 1

        declared_query_ids = sorted(
            set(query_ids or ())
            | {event["query_id"] for event in events}
        )
        max_node = max(
            [event["target_node"] for event in events]
            + [event["source_node"] for event in events]
            + ([-1] if not events else [])
        )
        node_total = node_count if node_count is not None else max_node + 1
        queries: dict[str, Any] = {}
        for query_id in declared_query_ids:
            query_events = [event for event in events if event["query_id"] == query_id]
            hash_events = [
                event for event in query_events if event["mode"] == "hash_repartition"
            ]
            basis_events = hash_events if hash_events else query_events
            received: dict[int, int] = defaultdict(int)
            received_hash: dict[int, int] = defaultdict(int)
            for event in query_events:
                received[event["target_node"]] += event["row_bytes"]
            for event in hash_events:
                received_hash[event["target_node"]] += event["row_bytes"]
            if basis_events:
                basis_received: dict[int, int] = defaultdict(int)
                for event in basis_events:
                    basis_received[event["target_node"]] += event["row_bytes"]
                bottleneck_bytes = max(basis_received.values())
                bottleneck_node = min(
                    node
                    for node, byte_count in basis_received.items()
                    if byte_count == bottleneck_bytes
                )
                basis_total = sum(basis_received.values())
                share = bottleneck_bytes / basis_total if basis_total else 0.0
                bottleneck = {
                    "node": bottleneck_node,
                    "bytes": bottleneck_bytes,
                    "share": share,
                    "share_percent": round(share * 100.0, 6),
                    "basis": "hash_repartition" if hash_events else "all_exchange",
                }
            else:
                bottleneck = {
                    "node": None,
                    "bytes": 0,
                    "share": 0.0,
                    "share_percent": 0.0,
                    "basis": "none",
                }

            stage_groups: dict[tuple[Any, ...], dict[str, Any]] = {}
            for event in query_events:
                key = (
                    event["join_id"],
                    event["stage"],
                    event["mode"],
                    event["table"],
                    event["target_node"],
                )
                stage = stage_groups.get(key)
                if stage is None:
                    stage = {
                        "join_id": event["join_id"],
                        "stage": event["stage"],
                        "mode": event["mode"],
                        "table": event["table"],
                        "target_node": event["target_node"],
                        "row_count": 0,
                        "bytes": 0,
                    }
                    stage_groups[key] = stage
                stage["row_count"] += 1
                stage["bytes"] += event["row_bytes"]

            repartition_units = {
                (
                    event["join_id"],
                    event["stage"],
                    event["table"],
                    event["target_node"],
                )
                for event in hash_events
            }
            queries[query_id] = {
                "total_bytes": sum(event["row_bytes"] for event in query_events),
                "row_count": len(query_events),
                "bytes_by_mode": {
                    mode: bytes_by_mode_value
                    for mode, bytes_by_mode_value in sorted(
                        (
                            mode,
                            sum(
                                event["row_bytes"]
                                for event in query_events
                                if event["mode"] == mode
                            ),
                        )
                        for mode in {event["mode"] for event in query_events}
                    )
                },
                "received_by_node": {
                    str(node): received.get(node, 0)
                    for node in range(node_total)
                },
                "hash_received_by_node": {
                    str(node): received_hash.get(node, 0)
                    for node in range(node_total)
                },
                "bottleneck": bottleneck,
                "stages": [
                    stage_groups[key] for key in sorted(stage_groups)
                ],
                "repartition_units": len(repartition_units),
                "repartition_exchange_groups": len(
                    {
                        (
                            event["join_id"],
                            event["stage"],
                            event["table"],
                            event["source_node"],
                            event["target_node"],
                        )
                        for event in hash_events
                    }
                ),
                "repartition_stage_count": len(
                    {
                        (event["join_id"], event["stage"])
                        for event in hash_events
                    }
                ),
            }

        summary = {
            "version": version,
            "node_count": node_total,
            "total_exchange_bytes": total_bytes,
            "total_exchange_rows": len(events),
            "broadcast_exchange_bytes": bytes_by_mode.get("broadcast", 0),
            "repartition_exchange_bytes": bytes_by_mode.get("hash_repartition", 0),
            "repartition_count": sum(
                query["repartition_units"] for query in queries.values()
            ),
            "repartition_exchange_groups": sum(
                query["repartition_exchange_groups"] for query in queries.values()
            ),
            "repartition_stage_count": sum(
                query["repartition_stage_count"] for query in queries.values()
            ),
            "rows_by_mode": dict(sorted(rows_by_mode.items())),
            "queries": queries,
            "ledger_entries": len(entries),
            "ledger_aggregate_sha256": sha256_json(entries),
            "verification": verification,
        }
        if summary["total_exchange_bytes"] != verification["row_bytes_sum"]:
            raise KernelError(
                "E_LEDGER",
                "summary exchange bytes differ from the row ledger sum",
                details={
                    "summary_bytes": summary["total_exchange_bytes"],
                    "ledger_bytes": verification["row_bytes_sum"],
                },
            )
        return summary

    def jsonl_rows(self, version: str | None = None) -> Iterable[dict[str, Any]]:
        for event in self.select(version):
            yield event
