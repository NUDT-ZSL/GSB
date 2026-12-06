from __future__ import annotations

from typing import Any

from . import BUSINESS_CODE_SHARD_REF


class SteleCacheError(Exception):
    business_code = "E_INTERNAL"


class ShardReferenceError(SteleCacheError):
    business_code = BUSINESS_CODE_SHARD_REF

    def __init__(self, conflicts: list[dict[str, Any]], message: str = "Shard reference or metadata conflict"):
        super().__init__(message)
        self.conflicts = conflicts

    def conflict_shard_ids(self) -> list[str]:
        ids: list[str] = []
        for conflict in self.conflicts:
            shard_id = conflict.get("shard_id")
            if shard_id is not None and shard_id not in ids:
                ids.append(str(shard_id))
        return ids


class DatasetSchemaError(SteleCacheError):
    business_code = "E_DATASET_SCHEMA"

    def __init__(self, errors: list[dict[str, Any]]):
        super().__init__("Dataset schema validation failed")
        self.errors = errors


class ShardTooLargeError(SteleCacheError):
    business_code = "E_SHARD_TOO_LARGE"
