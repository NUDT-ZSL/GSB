import json
import tempfile
import unittest
from pathlib import Path

from edge_sampler.generator import generate_sample
from edge_sampler.pipeline import run_pipeline


class PipelineEndToEndTests(unittest.TestCase):
    def test_full_run_on_small_sample(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            out_dir = root / "out"
            snap_dir = root / "snap"
            gen_config = {
                "seed": 777, "site_count": 8, "horizon_sec": 900, "recent_window_sec": 180,
                "baseline_rate_per_min": 6.0,
                "type_weights": {"MEASURE": 0.4, "HEARTBEAT": 0.3, "LINK_QOS": 0.14,
                                 "LINK_STATE": 0.12, "FAULT": 0.04},
                "error_ratios": {"MEASURE": 0.02, "HEARTBEAT": 0.0, "LINK_QOS": 0.05,
                                 "LINK_STATE": 0.06, "FAULT": 0.1},
                "hierarchy_depth": 3, "budget_cap": 30,
                "budget_overrides": {"S05": 3},
                "parent_overrides": {}, "quiet_window": [],
                "burst_episodes": [
                    {"episode_id": "B1", "kind": "test", "site_id": "S03", "type": "FAULT",
                     "at_sec": 760, "span_sec": 60, "count": 10, "error_ratio": 0.9},
                ],
                "inject_registry_conflicts": True,
                "registry_conflicts": [
                    {"kind": "duplicate_site_id", "site_id": "S02"},
                    {"kind": "missing_parent", "site_id": "S06", "missing_parent": "S99"},
                    {"kind": "hierarchy_cycle", "sites": ["S07", "S08"]},
                ],
            }
            manifest = generate_sample(gen_config, data_dir)
            cfg = {
                "schema": "test", "seed": 777, "horizon_sec": 900, "recent_window_sec": 180,
                "event_types": ["MEASURE", "LINK_STATE", "LINK_QOS", "FAULT", "HEARTBEAT"],
                "paths": {
                    "events": str(data_dir / "edge_events.jsonl"),
                    "manifest": str(data_dir / "edge_stream_manifest.json"),
                    "sites": str(data_dir / "sites.json"),
                    "out_dir": str(out_dir),
                    "snapshot_dir": str(snap_dir),
                },
                "layering": {"peak_cluster_sec": 60, "surge_critical": 4.0, "surge_high": 2.5,
                             "surge_mid": 1.5, "error_critical": 0.2, "error_high": 0.08,
                             "error_mid": 0.03, "default_stride": 8, "zero_window_stride": 32},
                "allocation": {"stride_ladder": [1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 24, 32, 64],
                               "budget_scale": 1.0},
                "arbitration": {"enabled": True},
                "reconcile": {"relative_tolerance": 0.1, "gate_basis": "expansion",
                              "legacy_uniform_stride": 10},
                "diagnosis": {"candidate_strides": [1, 2, 3, 4, 6, 8]},
            }
            config_path = root / "config.json"
            config_path.write_text(json.dumps(cfg), encoding="utf-8")
            report = run_pipeline(config_path, tag="test")

            for name in ["sampling_report.json", "diagnostic_view.json", "diagnostic_view.md",
                         "unreconstructable.json", "findings.json", "acceptance_report.json",
                         "legacy_comparison.json", "burst_recovery.json", "retained_events.jsonl"]:
                self.assertTrue((out_dir / name).exists(), f"缺少输出 {name}")
            self.assertTrue(report["acceptance_passed"])
            codes = {f["code"] for f in report["findings"]}
            self.assertIn("E_SITE", codes)
            self.assertIn("E_BUDGET", codes)
            self.assertIn("E_ARB", codes)
            # S05 预算硬封顶 3 且 5 类事件 -> E_DIAG
            diag_sites = {f["site_id"] for f in report["findings"] if f["code"] == "E_DIAG"}
            self.assertIn("S05", diag_sites)
            # 快照递增落盘
            snaps = list(snap_dir.glob("snapshot_v*.json"))
            self.assertEqual(len(snaps), 1)
            # 诊断视图按 site_id/type 稳定排序
            view = json.loads((out_dir / "diagnostic_view.json").read_text(encoding="utf-8"))
            keys = [(s["site_id"], c["type"]) for s in view["sites"] for c in s["cells"]]
            self.assertEqual(keys, sorted(keys))
            # 构造器真值总数与报告一致
            self.assertEqual(report["summary"]["total_events"], manifest["total_events"])


if __name__ == "__main__":
    unittest.main()
