"""GSB 灯光 cue 解析程序的验收级单元测试。

运行：.venv/bin/python -m unittest discover -s tests -v
"""
from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

from lightcue.analyzer import analyze_project  # noqa: E402
from lightcue.generator import DEFAULT_SEED, generate_sample_set  # noqa: E402
from lightcue.incremental import (  # noqa: E402
    apply_revision_bundle,
    changed_cues_between,
    compare_results,
    compute_closure,
    reparse_closure,
)
from lightcue.snapshot import load_snapshot, save_snapshot  # noqa: E402
from lightcue.timebase import absolute_to_cs, beat_to_cs  # noqa: E402
from lightcue.util import load_json  # noqa: E402
from lightcue.verify import verify_result  # noqa: E402


class TestTimeBaseHandCalculation(unittest.TestCase):
    """手算时间基锚点（独立于程序内部换算路径）。"""

    def test_beat_conversion_anchors(self):
        self.assertEqual(beat_to_cs(0, 120, 0), 0)
        self.assertEqual(beat_to_cs(2, 120, 0), 100)      # 2*500ms=1000ms -> 100cs
        self.assertEqual(beat_to_cs(16, 120, 0), 800)    # 16*500=8000ms -> 800cs
        self.assertEqual(beat_to_cs(12, 100, 50), 725)   # 12*600+50=7250ms -> 725cs
        self.assertEqual(beat_to_cs(3, 96, 300), 218)   # 3*625+300=2175ms=217.5cs -> 半入 218
        self.assertEqual(beat_to_cs(4, 100, 0), 240)     # 4*600=2400ms -> 240cs

    def test_absolute_conversion_anchors(self):
        self.assertEqual(absolute_to_cs(2.00), 200)
        self.assertEqual(absolute_to_cs(8.60), 860)
        self.assertEqual(absolute_to_cs(13.20), 1320)
        self.assertEqual(absolute_to_cs(7.125), 713)      # 712.5cs -> 半入 713
        self.assertEqual(absolute_to_cs(12.345), 1235)  # 1234.5cs -> 半入 1235
        self.assertEqual(absolute_to_cs("00:00:22.000"), 2200)
        self.assertEqual(absolute_to_cs("01:02:03.45"), 372345)  # 3723.45s*100


class GeneratedScenarioBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.data_dir = os.path.join(cls.tmp.name, "data")
        cls.summary = generate_sample_set(DEFAULT_SEED, cls.data_dir)
        cls.cues_doc = load_json(os.path.join(cls.data_dir, "cues.json"))
        cls.fixtures_doc = load_json(os.path.join(cls.data_dir, "fixtures.json"))
        cls.assets_doc = load_json(os.path.join(cls.data_dir, "assets.json"))
        cls.truth = load_json(os.path.join(cls.data_dir, "truth.json"))
        cls.result = analyze_project(cls.cues_doc, cls.fixtures_doc, cls.assets_doc)
        cls.report = verify_result(
            cls.result, cls.truth, cls.cues_doc, cls.fixtures_doc, cls.assets_doc
        )

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()


