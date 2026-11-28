from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .rules import RuleSet
from .util import canonical_digest, canonical_json


class SnapshotError(RuntimeError):
    pass


@dataclass(frozen=True)
class Snapshot:
    version: str
    digest: str
    effective_order: int
    content: dict[str, Any]
    activation_kind: str
    previous_content: dict[str, Any] | None

    def metadata(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "digest": self.digest,
            "effective_order": self.effective_order,
            "activation_kind": self.activation_kind,
        }


class SnapshotStore:
    def __init__(self, database_path: str):
        if database_path == ":memory:":
            self.database_path = database_path
        else:
            resolved = Path(database_path).expanduser().resolve()
            resolved.parent.mkdir(parents=True, exist_ok=True)
            self.database_path = str(resolved)
        self.connection = sqlite3.connect(self.database_path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS rule_snapshot (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                version TEXT NOT NULL,
                digest TEXT NOT NULL,
                effective_order INTEGER NOT NULL,
                content_json TEXT NOT NULL,
                activation_kind TEXT NOT NULL,
                previous_content_json TEXT
            )
            """
        )
        columns = {
            row["name"]
            for row in self.connection.execute(
                "PRAGMA table_info(rule_snapshot)"
            )
        }
        if "previous_content_json" not in columns:
            self.connection.execute(
                "ALTER TABLE rule_snapshot "
                "ADD COLUMN previous_content_json TEXT"
            )
        self.legacy_diff_column = "diff_json" in columns
        self.connection.commit()

    def close(self) -> None:
        self.connection.close()

    def load_current(self) -> Snapshot | None:
        row = self.connection.execute(
            """
            SELECT version, digest, effective_order, content_json,
                   activation_kind, previous_content_json
            FROM rule_snapshot
            WHERE singleton = 1
            """
        ).fetchone()
        if row is None:
            return None
        try:
            content = json.loads(row["content_json"])
        except (TypeError, json.JSONDecodeError) as error:
            raise SnapshotError("SQLite 中的规则快照不是合法 JSON") from error
        if not isinstance(content, dict):
            raise SnapshotError("SQLite 中的规则快照结构无效")
        if canonical_digest(content) != row["digest"]:
            raise SnapshotError("SQLite 中的规则快照摘要校验失败")
        previous_content = None
        if row["previous_content_json"] is not None:
            try:
                previous_content = json.loads(row["previous_content_json"])
            except (TypeError, json.JSONDecodeError) as error:
                raise SnapshotError(
                    "SQLite 中的上一版本规则快照不是合法 JSON"
                ) from error
            if not isinstance(previous_content, dict):
                raise SnapshotError("SQLite 中的上一版本规则快照结构无效")
        return Snapshot(
            version=row["version"],
            digest=row["digest"],
            effective_order=row["effective_order"],
            content=content,
            activation_kind=row["activation_kind"],
            previous_content=previous_content,
        )

    def replace(
        self,
        ruleset: RuleSet,
        activation_kind: str,
        previous_content: dict[str, Any] | None,
    ) -> None:
        content_json = canonical_json(ruleset.content)
        previous_json = (
            canonical_json(previous_content)
            if previous_content is not None
            else None
        )
        try:
            self.connection.execute("BEGIN IMMEDIATE")
            self.connection.execute("DELETE FROM rule_snapshot")
            values = (
                ruleset.version,
                ruleset.digest,
                ruleset.effective_order,
                content_json,
                activation_kind,
                previous_json,
            )
            if self.legacy_diff_column:
                self.connection.execute(
                    """
                    INSERT INTO rule_snapshot (
                        singleton, version, digest, effective_order,
                        content_json, activation_kind,
                        previous_content_json, diff_json
                    ) VALUES (1, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    values + ("{}",),
                )
            else:
                self.connection.execute(
                    """
                    INSERT INTO rule_snapshot (
                        singleton, version, digest, effective_order,
                        content_json, activation_kind, previous_content_json
                    ) VALUES (1, ?, ?, ?, ?, ?, ?)
                    """,
                    values,
                )
            self.connection.commit()
        except BaseException:
            self.connection.rollback()
            raise

    @staticmethod
    def identity(ruleset: RuleSet) -> tuple[str, str, int]:
        return (
            ruleset.version,
            ruleset.digest,
            ruleset.effective_order,
        )

    @staticmethod
    def snapshot_identity(snapshot: Snapshot) -> tuple[str, str, int]:
        return (
            snapshot.version,
            snapshot.digest,
            snapshot.effective_order,
        )
