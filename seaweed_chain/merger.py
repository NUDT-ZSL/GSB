"""Deterministic incremental compaction engine with checkpointed operations."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .errors import E_BLOCK_MISSING, E_MERGE_BLOCKED, BusinessError
from .planner import check_merge_gate
from .persistence import ChainDB

RECLAIM_OP = "OP-RECLAIM"


class CompactionEngine:
    """Runs reclaim + deterministic left-fold adjacent merges.

    Every operation is persisted before the next one; a new engine instance on
    the same database resumes from ``chain_nodes`` / ``merge_ops`` / checkpoints.
    Block and node ids are derived from the deterministic merge counter, so a
    resumed run produces byte-identical blocks versus a one-shot run.
    """

    def __init__(self, db: ChainDB, analysis: dict[str, Any]):
        self.db = db
        self.analysis = analysis
        self.resumed = False
        self.merge_counter = 0
        self.completed = False

    # ---- lifecycle --------------------------------------------------------
    def prepare(self) -> str:
        meta = self.db.meta_get()
        fingerprint = self.analysis["fingerprint"]
        if (
            meta is not None
            and meta.get("input_fingerprint") == fingerprint
            and self.db.count_nodes() > 0
        ):
            self.resumed = True
            self.merge_counter = int(self.db.get_checkpoint("merge_op_count", "0") or "0")
            self.completed = self.db.get_checkpoint("phase") == "completed"
            return "resumed"

        self.db.replace_analysis(self.analysis)
        self.db.reset_compaction()
        self.db.init_chain_nodes(self.analysis)
        recompute = (meta or {}).get("recompute_count", 0) or 0
        self.db.meta_upsert(self.analysis, phase="ready", recompute_count=recompute)
        self.db.set_checkpoint("merge_op_count", "0")
        self.db.set_checkpoint("phase", "ready")
        self.merge_counter = 0
        self.completed = False
        return "fresh"

    # ---- phase 1: tombstone / zero-ref reclamation ------------------------
    def apply_reclaim(self) -> dict[str, Any]:
        if self.db.op_done(RECLAIM_OP):
            row = self.db.conn.execute(
                "SELECT detail_json FROM merge_ops WHERE op_id=?", (RECLAIM_OP,)
            ).fetchone()
            detail = json.loads(row["detail_json"]) if row and row["detail_json"] else {}
            detail["skipped"] = True
            return detail

        items = self.analysis["reclaim_items"]
        for item in items:
            self.db.set_block_status(item["block_id"], "reclaimed")
            self.db.add_tombstone(
                tombstone_id=f"TOMB-{item['block_id']}",
                block=item,
                reason=item["reclaim_reason"],
                subreason=item["reclaim_subreason"],
                op_id=RECLAIM_OP,
            )
        detail = {
            "reclaimed": len(items),
            "reason_code": "REFCOUNT_ZERO_NO_LIVE_SNAPSHOT",
            "by_subreason": {
                sub: sum(1 for item in items if item["reclaim_subreason"] == sub)
                for sub in ("deleted_snapshot_exclusive", "unreferenced_version")
            },
        }
        self.db.record_op(RECLAIM_OP, "reclaim", 0, detail)
        self.db.set_checkpoint("phase", "reclaimed")
        return detail

    # ---- phase 2: one deterministic adjacent merge -----------------------
    def _oldest_snapshot_pair(self) -> tuple[dict[str, Any], dict[str, Any]] | None:
        active = self.db.get_active_nodes()
        chain = [node for node in active if node["kind"] in ("snapshot", "merged")]
        chain.sort(key=lambda node: (node["lo"], node["node_id"]))
        if len(chain) < 2:
            return None
        return chain[0], chain[1]

    def apply_one_merge(self) -> dict[str, Any] | None:
        pair = self._oldest_snapshot_pair()
        if pair is None:
            return None
        older_node, newer_node = pair

        scope_ids = sorted(
            {entry["block_id"] for entry in older_node["entries"].values()}
            | {entry["block_id"] for entry in newer_node["entries"].values()}
        )
        statuses = self.db.all_block_statuses()
        violations = check_merge_gate(
            scope_ids, self.analysis["refcounts"], statuses
        )
        if violations:
            raise BusinessError(
                E_MERGE_BLOCKED,
                "合并资格门禁未通过：相邻快照作用域内仍存在被已删除快照独占引用的活动块",
                {"older_node": older_node["node_id"], "newer_node": newer_node["node_id"],
                 "violations": violations},
            )

        self.merge_counter += 1
        op_seq = self.merge_counter
        op_id = f"MERGE-{op_seq:04d}"
        output_id = f"M-{op_seq:04d}"

        merged_entries: dict[str, dict[str, Any]] = {}
        ownership_rows: list[dict[str, Any]] = []
        union_keys = sorted(set(older_node["entries"]) | set(newer_node["entries"]))
        for key in union_keys:
            left_entry = older_node["entries"].get(key)
            right_entry = newer_node["entries"].get(key)
            winner_entry = right_entry or left_entry
            assert winner_entry is not None
            sources: list[str] = []
            for entry in (left_entry, right_entry):
                if entry is None:
                    continue
                for source in entry.get("sources", [entry["block_id"]]):
                    if source not in sources:
                        sources.append(source)
            sources.sort(key=lambda bid: self.analysis["blocks"][bid]["seq"])
            top_seq = max(self.analysis["blocks"][bid]["seq"] for bid in sources)
            merged_bid = f"MB-{op_seq:04d}-{key}"
            merged_block = {
                "block_id": merged_bid,
                "key": key,
                "seq": top_seq,
                "value": int(winner_entry["value"]),
                "kind": "merged",
                "status": "active",
                "op_id": op_id,
                "sources": sources,
            }
            self.db.insert_block(merged_block)
            self.db.add_ownership(merged_bid, op_id, key, merged_block["value"], sources)
            ownership_rows.append(
                {"new_block_id": merged_bid, "op_id": op_id, "key": key,
                 "value": merged_block["value"], "source_block_ids": sources}
            )
            merged_entries[key] = {
                "block_id": merged_bid,
                "seq": top_seq,
                "value": merged_block["value"],
                "sources": sources,
            }

        output_node = {
            "node_id": output_id,
            "kind": "merged",
            "version": None,
            "lo": min(older_node["lo"], newer_node["lo"]),
            "hi": max(older_node["hi"], newer_node["hi"]),
            "entries": merged_entries,
        }
        self.db.upsert_node(output_node, status="active", op_id=op_id)
        self.db.mark_nodes_merged([older_node["node_id"], newer_node["node_id"]], output_id, op_id)

        # Intermediate merged blocks of the consumed accumulator are superseded
        # by the new generation; the latest output's blocks stay active.
        if older_node["kind"] == "merged":
            for entry in older_node["entries"].values():
                self.db.set_block_status(entry["block_id"], "superseded")

        self.db.record_op(
            op_id,
            "merge_pair",
            op_seq,
            {
                "input_nodes": [older_node["node_id"], newer_node["node_id"]],
                "output_node": output_id,
                "merged_keys": union_keys,
                "ownership_count": len(ownership_rows),
            },
        )
        self.db.set_checkpoint("merge_op_count", str(op_seq))
        self.db.set_checkpoint("phase", "merging")
        return {
            "op_id": op_id,
            "output_node": output_id,
            "input_nodes": [older_node["node_id"], newer_node["node_id"]],
            "ownership": ownership_rows,
        }

    def run(self, max_merge_ops: int | None = None) -> dict[str, Any]:
        """Run reclaim then merges until the chain is one snapshot node or cap."""
        if not self.db.op_done(RECLAIM_OP):
            self.apply_reclaim()
        applied = 0
        while True:
            if max_merge_ops is not None and applied >= max_merge_ops:
                self.db.set_checkpoint("phase", "in_progress")
                break
            op = self.apply_one_merge()
            if op is None:
                self.finalize()
                break
            applied += 1
        return {
            "resumed": self.resumed,
            "merge_counter": self.merge_counter,
            "completed": self.completed,
            "applied_this_run": applied,
        }

    # ---- finalization: redirects + safety verification --------------------
    def finalize(self) -> dict[str, Any]:
        for version in self.analysis["live_versions"]:
            for key, bid in self.analysis["snapshot_refs"][version].items():
                self.db.add_redirect(version, key, bid)
        verification = self.verify_live_references()
        self.db.set_checkpoint("phase", "completed")
        meta = self.db.meta_get()
        self.db.meta_upsert(
            self.analysis,
            phase="completed",
            recompute_count=(meta or {}).get("recompute_count", 0),
        )
        self.completed = True
        return verification

    def verify_live_references(self) -> dict[str, Any]:
        """Assert every live-snapshot/latest referenced original block exists.

        Raises E_BLOCK_MISSING with the missing block id and owning snapshot
        when compaction erroneously removed a still-referenced block.
        """
        missing: list[dict[str, Any]] = []
        checked = 0
        for version in self.analysis["live_versions"]:
            for key, bid in self.analysis["snapshot_refs"][version].items():
                checked += 1
                block = self.db.get_block(bid)
                if block is None or block["status"] != "active":
                    missing.append(
                        {
                            "block_id": bid,
                            "key": key,
                            "snapshot_version": version,
                            "reason": "块不存在或已被回收",
                            "status_after_compaction": None if block is None else block["status"],
                        }
                    )
        for key, bid in self.analysis["latest_bid"].items():
            checked += 1
            block = self.db.get_block(bid)
            if block is None or block["status"] != "active":
                missing.append(
                    {
                        "block_id": bid,
                        "key": key,
                        "snapshot_version": "latest",
                        "reason": "最新读数锚点块缺失",
                        "status_after_compaction": None if block is None else block["status"],
                    }
                )
        if missing:
            first = missing[0]
            raise BusinessError(
                E_BLOCK_MISSING,
                "合并误删仍被存活快照或最新读数引用的数据块",
                {"missing": missing, **first},
            )
        refcount_checks = self._refcount_alignment_checks()
        return {
            "ok": True,
            "checked_reference_count": checked,
            "missing_count": 0,
            "refcount_alignment": refcount_checks,
        }

    def _refcount_alignment_checks(self) -> list[dict[str, Any]]:
        """Retained block maintained refcount must equal live referrer count."""
        checks = []
        for bid, rc in self.analysis["refcounts"].items():
            block = self.db.get_block(bid)
            if block is None or block["status"] != "active":
                continue
            expected = rc["live_refs"] + rc["latest_ref"]
            checks.append(
                {
                    "block_id": bid,
                    "key": rc["key"],
                    "refcount": rc["refcount"],
                    "expected_live_references": expected,
                    "live_snapshot_count": rc["live_refs"],
                    "latest_anchor": rc["latest_ref"],
                    "matches": rc["refcount"] == expected,
                }
            )
        return checks

    # ---- reader-facing view + deterministic state export ------------------
    def build_pruned_view(self) -> dict[str, Any]:
        nodes = self.db.get_active_nodes()
        blocks = self.db.active_blocks()
        redirect_map: dict[tuple[int, str], str] = {}
        for row in self.db.redirect_rows():
            redirect_map[(int(row["version"]), row["key"])] = row["block_id"]
        return {
            "nodes": nodes,
            "blocks": blocks,
            "redirect_map": redirect_map,
            "ownership_table": self.db.ownership_rows(),
            "tombstone_list": self.db.tombstone_rows(),
            "redirect_rows": self.db.redirect_rows(),
            "block_statuses": self.db.all_block_statuses(),
            "op_ids": self.db.done_op_ids(),
        }

    def canonical_state(self) -> dict[str, Any]:
        """Canonical, block-for-block comparable final state."""
        nodes = self.db.get_all_nodes()
        nodes.sort(key=lambda node: (node["lo"], node["node_id"]))
        return {
            "nodes": [
                {
                    "node_id": n["node_id"],
                    "kind": n["kind"],
                    "version": n["version"],
                    "lo": n["lo"],
                    "hi": n["hi"],
                    "status": n["status"],
                    "merged_into": n["merged_into"],
                    "op_id": n["op_id"],
                    "entries": {
                        key: {
                            "block_id": entry["block_id"],
                            "seq": entry["seq"],
                            "value": entry["value"],
                            "sources": entry.get("sources", []),
                        }
                        for key, entry in sorted(n["entries"].items())
                    },
                }
                for n in nodes
            ],
            "ownership": sorted(
                self.db.ownership_rows(),
                key=lambda row: (row["op_id"], row["new_block_id"]),
            ),
            "tombstones": sorted(self.db.tombstone_rows(), key=lambda row: row["tombstone_id"]),
            "redirects": sorted(
                self.db.redirect_rows(), key=lambda row: (row["version"], row["key"])
            ),
            "block_statuses": dict(sorted(self.db.all_block_statuses().items())),
            "ops": self.db.done_op_ids(),
        }


def canonical_hash(state: dict[str, Any]) -> str:
    raw = json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
