from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from layer_guard.consistency import compare_reports
from layer_guard.errors import GuardRequestError
from layer_guard.model import CacheEntry, CacheState, History, HistoryVersion, LayerSpec, Manifest
from layer_guard.rollback import evaluate_rollback
from layer_guard.sample import generate_sample
from layer_guard.schema import load_manifest
from layer_guard.topology import build_topology
from layer_guard.utils import sha256_bytes
from layer_guard.verifier import verify_manifest
from layer_guard.runner import evaluate_case_directory


FP_A = sha256_bytes(b"layer-a-content")
FP_B = sha256_bytes(b"layer-b-content")
FP_BAD = sha256_bytes(b"corrupt-same-length")


def make_manifest(layers: list[LayerSpec], path: Path | None = None) -> Manifest:
    return Manifest(
        path=path or Path("manifest.json"),
        artifact="unit-test",
        target_version="v-test",
        version_sequence=1,
        fingerprint_algorithm="sha256",
        layers=tuple(layers),
        raw={},
    )


def make_cache(entries: list[CacheEntry], path: Path | None = None) -> CacheState:
    return CacheState(
        path=path or Path("cache_state.json"),
        terminal_id="T-UNIT",
        terminal_name="unit terminal",
        entries=entries,
        raw={},
    )


class TopologyTests(unittest.TestCase):
    def test_cycle_and_dangling_are_reported(self) -> None:
        layers = [
            LayerSpec("A", 10, FP_A, ("B",), 0),
            LayerSpec("B", 10, FP_B, ("A", "MISSING"), 1),
        ]
        topology = build_topology(layers)
        self.assertFalse(topology.valid)
        self.assertIn({"layer_id": "B", "missing_dependency": "MISSING"}, topology.dangling)
        self.assertTrue({"A", "B"}.issubset(set(topology.cycle_layers)))

    def test_topological_order_places_dependencies_first(self) -> None:
        layers = [
            LayerSpec("L2", 10, FP_B, ("L1",), 1),
            LayerSpec("L1", 10, FP_A, (), 0),
        ]
        topology = build_topology(layers)
        self.assertTrue(topology.valid)
        self.assertEqual(topology.order, ["L1", "L2"])
        self.assertEqual(topology.position["L2"], 2)


