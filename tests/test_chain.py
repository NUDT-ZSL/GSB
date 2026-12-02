"""Offline deterministic test suite for the snapshot-chain compaction project.

Run:
    python -m unittest discover -s tests -v
    pytest -q
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from seaweed_chain.analysis import analyze_scenario  # noqa: E402
from seaweed_chain.compare import attribute_difference, run_workload  # noqa: E402
from seaweed_chain.errors import (  # noqa: E402
    E_BLOCK_MISSING,
    E_SNAPSHOT_INCONSISTENT,
    BusinessError,
)
from seaweed_chain.generator import (  # noqa: E402
    build_old_snapshot_sample,
    extend_scenario,
    generate_scenario,
)
from seaweed_chain.merger import CompactionEngine, canonical_hash  # noqa: E402
from seaweed_chain.model import validate_scenario, write_json  # noqa: E402
from seaweed_chain.persistence import ChainDB  # noqa: E402
from seaweed_chain.pipeline import run_main_pipeline  # noqa: E402
from seaweed_chain.pipeline import _persist_read_plans  # noqa: E402
from seaweed_chain.planner import build_merge_plan  # noqa: E402


def run_compaction(scenario, db_path: Path):
    analysis = analyze_scenario(scenario)
    db = ChainDB(db_path)
    engine = CompactionEngine(db, analysis)
    engine.prepare()
    engine.run()
    view = engine.build_pruned_view()
    return analysis, db, engine, view


class GeneratorTests(unittest.TestCase):
    def test_reproducible_and_invariants(self):
        first = generate_scenario(seed=4242, minutes=240, gap_range=(7, 12), delete_count=3)
        second = generate_scenario(seed=4242, minutes=240, gap_range=(7, 12), delete_count=3)
        self.assertEqual(
            json.dumps(first, sort_keys=True, ensure_ascii=False),
            json.dumps(second, sort_keys=True, ensure_ascii=False),
        )
        validate_scenario(first)

        versions = [e["version"] for e in first["snapshot_events"] if e["kind"] == "create"]
        self.assertEqual(versions, sorted(versions))
        self.assertEqual(len(versions), len(set(versions)))
        times = [e["time"] for e in first["snapshot_events"]]
        self.assertEqual(times, sorted(times), "event logical times must be strictly ordered")
        self.assertEqual(len(times), len(set(times)))
        seqs = [w["seq"] for w in first["writes"]]
        self.assertEqual(seqs, list(range(1, len(seqs) + 1)))

        # Independent cutoff inclusion check: every write at/before a create
        # time is what the snapshot view is built from.
        writes_by_key = {}
        for write in first["writes"]:
            writes_by_key.setdefault(write["key"], []).append(write)
        for event in first["snapshot_events"]:
            if event["kind"] != "create":
                continue
            cutoff = event["time"]
            for key, writes in writes_by_key.items():
                visible = [w for w in writes if w["seq"] <= cutoff]
                if not visible:
                    continue
                expected_block = f"blk-{visible[-1]['seq']:06d}"
                analysis = analyze_scenario(first)
                self.assertEqual(analysis["snapshot_refs"][event["version"]][key], expected_block)

    def test_json_roundtrip_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_json(Path(tmp) / "scn.json", generate_scenario(seed=7, minutes=60))
            loaded = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(loaded["seed"], 7)
            validate_scenario(loaded)


class ValidationErrorTests(unittest.TestCase):
    def _expect_code(self, scenario, location_fragment):
        with self.assertRaises(BusinessError) as ctx:
            validate_scenario(scenario)
        self.assertEqual(ctx.exception.code, E_SNAPSHOT_INCONSISTENT)
        self.assertIn(location_fragment, ctx.exception.details["location"])
        return ctx.exception

    def test_non_monotonic_versions_rejected_with_location(self):
        bad = {
            "writes": [{"seq": 1, "key": "DO", "value": 1},
                       {"seq": 2, "key": "DO", "value": 2}],
            "snapshot_events": [
                {"event_id": 1, "kind": "create", "version": 10, "time": 1},
                {"event_id": 2, "kind": "create", "version": 5, "time": 2},
            ],
        }
        exc = self._expect_code(bad, "snapshot_events[1].version")
        self.assertEqual(exc.details["previous_version"], 10)
        self.assertEqual(exc.details["actual_version"], 5)

    def test_broken_write_seq_rejected(self):
        bad = {
            "writes": [{"seq": 1, "key": "DO", "value": 1},
                       {"seq": 3, "key": "DO", "value": 2}],
            "snapshot_events": [
                {"event_id": 1, "kind": "create", "version": 1, "time": 1},
            ],
        }
        exc = self._expect_code(bad, "writes[1].seq")
        self.assertEqual(exc.details["expected"], 2)
        self.assertEqual(exc.details["actual"], 3)

    def test_delete_unknown_version_rejected(self):
        bad = {
            "writes": [{"seq": 1, "key": "DO", "value": 1}],
            "snapshot_events": [
                {"event_id": 1, "kind": "create", "version": 1, "time": 1},
                {"event_id": 2, "kind": "delete", "version": 99, "time": 1},
            ],
        }
        # delete time equal to previous event time also violates monotonic time;
        # use a valid later time to isolate the unknown-target check.
        bad["writes"].append({"seq": 2, "key": "DO", "value": 2})
        bad["snapshot_events"][1]["time"] = 2
        self._expect_code(bad, "snapshot_events[1].version")

    def test_cli_validate_reports_error(self):
        from seaweed_chain.cli import main

        with tempfile.TemporaryDirectory() as tmp:
            bad_path = Path(tmp) / "bad.json"
            bad_path.write_text(json.dumps({
                "writes": [{"seq": 1, "key": "DO", "value": 1},
                           {"seq": 2, "key": "DO", "value": 2}],
                "snapshot_events": [
                    {"event_id": 1, "kind": "create", "version": 20, "time": 1},
                    {"event_id": 2, "kind": "create", "version": 10, "time": 2},
                ],
            }), encoding="utf-8")
            self.assertEqual(main(["validate", str(bad_path)]), 1)


class EndToEndComparisonTests(unittest.TestCase):
    def test_small_scenario_all_reads_match_oracle(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scenario = generate_scenario(seed=101, minutes=150, gap_range=(7, 11), delete_count=3)
            analysis, db, engine, view = run_compaction(scenario, root / "state" / "t.db")
            plan = build_merge_plan(analysis)

            self.assertTrue(plan["boundary_count"] >= 5)
            comparison = run_workload(analysis, view)
            self.assertEqual(comparison["mismatched_count"], 0,
                             msg=json.dumps(comparison["diffs"], ensure_ascii=False))
            self.assertTrue(comparison["all_match"])

            # Pruned paths never mention merged-away original layers.
            merged_ids = {n["node_id"] for n in analysis["initial_nodes"]}
            for row in comparison["rows"]:
                pruned_node_ids = {hop["node_id"] for hop in row["pruned"]["hops"]}
                self.assertFalse(pruned_node_ids & merged_ids,
                                 msg=f"{row['request_id']} still uses merged layer")
                if row["target"] != "latest":
                    self.assertTrue(row["pruned"]["redirect_used"])
                    self.assertLessEqual(row["pruned"]["layers_visited"], 3)

            # Cost must shrink for deep historical reads.
            deep = [r for r in comparison["rows"] if r["target"] != "latest"]
            self.assertTrue(any(
                r["baseline"]["layers_visited"] > r["pruned"]["layers_visited"]
                for r in deep
            ))

            # SQLite persisted read plans and refcounts.
            persisted = _persist_read_plans(db, comparison)
            self.assertEqual(persisted, comparison["total_requests"])
            self.assertEqual(db.count_read_plans(), comparison["total_requests"])
            rc_rows = db.conn.execute("SELECT COUNT(*) AS c FROM refcounts").fetchone()["c"]
            self.assertEqual(rc_rows, analysis["write_count"])
            db.close()

    def test_pipeline_writes_artifacts_and_acceptance(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_main_pipeline(
                Path(tmp), seed=2024, minutes=90, gap_range=(6, 10), delete_count=2
            )
            for name in ("telemetry.json", "analysis_report.json", "merge_plan.json",
                         "merge_result.json", "read_paths.json", "read_results.json",
                         "comparison_report.json", "diagnostics.json", "run_summary.json"):
                self.assertTrue((Path(tmp) / "data" / name).exists(), msg=name)
            self.assertTrue(result["summary"]["comparison_all_match"])
            self.assertTrue((Path(tmp) / "state" / "chain.db").exists())


class OldSnapshotSampleTests(unittest.TestCase):
    def test_old_live_snapshot_block_retained_and_read_identical(self):
        with tempfile.TemporaryDirectory() as tmp:
            scenario = build_old_snapshot_sample()
            analysis, db, engine, view = run_compaction(scenario, Path(tmp) / "old.db")

            focus_bid = scenario["focus"]["expected_block_id"]
            self.assertEqual(focus_bid, "blk-000004")
            rc = analysis["refcounts"][focus_bid]
            self.assertEqual(rc["classification"], "live_pinned")
            self.assertEqual(rc["live_versions"], [10])
            self.assertEqual(rc["deleted_versions"], [15])
            self.assertEqual(rc["refcount"], 1)

            comparison = run_workload(analysis, view)
            row = next(r for r in comparison["rows"] if r["request_id"] == "REQ-SAL-V10")
            self.assertTrue(row["matched"])
            self.assertEqual(row["baseline_value"], 3012)
            self.assertEqual(row["pruned_value"], 3012)
            self.assertEqual(row["pruned"]["block_id"], focus_bid)

            alignment = next(
                item for item in engine.verify_live_references()["refcount_alignment"]
                if item["block_id"] == focus_bid
            )
            self.assertTrue(alignment["matches"])
            self.assertEqual(alignment["refcount"], alignment["live_snapshot_count"] == 1)
            db.close()

    def test_erroneous_deletion_raises_block_missing_with_owner(self):
        with tempfile.TemporaryDirectory() as tmp:
            scenario = build_old_snapshot_sample()
            analysis, db, engine, view = run_compaction(scenario, Path(tmp) / "old2.db")
            # Simulate a buggy reclaimer dropping the pinned SAL block.
            db.set_block_status("blk-000004", "reclaimed")
            with self.assertRaises(BusinessError) as ctx:
                engine.verify_live_references()
            self.assertEqual(ctx.exception.code, E_BLOCK_MISSING)
            missing = ctx.exception.details["missing"][0]
            self.assertEqual(missing["block_id"], "blk-000004")
            self.assertEqual(missing["snapshot_version"], 10)
            db.close()

    def test_comparison_attributes_merge_deletion(self):
        with tempfile.TemporaryDirectory() as tmp:
            scenario = build_old_snapshot_sample()
            analysis, db, engine, view = run_compaction(scenario, Path(tmp) / "old3.db")
            fault_view = dict(view)
            fault_view["blocks"] = {
                bid: block for bid, block in view["blocks"].items() if bid != "blk-000004"
            }
            comparison = run_workload(analysis, fault_view)
            diff = next(d for d in comparison["diffs"] if d["request_id"] == "REQ-SAL-V10")
            self.assertEqual(diff["class_code"], "MERGE_DELETED_BLOCK")
            self.assertEqual(diff["block_id"], "blk-000004")
            self.assertEqual(diff["snapshot_version"], 10)
            db.close()

    def test_comparison_attributes_version_mapping_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            scenario = build_old_snapshot_sample()
            analysis, db, engine, view = run_compaction(scenario, Path(tmp) / "old4.db")
            # Redirect v10/SAL to the active block that actually belongs to v20.
            tampered_redirects = {(10, "SAL"): "blk-000017"}
            comparison = run_workload(
                analysis, view, tamper_redirects=tampered_redirects
            )
            diff = next(d for d in comparison["diffs"] if d["request_id"] == "REQ-SAL-V10")
            self.assertEqual(diff["class_code"], "VERSION_MAPPING_ERROR")
            self.assertEqual(diff["block_id"], "blk-000017")
            db.close()

    def test_comparison_attributes_path_pruning_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            scenario = generate_scenario(seed=303, minutes=160, gap_range=(7, 11), delete_count=2)
            analysis, db, engine, view = run_compaction(scenario, Path(tmp) / "p.db")
            tampered_nodes = [json.loads(json.dumps(n)) for n in view["nodes"]]
            head = next(n for n in tampered_nodes if n["node_id"] == "LATEST-HEAD")
            self.assertIn("DO", head["entries"])
            # Point the newest-layer DO entry at a real active older DO block.
            do_latest_bid = analysis["latest_bid"]["DO"]
            candidate = None
            for bid, block in view["blocks"].items():
                if (
                    block.get("kind") == "write"
                    and block["key"] == "DO"
                    and bid != do_latest_bid
                ):
                    candidate = block
                    break
            self.assertIsNotNone(candidate, "需要一个活跃的旧 DO 原块用于故障注入")
            head["entries"]["DO"] = {
                "block_id": candidate["block_id"], "seq": candidate["seq"],
                "value": candidate["value"], "sources": [candidate["block_id"]],
            }
            comparison = run_workload(analysis, view, tamper_nodes=tampered_nodes)
            diff = next(d for d in comparison["diffs"] if d["request_id"] == "REQ-DO-LATEST")
            self.assertEqual(diff["class_code"], "PATH_PRUNING_ERROR")
            db.close()

    def test_attribute_stale_layer_hop_is_path_error(self):
        request = {"request_id": "REQ-X-V1", "key": "X", "target": 1}
        baseline = {"resolved_block_id": "b1", "value": 10, "status": "resolved"}
        pruned = {
            "resolved_block_id": "b2", "value": 11, "status": "resolved",
            "redirect_used": False, "error_code": None,
            "hops": [{"node_id": "L1"}],
        }
        attr = attribute_difference(request, baseline, pruned, {}, {"L1"})
        self.assertEqual(attr["class_code"], "PATH_PRUNING_ERROR")


class ResumePersistenceTests(unittest.TestCase):
    def test_interrupted_resume_matches_oneshot_block_for_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            scenario = generate_scenario(seed=555, minutes=260, gap_range=(6, 10), delete_count=2)
            analysis = analyze_scenario(scenario)

            db_one = ChainDB(tmp / "one.db")
            engine_one = CompactionEngine(db_one, analysis)
            engine_one.prepare()
            engine_one.run()
            state_one = engine_one.canonical_state()
            hash_one = canonical_hash(state_one)
            db_one.close()

            db_two = ChainDB(tmp / "two.db")
            engine_two = CompactionEngine(db_two, analysis)
            self.assertEqual(engine_two.prepare(), "fresh")
            engine_two.run(max_merge_ops=3)
            self.assertEqual(engine_two.merge_counter, 3)
            self.assertIn("MERGE-0003", db_two.done_op_ids())
            db_two.close()

            db_three = ChainDB(tmp / "two.db")
            engine_three = CompactionEngine(db_three, analysis)
            self.assertEqual(engine_three.prepare(), "resumed")
            engine_three.run()
            state_two = engine_three.canonical_state()
            hash_two = canonical_hash(state_two)
            db_three.close()

            self.assertEqual(hash_one, hash_two)
            self.assertEqual(state_one, state_two)
            self.assertEqual(len(state_two["ops"]), len(analysis["create_versions"]))

    def test_version_increase_triggers_recompute(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            scenario = generate_scenario(seed=666, minutes=180, gap_range=(7, 11), delete_count=2)
            analysis = analyze_scenario(scenario)
            db = ChainDB(tmp / "watch.db")
            engine = CompactionEngine(db, analysis)
            engine.prepare()
            engine.run()
            old_max = analysis["max_version"]

            extended = extend_scenario(scenario, extra_writes=10)
            analysis_ext = analyze_scenario(extended)
            from seaweed_chain.pipeline import detect_input_change

            change = detect_input_change(db, analysis_ext)
            self.assertEqual(change["state"], "version_increased")
            self.assertGreater(analysis_ext["max_version"], old_max)

            db.replace_analysis(analysis_ext)
            db.reset_compaction()
            meta = db.meta_get()
            db.meta_upsert(analysis_ext, phase="ready",
                           recompute_count=int(meta["recompute_count"]) + 1)
            db.init_chain_nodes(analysis_ext)
            engine_ext = CompactionEngine(db, analysis_ext)
            engine_ext.run()
            self.assertTrue(engine_ext.completed)
            self.assertEqual(db.meta_get()["max_snapshot_version"], analysis_ext["max_version"])
            self.assertEqual(detect_input_change(db, analysis_ext)["state"], "unchanged")
            db.close()


class CliAllTests(unittest.TestCase):
    def test_cli_all_small_run(self):
        from seaweed_chain.cli import main

        with tempfile.TemporaryDirectory() as tmp:
            code = main([
                "all", "--root", tmp, "--seed", "31337",
                "--minutes", "80", "--gap-min", "6", "--gap-max", "10",
            ])
            self.assertEqual(code, 0)
            acceptance = json.loads((Path(tmp) / "data" / "overall_acceptance.json").read_text("utf-8"))
            self.assertTrue(acceptance["main_comparison_all_match"])
            self.assertTrue(acceptance["old_snapshot_requirement7_pass"])
            self.assertTrue(acceptance["resume_requirement6_pass"])
            self.assertTrue((Path(tmp) / "state" / "chain.db").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
