#!/usr/bin/env python3
"""验收脚本：独立复算 + 重跑一致性 + 边界/版本核对。

运行：
    python3 verify.py

退出码 0 表示全部验收项通过；任一失败打印 FAIL 明细并以 1 退出。
本脚本不依赖 fiberplatform 的评分/选择实现做复算（仅复用标签树节点 id
与抽取结果作为输入契约），评分用纯 Python 数学重算，选择用独立贪心回放。
"""

from __future__ import annotations

import json
import math
import os
import shutil
import sqlite3
import sys
import tempfile
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))

from fiberplatform.pipeline import (  # noqa: E402
    DEFAULT_DATA_DIR, DEFAULT_DB_PATH, DEFAULT_OUTPUT_DIR, run_pipeline,
)
from fiberplatform.sample_generator import DEFAULT_SEED, generate_samples  # noqa: E402
from fiberplatform.taxonomy import LEAF_NODES, NODES, TREE_ORDER, extract_material  # noqa: E402
from fiberplatform import storage  # noqa: E402

DATA_DIR = Path(DEFAULT_DATA_DIR)
OUTPUT_DIR = Path(DEFAULT_OUTPUT_DIR)
DB_PATH = Path(DEFAULT_DB_PATH)

# 与 fiberplatform.scoring / sample_generator.manifest 一致的规格常量
SPEC_DIMS = ["tensile_strength", "modulus", "lightweight", "heat_resistance",
             "toughness", "cost_access"]
SPEC_W = [0.25, 0.20, 0.15, 0.15, 0.15, 0.10]
SPEC_SIM_W, SPEC_PRIOR_W, SPEC_ALPHA, SPEC_GATE = 0.70, 0.30, 1.0, 0.60
SPEC_UCB_C, SPEC_GAP_LAMBDA, SPEC_SAT = 0.20, 0.80, 3

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(ok), detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail and not ok else ""))