class SchemaValidationTests(unittest.TestCase):
    def test_missing_fingerprint_bad_length_and_bad_format_reject_request(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "manifest.json"
            path.write_text(
                json.dumps(
                    {
                        "target_version": "v1",
                        "layers": [
                            {"id": "OK", "length": 10, "fingerprint": FP_A, "depends_on": []},
                            {"id": "NO_FP", "length": 10, "depends_on": ["OK"]},
                            {"id": "BAD_LEN", "length": -1, "fingerprint": FP_A, "depends_on": []},
                            {"id": "BAD_FP", "length": 10, "fingerprint": "nope", "depends_on": []},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(GuardRequestError) as context:
                load_manifest(path)
            error = context.exception
            self.assertEqual(error.business_code, "E_INVALID_INPUT")
            fields = {(item["layer_id"], item["field"], item["code"]) for item in error.errors}
            self.assertIn(("NO_FP", "fingerprint", "E_MISSING_FINGERPRINT"), fields)
            self.assertIn(("BAD_LEN", "length", "E_INVALID_LENGTH"), fields)
            self.assertIn(("BAD_FP", "fingerprint", "E_INVALID_FINGERPRINT_FORMAT"), fields)


class VerificationTests(unittest.TestCase):
    def test_silent_corruption_blocks_dependents_and_locates_first_failure(self) -> None:
        layers = [
            LayerSpec("L1", 16, FP_A, (), 0),
            LayerSpec("L2", 16, FP_B, ("L1",), 1),
        ]
        manifest = make_manifest(layers)
        topology = build_topology(layers)
        cache = make_cache(
            [CacheEntry("L1", 16, FP_BAD), CacheEntry("L2", 16, FP_B)]
        )
        result = verify_manifest(manifest, cache, topology)
        self.assertEqual(result["first_failure"]["layer_id"], "L1")
        self.assertEqual(result["first_failure"]["position"], 1)
        self.assertEqual(result["diagnostics"][0]["failure_type"], "SILENT_CORRUPTION")
        statuses = {item["layer_id"]: item["status"] for item in result["sequence"]}
        self.assertEqual(statuses["L1"], "FAILED")
        self.assertEqual(statuses["L2"], "UNCHECKED")
        self.assertEqual(result["closure_reconciliation"]["closure_accounting_consistent"], True)

    def test_missing_layer_is_cache_gap_with_closure(self) -> None:
        layers = [
            LayerSpec("L1", 16, FP_A, (), 0),
            LayerSpec("L2", 16, FP_B, ("L1",), 1),
        ]
        manifest = make_manifest(layers)
        topology = build_topology(layers)
        cache = make_cache([CacheEntry("L2", 16, FP_B)])
        result = verify_manifest(manifest, cache, topology)
        self.assertEqual(result["diagnostics"][0]["failure_type"], "CACHE_GAP")
        self.assertEqual(result["diagnostics"][0]["affected_closure"], ["L1", "L2"])
        self.assertEqual(result["diagnostics"][0]["affected_dependent_layers"], ["L2"])
        statuses = {item["layer_id"]: item["status"] for item in result["sequence"]}
        self.assertEqual(statuses["L2"], "UNCHECKED")
        self.assertEqual(result["metrics"]["missing_layer_bytes"], 16)


class RollbackTests(unittest.TestCase):
    def _verification_for_gap(self) -> tuple[Manifest, object, dict]:
        layers = [LayerSpec("L1", 16, FP_A, (), 0)]
        manifest = make_manifest(layers)
        topology = build_topology(layers)
        cache = make_cache([])
        verification = verify_manifest(manifest, cache, topology)
        return manifest, cache, verification

    def test_incomplete_history_reason(self) -> None:
        manifest, cache, verification = self._verification_for_gap()
        history = History(
            path=Path("history.json"),
            versions=(
                HistoryVersion(
                    version="v-old-broken",
                    sequence=1,
                    released_at=None,
                    complete=False,
                    layers=(LayerSpec("L1", 16, FP_A),),
                    missing_layer_ids=("L1",),
                ),
            ),
        )
        result = evaluate_rollback(manifest, cache, verification, history)
        self.assertEqual(result["status"], "NO_CANDIDATE")
        self.assertEqual(result["reason_code"], "RB_HISTORY_INCOMPLETE")

    def test_complete_but_unsatisfied_dependency_reason(self) -> None:
        manifest, cache, verification = self._verification_for_gap()
        history = History(
            path=Path("history.json"),
            versions=(
                HistoryVersion(
                    version="v-old",
                    sequence=1,
                    released_at=None,
                    complete=True,
                    layers=(LayerSpec("L1", 16, FP_A),),
                ),
            ),
        )
        result = evaluate_rollback(manifest, cache, verification, history)
        self.assertEqual(result["status"], "NO_CANDIDATE")
        self.assertEqual(result["reason_code"], "RB_DEPENDENCY_UNSATISFIABLE")

    def test_verified_candidate_and_reference_reuse(self) -> None:
        manifest, _, verification = self._verification_for_gap()
        cache = make_cache([CacheEntry("L1", 16, FP_A)])
        history = History(
            path=Path("history.json"),
            versions=(
                HistoryVersion(
                    version="v-good",
                    sequence=1,
                    released_at=None,
                    complete=True,
                    layers=(LayerSpec("L1", 16, FP_A),),
                ),
            ),
        )
        result = evaluate_rollback(manifest, cache, verification, history)
        self.assertEqual(result["status"], "FOUND")
        self.assertEqual(result["candidate"]["version"], "v-good")
        self.assertEqual(result["reuse"]["candidate_reused_count"], 0)


class SampleDeterminismTests(unittest.TestCase):
    def test_fixed_seed_case_reports_match_business_results(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "sample"
            generate_sample(output, seed=20261206, layer_count=12)
            first = evaluate_case_directory(output)
            second = evaluate_case_directory(output)
            comparison = compare_reports(first, second)
            self.assertTrue(comparison["consistent"])
            self.assertEqual(comparison["required_difference_count"], 0)
            self.assertEqual(first["terminal_count"], 5)
            verdicts = {
                item["terminal_id"]: item["admission_verdict"]
                for item in first["terminal_summary"]
            }
            self.assertEqual(verdicts["T00_READY"], "可装载")
            self.assertEqual(verdicts["T01_SILENT_CORRUPT"], "需回退")
            self.assertEqual(verdicts["T03_ONE_GAP"], "需补取")


if __name__ == "__main__":
    unittest.main()
