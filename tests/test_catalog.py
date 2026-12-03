"""Acceptance tests for snapshot, cursor, prefix and recovery semantics."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

from genealogy_catalog.database import CatalogDB
from genealogy_catalog.errors import CursorError
from genealogy_catalog.model import Scope
from genealogy_catalog.service import CatalogService
from genealogy_catalog.source import CatalogSource


ROOT = Path(__file__).resolve().parent.parent
PAGES = ROOT / "data" / "pages.json"
EVENTS = ROOT / "data" / "events.json"
STORE = ROOT / "data" / "object_store"


def drain(service: CatalogService, first: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    items = list(first["items"])
    pages = [first]
    cursor = first["next_cursor"]
    while cursor is not None:
        page = service.page(snapshot_id=None, prefix=None, page_size=None, cursor_token=cursor)
        items.extend(page["items"])
        pages.append(page)
        cursor = page["next_cursor"]
    return items, pages


class CatalogTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tempdir.name) / "catalog.db"
        self.db = CatalogDB(self.db_path).open()
        self.source = CatalogSource(PAGES, EVENTS, STORE)
        self.service = CatalogService(self.db, self.source)
        self.build = self.service.build_base()
        self.base_id = self.source.base_snapshot_id

    def tearDown(self) -> None:
        self.db.close()
        self.tempdir.cleanup()

    def test_index_validation_and_rejections(self) -> None:
        self.assertEqual(self.build["entries"], 27)
        self.assertEqual(self.build["rejected_count"], 5)
        rejections = self.db.rejections(self.base_id)
        self.assertTrue(all(item["code"] == "E_INDEX" for item in rejections))
        self.assertTrue(any(item["field_path"].endswith(".branch") for item in rejections))
        self.assertTrue(any(item["field_path"].endswith(".lineage") for item in rejections))
        self.assertTrue(any(item["field_path"].endswith(".version") for item in rejections))
        self.assertTrue(any(item["field_path"].endswith(".object_id") for item in rejections))
        listed = self.db.list_entries(self.base_id, Scope.parse(""))
        keys = [entry.index_key for entry in listed]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertTrue(all(entry.version > 0 for entry in listed))

    def test_prefix_boundaries(self) -> None:
        branch_a = self.service.scan(snapshot_id=self.base_id, prefix="A支")
        branch_a2 = self.service.scan(snapshot_id=self.base_id, prefix="A支二号")
        lineage = self.service.scan(snapshot_id=self.base_id, prefix="A支/一世")
        self.assertEqual(branch_a["item_count"], 11)
        self.assertEqual(branch_a2["item_count"], 5)
        self.assertEqual(lineage["item_count"], 5)
        self.assertEqual({item["branch"] for item in branch_a["items"]}, {"A支"})
        self.assertEqual({item["branch"] for item in branch_a2["items"]}, {"A支二号"})
        self.assertEqual({item["lineage"] for item in lineage["items"]}, {"一世"})
        a_ids = {item["object_id"] for item in branch_a["items"]}
        a2_ids = {item["object_id"] for item in branch_a2["items"]}
        self.assertFalse(a_ids & a2_ids)

    def test_cursor_pagination_is_complete_and_rejects_bad_cursors(self) -> None:
        total = self.db.entry_count(self.base_id)
        first = self.service.page(
            snapshot_id=self.base_id,
            prefix="",
            page_size=4,
            cursor_token=None,
        )
        items, pages = drain(self.service, first)
        ids = [item["object_id"] for item in items]
        self.assertEqual(len(ids), total)
        self.assertEqual(len(set(ids)), total)
        positions = [item["position"] for item in items]
        self.assertEqual(positions, sorted(positions))
        self.assertEqual(pages[-1]["next_cursor"], None)

        first_a = self.service.page(
            snapshot_id=self.base_id,
            prefix="A支",
            page_size=3,
            cursor_token=None,
        )
        active_cursor = first_a["next_cursor"]
        with self.assertRaises(CursorError) as changed:
            self.service.page(
                snapshot_id=None,
                prefix=None,
                page_size=2,
                cursor_token=active_cursor,
            )
        self.assertEqual(changed.exception.code, "E_CURSOR")
        with self.assertRaises(CursorError):
            self.service.page(
                snapshot_id="snap-missing",
                prefix=None,
                page_size=None,
                cursor_token=active_cursor,
            )
        tampered = active_cursor[:-1] + ("0" if active_cursor[-1] != "0" else "1")
        with self.assertRaises(CursorError):
            self.service.page(
                snapshot_id=None,
                prefix=None,
                page_size=None,
                cursor_token=tampered,
            )
        consumed = self.service.page(
            snapshot_id=None,
            prefix=None,
            page_size=None,
            cursor_token=active_cursor,
        )
        self.assertGreater(consumed["item_count"], 0)
        with self.assertRaises(CursorError) as replay:
            self.service.page(
                snapshot_id=None,
                prefix=None,
                page_size=None,
                cursor_token=active_cursor,
            )
        self.assertEqual(replay.exception.details["reason"], "cursor_not_active")

    def test_snapshot_isolation_during_event_publish(self) -> None:
        first = self.service.page(
            snapshot_id=self.base_id,
            prefix="A支",
            page_size=3,
            cursor_token=None,
        )
        self.service.publish("snap-0002")
        continued = self.service.page(
            snapshot_id=None,
            prefix=None,
            page_size=None,
            cursor_token=first["next_cursor"],
        )
        items, pages = drain(self.service, continued)
        all_items = first["items"] + items
        ids = [item["object_id"] for item in all_items]
        self.assertEqual(len(ids), 11)
        self.assertEqual(len(set(ids)), 11)
        old_a7 = next(item for item in all_items if item["page_id"] == "page-A-007")
        self.assertEqual(old_a7["version"], 1)
        new_entries = self.db.list_entries("snap-0002", Scope.parse("A支"))
        new_a7 = next(entry for entry in new_entries if entry.page_id == "page-A-007")
        self.assertEqual(new_a7.version, 2)
        self.assertEqual(self.db.entry_count(self.base_id, Scope.parse("A支")), 11)
        self.assertEqual(len(new_entries), 13)
        self.assertEqual(pages[-1]["snapshot"]["snapshot_id"], self.base_id)

    def test_snapshot_diff_marks_affected_pages_and_keeps_adjacent_branch_out(self) -> None:
        self.service.publish("snap-0002")
        self.service.publish("snap-0003")
        first = self.service.page(
            snapshot_id=self.base_id,
            prefix="A支",
            page_size=3,
            cursor_token=None,
        )
        diff = self.service.diff(
            from_snapshot=self.base_id,
            to_snapshot="snap-0003",
            prefix="A支",
            cursor_token=first["next_cursor"],
        )
        self.assertIn("A支", diff["affected_branches"])
        self.assertNotIn("A支二号", diff["affected_branches"])
        self.assertEqual(diff["branch_diff"]["A支"]["added_pages"], 3)
        self.assertEqual(diff["branch_diff"]["A支"]["version_replaced"], 2)
        self.assertTrue(any(item["type"] == "version_replaced" for item in diff["differences"]))
        self.assertTrue(any(item["affected"] for item in diff["differences"]))
        self.assertTrue(any(item["after_cursor"] for item in diff["differences"]))

    def test_cache_hit_and_source_read_statistics(self) -> None:
        self.db.clear_cache(self.base_id)
        cold = self.service.scan(snapshot_id=self.base_id, prefix="A支")
        cold_totals = cold["stats"]["totals"]
        self.assertEqual(cold_totals["cache_hits"], 0)
        self.assertEqual(cold_totals["cache_misses"], 11)
        self.assertEqual(cold_totals["source_reads"], 11)
        self.assertEqual(cold_totals["hit_rate"], 0.0)
        warm = self.service.scan(snapshot_id=self.base_id, prefix="A支")
        warm_totals = warm["stats"]["totals"]
        self.assertEqual(warm_totals["cache_hits"], 11)
        self.assertEqual(warm_totals["cache_misses"], 0)
        self.assertEqual(warm_totals["source_reads"], 0)
        self.assertEqual(warm_totals["hit_rate"], 1.0)
        self.assertEqual(set(warm["stats"]["branches"]), {"A支"})
        with self.db.transaction() as tx:
            operation_reads = tx.execute(
                "SELECT COUNT(*) AS n FROM source_reads WHERE operation_id = ?",
                (cold["operation_id"],),
            ).fetchone()["n"]
        self.assertEqual(int(operation_reads), 11)

    def test_reconcile_classifies_missing_and_stale_pages(self) -> None:
        clean = self.service.reconcile(snapshot_id=self.base_id, prefix="A支")
        self.assertTrue(clean["version_consistent"])
        self.assertEqual(clean["difference_count"], 0)
        removed = self.db.list_entries(self.base_id, Scope.parse("A支"))[4]
        with self.db.transaction() as tx:
            tx.execute(
                "DELETE FROM entries WHERE snapshot_id = ? AND position = ?",
                (self.base_id, removed.position),
            )
            tx.execute(
                """
                INSERT INTO entries(
                    snapshot_id, position, index_key, branch, lineage, page_id,
                    object_id, version, shard, source_path
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self.base_id,
                    999,
                    "A支/一世/page-EXTRA",
                    "A支",
                    "一世",
                    "page-EXTRA",
                    "scan-extra-v1",
                    1,
                    removed.shard,
                    "test-extra",
                ),
            )
        diff = self.service.reconcile(snapshot_id=self.base_id, prefix="A支")
        self.assertFalse(diff["version_consistent"])
        self.assertEqual(diff["categories"]["INDEX_MISSING_PAGE"], 1)
        self.assertEqual(diff["categories"]["INDEX_STALE_PAGE"], 1)
        self.assertIn("A支", diff["affected"])
        types = {item["type"] for item in diff["differences"]}
        self.assertEqual(types, {"INDEX_MISSING_PAGE", "INDEX_STALE_PAGE"})
        self.assertEqual(diff["differences"][0]["branch"], "A支")

    def test_resume_after_reopen_and_index_version_rebuild(self) -> None:
        first = self.service.page(
            snapshot_id=self.base_id,
            prefix="A支",
            page_size=3,
            cursor_token=None,
        )
        session_id = first["session_id"]
        self.db.close()
        self.db = CatalogDB(self.db_path).open()
        self.service = CatalogService(self.db, self.source)

        with self.db.transaction() as tx:
            tx.execute(
                "UPDATE sessions SET index_generation = 999 WHERE session_id = ?",
                (session_id,),
            )
            tx.execute(
                "DELETE FROM entries WHERE snapshot_id = ? AND position = 7",
                (self.base_id,),
            )
        resumed = self.service.resume(session_id=session_id, check_full_integrity=True)
        self.assertTrue(resumed["resumed"])
        self.assertTrue(resumed["rebuild"]["rebuilt"])
        self.assertIn("index_generation mismatch", resumed["rebuild"]["reason"])
        self.assertIn("snapshot digest mismatch", resumed["rebuild"]["reason"])
        remaining: list[dict[str, Any]] = []
        result = resumed
        while True:
            remaining.extend(result["items"])
            if result["status"] == "completed":
                break
            result = self.service.resume(session_id=session_id, check_full_integrity=True)
        persisted = []
        for row in self.db.session_pages(session_id):
            persisted.extend(json.loads(row["items_json"]))
        ids = [item["object_id"] for item in persisted]
        self.assertEqual(len(ids), 11)
        self.assertEqual(len(set(ids)), 11)
        self.assertEqual(remaining, persisted[3:])


