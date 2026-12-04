import json
import shutil
import tempfile
import unittest
from pathlib import Path

from normalizer.aggregate import build_aggregate_view
from normalizer.config import load_rules
from normalizer.generator import SEED, generate_workloads, write_manifests
from normalizer.io_utils import read_yaml_documents
from normalizer.parser import (
    E_INVALID,
    E_MISSING,
    E_UNIT,
    parse_all,
)
from normalizer.reports import (
    build_compatibility,
    build_diff,
    build_normalized,
    build_overage_markers,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.rules = load_rules(PROJECT_ROOT / "config" / "rules.yaml")
        self.workloads = generate_workloads(SEED)
        self.normalized, self.errors = parse_all(self.workloads, self.rules)

    def test_generation_is_deterministic_and_covers_versions(self):
        again = generate_workloads(SEED)
        self.assertEqual(
            json.dumps(self.workloads, sort_keys=True, ensure_ascii=False),
            json.dumps(again, sort_keys=True, ensure_ascii=False),
        )
        api_versions = {item["apiVersion"] for item in self.workloads}
        self.assertGreaterEqual(len(api_versions), 3)
        self.assertIn("apps/v1beta1", api_versions)

    def test_manifest_file_byte_identical(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = Path(tmp) / "a.yaml"
            second = Path(tmp) / "b.yaml"
            write_manifests(first)
            write_manifests(second)
            self.assertEqual(first.read_bytes(), second.read_bytes())
            self.assertEqual(len(read_yaml_documents(first)), len(self.workloads))

    def test_business_error_codes(self):
        by_id = {error.workload_id: error.code for error in self.errors}
        self.assertEqual(by_id["wl-e-unit"], E_UNIT)
        self.assertEqual(by_id["wl-e-invalid"], E_INVALID)
        self.assertEqual(by_id["wl-e-missing"], E_MISSING)
        for error in self.errors:
            self.assertTrue(error.field_path)

    def test_normalized_internal_model(self):
        by_id = {item.workload_id: item for item in self.normalized}
        baseline = by_id["wl-baseline-pod"].containers[0]
        self.assertEqual(baseline.fields["cpu"].requested, 2000)
        self.assertEqual(baseline.fields["memory"].requested, 2048)
        self.assertEqual(baseline.fields["ephemeral_storage"].requested, 10240)

        mixed = by_id["wl-mixed-units-deploy"].containers[0]
        self.assertEqual(mixed.fields["cpu"].requested, 1500)
        self.assertEqual(mixed.fields["memory"].requested, 512)

    def test_default_fill_traceable(self):
        by_id = {item.workload_id: item for item in self.normalized}
        minimal = by_id["wl-default-fields"].containers[0]
        cpu = minimal.fields["cpu"]
        self.assertTrue(cpu.defaulted)
        self.assertEqual(cpu.requested, 500)
        self.assertEqual(cpu.source, "rules.yaml#/defaults/cpu")

        legacy = by_id["wl-legacy-no-storage"].containers[0]
        storage = legacy.fields["ephemeral_storage"]
        self.assertTrue(storage.defaulted)
        self.assertFalse(storage.supported_by_version)
        self.assertEqual(storage.requested, self.rules.defaults["ephemeral_storage"])

    def test_overage_levels_and_clamping(self):
        markers = build_overage_markers(self.normalized)
        by_id = {(m["workload_id"], m["resource"]): m for m in markers}
        self.assertEqual(by_id[("wl-cpu-l1", "cpu")]["overage_level"], 1)
        self.assertEqual(by_id[("wl-mem-l2", "memory")]["overage_level"], 2)
        self.assertEqual(by_id[("wl-storage-l3", "ephemeral_storage")]["overage_level"], 3)

        by_id_workload = {item.workload_id: item for item in self.normalized}
        boundary = by_id_workload["wl-boundary-ok"].containers[0]
        self.assertEqual(boundary.overage_count, 0)

        cpu_l1 = by_id_workload["wl-cpu-l1"].containers[0].fields["cpu"]
        self.assertEqual(cpu_l1.requested, 6000)
        self.assertEqual(cpu_l1.effective, self.rules.limits["cpu"])

    def test_diff_stable_order_and_change_types(self):
        first = build_diff(self.normalized)
        second = build_diff(self.normalized)
        self.assertEqual(
            json.dumps(first, sort_keys=True, ensure_ascii=False),
            json.dumps(second, sort_keys=True, ensure_ascii=False),
        )
        change_types = {entry["change_type"] for entry in first}
        self.assertIn("unit_conversion", change_types)
        self.assertIn("default_fill", change_types)
        self.assertIn("overage_clamped", change_types)

    def test_compatibility_reports(self):
        report = build_compatibility(self.normalized, self.errors)
        groups = {group["equivalence_group"]: group for group in report["groups"]}

        equiv_a = groups["equiv-a"]
        self.assertEqual(equiv_a["status"], "consistent")
        for member in equiv_a["members"]:
            self.assertTrue(member["consistent_with_baseline"])

        equiv_b = groups["equiv-b"]
        self.assertEqual(equiv_b["status"], "semantic_difference")
        legacy_member = next(
            member for member in equiv_b["members"]
            if member["apiVersion"] == "apps/v1beta1"
        )
        self.assertFalse(legacy_member["consistent_with_baseline"])
        diff_fields = {item["resource"] for item in legacy_member["field_differences"]}
        self.assertIn("ephemeral_storage", diff_fields)

    def test_normalized_view_keeps_identity_fields(self):
        view = build_normalized(self.normalized)
        for item in view:
            self.assertTrue(item["workload_id"])
            self.assertTrue(item["apiVersion"])
            self.assertTrue(item["containers"][0]["container_name"])

    def test_incremental_aggregation_only_recomputes_changed(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            first, first_ledger = build_aggregate_view(self.normalized, state)
            self.assertEqual(first_ledger["summary"]["reused_count"], 0)
            self.assertEqual(
                first_ledger["summary"]["recomputed_count"], len(self.normalized)
            )
            self.assertEqual(
                first["summary"]["total_overage_items"],
                sum(item.overage_count for item in
                    [c for wl in self.normalized for c in wl.containers]),
            )

            second, second_ledger = build_aggregate_view(self.normalized, state)
            self.assertEqual(
                second_ledger["summary"]["reused_count"], len(self.normalized)
            )
            self.assertEqual(second_ledger["summary"]["recomputed_count"], 0)
            self.assertEqual(
                json.dumps(first, sort_keys=True),
                json.dumps(second, sort_keys=True),
            )

            changed = [dict(item) for item in self.workloads]
            for item in changed:
                if item["metadata"]["name"] == "wl-baseline-pod":
                    item["spec"]["containers"][0]["resources"]["requests"]["cpu"] = "3"
            normalized_changed, _ = parse_all(changed, self.rules)
            third, third_ledger = build_aggregate_view(normalized_changed, state)
            self.assertEqual(third_ledger["summary"]["recomputed_count"], 1)
            self.assertEqual(third_ledger["recomputed_workloads"],
                             ["wl-baseline-pod"])
            self.assertEqual(third_ledger["summary"]["reused_count"],
                             len(self.normalized) - 1)

            state_bytes = Path(state).read_bytes()
            build_aggregate_view(normalized_changed, state)
            self.assertEqual(Path(state).read_bytes(), state_bytes)


if __name__ == "__main__":
    unittest.main()