class TestGeneratedScenarioAgainstTruth(GeneratedScenarioBase):
    def test_verification_passes(self):
        self.assertTrue(self.report["ok"], msg=json.dumps(self.report["errors"], ensure_ascii=False))
        self.assertLess(self.report["max_pose_abs_diff"], 1e-9)

    def test_cue_times_and_states(self):
        expected_t = {
            "C01": 0, "C02": 200, "C03": 100, "C04": 500, "C05": 500,
            "C06": 500, "C07": 500, "C08": 800, "C09": 860, "C10": 1000,
            "C11": 1100, "C12": 725, "C13": 1320, "C14": 1400, "C15": 1500,
            "C16": 1250, "C17": 1500, "C18": 218, "C19": 2200, "C20": 713,
        }
        states = {r["cue_id"]: r["cue_state"] for r in self.result["timetable"]}
        for cid, t in expected_t.items():
            row = next(r for r in self.result["timetable"] if r["cue_id"] == cid)
            self.assertEqual(row["t_cs"], t, msg=f"{cid} time")
        self.assertEqual(states["C12"], "ambiguous")
        self.assertEqual(states["C15"], "ambiguous")
        self.assertEqual(states["C13"], "broken")
        self.assertEqual(states["C14"], "broken")
        self.assertEqual(states["C17"], "broken")
        for cid in ("C01", "C02", "C03", "C04", "C05", "C06", "C07", "C08",
                    "C09", "C10", "C11", "C16", "C18", "C19", "C20"):
            self.assertEqual(states[cid], "executable", msg=cid)
        # C16 引用链可解析但姿态缺参
        c16 = next(r for r in self.result["timetable"] if r["cue_id"] == "C16")
        self.assertEqual(c16["pose_state"], "missing_params")

    def test_missing_and_ambiguous_lists(self):
        missing = {(i["cue_id"], i["level"], str(i["ref"]))
                   for i in self.result["missing_refs"]}
        self.assertEqual(missing, {
            ("C13", "gobo", "G-502"),
            ("C14", "material", "M-9999"),
            ("C17", "fixture", "F99"),
        })
        amb = {(i["cue_id"], i["level"], str(i["ref"]), len(i["candidates"]))
               for i in self.result["ambiguous_refs"]}
        self.assertEqual(amb, {
            ("C12", "gobo", "G-501", 2),
            ("C15", "fixture", "F09", 2),
        })
        # 歧义候选携带版本/状态，可供逐条复核
        g501 = next(i for i in self.result["ambiguous_refs"]
                    if i["cue_id"] == "C12" and i["level"] == "gobo")
        versions = sorted(c["version"] for c in g501["candidates"])
        self.assertEqual(versions, ["v1", "v2"])

    def test_param_issue_locator(self):
        self.assertEqual(len(self.result["param_issues"]), 1)
        issue = self.result["param_issues"][0]
        self.assertEqual((issue["cue_id"], issue["fixture_id"], issue["field"]),
                         ("C16", "F07", "position"))
        self.assertIn("F07", issue["locator"])

    def test_conflicts_three_types(self):
        conflicts = self.result["conflicts"]
        by_type: dict[str, list] = {}
        for c in conflicts:
            by_type.setdefault(c["conflict_type"], []).append(c)
        self.assertEqual(len(by_type["same_time_occupancy"]), 2)
        self.assertEqual(len(by_type["adjacent_too_close"]), 1)
        self.assertEqual(len(by_type["fade_overlap"]), 2)

        same_pairs = {
            (c["fixture_id"], tuple(c["cue_ids"]), c["at_cs"])
            for c in by_type["same_time_occupancy"]
        }
        self.assertIn(("F01", ("C04", "C05"), 500), same_pairs)
        self.assertIn(("F02", ("C06", "C07"), 500), same_pairs)

        adj = by_type["adjacent_too_close"][0]
        self.assertEqual((adj["fixture_id"], tuple(adj["cue_ids"])), ("F03", ("C08", "C09")))
        self.assertEqual(adj["interval_cs"], 60)
        self.assertEqual(adj["required_min_cs"], 200)

        fade = by_type["fade_overlap"]
        self.assertTrue(all(c["fixture_id"] == "F04" and tuple(c["cue_ids"]) == ("C10", "C11")
                            and c["overlap_cs"] == 50 for c in fade))
        kind_pairs = {
            (c["window_a"]["kind"], c["window_b"]["kind"]) for c in fade
        }
        self.assertEqual(kind_pairs, {("fade_in", "fade_in"),
                                     ("fade_out", "fade_in")})

    def test_pose_hand_anchors_and_unit_vectors(self):
        def sample(cue_id, fixture_id, at_cs):
            return next(s for s in self.result["pose_samples"]
                        if s["cue_id"] == cue_id and s["fixture_id"] == fixture_id
                        and s["sample_cs"] == at_cs)

        top = sample("C03", "F06", 100)
        self.assertAlmostEqual(top["azimuth_deg"], 0.0, places=9)
        self.assertAlmostEqual(top["elevation_deg"], -90.0, places=9)
        self.assertAlmostEqual(top["direction_unit"]["x"], 0.0, places=9)
        self.assertAlmostEqual(top["direction_unit"]["y"], 0.0, places=9)
        self.assertAlmostEqual(top["direction_unit"]["z"], -1.0, places=9)

        back = sample("C12", "F05", 725)
        self.assertAlmostEqual(back["azimuth_deg"], 90.0, places=9)
        self.assertAlmostEqual(back["elevation_deg"], 0.0, places=9)
        self.assertAlmostEqual(back["direction_unit"]["x"], 0.0, places=9)
        self.assertAlmostEqual(back["direction_unit"]["y"], 1.0, places=9)
        self.assertAlmostEqual(back["direction_unit"]["z"], 0.0, places=9)

        for s in self.result["pose_samples"]:
            d = s["direction_unit"]
            norm = (d["x"] ** 2 + d["y"] ** 2 + d["z"] ** 2) ** 0.5
            self.assertAlmostEqual(norm, 1.0, places=9)


