from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .errors import KernelError
from .model import Catalog
from .util import canonical_json, row_bytes, sha256_bytes, stable_hash_int


DEFAULT_PARTITIONING: dict[str, dict[str, Any]] = {
    "fonds": {
        "key": "fonds_no",
        "function": "ordinal",
        "namespace": "fonds",
        "offset": 1,
    },
    "cases": {
        "key": "fonds_no",
        "function": "ordinal",
        "namespace": "cases",
        "offset": 1,
    },
    "files": {
        "key": "file_id",
        "function": "sha256_mod",
        "namespace": "files",
        "digest_bytes": 8,
    },
}


@dataclass(frozen=True)
class PartitionConfig:
    table: str
    key: str
    function: str
    namespace: str
    offset: int = 1
    digest_bytes: int = 8


def hash_node(namespace: str, value: Any, nodes: int, digest_bytes: int = 8) -> int:
    return stable_hash_int(namespace, value, digest_bytes) % nodes


def join_namespace(join_columns: list[str]) -> str:
    return "join:" + ",".join(sorted(join_columns))


def join_node(join_columns: list[str], values: list[Any], nodes: int) -> int:
    return hash_node(join_namespace(join_columns), values, nodes)


def _ordinal_slot(value: Any) -> int:
    text = str(value)
    match = re.search(r"(\d+)$", text)
    if not match:
        raise ValueError("partition key has no trailing integer")
    return int(match.group(1))