def load(path: Path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def independent_score(material, vectors_by_id, query, history, ext):
    """纯 Python 复算单材料初检分（与 scoring.py 同规格）。"""
    mid = material["material_id"]
    vec = vectors_by_id[mid]
    q = query["target_vector"]
    d2 = sum(SPEC_W[i] * (vec[i] - q[i]) ** 2 for i in range(len(SPEC_DIMS)))
    distance = math.sqrt(d2)
    sim = max(0.0, min(1.0, 1.0 - distance))

    counts = {fid: {nid: 0 for nid in LEAF_NODES} for fid in FAMILY_IDS}
    fam_n = Counter()
    for h in history:
        fid = h["family_id"]
        fam_n[fid] += 1
        if h["node_id"] in counts[fid]:
            counts[fid][h["node_id"]] += 1
    alpha = SPEC_ALPHA
    denom_vocab = len(LEAF_NODES)
    prior_map = {
        fid: {nid: (counts[fid][nid] + alpha) / (fam_n[fid] + alpha * denom_vocab)
              for nid in LEAF_NODES}
        for fid in FAMILY_IDS
    }
    node = ext[mid]["leaf_node_id"] or ext[mid]["top_node_id"]
    fam = ext[mid]["family_id"]
    if fam in prior_map and node in prior_map[fam]:
        prior = prior_map[fam][node]
        n_family = fam_n[fam]
    else:
        prior, n_family = 1.0 / len(LEAF_NODES), 0
    score = SPEC_SIM_W * sim + SPEC_PRIOR_W * prior
    return {"distance": distance, "similarity": sim, "prior": prior,
            "score": score, "family_sample_count": n_family, "node": node, "fam": fam}


def node_belongs(member, ancestor):
    if member == ancestor:
        return True
    cur_id = member
    while cur_id in NODES:
        cur_id = NODES[cur_id].parent_id
        if cur_id == ancestor:
            return True
    return False


def independent_replay(scenario, materials, ext_by_id, score_map):
    """独立重放一个场景的全部批次选择与覆盖状态（纯 Python）。"""
    cand_node = {m["material_id"]: (ext_by_id[m["material_id"]]["leaf_node_id"]
                                    or ext_by_id[m["material_id"]]["top_node_id"])
                 for m in materials}
    node_total = Counter(cand_node.values())
    pulls: Counter = Counter()
    exposed: set[str] = set()
    mat_node: dict[str, str] = {}
    node_members: dict[str, set] = {nid: set() for nid in TREE_ORDER}
    streak: dict[str, int] = {nid: 0 for nid in TREE_ORDER}
    out_batches = []

    for seq, cfg in enumerate(scenario["batches"], start=1):
        bno = cfg["batch_no"]
        budget = cfg["budget"]
        slots = int(cfg["display_slots"])
        if not isinstance(budget, int) or budget < 0:
            out_batches.append({"batch_no": bno, "status": "REJECTED",
                                "reject_code": "E_BUDGET_NEGATIVE" if budget < 0 else "E_BUDGET_ZERO",
                                "explore_ids": [], "item_ids": [],
                                "consumed": 0, "remaining": float(budget),
                                "coverage": {}})
            continue
        if budget == 0:
            out_batches.append({"batch_no": bno, "status": "REJECTED",
                                "reject_code": "E_BUDGET_ZERO",
                                "explore_ids": [], "item_ids": [],
                                "consumed": 0, "remaining": 0.0, "coverage": {}})
            continue

        cap = min(budget, slots)
        picked: list[str] = []
        picked_set: set[str] = set()
        inbatch_node: Counter = Counter()
        while len(picked) < cap:
            best = None
            best_key = None
            for mid in score_map:
                if mid in picked_set:
                    continue
                if pulls[mid] >= SPEC_SAT:
                    continue
                node = cand_node[mid]
                ucb = score_map[mid] + SPEC_UCB_C / math.sqrt(1 + pulls[mid])
                exp = len(node_members[node]) + inbatch_node[node]
                gap = max(0.0, 1.0 - exp / node_total[node])
                priority = ucb + SPEC_GAP_LAMBDA * gap
                key = (priority, score_map[mid])
                if best_key is None or key > best_key or (
                        key == best_key and mid < best):
                    best_key, best = key, mid
            assert best is not None
            picked.append(best)
            picked_set.add(best)
            inbatch_node[cand_node[best]] += 1

        chosen = set(picked)
        rest = sorted((mid for mid in score_map if mid not in chosen),
                      key=lambda mid: (-score_map[mid], mid))
        exploit = rest[:max(0, slots - len(picked))]
        item_ids = picked + exploit

        item_node_counts: Counter = Counter()
        for mid in item_ids:
            node = cand_node[mid]
            pulls[mid] += 1
            exposed.add(mid)
            mat_node[mid] = node
            node_members[node].add(mid)
            item_node_counts[node] += 1

        coverage = {}
        for nid in TREE_ORDER:
            bc = sum(cnt for mn, cnt in item_node_counts.items() if node_belongs(mn, nid))
            if bc > 0:
                streak[nid] = 0
            else:
                streak[nid] += 1
            exp_distinct = sum(1 for mid in exposed if node_belongs(mat_node.get(mid), nid))
            cand_count = sum(1 for mid, n in cand_node.items() if node_belongs(n, nid))
            coverage[nid] = {
                "exposed_distinct": exp_distinct,
                "batch_exposure_count": bc,
                "coverage_rate": round(exp_distinct / cand_count, 6) if cand_count else 0.0,
                "uncovered_streak": streak[nid],
                "candidate_count": cand_count,
            }
        out_batches.append({
            "batch_no": bno, "status": "ACCEPTED",
            "explore_ids": picked, "item_ids": item_ids,
            "consumed": float(len(picked)), "remaining": float(budget - len(picked)),
            "coverage": coverage,
        })
    return out_batches


def batch_by_no(artifacts, bno):
    for sc in artifacts["scenarios"]:
        for b in sc["batches"]:
            if b["batch_no"] == bno:
                return sc, b
    raise KeyError(bno)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="fiber_verify_"))
    print(f"临时复算目录：{tmp}")

    # ------------------------------------------------------------------
    # 0) 生成器可重复：重生成到临时目录并与工作区 data/ 比对
    # ------------------------------------------------------------------
    gen_a = generate_samples(DEFAULT_SEED, str(tmp / "gen_a"))
    gen_b = generate_samples(DEFAULT_SEED, str(tmp / "gen_b"))
    same_gen = True
    for name in sorted(gen_a):
        rel = os.path.basename(name)
        a = load(Path(gen_a[rel])) if False else load(tmp / "gen_a" / rel)
        b = load(tmp / "gen_b" / rel)
        if a != b:
            same_gen = False
            print(f"  生成不一致: {rel}")
    check("样本生成器固定种子可重复（两目录逐文件一致）", same_gen)

    generate_samples(DEFAULT_SEED, str(DATA_DIR))  # 刷新交付 data/（同种子幂等）
    data = {
        "materials": load(DATA_DIR / "materials.json")["materials"],
        "vectors": {v["material_id"]: v["vector"]
                    for v in load(DATA_DIR / "similarity_vectors.json")["vectors"]},
        "history": load(DATA_DIR / "history_materials.json")["history"],
        "queries": load(DATA_DIR / "query_intents.json")["queries"],
        "scenarios": load(DATA_DIR / "batch_scenarios.json")["scenarios"],
        "edges": load(DATA_DIR / "edge_cases.json")["records"],
        "manifest": load(DATA_DIR / "manifest.json"),
    }
    check("manifest 常量与验收规格一致",
          data["manifest"]["constants"]["dim_weights"] == SPEC_W
          and data["manifest"]["constants"]["ucb_c"] == SPEC_UCB_C
          and data["manifest"]["constants"]["gap_lambda"] == SPEC_GAP_LAMBDA)

    ext_by_id = {m["material_id"]: extract_material(
        m["material_id"],
        " ".join(str(x) for x in [m.get("name"), m.get("grade"), m.get("supplier_desc")] if x)
    ).to_dict() for m in data["materials"]}
    truth_ok = all(
        ext_by_id[m["material_id"]]["leaf_node_id"] == m["truth"]["node_id"]
        and ext_by_id[m["material_id"]]["family_id"] == m["truth"]["family_id"]
        for m in data["materials"]
    )
    check("抽取归一与样本内嵌真值 57/57 完全一致", truth_ok,
          f"materials={len(data['materials'])}")

    # ------------------------------------------------------------------
    # 1) 运行正式管线到交付 output/（重置 DB，版本 v1）
    # ------------------------------------------------------------------
    artifacts = run_pipeline(reset_db=True, persist=True, write_reports=True,
                             seed=DEFAULT_SEED)
    check("正式管线运行并写出报告/数据库",
          (OUTPUT_DIR / "batch_lists.json").exists()
          and DB_PATH.exists() and artifacts["ledger_version"] == 1)

    # ------------------------------------------------------------------
    # 2) 独立复算初检分，与 score_report 逐项比对
    # ------------------------------------------------------------------
    global FAMILY_IDS
    FAMILY_IDS = sorted({h["family_id"] for h in data["history"]})
    q_aero = next(q for q in data["queries"] if q["query_id"] == "Q_AERO_HS")
    indep = {m["material_id"]: independent_score(
        m, data["vectors"], q_aero, data["history"], ext_by_id)
        for m in data["materials"]}
    report_scores = {s["material_id"]: s for s in artifacts["score_report"]["scores"]}
    max_err = 0.0
    for mid, calc in indep.items():
        rep = report_scores[mid]
        max_err = max(max_err,
                      abs(calc["score"] - rep["initial_score"]),
                      abs(calc["similarity"] - rep["similarity"]),
                      abs(calc["prior"] - rep["prior_value"]))
        if calc["family_sample_count"] != rep["family_sample_count"]:
            max_err = 9.99
    check("初检分/相似度/家族先验独立复算一致（tol 1e-9）", max_err < 1e-9,
          f"max_abs_err={max_err:.2e}")

    # 排序核对：报告排序必须与独立分数降序一致
    ordered_report = [s["material_id"] for s in artifacts["score_report"]["scores"]]
    ordered_indep = sorted(indep, key=lambda mid: (-round(indep[mid]["score"], 12), mid))
    check("初检分排序与独立复算排序一致", ordered_report == ordered_indep)

    # 构造向量与真值意图的语义核对：各查询的最高相似材料应落在预期分支
    branch_expect = {
        "Q_AERO_HS": {"CARBON_PAN_HS", "CARBON_PAN_HM", "CARBON_PITCH", "PBO_HM"},
        "Q_PROT_ARAMID": {"ARAMID_PARA"},
        "Q_INFRA_BASALT": {"BASALT_CONT", "BASALT_CHOP", "GLASS_E", "GLASS_C"},
        "Q_CABLE_UHMWPE": {"UHMWPE_HM"},
    }
    semantic_ok = True
    semantic_detail = []
    for q in data["queries"]:
        sims = {}
        for m in data["materials"]:
            v = data["vectors"][m["material_id"]]
            d = math.sqrt(sum(SPEC_W[i] * (v[i] - q["target_vector"][i]) ** 2
                               for i in range(6)))
            sims[m["material_id"]] = 1 - d
        top_mid = max(sims, key=lambda mid: (sims[mid], -int(mid.split("-")[1])))
        top_node = ext_by_id[top_mid]["leaf_node_id"]
        ok = top_node in branch_expect[q["query_id"]]
        semantic_ok = semantic_ok and ok
        semantic_detail.append(f"{q['query_id']}->top {top_mid} {top_node}")
    check("构造相似度向量与查询意图/内嵌层级语义吻合", semantic_ok, "; ".join(semantic_detail))

    # ------------------------------------------------------------------
    # 3) 独立重放选择，逐批比对探索顺序、清单、预算与覆盖曲线
    # ------------------------------------------------------------------
    score_map = {mid: report_scores[mid]["initial_score"] for mid in report_scores}
    replay_by_scenario = {}
    replay_ok = True
    replay_detail = []
    for sc in data["scenarios"]:
        replay = independent_replay(sc, data["materials"], ext_by_id, score_map)
        replay_by_scenario[sc["scenario_id"]] = replay
        for rb in replay:
            sc_obj, ab = batch_by_no(artifacts, rb["batch_no"])
            if ab["status"] != rb["status"]:
                replay_ok = False
                replay_detail.append(f"{rb['batch_no']} status {ab['status']}!={rb['status']}")
                continue
            if ab["status"] == "REJECTED":
                if ab.get("reject_code") != rb["reject_code"]:
                    replay_ok = False
                    replay_detail.append(f"{rb['batch_no']} code mismatch")
                continue
            art_explore = [it["material_id"] for it in ab["items"] if it["is_exploration"]]
            art_items = [it["material_id"] for it in ab["items"]]
            if art_explore != rb["explore_ids"]:
                replay_ok = False
                replay_detail.append(
                    f"{rb['batch_no']} explore mismatch\n  art={art_explore}\n  ind={rb['explore_ids']}")
            if art_items != rb["item_ids"]:
                replay_ok = False
                replay_detail.append(f"{rb['batch_no']} item order mismatch")
            if abs(ab["budget_consumed"] - rb["consumed"]) > 1e-9 or \
               abs(ab["budget_remaining"] - rb["remaining"]) > 1e-9:
                replay_ok = False
                replay_detail.append(f"{rb['batch_no']} budget mismatch")
            art_cov = {r["node_id"]: r for r in ab["coverage"]}
            for nid, rc in rb["coverage"].items():
                ac = art_cov.get(nid)
                if ac is None:
                    replay_ok = False
                    replay_detail.append(f"{rb['batch_no']} missing coverage {nid}")
                    continue
                for field_name, key in (("exposed_distinct", "exposed_distinct"),
                                        ("batch_exposure_count", "batch_exposure_count"),
                                        ("coverage_rate", "coverage_rate"),
                                        ("uncovered_streak", "uncovered_streak")):
                    if ac[field_name] != rc[key]:
                        replay_ok = False
                        replay_detail.append(
                            f"{rb['batch_no']} {nid}.{field_name}: "
                            f"art={ac[field_name]} ind={rc[key]}")
    check("独立贪心回放复现全部批次探索选择/清单/预算/覆盖", replay_ok,
          " | ".join(replay_detail[:5]))

    # 批次内材料不重复
    no_dup = all(len({it["material_id"] for it in b["items"]}) == len(b["items"])
                 for sc in artifacts["scenarios"] for b in sc["batches"] if b["status"] == "ACCEPTED")
    check("同一材料在批次内不重复入选", no_dup)

    # 探索标记/环境标记齐全
    flags_ok = all(it.get("environment") == "local_offline"
                   and isinstance(it.get("is_exploration"), bool)
                   and it.get("slot_kind") in ("exploration_budget", "score_competition")
                   for sc in artifacts["scenarios"] for b in sc["batches"]
                   for it in b["items"])
    check("批次清单每条带探索标记与环境标记", flags_ok)

    # ------------------------------------------------------------------
    # 4) 账目与 SQLite 独立对账（直接用 sqlite3，不走 storage 对账函数）
    # ------------------------------------------------------------------
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    db_checks_ok = True
    db_detail = []
    for row in conn.execute("SELECT * FROM batch_ledger ORDER BY batch_no"):
        bno = row["batch_no"]
        agg = conn.execute(
            "SELECT COALESCE(SUM(amount),0) s, COUNT(*) n, "
            "COALESCE(SUM(CASE WHEN is_exploration=1 THEN 1 ELSE 0 END),0) ex "
            "FROM ledger_entries WHERE ledger_version=? AND batch_no=?",
            (row["ledger_version"], bno)).fetchone()
        ok = (abs(agg["s"] - row["budget_consumed"]) < 1e-9
              and agg["n"] == row["item_count"]
              and agg["ex"] == row["exploration_count"]
              and abs(row["budget_remaining"] - (row["budget_total"] - row["budget_consumed"])) < 1e-9)
        # 与 batch_lists.json 逐项一致
        _, ab = batch_by_no(artifacts, bno)
        json_ids = [it["material_id"] for it in ab["items"]]
        db_ids = [r["material_id"] for r in conn.execute(
            "SELECT material_id FROM ledger_entries WHERE ledger_version=? AND batch_no=? ORDER BY seq",
            (row["ledger_version"], bno))]
        ok = ok and json_ids == db_ids
        if not ok:
            db_checks_ok = False
            db_detail.append(bno)
    check("SQLite 账目累加与批次清单逐项对得上", db_checks_ok, ",".join(db_detail))

    # 覆盖快照行数 = 接受批次数 * 节点数
    n_accepted = conn.execute("SELECT COUNT(*) FROM batch_ledger WHERE status='ACCEPTED'").fetchone()[0]
    snap_n = conn.execute("SELECT COUNT(*) FROM coverage_snapshot").fetchone()[0]
    check("覆盖快照按批次×节点完整写入", snap_n == n_accepted * len(TREE_ORDER),
          f"snap={snap_n}, expected={n_accepted * len(TREE_ORDER)}")

    # 业务异常码齐全且带批次号
    exc_rows = [dict(r) for r in conn.execute("SELECT * FROM exceptions")]
    codes_present = {r["business_code"] for r in exc_rows}
    expected_codes = {e["expect_code"] for e in data["edges"]} | \
        {"E_BUDGET_ZERO", "E_BUDGET_NEGATIVE"}
    check("八类业务码全部落账且带批次号", expected_codes <= codes_present
          and all(r["batch_no"] for r in exc_rows),
          f"codes={sorted(codes_present)}")
    edge_map = {e["expect_code"]: e for e in data["edges"]}
    fault_exc = [r for r in exc_rows if r["batch_no"] == "FAULT-B01"]
    fault_codes = {r["business_code"] for r in fault_exc}
    check("异常混批：5 条边缘样本的预期码全部命中且好材料照常入选",
          {e["expect_code"] for e in data["edges"]} <= fault_codes
          and batch_by_no(artifacts, "FAULT-B01")[1]["candidate_count"] == 57
          and batch_by_no(artifacts, "FAULT-B01")[1]["item_count"] == 24,
          f"fault_codes={sorted(fault_codes)}")

    # ------------------------------------------------------------------
    # 5) 预算边界与覆盖曲线性质
    # ------------------------------------------------------------------
    _, e00 = batch_by_no(artifacts, "EDGE-B00")
    _, en1 = batch_by_no(artifacts, "EDGE-BN1")
    _, e01 = batch_by_no(artifacts, "EDGE-B01")
    check("零预算/负预算批次被业务码拒绝并写账目",
          e00["status"] == "REJECTED" and e00["reject_code"] == "E_BUDGET_ZERO"
          and en1["status"] == "REJECTED" and en1["reject_code"] == "E_BUDGET_NEGATIVE"
          and e01["status"] == "ACCEPTED" and e01["budget_consumed"] == 2)
    tight = replay_by_scenario["TIGHT"]
    tight_final = tight[-1]
    uncovered_leaf = {nid for nid, c in tight_final["coverage"].items()
                      if NODES[nid].level == 2 and c["exposed_distinct"] == 0}
    check("紧预算边界：6 批×1 额度后 7 个细类未覆盖（含分数门槛与预算两类归因）",
          len(uncovered_leaf) == 7 and {"GLASS_C", "GLASS_E", "BASALT_CHOP"} <= uncovered_leaf,
          f"uncovered={sorted(uncovered_leaf)}")
    # 覆盖率累计单调不减（按场景/节点）
    monotonic = True
    for sc in data["scenarios"]:
        rb = replay_by_scenario[sc["scenario_id"]]
        series: dict[str, list[int]] = {}
        for b in rb:
            if b["status"] != "ACCEPTED":
                continue
            for nid, c in b["coverage"].items():
                series.setdefault(nid, []).append(c["exposed_distinct"])
        for nid, vals in series.items():
            if any(vals[i + 1] < vals[i] for i in range(len(vals) - 1)):
                monotonic = False
    check("层级覆盖集合只增不减、覆盖率曲线单调", monotonic)

    # 归因原因与独立规则一致
    attr_final = artifacts["attribution"]["latest"]
    tight_attr = [r for r in attr_final if r["scenario_id"] == "TIGHT"
                  and NODES[r["node_id"]].level == 2]
    cause_map = {r["node_id"]: r["cause_code"] for r in tight_attr}
    check("归因区分 LOW_SCORE_BELOW_GATE 与 BUDGET_EXHAUSTED",
          cause_map.get("GLASS_C") == "LOW_SCORE_BELOW_GATE"
          and cause_map.get("GLASS_E") == "LOW_SCORE_BELOW_GATE"
          and cause_map.get("BASALT_CHOP") == "LOW_SCORE_BELOW_GATE"
          and cause_map.get("BASALT_CONT") == "BUDGET_EXHAUSTED"
          and cause_map.get("UHMWPE_HM") is None  # 第6批已覆盖，末端无开放归因
          and cause_map.get("CARBON_PAN_LT") == "BUDGET_EXHAUSTED",
          f"causes={cause_map}")
    check("归因建议含补充标注/追加预算动作",
          any(r["action"] == "SUPPLEMENT_ANNOTATION" for r in tight_attr)
          and any(r["action"] == "ADD_BUDGET" for r in tight_attr))

    # 新策略 MAIN 末端全部 13 细类覆盖
    main_last = [b for b in artifacts["scenarios"]
                 if b["scenario_id"] == "MAIN"][0]["batches"][-1]
    main_covered = {r["node_id"] for r in main_last["coverage"]
                    if NODES[r["node_id"]].level == 2 and r["exposed_distinct"] > 0}
    check("UCB+覆盖缺口策略 MAIN 6 批覆盖全部 13 个细类层级", len(main_covered) == 13,
          f"covered={len(main_covered)}")
    baseline = artifacts["baseline_comparison"]
    base_zero = {r["node_id"] for r in baseline["node_coverage_final"]
                 if r["baseline_covered"] == 0}
    check("纯初检分基线对照复现热门层级垄断（9 个细类零覆盖）", len(base_zero) == 9,
          f"baseline_zero={sorted(base_zero)}")

    # ------------------------------------------------------------------
    # 6) 重跑一致性：两个全新临时目录结果业务内容完全一致
    # ------------------------------------------------------------------
    out_a = tmp / "run_a"; out_b = tmp / "run_b"
    art_a = run_pipeline(data_dir=DEFAULT_DATA_DIR, output_dir=str(out_a),
                         db_path=str(tmp / "a.db"), reset_db=True,
                         persist=True, write_reports=False, seed=DEFAULT_SEED)
    art_b = run_pipeline(data_dir=DEFAULT_DATA_DIR, output_dir=str(out_b),
                         db_path=str(tmp / "b.db"), reset_db=True,
                         persist=True, write_reports=False, seed=DEFAULT_SEED)

    def canonical_blob(art):
        keep = {k: v for k, v in art.items() if k not in
                ("report_paths", "db_path", "ledger_version")}
        return json.dumps(keep, ensure_ascii=False, sort_keys=True, default=str)

    check("独立重跑业务结果完全一致（分数/选择/账目/覆盖/归因）",
          canonical_blob(art_a) == canonical_blob(art_b))

    # SQLite 业务表内容跨库一致（去掉版本号/run 行）
    def db_business_dump(path):
        c = sqlite3.connect(path)
        c.row_factory = sqlite3.Row
        dump = {}
        for table in ("batch_ledger", "ledger_entries", "exceptions",
                      "coverage_snapshot", "attribution", "exposure_members"):
            rows = [dict(r) for r in c.execute(f"SELECT * FROM {table} ORDER BY 1,2,3,4")]
            for r in rows:
                r.pop("ledger_version", None)
            dump[table] = rows
        c.close()
        return json.dumps(dump, ensure_ascii=False, sort_keys=True, default=str)
    check("两次重跑 SQLite 业务表内容一致",
          db_business_dump(str(tmp / "a.db")) == db_business_dump(str(tmp / "b.db")))

    # ------------------------------------------------------------------
    # 7) 版本化快照替换与旧快照失效识别
    # ------------------------------------------------------------------
    db_v = str(tmp / "version.db")
    run_pipeline(data_dir=DEFAULT_DATA_DIR, output_dir=str(tmp / "v1out"),
                 db_path=db_v, reset_db=True, persist=True, write_reports=False)
    run_pipeline(data_dir=DEFAULT_DATA_DIR, output_dir=str(tmp / "v2out"),
                 db_path=db_v, reset_db=False, persist=True, write_reports=False)
    conn_v = sqlite3.connect(db_v)
    conn_v.row_factory = sqlite3.Row
    versions = [r[0] for r in conn_v.execute("SELECT ledger_version FROM runs ORDER BY 1")]
    stale = [dict(r) for r in conn_v.execute("SELECT * FROM v_stale_coverage")]
    cur_main = conn_v.execute(
        "SELECT current_ledger_version FROM snapshot_versions WHERE batch_no='MAIN-B01'").fetchone()[0]
    snap_versions_main = [r[0] for r in conn_v.execute(
        "SELECT DISTINCT ledger_version FROM coverage_snapshot WHERE batch_no='MAIN-B01' ORDER BY 1")]
    stale_versions = {r["stale_version"] for r in stale}
    check("同库重跑产生新版本且旧快照被识别失效",
          versions == [1, 2] and cur_main == 2 and snap_versions_main == [1, 2]
          and stale_versions == {1} and len(stale) > 0,
          f"versions={versions} stale_rows={len(stale)}")
    # storage 层查询同样能识别
    conn_s = storage.connect(db_v)
    check("storage.stale_snapshots 与覆盖曲线当前版本查询可用",
          len(storage.stale_snapshots(conn_s)) == len(stale)
          and all(r["ledger_version"] == 2 for r in storage.coverage_series(
              conn_s, "BASALT_CONT", scenario_id="MAIN")))
    conn_s.close()
    conn_v.close()

    # ------------------------------------------------------------------
    # 汇总
    # ------------------------------------------------------------------
    passed = sum(1 for _, ok, _ in CHECKS if ok)
    failed = len(CHECKS) - passed
    report = {
        "seed": DEFAULT_SEED,
        "total_checks": len(CHECKS),
        "passed": passed,
        "failed": failed,
        "checks": [{"name": n, "passed": ok, "detail": d} for n, ok, d in CHECKS],
    }
    report_path = OUTPUT_DIR / "verification_report.json"
    with open(report_path, "w", encoding="utf-8") as h:
        json.dump(report, h, ensure_ascii=False, indent=2)
    shutil.rmtree(tmp, ignore_errors=True)
    print("\n" + "=" * 72)
    print(f"验收结果：{passed}/{len(CHECKS)} 通过，失败 {failed}")
    print(f"验收报告：{report_path}")
    shutil.rmtree(tmp, ignore_errors=True)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
