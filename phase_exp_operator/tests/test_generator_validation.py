import csv
import json
import tempfile
import unittest
from pathlib import Path

from _path import ROOT  # noqa: F401
from phase_exp.generator import generate_dataset
from phase_exp.io_csv import load_dataset
from phase_exp.validation import validate_dataset


class TestGenerator(unittest.TestCase):
    def test_fixed_seed_deterministic_and_complete(self):
        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            m1 = generate_dataset(d1, seed=20261204, n_normal=120, n_boundary=30,
                                  n_period=27, n_nodes=10)
            generate_dataset(d2, seed=20261204, n_normal=120, n_boundary=30,
                             n_period=27, n_nodes=10)
            for name in ("edges.csv", "phases.csv", "nodes.txt"):
                self.assertEqual(
                    (Path(d1) / name).read_bytes(),
                    (Path(d2) / name).read_bytes(),
                    f"{name} 应在同种子下逐字节一致",
                )
            self.assertEqual(m1["counts"]["edges"], 177)
            self.assertEqual(m1["counts"]["normal"], 120)
            self.assertEqual(m1["counts"]["boundary"], 30)
            self.assertEqual(m1["counts"]["period"], 27)

            ds = load_dataset(d1)
            graph = validate_dataset(ds)
            self.assertEqual(graph.issues, [])
            self.assertEqual(graph.n_edges, 177)
            node_set = set(ds.node_ids)
            for edge in ds.edges:
                self.assertIn(edge.src, node_set)
                self.assertIn(edge.dst, node_set)
                self.assertGreaterEqual(edge.weight, 0.0)

            kinds = set(graph.kinds)
            self.assertEqual(kinds, {"normal", "boundary", "period"})
            period_truth = [t["truth_k"] for k, t in zip(graph.kinds, graph.truth)
                             if k == "period"]
            self.assertTrue(all(str(v) != "" for v in period_truth))
            boundary_m = [t["truth_m"] for k, t in zip(graph.kinds, graph.truth)
                          if k == "boundary"]
            self.assertTrue(all(str(v) != "" for v in boundary_m))
            manifest = json.loads((Path(d1) / "sample_manifest.json").read_text("utf-8"))
            self.assertEqual(manifest["seed"], 20261204)

    def test_different_seed_changes_samples(self):
        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            generate_dataset(d1, seed=1, n_normal=200, n_boundary=0, n_period=0)
            generate_dataset(d2, seed=2, n_normal=200, n_boundary=0, n_period=0)
            self.assertNotEqual(
                (Path(d1) / "phases.csv").read_bytes(),
                (Path(d2) / "phases.csv").read_bytes(),
            )


class TestValidationRules(unittest.TestCase):
    def _write_bad_bundle(self, root: Path) -> Path:
        root.mkdir(parents=True, exist_ok=True)
        (root / "nodes.txt").write_text("N0\nN1\n", encoding="utf-8")
        with (root / "edges.csv").open("w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["edge_id", "src", "dst", "weight"])
            w.writerow(["E1", "N0", "N1", "1.5"])          # 合法
            w.writerow(["E2", "N9", "N1", "0.5"])          # 源端点不存在
            w.writerow(["E3", "N0", "N1", "-0.2"])         # 负权重
            w.writerow(["E4", "N0", "N1", "0"])            # 权重 0 合法
            w.writerow(["E5", "N0", "N1", "3.0"])          # 相位为 NaN
            w.writerow(["E6", "N0", "N1", "2.0"])          # 缺少相位行
        with (root / "phases.csv").open("w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["edge_id", "phase", "kind", "truth_m", "truth_offset",
                        "truth_k", "truth_note"])
            w.writerow(["E1", "0.7", "normal", "", "", "", ""])
            w.writerow(["E2", "1.1", "normal", "", "", "", ""])
            w.writerow(["E3", "2.2", "normal", "", "", "", ""])
            w.writerow(["E4", "3.3", "normal", "", "", "", ""])
            w.writerow(["E5", "nan", "normal", "", "", "", ""])
            w.writerow(["E9", "4.4", "normal", "", "", "", ""])  # 相位引用未知边
        return root

    def test_issues_collected_and_order_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._write_bad_bundle(Path(tmp) / "data")
            dataset = load_dataset(root)
            graph = validate_dataset(dataset)
            reasons = " | ".join(i.reason for i in graph.issues)
            self.assertIn("不在节点集合", reasons)
            self.assertIn("权重为负", reasons)
            self.assertIn("有限浮点数", reasons)
            self.assertIn("不存在于边表", reasons)
            # 仅 E1、E4 完全合法（E4 权重 0 且相位有限）
            self.assertEqual(graph.edge_ids, ["E1", "E4"])
            self.assertEqual(graph.orig_indices, [0, 3])
            np_phases = list(graph.phases)
            self.assertEqual(np_phases, [0.7, 3.3])


if __name__ == "__main__":
    unittest.main()