class PartitionManager:
    def __init__(
        self,
        nodes: int,
        configs: dict[str, dict[str, Any]] | None = None,
        *,
        query: str | None = None,
    ) -> None:
        if not isinstance(nodes, int) or nodes <= 0:
            raise KernelError(
                "E_SPEC_PARTITION",
                f"node count must be a positive integer, got {nodes!r}",
                query=query,
                field="nodes",
            )
        self.nodes = nodes
        self.configs: dict[str, PartitionConfig] = {}
        merged = {name: dict(value) for name, value in DEFAULT_PARTITIONING.items()}
        for table_name, value in (configs or {}).items():
            if table_name not in merged:
                raise KernelError(
                    "E_SPEC_PARTITION",
                    f"partitioning references unknown table '{table_name}'",
                    query=query,
                    field=f"partitioning.{table_name}",
                )
            if not isinstance(value, dict):
                raise KernelError(
                    "E_SPEC_PARTITION",
                    f"partitioning for '{table_name}' must be an object",
                    query=query,
                    field=f"partitioning.{table_name}",
                )
            merged[table_name].update(value)

        for table_name, value in merged.items():
            function = str(value.get("function", "sha256_mod"))
            if function in ("hash", "hash_mod"):
                function = "sha256_mod"
            if function in ("numeric_ordinal", "slot"):
                function = "ordinal"
            if function not in ("sha256_mod", "ordinal"):
                raise KernelError(
                    "E_SPEC_PARTITION",
                    f"unsupported partition function '{function}' for table '{table_name}'",
                    query=query,
                    field=f"partitioning.{table_name}.function",
                )
            key = str(value.get("key", ""))
            if not key:
                raise KernelError(
                    "E_SPEC_PARTITION",
                    f"partition key is required for table '{table_name}'",
                    query=query,
                    field=f"partitioning.{table_name}.key",
                )
            try:
                offset = int(value.get("offset", 1))
                digest_bytes = int(value.get("digest_bytes", 8))
            except (TypeError, ValueError) as exc:
                raise KernelError(
                    "E_SPEC_PARTITION",
                    f"invalid numeric partition option for table '{table_name}': {exc}",
                    query=query,
                    field=f"partitioning.{table_name}",
                ) from exc
            if digest_bytes < 1 or digest_bytes > 32:
                raise KernelError(
                    "E_SPEC_PARTITION",
                    "digest_bytes must be between 1 and 32",
                    query=query,
                    field=f"partitioning.{table_name}.digest_bytes",
                )
            self.configs[table_name] = PartitionConfig(
                table=table_name,
                key=key,
                function=function,
                namespace=str(value.get("namespace", table_name)),
                offset=offset,
                digest_bytes=digest_bytes,
            )

    def config(self, table: str) -> PartitionConfig:
        return self.configs[table]

    def initial_node(
        self,
        table: str,
        row: dict[str, Any],
        *,
        query: str | None = None,
    ) -> int:
        config = self.config(table)
        if config.key not in row:
            raise KernelError(
                "E_SPEC_COLUMN",
                f"partition key column '{config.key}' is missing from table '{table}'",
                query=query,
                field=f"{table}.{config.key}",
            )
        value = row[config.key]
        if config.function == "sha256_mod":
            return hash_node(
                config.namespace,
                value,
                self.nodes,
                config.digest_bytes,
            )
        try:
            slot = _ordinal_slot(value) - config.offset
        except ValueError as exc:
            raise KernelError(
                "E_SPEC_PARTITION",
                f"ordinal partition key '{config.key}' value {value!r} has no trailing integer",
                query=query,
                field=f"{table}.{config.key}",
            ) from exc
        if slot < 0 or slot >= self.nodes:
            raise KernelError(
                "E_PARTITION_OVERFLOW",
                (
                    f"partition count {self.nodes} cannot hold ordinal slot {slot} "
                    f"for {table}.{config.key}={value!r} "
                    f"(ordinal values require at least {slot + 1} nodes)"
                ),
                query=query,
                field=f"{table}.{config.key}",
                details={
                    "nodes": self.nodes,
                    "slot": slot,
                    "value": value,
                    "required_nodes": slot + 1,
                },
            )
        return slot

    def validate_table(
        self,
        table: str,
        rows: list[dict[str, Any]],
        *,
        query: str | None = None,
    ) -> None:
        config = self.config(table)
        distinct: set[str] = set()
        max_slot = -1
        overflow_value: Any = None
        overflow_slot = -1
        for row in rows:
            value = row.get(config.key)
            distinct.add(canonical_json(value))
            if config.function == "ordinal":
                try:
                    slot = _ordinal_slot(value) - config.offset
                except ValueError:
                    continue
                max_slot = max(max_slot, slot)
                if (slot >= self.nodes or slot < 0) and overflow_value is None:
                    overflow_value = value
                    overflow_slot = slot
        if overflow_value is not None:
            required_nodes = max(max_slot + 1, 1)
            raise KernelError(
                "E_PARTITION_OVERFLOW",
                (
                    f"partition count {self.nodes} is smaller than the ordinal "
                    f"partition-key requirement for {table}.{config.key}: "
                    f"value {overflow_value!r} maps to slot {overflow_slot}, "
                    f"distinct values={len(distinct)}, required_nodes={required_nodes}"
                ),
                query=query,
                field=f"{table}.{config.key}",
                details={
                    "nodes": self.nodes,
                    "slot": overflow_slot,
                    "value": overflow_value,
                    "distinct_values": len(distinct),
                    "required_nodes": required_nodes,
                },
            )

    def distribution(
        self,
        table: str,
        rows: list[dict[str, Any]],
        *,
        query: str | None = None,
    ) -> dict[str, Any]:
        config = self.config(table)
        self.validate_table(table, rows, query=query)
        nodes: list[dict[str, Any]] = []
        digest_parts: list[str] = []
        total_bytes = 0
        for node in range(self.nodes):
            assigned = [
                row for row in rows if self.initial_node(table, row, query=query) == node
            ]
            byte_count = sum(row_bytes(row) for row in assigned)
            total_bytes += byte_count
            row_ids = [str(row.get("fonds_no") if table == "fonds" else _row_id(table, row)) for row in assigned]
            digest_parts.extend(
                f"{node}|{_row_id(table, row)}|{sha256_bytes(canonical_json(row).encode('utf-8'))}"
                for row in assigned
            )
            nodes.append(
                {
                    "node": node,
                    "row_count": len(assigned),
                    "bytes": byte_count,
                    "row_ids": row_ids,
                }
            )
        return {
            "table": table,
            "partition_key": config.key,
            "function": {
                "type": config.function,
                "namespace": config.namespace,
                "offset": config.offset,
                "digest_bytes": config.digest_bytes,
                "formula": (
                    "int.from_bytes(sha256(canonical_json([namespace,key]))[:digest_bytes],"
                    "'big') % nodes"
                    if config.function == "sha256_mod"
                    else "trailing_integer(key) - offset"
                ),
            },
            "nodes": nodes,
            "total_rows": len(rows),
            "total_bytes": total_bytes,
            "digest": sha256_bytes("\n".join(digest_parts).encode("utf-8")),
        }


def _row_id(table: str, row: dict[str, Any]) -> str:
    if table == "fonds":
        return str(row.get("fonds_no"))
    if table == "cases":
        return str(row.get("case_id"))
    if table == "files":
        return str(row.get("file_id"))
    return canonical_json(row)