class TestDeterministicGenerator(unittest.TestCase):
    def test_same_seed_byte_identical(self):
        with tempfile.TemporaryDirectory() as tmp:
            d1 = os.path.join(tmp, "a")
            d2 = os.path.join(tmp, "b")
            generate_sample_set(4242, d1)
            generate_sample_set(4242, d2)
            for name in ("cues.json", "fixtures.json", "assets.json",
                         "truth.json", "revision.json", "run_summary.json"):
                with open(os.path.join(d1, name), "rb") as f:
                    b1 = f.read()
                with open(os.path.join(d2, name), "rb") as f:
                    b2 = f.read()
                self.assertEqual(b1, b2, msg=f"{name} 同种子应逐字节一致")

    def test_different_seed_changes_derived_jitter(self):
        with tempfile.TemporaryDirectory() as tmp:
            d1 = os.path.join(tmp, "a")
            d2 = os.path.join(tmp, "b")
            s1 = generate_sample_set(1, d1)
            s2 = generate_sample_set(2, d2)
            self.assertNotEqual(s1["file_sha256"]["fixtures.json"],
                                s2["file_sha256"]["fixtures.json"])
            self.assertEqual(s1["seed"], 1)
            self.assertEqual(s2["seed"], 2)


class TestIncrementalReparse(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.data = os.path.join(cls.tmp.name, "data")
        cls.revised = os.path.join(cls.tmp.name, "data_revised")
        generate_sample_set(DEFAULT_SEED, cls.data)
        cls.cues = load_json(os.path.join(cls.data, "cues.json"))
        cls.fx = load_json(os.path.join(cls.data, "fixtures.json"))
        cls.assets = load_json(os.path.join(cls.data, "assets.json"))
        cls.revision = load_json(os.path.join(cls.data, "revision.json"))
        cls.before = analyze_project(cls.cues, cls.fx, cls.assets)
        apply_revision_bundle(cls.data, cls.revised, cls.revision)
        cls.rcues = load_json(os.path.join(cls.revised, "cues.json"))
        cls.rfx = load_json(os.path.join(cls.revised, "fixtures.json"))
        cls.rassets = load_json(os.path.join(cls.revised, "assets.json"))
        cls.closure = compute_closure(cls.rcues, cls.rfx, cls.rassets, cls.revision)
        cls.local = reparse_closure(
            cls.before,
            {"cues": cls.rcues, "fixtures": cls.rfx, "assets": cls.rassets},
            cls.closure,
        )
        cls.full = analyze_project(cls.rcues, cls.rfx, cls.rassets)
        cls.compare = compare_results(cls.local, cls.full)
        cls.coverage = changed_cues_between(cls.before, cls.local)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_closure_is_tight_and_complete(self):
        self.assertEqual(set(self.closure["cue_ids"]),
                         {"C08", "C09", "C12", "C13", "C14"})
        self.assertEqual(set(self.closure["fixture_ids"]), {"F03", "F05"})

    def test_local_matches_full_cue_by_cue(self):
        self.assertTrue(self.compare["consistent"],
                        msg=json.dumps(self.compare, ensure_ascii=False, default=str))
        self.assertIsNone(self.compare["first_diff_cue_id"])
        self.assertTrue(all(self.compare["list_checks"].values()))

    def test_coverage_matches_actual_changes(self):
        self.assertEqual(set(self.coverage["changed_cue_ids"]), {"C08", "C09", "C13"})
        # 变化 cue 全部落在闭包内
        self.assertTrue(set(self.coverage["changed_cue_ids"]) <=
                        set(self.closure["cue_ids"]))
        self.assertEqual(len(self.coverage["conflicts_removed"]), 1)

    def test_revision_effects(self):
        rows = {r["cue_id"]: r for r in self.full["timetable"]}
        self.assertEqual(rows["C09"]["t_cs"], 1000)
        self.assertEqual(rows["C13"]["cue_state"], "executable")
        self.assertEqual(rows["C13"]["chain"]["gobo"]["status"], "resolved")
        self.assertEqual(rows["C13"]["chain"]["gobo"]["version"], "v1")
        self.assertEqual(len(self.full["conflicts"]), 4)
        self.assertFalse(any(c["conflict_type"] == "adjacent_too_close"
                             for c in self.full["conflicts"]))
        # 未修订的断链/歧义保持
        states = {cid: r["cue_state"] for cid, r in rows.items()}
        self.assertEqual(states["C14"], "broken")
        self.assertEqual(states["C17"], "broken")
        self.assertEqual(states["C12"], "ambiguous")
        self.assertEqual(states["C15"], "ambiguous")

    def test_snapshot_roundtrip(self):
        path = os.path.join(self.tmp.name, "snap.json")
        save_snapshot(path, self.before, label="before", input_dir=self.data)
        loaded = load_snapshot(path)
        self.assertEqual(loaded["meta"]["label"], "before")
        self.assertEqual(loaded["result"]["schema"], "lightcue.parse_result/v1")
        self.assertEqual(len(loaded["result"]["timetable"]), 20)
        from lightcue.snapshot import load_result

        self.assertEqual(len(load_result(path)["timetable"]), 20)


class TestComparisonLocator(unittest.TestCase):
    def test_first_diff_cue_located_in_file_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = os.path.join(tmp, "data")
            generate_sample_set(DEFAULT_SEED, data)
            docs = (load_json(os.path.join(data, "cues.json")),
                    load_json(os.path.join(data, "fixtures.json")),
                    load_json(os.path.join(data, "assets.json")))
            full = analyze_project(*docs)
            local = copy.deepcopy(full)
            c07 = next(r for r in local["timetable"] if r["cue_id"] == "C07")
            c07["name"] = "被修订的名称"
            cmp = compare_results(local, full)
            self.assertFalse(cmp["consistent"])
            self.assertEqual(cmp["first_diff_cue_id"], "C07")
            self.assertIn("name", cmp["cue_diffs"][0]["changed_keys"])

    def test_list_only_diff_reported_without_cue_diff(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = os.path.join(tmp, "data")
            generate_sample_set(DEFAULT_SEED, data)
            docs = (load_json(os.path.join(data, "cues.json")),
                    load_json(os.path.join(data, "fixtures.json")),
                    load_json(os.path.join(data, "assets.json")))
            full = analyze_project(*docs)
            local = copy.deepcopy(full)
            local["conflicts"].pop()
            cmp = compare_results(local, full)
            self.assertIsNone(cmp["first_diff_cue_id"])
            self.assertFalse(cmp["list_checks"]["conflicts_equal"])
            self.assertFalse(cmp["consistent"])


class TestCliSmoke(unittest.TestCase):
    def test_generate_and_verify_subprocess(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = os.path.join(tmp, "data")
            out = os.path.join(tmp, "out")
            env = dict(os.environ)
            gen = subprocess.run(
                [sys.executable, os.path.join(REPO_ROOT, "run.py"),
                 "generate", "--seed", "777", "--data", data],
                cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(gen.returncode, 0, msg=gen.stderr)
            self.assertTrue(os.path.exists(os.path.join(data, "truth.json")))
            ver = subprocess.run(
                [sys.executable, os.path.join(REPO_ROOT, "run.py"),
                 "verify", "--data", data, "--out", out],
                cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(ver.returncode, 0, msg=ver.stdout + ver.stderr)
            self.assertIn("PASS", ver.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
