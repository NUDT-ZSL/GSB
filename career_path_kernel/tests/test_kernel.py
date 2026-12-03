"""验收测试：用仓库内人工构造的固定样本核对全部业务规则。

运行方式（在 career_path_kernel/ 目录下）：
    python3 -m unittest discover -s tests -v
或：
    bash run_acceptance.sh

覆盖：
- 依赖边关系、环路成员检测与确定性破环（含严格不可破环）
- NumPy 需求矩阵按职位分别归一、孤立单次低支持降权清单与原因
- 缺口识别、严重度三构成项数值与排序
- 路径前置约束、阻塞缺口原因与依赖链
- 每条推荐的路径证据字段（含无历史证据显式标记）
- 置信度三因子数值、汇总分与阈值复核标记
- v1→v2 快照整体替换对比与边变化因果归因
- SQLite 快照持久化与整体替换
- CLI 三类异常输入的整数退出码与业务错误码、不产出半成品
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from careerpath.config import Config  # noqa: E402
from careerpath.database import import_snapshot, list_snapshots, load_snapshot_from_db  # noqa: E402
from careerpath.demand import build_demand_matrix  # noqa: E402
from careerpath.engine import analyze_snapshot  # noqa: E402
from careerpath.errors import CycleUnbreakableError  # noqa: E402
from careerpath.graph import build_graph  # noqa: E402
from careerpath.model import (  # noqa: E402
    DemandEdge,
    DepEdge,
    Job,
    Requirement,
    Skill,
    SnapshotData,
    Student,
    load_snapshot,
    load_student,
)
from careerpath.versiondiff import compare_versions, diff_edge_changes  # noqa: E402

V1 = PROJECT_ROOT / "samples" / "v1"
V2 = PROJECT_ROOT / "samples" / "v2"
BAD_CYCLE = PROJECT_ROOT / "samples" / "bad_cycle"
DEMO_STUDENT = PROJECT_ROOT / "samples" / "student" / "student_demo.json"


def v1_data():
    return load_snapshot(V1)


def v2_data():
    return load_snapshot(V2)


def demo_student(data):
    return load_student(DEMO_STUDENT, data)


class TestSampleEdges(unittest.TestCase):
    def test_dependency_edge_relations_and_sources(self):
        data = v1_data()
        edge_by_id = {e.id: e for e in data.dep_edges}
        self.assertEqual(edge_by_id["DE-02"].prerequisite, "S_SQL")
        self.assertEqual(edge_by_id["DE-02"].successor, "S_PANDAS")
        self.assertEqual(edge_by_id["DE-02"].source, "curriculum_standard")
        self.assertEqual(edge_by_id["DE-07"].prerequisite, "S_PANDAS")
        self.assertEqual(edge_by_id["DE-07"].successor, "S_SQL")
        self.assertEqual(edge_by_id["DE-07"].source, "history_mining")
        self.assertEqual(edge_by_id["DE-16"].prerequisite, "S_JS")
        self.assertEqual(edge_by_id["DE-16"].successor, "S_DASH")

    def test_demand_edges_record_job_skill_raw_count(self):
        data = v1_data()
        qe = {(e.job, e.skill): e for e in data.demand_edges}
        self.assertEqual(qe[("JOB_DA", "S_SQL")].raw_count, 128)
        self.assertEqual(qe[("JOB_DA", "S_LLM")].raw_count, 1)
        self.assertEqual(qe[("JOB_FE", "S_VIZ")].raw_count, 12)
        self.assertEqual(qe[("JOB_DA", "S_VIZ")].raw_count, 57)
        # 要求清单与需求边一一对应
        req_pairs = {(r.job, r.skill) for r in data.requirements}
        dem_pairs = {(e.job, e.skill) for e in data.demand_edges}
        self.assertEqual(req_pairs, dem_pairs)

    def test_history_cases_reference_jobs_and_skills(self):
        data = v1_data()
        self.assertEqual(len(data.cases), 8)
        ids = {c.case_id for c in data.cases}
        self.assertEqual(ids, {f"HC-00{i}" for i in range(1, 9)})
        job_ids = set(data.job_ids)
        skill_ids = set(data.skill_ids)
        for case in data.cases:
            self.assertIn(case.matched_job, job_ids)
            self.assertTrue(set(case.skills) <= skill_ids)


class TestCycleDetectionAndBreaking(unittest.TestCase):
    def test_v1_cycle_members_detected_and_broken_deterministically(self):
        data = v1_data()
        report = build_graph(data.skill_ids, data.dep_edges, data.config)
        self.assertEqual(len(report.cycles), 1)
        cycle = report.cycles[0]
        self.assertEqual(set(cycle.members), {"S_SQL", "S_PANDAS"})
        self.assertEqual(set(cycle.edge_ids), {"DE-02", "DE-07"})
        # 信任度最低的 history_mining 反向边 DE-07 被停用
        self.assertEqual(len(report.broken_edges), 1)
        broken = report.broken_edges[0]
        self.assertEqual(broken.edge_id, "DE-07")
        self.assertEqual(broken.source, "history_mining")
        self.assertEqual(broken.trust, 1)
        self.assertIn("S_SQL", broken.cycle_members)
        self.assertTrue(broken.reason)
        # 产出的 DAG 无环且保留权威边
        self.assertTrue(report.dag.is_dag())
        self.assertNotIn("DE-07", report.dag.active_ids)
        self.assertIn("DE-02", report.dag.active_ids)
        # 原边仍在原图中（数据库保留原始材料）
        self.assertIn("DE-07", report.original.edge_map)

    def test_strict_policy_raises_unbreakable_with_members(self):
        data = load_snapshot(BAD_CYCLE)
        with self.assertRaises(CycleUnbreakableError) as ctx:
            build_graph(data.skill_ids, data.dep_edges, data.config)
        err = ctx.exception
        self.assertEqual(err.code, "E_CYCLE_UNBREAKABLE")
        self.assertEqual(err.exit_code, 4)
        cycles = err.details["cycles"]
        self.assertEqual(len(cycles), 1)
        self.assertEqual(set(cycles[0]["members"]), {"S_A", "S_B", "S_C"})

    def test_all_locked_cycle_is_unbreakable_even_in_break_policy(self):
        config = Config(cycle_policy="break")
        edges = [
            DepEdge(id="L1", prerequisite="A", successor="B", source="curriculum_standard", locked=True),
            DepEdge(id="L2", prerequisite="B", successor="A", source="curriculum_standard", locked=True),
        ]
        with self.assertRaises(CycleUnbreakableError):
            build_graph(["A", "B"], edges, config)

    def test_break_policy_removes_one_locked_allowed_edge(self):
        config = Config(cycle_policy="break")
        edges = [
            DepEdge(id="H1", prerequisite="A", successor="B", source="history_mining"),
            DepEdge(id="C1", prerequisite="B", successor="A", source="curriculum_standard", locked=True),
        ]
        report = build_graph(["A", "B"], edges, config)
        self.assertTrue(report.dag.is_dag())
        self.assertEqual([b.edge_id for b in report.broken_edges], ["H1"])


class TestDemandMatrix(unittest.TestCase):
    def setUp(self):
        self.data = v1_data()
        self.matrix = build_demand_matrix(self.data)

    def test_per_job_weights_kept_separate_and_normalized(self):
        m = self.matrix
        j_da = m.jobs.index("JOB_DA")
        self.assertTrue(abs(m.weight[j_da].sum() - 1.0) < 1e-9)
        j_fe = m.jobs.index("JOB_FE")
        self.assertTrue(abs(m.weight[j_fe].sum() - 1.0) < 1e-9)
        # 同一技能 S_VIZ 在两个职位下权重分别保留、不合并
        w_da_viz = m.weight_of("JOB_DA", "S_VIZ")
        w_fe_viz = m.weight_of("JOB_FE", "S_VIZ")
        self.assertNotAlmostEqual(w_da_viz, w_fe_viz, places=6)
        # DA 调整后总量 = 509 - 0.5（LLM 1→0.5）= 508.5
        self.assertAlmostEqual(w_da_viz, 57 / 508.5, places=8)
        self.assertAlmostEqual(w_fe_viz, 12 / 279.5, places=8)
        self.assertIsInstance(m.raw, np.ndarray)

    def test_downgrade_list_and_reasons(self):
        m = self.matrix
        downgraded = {d.edge_id: d for d in m.downgrades}
        self.assertEqual(set(downgraded), {"QE-DA-LLM", "QE-FE-WEBGL"})
        for edge_id, d in downgraded.items():
            self.assertEqual(d.raw_count, 1)
            self.assertEqual(d.min_support, 5)
            self.assertEqual(d.discount, 0.5)
            self.assertAlmostEqual(d.adjusted_count, 0.5)
            self.assertIn("raw_count=1", d.reason)
            self.assertIn("min_support=5", d.reason)
            self.assertTrue(d.to_dict()["downweighted"])
        # 降权后边仍在矩阵中且权重非零
        self.assertGreater(m.weight_of("JOB_DA", "S_LLM"), 0.0)
        self.assertAlmostEqual(m.weight_of("JOB_DA", "S_LLM"), 0.5 / 508.5, places=8)

    def test_min_support_is_configurable(self):
        config = Config(min_support=1)  # count=1 不再满足 raw < min_support
        data = SnapshotData(
            samples_dir=str(V1), config=config, skills=self.data.skills, jobs=self.data.jobs,
            dep_edges=self.data.dep_edges, demand_edges=self.data.demand_edges,
            requirements=self.data.requirements, cases=self.data.cases,
        )
        matrix = build_demand_matrix(data)
        self.assertEqual(matrix.downgrades, [])
        self.assertAlmostEqual(matrix.weight_of("JOB_DA", "S_LLM"), 1 / 509, places=8)


class TestGapSeverity(unittest.TestCase):
    def setUp(self):
        self.data = v1_data()
        self.student = demo_student(self.data)
        self.result = analyze_snapshot(self.data, self.student, "JOB_DA", 0.6)
        self.gaps = {g.skill_id: g for g in self.result.gap_report.gaps}

    def test_gap_ranking_order(self):
        order = [g.skill_id for g in self.result.gap_report.gaps]
        self.assertEqual(order, ["S_DASH", "S_VIZ", "S_PANDAS", "S_ML",
                                "S_STAT", "S_SQL", "S_LLM"])
        ranks = {g.skill_id: g.rank for g in self.result.gap_report.gaps}
        self.assertEqual(ranks["S_DASH"], 1)
        self.assertEqual(ranks["S_LLM"], 7)

    def test_covered_skills_use_mastery_threshold(self):
        covered = {c.skill_id for c in self.result.gap_report.covered}
        self.assertEqual(covered, {"S_PY", "S_EXCEL"})  # S_SQL 自评 2 < 阈值 3
        self.assertEqual(self.result.gap_report.mastered, {"S_PY": 4, "S_EXCEL": 5, "S_HTML": 3})

    def test_severity_components_hand_computed(self):
        # S_SQL：w=128/508.5；自评 2 → 上限 0.4；无未满足前置（反向环边已破）
        sql = self.gaps["S_SQL"]
        self.assertAlmostEqual(sql.demand_weight, 128 / 508.5, places=6)
        self.assertEqual(sql.proficiency_ceiling, 0.4)
        self.assertAlmostEqual(sql.proficiency_gap, 0.6, places=9)
        self.assertEqual(sql.unmet_prereq_count, 0)
        self.assertEqual(sql.prereq_pressure, 0.0)
        expected = 0.5 * (128 / 508.5) + 0.25 * 0.6 + 0.25 * 0.0
        self.assertAlmostEqual(sql.severity, expected, places=6)
        # S_DASH：5 个未满足前置（超过 cap=4 → 压力截断为 1）
        dash = self.gaps["S_DASH"]
        self.assertEqual(dash.unmet_prereq_count, 5)
        self.assertEqual(dash.prereq_cap, 4)
        self.assertEqual(dash.prereq_pressure, 1.0)
        expected_dash = 0.5 * (22 / 508.5) + 0.25 * 1.0 + 0.25 * 1.0
        self.assertAlmostEqual(dash.severity, expected_dash, places=6)
        # 每个缺口的贡献项之和必须等于严重度
        for gap in self.result.gap_report.gaps:
            c = gap.components()
            recomposed = c["demand_contribution"] + c["proficiency_contribution"] + c["prereq_contribution"]
            self.assertAlmostEqual(recomposed, gap.severity, places=5)

    def test_unmet_prereq_details_flag_out_of_universe(self):
        ml = self.gaps["S_ML"]
        ids = {p.skill_id: p for p in ml.unmet_prereqs}
        self.assertIn("S_MATH", ids)
        self.assertFalse(ids["S_MATH"].required_by_any_job)
        self.assertEqual(ids["S_MATH"].status, "not_mastered")
        self.assertIn("S_STAT", ids)  # S_STAT 是 JOB_DA 要求技能
        self.assertTrue(ids["S_STAT"].required_by_any_job)


class TestPathConstraints(unittest.TestCase):
    def setUp(self):
        self.data = v1_data()
        self.student = demo_student(self.data)
        self.result = analyze_snapshot(self.data, self.student, "JOB_DA", 0.6)
        self.plan = self.result.plan
        self.pos = {it.skill_id: it.position for it in self.plan.items}

    def test_exact_deterministic_sequence(self):
        self.assertEqual(
            self.plan.sequence,
            ["S_SQL", "S_PANDAS", "S_VIZ", "S_CSS", "S_JS", "S_DASH", "S_STAT", "S_LLM"],
        )
        self.assertEqual(len(self.plan.items), 8)

    def test_every_prerequisite_satisfied_earlier_or_mastered(self):
        self.assertTrue(self.plan.constraint_verification["all_path_constraints_satisfied"])
        mastered = set(self.result.gap_report.mastered)
        for item in self.plan.items:
            for pe in item.prereq_evidence:
                self.assertIn(pe.status, ("mastered", "planned_earlier"))
                if pe.status == "planned_earlier":
                    self.assertLess(pe.position, item.position)
                if pe.status == "mastered":
                    self.assertIn(pe.skill_id, mastered)

    def test_key_chain_ordering(self):
        self.assertLess(self.pos["S_SQL"], self.pos["S_PANDAS"])
        self.assertLess(self.pos["S_PANDAS"], self.pos["S_VIZ"])
        self.assertLess(self.pos["S_VIZ"], self.pos["S_DASH"])
        self.assertLess(self.pos["S_CSS"], self.pos["S_JS"])
        self.assertLess(self.pos["S_JS"], self.pos["S_DASH"])
        # 已掌握前置不占路径位置
        self.assertNotIn("S_PY", self.pos)
        self.assertNotIn("S_HTML", self.pos)
        self.assertNotIn("S_EXCEL", self.pos)

    def test_blocked_gap_reported_not_dropped(self):
        blocked = {b.skill_id: b for b in self.plan.blocked_gaps}
        self.assertEqual(set(blocked), {"S_ML"})
        b = blocked["S_ML"]
        self.assertIn("S_MATH", b.reason)
        self.assertTrue(b.blocking_prerequisites)
        self.assertEqual(b.blocking_prerequisites[0]["skill_id"], "S_MATH")
        self.assertIn(["S_MATH", "S_ML"], b.dependency_chains)
        self.assertNotIn("S_ML", self.plan.sequence)

    def test_path_item_constraint_ok_flags(self):
        for item in self.plan.items:
            self.assertTrue(item.constraint_ok, msg=f"{item.skill_id} 约束未满足")


class TestEvidenceAndConfidence(unittest.TestCase):
    def setUp(self):
        self.data = v1_data()
        self.student = demo_student(self.data)
        self.result = analyze_snapshot(self.data, self.student, "JOB_DA", 0.6)
        self.items = {it.skill_id: it for it in self.result.plan.items}

    def test_evidence_fields_complete_for_every_item(self):
        for skill_id, item in self.items.items():
            ev = item.to_dict()["path_evidence"]
            self.assertIn("prerequisite_satisfaction", ev)
            self.assertIn("target_job_demand", ev)
            self.assertIn("history_cases", ev)
            dem = ev["target_job_demand"]
            self.assertIn("demand_strength_score", dem)
            hist = ev["history_cases"]
            # 没有历史证据时也必须有显式字段与标记
            self.assertIn("adopted_case_ids", hist)
            self.assertIn("history_evidence_status", hist)
            self.assertIsInstance(hist["adopted_cases"], list)
            conf = item.confidence.to_dict()
            self.assertEqual([f["name"] for f in conf["factors"]],
                             ["prereq_completeness", "history_support", "demand_percentile"])

    def test_llm_low_confidence_factors_and_review(self):
        llm = self.items["S_LLM"]
        conf = llm.confidence
        self.assertTrue(conf.needs_review)
        self.assertAlmostEqual(conf.score, 0.35 * 1.0 + 0.30 * (1 / 3) + 0.35 * (1 / 9), places=5)
        factors = {f.name: f for f in conf.factors}
        self.assertAlmostEqual(factors["history_support"].value, 1 / 3, places=6)
        self.assertEqual(factors["history_support"].detail["adopted_case_ids"], ["HC-004"])
        self.assertAlmostEqual(factors["demand_percentile"].value, 1 / 9, places=6)
        self.assertAlmostEqual(factors["demand_percentile"].shortfall, 0.35 * (8 / 9), places=5)
        self.assertTrue(conf.review_reasons)
        self.assertTrue(any("HC-004" in r for r in conf.review_reasons))
        self.assertTrue(any("拉低总分" in r for r in conf.review_reasons))
        # 证据：前置 S_PY 已掌握
        pre = {p.skill_id: p for p in llm.prereq_evidence}
        self.assertEqual(pre["S_PY"].status, "mastered")
        self.assertEqual(llm.history_evidence["adopted_case_ids"], ["HC-004"])

    def test_sql_high_confidence_with_five_same_job_cases(self):
        sql = self.items["S_SQL"]
        self.assertFalse(sql.confidence.needs_review)
        self.assertAlmostEqual(sql.confidence.score, 1.0, places=6)
        self.assertEqual(sql.history_evidence["same_job_case_count"], 5)
        self.assertEqual(set(sql.history_evidence["adopted_case_ids"]),
                         {"HC-001", "HC-002", "HC-003", "HC-004", "HC-005"})

    def test_cross_job_history_and_zero_demand_factor_for_prereq_only_skill(self):
        js = self.items["S_JS"]
        self.assertFalse(js.demand_evidence["directly_required_by_target_job"])
        self.assertEqual(js.demand_evidence["demand_strength_score"], 0.0)
        self.assertEqual(set(js.history_evidence["adopted_case_ids"]),
                         {"HC-006", "HC-007", "HC-008"})
        self.assertEqual(js.history_evidence["cross_job_case_count"], 3)
        factors = {f.name: f for f in js.confidence.factors}
        self.assertEqual(factors["demand_percentile"].value, 0.0)
        self.assertAlmostEqual(js.confidence.score, 0.35 + 0.30, places=6)
        # 阈值提高到 0.8 时 S_JS 必须被标记复核，且因子明细列出需求分位拉低
        res80 = analyze_snapshot(self.data, self.student, "JOB_DA", 0.8)
        js80 = {it.skill_id: it for it in res80.plan.items}["S_JS"]
        self.assertTrue(js80.confidence.needs_review)
        self.assertTrue(any("不是目标职位的直接需求技能" in r for r in js80.confidence.review_reasons))

    def test_v2_new_skill_explicit_no_history_marker(self):
        data2 = v2_data()
        result2 = analyze_snapshot(data2, demo_student(data2), "JOB_DA", 0.6)
        story = {it.skill_id: it for it in result2.plan.items}["S_DATA_STORY"]
        self.assertEqual(story.history_evidence["adopted_case_ids"], [])
        self.assertFalse(story.history_evidence["has_history_evidence"])
        self.assertEqual(story.history_evidence["history_evidence_status"], "无历史证据")
        self.assertTrue(story.confidence.needs_review)
        self.assertTrue(any("无历史案例支持" in r for r in story.confidence.review_reasons))

    def test_confidence_score_equals_weighted_factors(self):
        for item in self.items.values():
            total = sum(f.weighted_score for f in item.confidence.factors)
            self.assertAlmostEqual(total, item.confidence.score, places=9)


class TestVersionDiff(unittest.TestCase):
    def setUp(self):
        self.old = v1_data()
        self.new = v2_data()
        self.student = demo_student(self.old)
        self.diff = compare_versions(self.old, self.new, self.student, "JOB_DA", 0.6)["comparison"]
        self.change_by_edge = {}
        for ch in self.diff["edge_changes"]:
            if ch.get("edge_id"):
                self.change_by_edge[ch["edge_id"]] = ch["change_id"]

    def test_edge_changes_identified_by_snapshot_set_diff(self):
        kinds = {(ch["kind"], ch.get("edge_id")) for ch in self.diff["edge_changes"]}
        self.assertIn(("dependency_edge_added", "DE-17"), kinds)
        self.assertIn(("dependency_edge_added", "DE-18"), kinds)
        self.assertIn(("dependency_edge_removed", "DE-16"), kinds)
        self.assertIn(("demand_edge_added", "QE-DA-STORY"), kinds)
        self.assertIn(("demand_edge_removed", "QE-DA-LLM"), kinds)
        dash_change = next(ch for ch in self.diff["edge_changes"]
                           if ch.get("edge_id") == "QE-DA-DASH")
        self.assertEqual(dash_change["changed_fields"]["raw_count"]["before"], 22)
        self.assertEqual(dash_change["changed_fields"]["raw_count"]["after"], 70)

    def test_recommendation_added_removed_order(self):
        rd = self.diff["recommendation_diff"]
        self.assertEqual([e["skill_id"] for e in rd["added_recommendations"]], ["S_DATA_STORY"])
        removed = {e["skill_id"]: e for e in rd["removed_recommendations"]}
        self.assertEqual(set(removed), {"S_CSS", "S_JS", "S_STAT", "S_LLM"})
        self.assertEqual(removed["S_STAT"]["cause_type"], "gap_became_blocked")
        self.assertEqual(removed["S_LLM"]["cause_type"], "demand_edge_removed")
        self.assertEqual(removed["S_CSS"]["cause_type"], "prerequisite_chain_changed")
        order = {o["skill_id"]: o for o in rd["order_changes"]}
        self.assertIn("S_DASH", order)
        self.assertEqual((order["S_DASH"]["old_position"], order["S_DASH"]["new_position"]), (6, 4))

    def test_attribution_points_to_specific_edge_changes(self):
        rd = self.diff["recommendation_diff"]
        added = rd["added_recommendations"][0]
        ref_ids = {r["change_id"] for r in added["causal_edge_changes"]}
        self.assertIn(self.change_by_edge["QE-DA-STORY"], ref_ids)
        self.assertIn(self.change_by_edge["DE-18"], ref_ids)
        removed = {e["skill_id"]: e for e in rd["removed_recommendations"]}
        css_refs = {r["change_id"] for r in removed["S_CSS"]["causal_edge_changes"]}
        js_refs = {r["change_id"] for r in removed["S_JS"]["causal_edge_changes"]}
        stat_refs = {r["change_id"] for r in removed["S_STAT"]["causal_edge_changes"]}
        llm_refs = {r["change_id"] for r in removed["S_LLM"]["causal_edge_changes"]}
        self.assertIn(self.change_by_edge["DE-16"], css_refs)
        self.assertIn(self.change_by_edge["DE-16"], js_refs)
        self.assertIn(self.change_by_edge["DE-17"], stat_refs)
        self.assertIn(self.change_by_edge["QE-DA-LLM"], llm_refs)
        # 反事实回放表覆盖每条结构边变化，且 DE-17 单独即可使 S_STAT 退出
        cf_by_change = {r["change_id"]: r["counterfactual_effect"]
                         for r in self.diff["counterfactual_replays"]}
        self.assertIn("S_STAT", cf_by_change[self.change_by_edge["DE-17"]]["removed"])
        self.assertIn("S_CSS", cf_by_change[self.change_by_edge["DE-16"]]["removed"])

    def test_diff_edge_changes_helper_returns_metadata_separately(self):
        changes, metadata = diff_edge_changes(self.old, self.new)
        structural_ids = {c["edge_id"] for c in changes}
        # DE-07/DE-09 结构未变（仅 note 文案变化），不进入结构性边变化
        self.assertNotIn("DE-07", structural_ids)
        self.assertNotIn("DE-09", structural_ids)
        # DE-07/DE-09 仅 note 变化进入 metadata
        meta_ids = {m["edge_id"] for m in metadata}
        self.assertTrue({"DE-07", "DE-09"} & meta_ids)


class TestSqliteSnapshot(unittest.TestCase):
    def test_import_whole_replacement_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "test.db"
            rec1 = import_snapshot(db, v1_data())
            self.assertEqual(rec1["snapshot_id"], "SNAP-V1")
            rec2 = import_snapshot(db, v2_data())
            self.assertEqual(rec2["snapshot_id"], "SNAP-V2")
            snaps = list_snapshots(db)
            self.assertEqual([s["snapshot_id"] for s in snaps], ["SNAP-V1", "SNAP-V2"])
            import sqlite3
            conn = sqlite3.connect(db)
            try:
                # 工作表已整体替换为 v2
                self.assertEqual(conn.execute(
                    "SELECT COUNT(*) FROM demand_edges WHERE id='QE-DA-STORY'").fetchone()[0], 1)
                self.assertEqual(conn.execute(
                    "SELECT COUNT(*) FROM demand_edges WHERE id='QE-DA-LLM'").fetchone()[0], 0)
                self.assertEqual(conn.execute("SELECT is_current FROM version_snapshots "
                                              "WHERE snapshot_id='SNAP-V2'").fetchone()[0], 1)
            finally:
                conn.close()
            # 从库中读取 v1 快照并重算，序列与目录直读一致
            data_v1_db = load_snapshot_from_db(db, seq=1)
            res_dir = analyze_snapshot(v1_data(), demo_student(v1_data()), "JOB_DA", 0.6)
            res_db = analyze_snapshot(data_v1_db, demo_student(data_v1_db), "JOB_DA", 0.6)
            self.assertEqual(res_db.plan.sequence, res_dir.plan.sequence)

    def test_bad_cycle_import_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "bad.db"
            with self.assertRaises(CycleUnbreakableError):
                import_snapshot(db, load_snapshot(BAD_CYCLE))
            self.assertFalse(db.exists(), "成环不可打破时不得创建/写入数据库半成品")


class TestMiniHandBuiltCase(unittest.TestCase):
    """独立于大样本的人工构造最小算例，逐条核对公式。"""

    def test_minimal_chain_formulas(self):
        config = Config(cycle_policy="break")
        data = SnapshotData(
            samples_dir="<mini>", config=config,
            skills=[
                Skill(id="A", name="技能A"),
                Skill(id="B", name="技能B"),
                Skill(id="C", name="技能C"),
            ],
            jobs=[Job(id="J1", name="职位1")],
            dep_edges=[
                DepEdge(id="D1", prerequisite="A", successor="B", source="curriculum_standard"),
                DepEdge(id="D2", prerequisite="B", successor="C", source="curriculum_standard"),
            ],
            demand_edges=[
                DemandEdge(id="Q0", job="J1", skill="B", raw_count=5, source="test"),
                DemandEdge(id="Q1", job="J1", skill="C", raw_count=10, source="test"),
            ],
            requirements=[
                Requirement(job="J1", skill="B", required_level=2),
                Requirement(job="J1", skill="C", required_level=3),
            ],
            cases=[],
        )
        student = Student(student_id="MINI", name="迷你学员", skills={"A": 4})
        result = analyze_snapshot(data, student, "J1", 0.6)
        self.assertEqual(result.plan.sequence, ["B", "C"])
        gap_c = result.gap_report.gap_by_id("C")
        self.assertAlmostEqual(gap_c.demand_weight, 10 / 15, places=6)
        self.assertAlmostEqual(gap_c.severity,
                               0.5 * (10 / 15) + 0.25 * 1.0 + 0.25 * 0.25, places=6)
        self.assertEqual(gap_c.unmet_prereq_count, 1)  # 仅 B；A 已掌握
        c_item = result.plan.item_by_skill("C")
        self.assertAlmostEqual(c_item.confidence.score, 0.35 * 1 + 0.30 * 0 + 0.35 * 1, places=6)
        b_item = result.plan.item_by_skill("B")
        # B 无历史（0 分），需求分位 1/2（权重 5/15 在两个需求技能中最低）
        self.assertTrue(b_item.confidence.needs_review)  # 0.35 + 0.35*0.5 = 0.525 < 0.6
        self.assertAlmostEqual(b_item.confidence.score, 0.35 * 1 + 0.30 * 0 + 0.35 * 0.5, places=6)
        self.assertEqual(b_item.history_evidence["adopted_case_ids"], [])


class TestCliExitCodes(unittest.TestCase):
    def run_cli(self, *args, cwd=PROJECT_ROOT):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(PROJECT_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        return subprocess.run(
            [sys.executable, "-m", "careerpath", *args],
            cwd=str(cwd), env=env, capture_output=True, text=True, timeout=120,
        )

    def test_unknown_job_exit_2_and_error_code(self):
        proc = self.run_cli("analyze", "--job", "JOB_UNKNOWN")
        self.assertEqual(proc.returncode, 2, msg=proc.stderr)
        self.assertIn("E_UNKNOWN_JOB", proc.stderr)
        payload = json.loads(proc.stderr.split("\n[业务错误")[0])
        self.assertEqual(payload["error"]["exit_code"], 2)

    def test_unknown_skill_exit_3(self):
        proc = self.run_cli("analyze", "--student",
                             "samples/student/student_unknown_skill.json")
        self.assertEqual(proc.returncode, 3, msg=proc.stderr)
        self.assertIn("E_UNKNOWN_SKILL", proc.stderr)

    def test_unbreakable_cycle_exit_4(self):
        proc = self.run_cli("analyze", "--samples", "samples/bad_cycle",
                            "--student", "samples/student/student_bad_cycle.json",
                            "--job", "JOB_BAD")
        self.assertEqual(proc.returncode, 4, msg=proc.stderr)
        self.assertIn("E_CYCLE_UNBREAKABLE", proc.stderr)
        self.assertIn("S_A", proc.stderr)

    def test_error_does_not_write_output_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "should_not_exist.json"
            proc = self.run_cli("analyze", "--job", "JOB_UNKNOWN", "--out", str(out))
            self.assertEqual(proc.returncode, 2)
            self.assertFalse(out.exists())

    def test_analyze_json_and_compare_and_demo_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "analysis.json"
            proc = self.run_cli("analyze", "--format", "json", "--out", str(out))
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["analysis"]["job_id"], "JOB_DA")

        proc = self.run_cli("compare", "--old", "samples/v1", "--new", "samples/v2",
                            "--format", "json")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        diff = json.loads(proc.stdout)
        self.assertTrue(diff["ok"])

        proc = self.run_cli("demo", "--script", "samples/student/demo_session.txt")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("careerpath> diff-reasons", proc.stdout)
        self.assertIn("S_DATA_STORY", proc.stdout)
        self.assertIn("需人工复核", proc.stdout)

    def test_interactive_help_command(self):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(PROJECT_ROOT)
        proc = subprocess.run(
            [sys.executable, "-m", "careerpath", "demo",
             "--student-spec", "S_PY:4,S_EXCEL:5,S_SQL:2,S_HTML:3"],
            cwd=str(PROJECT_ROOT), env=env, input="help\npath\nquit\n",
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("可用命令", proc.stdout)
        self.assertIn("学习路径", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
