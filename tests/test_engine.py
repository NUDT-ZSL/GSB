"""End-to-end and independent-oracle tests for the local compiler."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from policy_flow_engine.pipeline import run_pipeline

ROOT = Path(__file__).resolve().parents[1]
INPUTS = ROOT / "inputs"


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def ip_range(text: str) -> tuple[int, int]:
    if "-" in text:
        left, right = text.split("-", 1)
        return int(ipaddress.IPv4Address(left)), int(ipaddress.IPv4Address(right)) + 1
    if "/" in text:
        network = ipaddress.ip_network(text, strict=False)
        return int(network.network_address), int(network.broadcast_address) + 1
    value = int(ipaddress.IPv4Address(text))
    return value, value + 1


def port_range(text: str) -> tuple[int, int]:
    if text == "any":
        return 0, 65536
    if "-" in text:
        left, right = text.split("-", 1)
        return int(left), int(right) + 1
    return int(text), int(text) + 1


def independent_flow_match(flow: dict, probe: dict) -> bool:
    match = flow["match"]
    own_protocol = match["protocol"]
    probe_protocol = probe["protocol"]
    if own_protocol != "any" and probe_protocol != "any" and own_protocol != probe_protocol:
        return False
    src_lo, src_hi = ip_range(match["src_ip"])
    dst_lo, dst_hi = ip_range(match["dst_ip"])
    sport_lo, sport_hi = port_range(match["src_port"])
    dport_lo, dport_hi = port_range(match["dst_port"])
    src = int(ipaddress.IPv4Address(probe["src_ip"]))
    dst = int(ipaddress.IPv4Address(probe["dst_ip"]))
    return (
        src_lo <= src < src_hi
        and dst_lo <= dst < dst_hi
        and sport_lo <= probe["src_port"] < sport_hi
        and dport_lo <= probe["dst_port"] < dport_hi
    )


def independent_actual_action(effective_flows: list[dict], probe: dict, default: str) -> str:
    actions = []
    for _ in probe["path_nodes"]:
        candidates = [
            flow for flow in effective_flows if independent_flow_match(flow, probe)
        ]
        winner = (
            min(
                candidates,
                key=lambda flow: (
                    flow["priority"],
                    flow["decision_key"],
                    flow["flow_id"],
                    flow["expansion_index"],
                ),
            )
            if candidates
            else None
        )
        actions.append(winner["action"] if winner else default)
    return "deny" if "deny" in actions else "allow"


class EngineEndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp_dir = Path(tempfile.mkdtemp(prefix="policy-flow-tests-"))
        cls.output_dir = cls.temp_dir / "output"
        cls.summary = run_pipeline(INPUTS, cls.output_dir)
        cls.compiled = load_json(cls.output_dir / "compiled_flows.json")
        cls.effective = load_json(cls.output_dir / "effective_flows.json")
        cls.conflicts = load_json(cls.output_dir / "conflicts.json")
        cls.resolutions = load_json(cls.output_dir / "conflict_resolutions.json")
        cls.reachability = load_json(cls.output_dir / "reachability.json")
        cls.uncovered = load_json(cls.output_dir / "uncovered_policies.json")
        cls.pending = load_json(cls.output_dir / "pending_conflicts.json")
        cls.errors = load_json(cls.output_dir / "errors.json")
        cls.snapshot_diff = load_json(cls.output_dir / "snapshot_diff.json")

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.temp_dir, ignore_errors=True)

    def test_expected_sample_counts(self) -> None:
        counts = self.summary["counts"]
        self.assertEqual(counts["input_policy_count"], 15)
        self.assertEqual(counts["valid_policy_count"], 10)
        self.assertEqual(counts["compiled_flow_count"], 17)
        self.assertEqual(counts["effective_flow_count"], 12)
        self.assertEqual(counts["resolution_count"], 5)
        self.assertEqual(counts["pending_conflict_count"], 1)
        self.assertEqual(counts["uncovered_policy_count"], 1)

    def test_business_errors_are_integer_and_continue(self) -> None:
        codes = sorted(error["code"] for error in self.errors["errors"])
        self.assertEqual(codes, [1002, 1004, 1007, 1007, 3001])
        self.assertTrue(all(isinstance(code, int) for code in codes))
        self.assertEqual(self.errors["summary"]["error_count"], 5)

    def test_same_policy_expansion_is_disjoint(self) -> None:
        by_policy: dict[str, list[dict]] = {}
        for flow in self.compiled["flows"]:
            by_policy.setdefault(flow["policy_id"], []).append(flow)

        def intervals(flow: dict):
            match = flow["match"]
            return {
                "src_ip": ip_range(match["src_ip"]),
                "dst_ip": ip_range(match["dst_ip"]),
                "src_port": port_range(match["src_port"]),
                "dst_port": port_range(match["dst_port"]),
                "protocol": match["protocol"],
            }

        for flows in by_policy.values():
            for index, left in enumerate(flows):
                for right in flows[index + 1 :]:
                    li = intervals(left)
                    ri = intervals(right)
                    overlaps = all(
                        max(li[key][0], ri[key][0]) < min(li[key][1], ri[key][1])
                        for key in ("src_ip", "dst_ip", "src_port", "dst_port")
                    ) and (
                        li["protocol"] == ri["protocol"]
                        or "any" in {li["protocol"], ri["protocol"]}
                    )
                    self.assertFalse(overlaps, (left["flow_id"], right["flow_id"]))

    def test_effective_table_has_no_shadow_or_same_priority_overlap(self) -> None:
        audit = self.conflicts["summary"]
        self.assertFalse(audit["effective_table_has_full_shadow_conflict"])
        self.assertFalse(audit["effective_table_has_same_priority_conflict"])
        self.assertEqual(audit["effective_full_shadow_pairs"], [])
        self.assertEqual(audit["effective_same_priority_pairs"], [])

    def test_independent_reachability_agrees_with_all_probes(self) -> None:
        effective = self.effective["flows"]
        checked = 0
        for policy in self.reachability["policies"]:
            for probe in policy["probes"]:
                if not probe["route_complete"]:
                    self.assertEqual(probe["actual_action"], "unreachable")
                    continue
                action = independent_actual_action(effective, probe, "deny")
                self.assertEqual(
                    action, probe["actual_action"], (policy["policy_id"], probe)
                )
                checked += 1
        self.assertGreater(checked, 0)

    def test_sample_reachability_conclusions(self) -> None:
        by_policy = {
            item["policy_id"]: item for item in self.reachability["policies"]
        }
        self.assertTrue(by_policy["P100"]["consistent"])
        self.assertEqual(by_policy["P110"]["actual_action"], "mixed")
        self.assertIn("shadowed", by_policy["P110"]["causes"])
        self.assertEqual(by_policy["P121"]["actual_action"], "deny")
        self.assertIn("uncovered", by_policy["P121"]["causes"])
        self.assertEqual(by_policy["P141"]["actual_action"], "deny")
        self.assertIn("shadowed", by_policy["P141"]["causes"])
        self.assertEqual(by_policy["P150"]["actual_action"], "unreachable")
        self.assertTrue(by_policy["P160"]["consistent"])

    def test_uncovered_fragments_and_partition(self) -> None:
        self.assertEqual(
            [item["policy_id"] for item in self.uncovered["policies"]], ["P121"]
        )
        fragments = self.uncovered["policies"][0]["missing_fragments"]
        self.assertEqual({fragment["dst_port"] for fragment in fragments}, {"8091-8100"})
        check = self.pending["partition_check"]
        self.assertTrue(check["union_matches_all_original"])
        self.assertTrue(check["uncovered_and_triage_are_disjoint"])
        self.assertEqual(check["duplicate_policy_ids"], [])
        self.assertEqual(check["missing_policy_ids"], [])

    def test_conflict_classes_and_resolution_records(self) -> None:
        kinds = {conflict["classification"] for conflict in self.conflicts["conflicts"]}
        self.assertEqual(kinds, {"full_shadow", "partial_overlap"})
        for resolution in self.resolutions["resolutions"]:
            self.assertIn("winner", resolution)
            self.assertIn("loser", resolution)
            self.assertIn("overlap", resolution)
            self.assertTrue(resolution["affected_policies"])
        self.assertEqual(len(self.pending["pending_conflicts"]), 1)
        self.assertEqual(
            self.pending["pending_conflicts"][0]["classification"],
            "partial_overlap",
        )

    def test_snapshot_diff_contains_all_change_types_and_reconstructs(self) -> None:
        self.assertEqual(self.snapshot_diff["summary"]["added_count"], 1)
        self.assertEqual(self.snapshot_diff["summary"]["removed_count"], 1)
        self.assertEqual(self.snapshot_diff["summary"]["action_changed_count"], 1)
        self.assertEqual(self.snapshot_diff["summary"]["changed_count"], 2)
        self.assertTrue(self.snapshot_diff["verification"]["consistent"])
        self.assertTrue(
            self.snapshot_diff["verification"]["reconstructed_matches_current"]
        )

    def test_assets_are_deterministic_across_reruns(self) -> None:
        second = self.temp_dir / "output-second"
        run_pipeline(INPUTS, second)

        def digest_tree(root: Path) -> dict[str, str]:
            result = {}
            for path in sorted(item for item in root.rglob("*") if item.is_file()):
                result[str(path.relative_to(root))] = hashlib.sha256(
                    path.read_bytes()
                ).hexdigest()
            return result

        self.assertEqual(digest_tree(self.output_dir), digest_tree(second))


if __name__ == "__main__":
    unittest.main()

