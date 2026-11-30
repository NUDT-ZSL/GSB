from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.request import Request, urlopen

from tracklab.analyzer import WorkspaceAnalyzer
from tracklab.config import AssociationConfig
from tracklab.dataset import DatasetLoader
from tracklab.evaluation import evaluate_analysis, evaluate_manual_rebind
from tracklab.server import WorkbenchHTTPServer
from tracklab.synthetic import (
    generate_dataset,
    mutate_boundary_time,
    mutate_library,
)


class TrackLabTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="tracklab_test_")
        self.root = Path(self.temp.name)
        self.data = self.root / "data"
        self.state = self.root / "state.json"
        generate_dataset(self.data, seed=20260701)
        self.analyzer = WorkspaceAnalyzer(self.data, self.state)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_deterministic_generation(self) -> None:
        other = self.root / "data_again"
        generate_dataset(other, seed=20260701)
        relative_files = [
            "manifest.json",
            "library.json",
            "boundaries.json",
            "shots/shot_01.json",
            "shots/shot_02.json",
            "shots/shot_03.json",
        ]
        for relative in relative_files:
            self.assertEqual(
                (self.data / relative).read_bytes(),
                (other / relative).read_bytes(),
                relative,
            )

    def test_accuracy_and_review_guards(self) -> None:
        analysis = self.analyzer.analyze(incremental=False, clear_cache=True)
        dataset = DatasetLoader(self.data).load()
        evaluation = evaluate_analysis(dataset, analysis)
        self.assertTrue(evaluation["passed"], json.dumps(evaluation, ensure_ascii=False))
        self.assertGreaterEqual(
            evaluation["intra_shot"]["candidate_association_accuracy"], 0.98
        )
        self.assertEqual(evaluation["intra_shot"]["impure_track_count"], 0)
        self.assertGreaterEqual(evaluation["cross_shot"]["precision"], 0.98)
        self.assertGreaterEqual(evaluation["cross_shot"]["recall"], 0.98)
        guards = evaluation["review_guards"]
        self.assertGreater(guards["low_confidence_link_count"], 0)
        self.assertTrue(guards["low_confidence_links_all_flagged"])
        self.assertTrue(guards["boundary_links_have_two_alternatives"])
        self.assertTrue(guards["reconnected_tracks_marked_review"])

    def test_candidate_list_has_initial_similarity(self) -> None:
        analysis = self.analyzer.analyze(incremental=False, clear_cache=True)
        self.assertGreater(analysis["candidate_count"], 0)
        for candidate in analysis["candidates"]:
            self.assertIn("initial_subject", candidate)
            self.assertGreaterEqual(candidate["initial_similarity"], -1.0)
            self.assertLessEqual(candidate["initial_similarity"], 1.0)
            self.assertEqual(len(candidate["initial_candidates"]), 3)

    def test_invalid_shots_do_not_interrupt_processing(self) -> None:
        invalid_root = self.root / "invalid"
        generate_dataset(invalid_root, seed=20260701, with_invalid_shots=True)
        analyzer = WorkspaceAnalyzer(invalid_root, self.root / "invalid_state.json")
        analysis = analyzer.analyze(incremental=False, clear_cache=True)
        errors = {(error["shot_id"], error["code"]) for error in analysis["errors"]}
        self.assertEqual(
            errors,
            {
                ("S04", "E_DET_MISSING_FIELD"),
                ("S05", "E_FEATURE_DIM_MISMATCH"),
                ("S06", "E_BOUNDARY_FRAME_CONFLICT"),
            },
        )
        self.assertEqual(analysis["stats"]["shot_count"], 3)
        self.assertEqual(analysis["stats"]["skipped_shot_count"], 3)
        self.assertGreater(analysis["stats"]["track_count"], 0)

    def test_boundary_change_is_scoped_incremental(self) -> None:
        first = self.analyzer.analyze(incremental=False, clear_cache=True)
        first_tracks = {
            shot_id: tracks
            for shot_id in ("S01", "S02", "S03")
            for tracks in [
                [track for track in first["tracks"] if track["shot_id"] == shot_id]
            ]
        }
        mutate_boundary_time(self.data, shot_id="S02", shift_seconds=0.5)
        second = self.analyzer.analyze(incremental=True)
        summary = second["run_summary"]
        self.assertEqual(summary["affected_shots"], ["S02"])
        self.assertEqual(summary["preserved_shots"], ["S01", "S03"])
        self.assertEqual(
            {
                (pair["source_shot_id"], pair["target_shot_id"])
                for pair in summary["recomputed_cross_pairs"]
            },
            {("S01", "S02"), ("S02", "S03")},
        )
        self.assertEqual(summary["preserved_cross_links"], 3)
        for shot_id in ("S01", "S03"):
            current_tracks = [
                track for track in second["tracks"] if track["shot_id"] == shot_id
            ]
            self.assertEqual(current_tracks, first_tracks[shot_id])

    def test_library_change_only_recomputes_affected_shot(self) -> None:
        self.analyzer.analyze(incremental=False, clear_cache=True)
        mutate_library(self.data, subject_id="SUBJ_E", drift=0.15)
        analysis = self.analyzer.analyze(incremental=True)
        summary = analysis["run_summary"]
        self.assertEqual(summary["changed_library_subjects"], ["SUBJ_E"])
        self.assertEqual(summary["affected_shots"], ["S03"])
        self.assertEqual(summary["preserved_shots"], ["S01", "S02"])
        self.assertEqual(summary["preserved_cross_links"], 3)
        self.assertEqual(
            {
                (pair["source_shot_id"], pair["target_shot_id"])
                for pair in summary["recomputed_cross_pairs"]
            },
            {("S01", "S03"), ("S02", "S03")},
        )

    def test_manual_rebind_is_kept_across_incremental_and_full_runs(self) -> None:
        analysis = self.analyzer.analyze(incremental=False, clear_cache=True)
        low_link = next(
            link
            for link in analysis["effective_cross_links"]
            if link["confidence"] < analysis["config"]["cross_review_threshold"]
        )
        alternative = next(
            item
            for item in low_link["candidate_associations"]
            if item["target_track_id"] != low_link["target_track_id"]
        )
        decision = self.analyzer.record_decision(
            "rebind",
            low_link["source_track_id"],
            low_link["target_track_id"],
            alternative["target_track_id"],
            note="测试改绑保留",
        )
        incremental = self.analyzer.analyze(incremental=True)
        self.assertEqual(incremental["decisions_applied"], 1)
        source_links = [
            link
            for link in incremental["cross_links"]
            if link["source_track_id"] == low_link["source_track_id"]
            and link["target_shot_id"] == low_link["target_shot_id"]
        ]
        chosen = next(
            link
            for link in source_links
            if link["target_track_id"] == alternative["target_track_id"]
        )
        superseded = next(
            link
            for link in source_links
            if link["target_track_id"] == low_link["target_track_id"]
        )
        self.assertEqual(chosen["status"], "confirmed")
        self.assertTrue(chosen["manual"])
        self.assertEqual(chosen["manual_decision_id"], decision["decision_id"])
        self.assertEqual(superseded["status"], "superseded")
        self.assertFalse(superseded["effective"])

        mutate_boundary_time(self.data, shot_id="S02", shift_seconds=0.35)
        after_change = self.analyzer.analyze(incremental=True)
        confirmed = [
            link
            for link in after_change["cross_links"]
            if link["source_track_id"] == low_link["source_track_id"]
            and link["target_track_id"] == alternative["target_track_id"]
            and link["status"] == "confirmed"
        ]
        self.assertEqual(len(confirmed), 1)

        after_reset = self.analyzer.analyze(incremental=False, clear_cache=True)
        preserved = [
            link
            for link in after_reset["cross_links"]
            if link.get("manual_decision_id") == decision["decision_id"]
        ]
        self.assertEqual(len(preserved), 1)
        self.assertEqual(len(after_reset["decisions"]), 1)

    def test_confirm_and_reject_actions_are_effective(self) -> None:
        analysis = self.analyzer.analyze(incremental=False, clear_cache=True)
        first, second = analysis["effective_cross_links"][:2]
        self.analyzer.record_decision(
            "reject",
            first["source_track_id"],
            first["target_track_id"],
            note="测试拒绝",
        )
        self.analyzer.record_decision(
            "confirm",
            second["source_track_id"],
            second["target_track_id"],
            note="测试确认",
        )
        updated = self.analyzer.analyze(incremental=True)
        rejected = next(
            link for link in updated["cross_links"] if link["link_id"] == first["link_id"]
        )
        confirmed = next(
            link for link in updated["cross_links"] if link["link_id"] == second["link_id"]
        )
        self.assertEqual(rejected["status"], "rejected")
        self.assertFalse(rejected["effective"])
        self.assertEqual(confirmed["status"], "confirmed")
        self.assertTrue(confirmed["effective"])
        self.assertEqual(len(updated["decisions"]), 2)

    def test_acceptance_manual_rebind_artifact(self) -> None:
        result = evaluate_manual_rebind(self.data)
        self.assertTrue(result["passed"], json.dumps(result, ensure_ascii=False))
        self.assertTrue(result["retained_after_incremental"])
        self.assertTrue(result["retained_after_boundary_change"])
        self.assertTrue(result["retained_after_full_cache_reset"])

    def test_http_review_endpoint_persists_decision(self) -> None:
        analysis = self.analyzer.analyze(incremental=False, clear_cache=True)
        low_link = next(
            link
            for link in analysis["effective_cross_links"]
            if link["confidence"] < analysis["config"]["cross_review_threshold"]
        )
        server = WorkbenchHTTPServer(
            ("127.0.0.1", 0),
            self.analyzer,
            analysis,
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            host, port = server.server_address[:2]
            request = Request(
                f"http://{host}:{port}/api/review",
                data=json.dumps(
                    {
                        "action": "confirm",
                        "source_track_id": low_link["source_track_id"],
                        "target_track_id": low_link["target_track_id"],
                        "note": "HTTP 复核测试",
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(request, timeout=5) as response:
                payload = json.loads(response.read().decode("utf-8"))
            self.assertTrue(payload["ok"])
            with urlopen(
                f"http://{host}:{port}/api/bootstrap",
                timeout=5,
            ) as response:
                bootstrap = json.loads(response.read().decode("utf-8"))
            decisions = bootstrap["analysis"]["decisions"]
            self.assertEqual(decisions[-1]["note"], "HTTP 复核测试")
            confirmed = [
                link
                for link in bootstrap["analysis"]["cross_links"]
                if link["link_id"] == low_link["link_id"]
            ][0]
            self.assertEqual(confirmed["status"], "confirmed")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_config_update_triggers_all_shot_recompute(self) -> None:
        self.analyzer.analyze(incremental=False, clear_cache=True)
        changed = WorkspaceAnalyzer(
            self.data,
            self.state,
            AssociationConfig(appearance_weight=0.62, motion_weight=0.38),
        )
        analysis = changed.analyze(incremental=True)
        self.assertTrue(analysis["run_summary"]["config_changed"])
        self.assertEqual(
            analysis["run_summary"]["affected_shots"],
            ["S01", "S02", "S03"],
        )


if __name__ == "__main__":
    unittest.main()