class CliCrashRecoveryTest(unittest.TestCase):
    def test_sigkill_then_resume_uses_last_durable_page(self) -> None:
        tempdir = tempfile.TemporaryDirectory()
        db_path = Path(tempdir.name) / "catalog.db"
        out_path = Path(tempdir.name) / "walk.jsonl"
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT)
        try:
            build = subprocess.run(
                [sys.executable, str(ROOT / "catalog.py"), "build", "--reset", "--db", str(db_path)],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(json.loads(build.stdout)["ok"], True)
            subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "catalog.py"),
                    "publish",
                    "--all",
                    "--db",
                    str(db_path),
                ],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            process = subprocess.Popen(
                [
                    sys.executable,
                    str(ROOT / "catalog.py"),
                    "walk",
                    "--snapshot",
                    "snap-0001",
                    "--prefix",
                    "A支",
                    "--page-size",
                    "1",
                    "--delay-ms",
                    "80",
                    "--out",
                    str(out_path),
                    "--db",
                    str(db_path),
                ],
                cwd=ROOT,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            deadline = time.time() + 5
            while time.time() < deadline:
                if out_path.exists() and out_path.stat().st_size > 0:
                    break
                time.sleep(0.01)
            self.assertTrue(out_path.exists() and out_path.stat().st_size > 0)
            process.kill()
            process.wait(timeout=5)

            status = subprocess.run(
                [sys.executable, str(ROOT / "catalog.py"), "status", "--db", str(db_path)],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            parsed = json.loads(status.stdout)
            active = [
                session
                for session in parsed["sessions"]
                if session["page_size"] == 1 and session["status"] in ("active", "completed")
            ]
            self.assertTrue(active)
            session = active[-1]
            first_ids = []
            for line in out_path.read_text(encoding="utf-8").splitlines():
                first_ids.extend(item["object_id"] for item in json.loads(line)["items"])
            resumed_pages: list[dict[str, Any]] = []
            if session["status"] == "active":
                resume = subprocess.run(
                    [
                        sys.executable,
                        str(ROOT / "catalog.py"),
                        "resume",
                        "--session",
                        session["session_id"],
                        "--drain",
                        "--db",
                        str(db_path),
                    ],
                    cwd=ROOT,
                    env=env,
                    capture_output=True,
                    text=True,
                    check=True,
                )
                resumed_pages = json.loads(resume.stdout)["pages"]
            resumed_ids = []
            for page in resumed_pages:
                resumed_ids.extend(item["object_id"] for item in page["items"])
            all_ids = first_ids + resumed_ids
            self.assertEqual(len(all_ids), 11)
            self.assertEqual(len(set(all_ids)), 11)
            conn = sqlite3.connect(db_path)
            try:
                row = conn.execute(
                    "SELECT seen_count, status FROM sessions WHERE session_id = ?",
                    (session["session_id"],),
                ).fetchone()
            finally:
                conn.close()
            self.assertEqual(row[0], 11)
            self.assertEqual(row[1], "completed")
        finally:
            tempdir.cleanup()


if __name__ == "__main__":
    unittest.main()
