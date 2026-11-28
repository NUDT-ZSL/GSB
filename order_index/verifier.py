from __future__ import annotations

import json
from typing import Any, Sequence

from .config import Configuration, IndexDefinition, quote_identifier
from .db import connect
from .gate import FairWriteGate
from .index_store import IndexStore, rebuild_baseline_tables


def _display_key(key_json: str) -> list[Any]:
    return json.loads(key_json)


class OnlineIndexVerifier:
    def __init__(self, path: str, configuration: Configuration) -> None:
        self.path = path
        self.configuration = configuration

    def build_baseline(self) -> dict[str, int]:
        return rebuild_baseline_tables(self.path, self.configuration.indexes)

    def _actual_unique_violations(
        self,
        connection: Any,
        definition: IndexDefinition,
    ) -> list[dict[str, Any]]:
        if not definition.unique:
            return []
        rows = connection.execute(
            f"""
            SELECT key_json, COUNT(*) AS entry_count
            FROM {quote_identifier(definition.index_table)}
            GROUP BY key_json
            HAVING COUNT(*) > 1
            ORDER BY key_json
            """
        ).fetchall()
        return [
            {
                "key": _display_key(row["key_json"]),
                "count": int(row["entry_count"]),
            }
            for row in rows
        ]

    def _base_unique_violations(
        self,
        connection: Any,
        definition: IndexDefinition,
    ) -> list[dict[str, Any]]:
        if not definition.unique:
            return []
        key_names = [quote_identifier(column.name) for column in definition.key_columns]
        group_columns = ", ".join(
            f"{name} COLLATE {column.collation}"
            for name, column in zip(key_names, definition.key_columns)
        )
        select_columns = ", ".join(key_names)
        rows = connection.execute(
            f"""
            SELECT {select_columns}, COUNT(*) AS entry_count
            FROM {quote_identifier(definition.table)}
            GROUP BY {group_columns}
            HAVING COUNT(*) > 1
            ORDER BY {select_columns}
            """
        ).fetchall()
        return [
            {
                "key": [row[column.name] for column in definition.key_columns],
                "count": int(row["entry_count"]),
            }
            for row in rows
        ]

    def verify(self) -> dict[str, Any]:
        connection = connect(self.path, readonly=True)
        try:
            connection.execute("BEGIN")
            report: dict[str, Any] = {
                "consistent": True,
                "indexes": {},
                "missing_total": 0,
                "stale_total": 0,
                "affected_partitions_total": 0,
            }
            for definition in self.configuration.indexes:
                actual_store = IndexStore(self.path, definition)
                baseline_store = IndexStore(self.path, definition, baseline=True)
                partitions: list[dict[str, Any]] = []
                affected: set[int] = set()
                missing_total = 0
                stale_total = 0
                for partition_id in range(definition.partition_count):
                    actual = actual_store.partition_set(connection, partition_id)
                    expected = baseline_store.partition_set(connection, partition_id)
                    missing = expected - actual
                    stale = actual - expected
                    if missing or stale:
                        affected.add(partition_id)
                    missing_total += len(missing)
                    stale_total += len(stale)
                    missing_items = [
                        {"row_id": row_id, "key": _display_key(key_json)}
                        for row_id, key_json in sorted(missing)
                    ]
                    stale_items = [
                        {"row_id": row_id, "key": _display_key(key_json)}
                        for row_id, key_json in sorted(stale)
                    ]
                    partitions.append(
                        {
                            "partition_id": partition_id,
                            "actual_entries": len(actual),
                            "expected_entries": len(expected),
                            "missing_entries": missing_items,
                            "stale_entries": stale_items,
                            "inconsistent_keys": [
                                _display_key(key_json)
                                for key_json in sorted(
                                    {key_json for _, key_json in missing | stale}
                                )
                            ],
                            "consistent": not missing and not stale,
                        }
                    )
                actual_unique = self._actual_unique_violations(connection, definition)
                base_unique = self._base_unique_violations(connection, definition)
                index_consistent = (
                    missing_total == 0
                    and stale_total == 0
                    and not actual_unique
                    and not base_unique
                )
                report["indexes"][definition.id] = {
                    "table": definition.table,
                    "unique": definition.unique,
                    "partition_count": definition.partition_count,
                    "actual_entries": actual_store.count(connection),
                    "baseline_entries": baseline_store.count(connection),
                    "missing_total": missing_total,
                    "stale_total": stale_total,
                    "affected_partitions": sorted(affected),
                    "partitions": partitions,
                    "actual_unique_violations": actual_unique,
                    "base_unique_violations": base_unique,
                    "consistent": index_consistent,
                }
                report["missing_total"] += missing_total
                report["stale_total"] += stale_total
                report["affected_partitions_total"] += len(affected)
                report["consistent"] = report["consistent"] and index_consistent
            connection.execute("COMMIT")
            return report
        except BaseException:
            try:
                connection.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            connection.close()

    def repair(
        self,
        affected_by_index: dict[str, Sequence[int]],
        gate: FairWriteGate,
    ) -> dict[str, Any]:
        targets = {
            index_id: sorted(set(int(partition) for partition in partitions))
            for index_id, partitions in affected_by_index.items()
            if partitions
        }
        result = {
            "requested_partitions": targets,
            "rebuilt_partitions": {},
            "rebuilt_entries": 0,
            "untouched_partitions": {},
        }
        for definition in self.configuration.indexes:
            result["untouched_partitions"][definition.id] = list(
                range(definition.partition_count)
            )
        if not targets:
            return result

        ticket = gate.acquire_new("partition-repair")
        connection = connect(self.path)
        try:
            connection.execute("BEGIN IMMEDIATE")
            for definition in self.configuration.indexes:
                partitions = targets.get(definition.id, [])
                if not partitions:
                    continue
                actual = quote_identifier(definition.index_table)
                baseline = quote_identifier(definition.baseline_table)
                key_columns = [f"k{position}" for position in range(len(definition.key_columns))]
                columns = ", ".join(
                    ["row_id", *key_columns, "key_json", "partition_id", "commit_seq", "origin"]
                )
                loaded = 0
                for partition_id in partitions:
                    expected_count = int(
                        connection.execute(
                            f"SELECT COUNT(*) FROM {baseline} WHERE partition_id = ?",
                            (partition_id,),
                        ).fetchone()[0]
                    )
                    connection.execute(
                        f"DELETE FROM {actual} WHERE partition_id = ?",
                        (partition_id,),
                    )
                    connection.execute(
                        f"""
                        INSERT OR REPLACE INTO {actual} ({columns})
                        SELECT {columns} FROM {baseline}
                        WHERE partition_id = ?
                        """,
                        (partition_id,),
                    )
                    loaded += expected_count
                    result["rebuilt_partitions"].setdefault(definition.id, []).append(
                        partition_id
                    )
                result["rebuilt_entries"] += loaded
                untouched = [
                    partition
                    for partition in range(definition.partition_count)
                    if partition not in partitions
                ]
                result["untouched_partitions"][definition.id] = untouched
            connection.execute("COMMIT")
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()
            gate.release(ticket)
        return result
