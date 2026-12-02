from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from archery_replay.engine import fold_overflow, run_simulation
from archery_replay.generator import generate_scenario_files
from archery_replay.loader import load_scenario
from archery_replay.model import ActionDeclaration, Member, Scenario
from archery_replay.recompute import compare_local_with_full, local_recompute
from archery_replay.storage import SnapshotStore


class ReplayKernelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="archery-replay-test-"))

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _generate(self, seed: int = 42) -> Path:
        data_dir = self.temp_dir / "data"
        generate_scenario_files(seed, data_dir)
        return data_dir

    def test_generated_scenario_covers_required_cases(self) -> None:
        data_dir = self._generate()
        scenario = load_scenario(data_dir)
        self.assertEqual(0, len(scenario.issues))
        result = run_simulation(scenario)

        self.assertEqual(10, result["summary"]["fire_count"])
        self.assertEqual(1, result["summary"]["cancel_count"])
        self.assertGreaterEqual(result["summary"]["tie_count"], 1)
        self.assertEqual(2, result["summary"]["overflow_record_count"])
        for overflow in result["overflow_records"]:
            self.assertGreaterEqual(overflow["extra_shot_rights"], 2)
            self.assertGreaterEqual(overflow["fold_count"], 2)
            self.assertEqual(
                overflow["before_action_value"],
                overflow["after_action_value"]
                + overflow["extra_shot_rights"] * overflow["overflow_threshold"],
            )

        rush_tie = next(
            item for item in result["tie_decisions"] if item["time"] == 6
        )
        self.assertEqual("A02", rush_tie["winner"]["member_id"])
        self.assertEqual("抢射声明优先", rush_tie["basis"])

        a01_fire = next(
            item
            for item in result["firing_events"]
            if item["action_id"] == "ACT-A01-TIE"
        )
        self.assertEqual(6, a01_fire["locked_at"])
        self.assertEqual(7, a01_fire["time"])

        canceled = next(
            item
            for item in result["cancellations"]
            if item["action_id"] == "ACT-A02-CRITICAL"
        )
        self.assertEqual(8, canceled["time"])
        self.assertEqual(1, canceled["remaining_action_value"])

        retained = next(
            item
            for item in result["interrupt_decisions"]
            if item["action_id"] == "ACT-B02-LOCKED"
        )
        self.assertEqual("保留", retained["outcome"])
        b02_fire = next(
            item
            for item in result["firing_events"]
            if item["action_id"] == "ACT-B02-LOCKED"
        )
        self.assertEqual(18, b02_fire["time"])
        self.assertEqual(10, b02_fire["locked_at"])

        states = {item["state"] for item in result["diagnostics"]}
        self.assertEqual({"准备", "拉弓", "瞄准", "出手", "取消"}, states)
        for member_id, stats in result["member_stats"].items():
            self.assertIn("fire_count", stats)
            self.assertIn("cancel_count", stats)
            self.assertIn("average_interrupted_action_value", stats)

    def test_action_file_order_does_not_change_firing_order(self) -> None:
        data_dir = self._generate()
        baseline = run_simulation(load_scenario(data_dir))
        actions_path = data_dir / "actions.json"
        actions = json.loads(actions_path.read_text(encoding="utf-8"))
        actions.reverse()
        actions_path.write_text(
            json.dumps(actions, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        reordered = run_simulation(load_scenario(data_dir))

        def signature(result: dict) -> list[tuple]:
            return [
                (
                    item["time"],
                    item["member_id"],
                    item["action_id"],
                    item["shot_ordinal"],
                    item["shot_kind"],
                )
                for item in result["firing_events"]
            ]

        self.assertEqual(signature(baseline), signature(reordered))

    def test_eparam_reports_row_and_continues_loading(self) -> None:
        data_dir = self.temp_dir / "invalid-data"
        data_dir.mkdir(parents=True)
        members = [
            {
                "member_id": "OK",
                "prep_duration": 2,
                "aim_duration": 1,
                "recovery_amount": 0,
                "initial_action_value": 0,
            },
            {
                "member_id": "MISSING",
                "prep_duration": 2,
                "aim_duration": 1,
                "recovery_amount": 0,
            },
            {
                "member_id": "NONINT",
                "prep_duration": "3",
                "aim_duration": 1,
                "recovery_amount": 0,
                "initial_action_value": 0,
            },
        ]
        actions = [
            {
                "action_id": "A-OK",
                "member_id": "OK",
                "declared_at": 0,
                "required_action_value": 1,
                "prerequisite": None,
                "interruptible": True,
            },
            {
                "action_id": "A-BAD",
                "member_id": "OK",
                "declared_at": 0,
                "required_action_value": "1",
                "prerequisite": None,
                "interruptible": True,
            },
        ]
        (data_dir / "config.json").write_text(
            json.dumps({"seed": 7, "default_overflow_threshold": 12}),
            encoding="utf-8",
        )
        (data_dir / "members_v1.json").write_text(
            json.dumps(members), encoding="utf-8"
        )
        (data_dir / "actions.json").write_text(
            json.dumps(actions), encoding="utf-8"
        )
        (data_dir / "events.json").write_text("[]", encoding="utf-8")

        scenario = load_scenario(data_dir)
        self.assertEqual(["OK"], list(scenario.members))
        self.assertEqual(["A-OK"], [item.action_id for item in scenario.actions])
        self.assertGreaterEqual(len(scenario.issues), 3)
        self.assertTrue(all(issue.code == "E_PARAM" for issue in scenario.issues))
        result = run_simulation(scenario)
        self.assertGreaterEqual(result["summary"]["fire_count"], 1)

    def test_overflow_integer_formula(self) -> None:
        self.assertEqual((10, 0, 0), (
            fold_overflow(10, 10).after,
            fold_overflow(10, 10).extra_rights,
            len(fold_overflow(10, 10).steps),
        ))
        folded = fold_overflow(29, 12)
        self.assertEqual(5, folded.after)
        self.assertEqual(2, folded.extra_rights)
        self.assertEqual(2, len(folded.steps))
        folded = fold_overflow(31, 10)
        self.assertEqual(1, folded.after)
        self.assertEqual(3, folded.extra_rights)

    def test_same_declaration_tie_uses_member_priority(self) -> None:
        members = {
            "LOW": Member("LOW", 1, 1, 0, 0, priority=2, overflow_threshold=12),
            "HIGH": Member("HIGH", 1, 1, 0, 0, priority=1, overflow_threshold=12),
        }
        actions = [
            ActionDeclaration("A-LOW", "LOW", 0, 0, None, True, None),
            ActionDeclaration("A-HIGH", "HIGH", 0, 0, None, True, None),
        ]
        result = run_simulation(
            Scenario(
                seed=1,
                default_overflow_threshold=12,
                members=members,
                actions=sorted(actions, key=lambda item: item.action_id),
                events=[],
                version=1,
            )
        )
        self.assertEqual(1, len(result["tie_decisions"]))
        tie = result["tie_decisions"][0]
        self.assertEqual("HIGH", tie["winner"]["member_id"])
        self.assertEqual("队员优先级较小者优先", tie["basis"])
        self.assertEqual(["LOW"], [item["member_id"] for item in tie["losers"]])
        self.assertEqual(2, result["firing_events"][0]["time"])
        self.assertEqual(3, result["firing_events"][1]["time"])

    def test_local_recompute_matches_full_recompute(self) -> None:
        data_dir = self._generate()
        baseline = run_simulation(
            load_scenario(data_dir, "members_v1.json", version=1)
        )
        revised = run_simulation(
            load_scenario(data_dir, "members_v2.json", version=2)
        )
        local = local_recompute(baseline, revised)
        comparison = compare_local_with_full(local, revised)
        self.assertEqual(["A01", "B01"], local["local_recompute"]["affected_member_ids"])
        self.assertEqual(2, local["local_recompute"]["cutoff_time"])
        self.assertEqual(
            6,
            local["local_recompute"]["independent_suffix_run"]["action_count"],
        )
        self.assertEqual("MATCH", comparison["status"])
        self.assertEqual([], comparison["inconsistent_unit_ids"])
        self.assertIsNone(comparison["first_inconsistent_time"])

    def test_sqlite_snapshot_replacement_and_version_diff(self) -> None:
        data_dir = self._generate()
        baseline = run_simulation(
            load_scenario(data_dir, "members_v1.json", version=1)
        )
        revised = run_simulation(
            load_scenario(data_dir, "members_v2.json", version=2)
        )
        db_path = self.temp_dir / "snapshots.sqlite3"
        with SnapshotStore(db_path) as store:
            first = store.save(baseline)
            second = store.save(revised)
            self.assertIn("新增版本", first["change_kind"])
            self.assertIn("新增版本", second["change_kind"])
            replay = store.save(baseline)
            self.assertIn("同版本重放", replay["change_kind"])
            self.assertTrue(replay["replaced"])

            snap = store.load_version(1)
            self.assertIsNotNone(snap)
            self.assertEqual(10, snap["summary"]["fire_count"])
            self.assertEqual(
                10,
                store.connection.execute(
                    "SELECT COUNT(*) FROM firing_snapshots WHERE version = 1"
                ).fetchone()[0],
            )

            diff = store.diff_versions(1, 2)
            self.assertGreater(diff["changed_round_count"], 0)
            self.assertIn("2", [str(item["round"]) for item in diff["changed_rounds"]])
            self.assertEqual(2, len(store.version_meta()))


if __name__ == "__main__":
    unittest.main()
