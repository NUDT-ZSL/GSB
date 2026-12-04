import json
import tempfile
import unittest
from pathlib import Path

from edge_sampler.generator import generate_sample
from edge_sampler.io_utils import load_jsonl


def small_config(**overrides):
    config = {
        "seed": 4242,
        "site_count": 6,
        "horizon_sec": 600,
        "recent_window_sec": 120,
        "baseline_rate_per_min": 6.0,
        "type_weights": {
            "MEASURE": 0.4, "HEARTBEAT": 0.3, "LINK_QOS": 0.14,
            "LINK_STATE": 0.12, "FAULT": 0.04,
        },
        "error_ratios": {
            "MEASURE": 0.02, "HEARTBEAT": 0.0, "LINK_QOS": 0.05,
            "LINK_STATE": 0.06, "FAULT": 0.1,
        },
        "hierarchy_depth": 3,
        "budget_cap": 40,
        "budget_overrides": {},
        "parent_overrides": {},
        "quiet_window": [],
        "burst_episodes": [
            {"episode_id": "B1", "kind": "test", "site_id": "S02", "type": "FAULT",
             "at_sec": 500, "span_sec": 40, "count": 8, "error_ratio": 0.9},
        ],
        "inject_registry_conflicts": False,
        "registry_conflicts": [],
    }
    config.update(overrides)
    return config


class GeneratorTests(unittest.TestCase):
    def test_fixed_seed_byte_reproducible(self):
        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            m1 = generate_sample(small_config(), d1)
            m2 = generate_sample(small_config(), d2)
            for name in ["edge_events.jsonl", "sites.json", "edge_stream_manifest.json"]:
                p1 = Path(d1) / "data" / name
                p2 = Path(d2) / "data" / name
                self.assertEqual(p1.read_bytes(), p2.read_bytes(), f"{name} 两次生成不一致")
            self.assertEqual(m1["total_events"], m2["total_events"])

    def test_embedded_truth_matches_stream(self):
        with tempfile.TemporaryDirectory() as d:
            manifest = generate_sample(small_config(), d)
            events = load_jsonl(Path(d) / "data" / "edge_events.jsonl")
            recount = {}
            for e in events:
                recount.setdefault(e["site_id"], {})
                recount[e["site_id"]][e["type"]] = recount[e["site_id"]].get(e["type"], 0) + 1
            for sid, types in manifest["counts"].items():
                for t, n in types.items():
                    self.assertEqual(n, recount.get(sid, {}).get(t, 0), f"{sid}/{t} 真值不一致")
            self.assertEqual(manifest["total_events"], len(events))

    def test_clean_registry_hierarchy_valid(self):
        with tempfile.TemporaryDirectory() as d:
            generate_sample(small_config(site_count=12, hierarchy_depth=4), d)
            sites = json.loads((Path(d) / "data" / "sites.json").read_text(encoding="utf-8"))["sites"]
            ids = {s["site_id"] for s in sites}
            self.assertEqual(len(ids), 12)
            for s in sites:
                if s["parent_id"] is not None:
                    self.assertIn(s["parent_id"], ids)
            levels = {s["level"] for s in sites}
            self.assertEqual(max(levels), 3)

    def test_conflict_injection_records(self):
        with tempfile.TemporaryDirectory() as d:
            config = small_config(site_count=8, inject_registry_conflicts=True,
                                  registry_conflicts=[
                                      {"kind": "duplicate_site_id", "site_id": "S03"},
                                      {"kind": "missing_parent", "site_id": "S05",
                                       "missing_parent": "S99"},
                                  ])
            manifest = generate_sample(config, d)
            sites = json.loads((Path(d) / "data" / "sites.json").read_text(encoding="utf-8"))["sites"]
            ids = [s["site_id"] for s in sites]
            self.assertEqual(ids.count("S03"), 2)
            s05 = next(s for s in sites if s["site_id"] == "S05" and s.get("parent_id") == "S99")
            self.assertIsNotNone(s05)
            self.assertEqual(len(manifest["registry_conflicts_applied"]), 2)


if __name__ == "__main__":
    unittest.main()
