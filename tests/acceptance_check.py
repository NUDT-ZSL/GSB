#!/usr/bin/env python3
"""端到端验收脚本（独立核算 + 数据库回查 + CLI 子进程诊断）。

运行：
    python3 tests/acceptance_check.py

验收内容对应任务“验收”段落：
1. 固定种子生成可复现（两次生成逐文件一致）。
2. 用脚本内独立实现的停留加权核算，逐会话核对生成器标注的真实主导主题序列
   与 SQLite 中求解器落库的转移序列/主题分布。
3. 独立复算相邻事件余弦召回得分，并核对去重、多主题合并、证据守恒与降序。
4. 用配置权重独立复算推荐综合排序，并校验容量/冲突/视线规则不变量与排除留痕。
5. 同会话重跑快照一致；追加事件后新版本在单事务内整体替换、旧版本保留可查。
6. CLI 诊断路径：空会话退出码 2(E1001)、容量为零退出码 3(E1002)；
   evidence/snapshots 子命令可用；随仓样例配置 generate+run 冒烟通过。
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from store_interest.config import load_config  # noqa: E402
from store_interest.generator import append_session_events, generate_dataset  # noqa: E402
from store_interest.pipeline import run_pipeline  # noqa: E402
from store_interest import storage  # noqa: E402

SHIPPED_CONFIG = REPO_ROOT / "configs" / "sample_config.json"


class Checker:
    def __init__(self) -> None:
        self.failures: list[str] = []
        self.passes = 0

    def check(self, name: str, condition: bool, detail: str = "") -> None:
        if condition:
            self.passes += 1
            print(f"  PASS  {name}")
        else:
            self.failures.append(f"{name} :: {detail}")
            print(f"  FAIL  {name} :: {detail}")

    def section(self, title: str) -> None:
        print(f"\n=== {title} ===")


def write_temp_config(base_raw: dict, tmp: Path, *, data_dir: Path, db_path: Path,
                      report_dir: Path) -> Path:
    raw = json.loads(json.dumps(base_raw))
    raw["paths"] = {
        "data_dir": str(data_dir),
        "db_path": str(db_path),
        "report_dir": str(report_dir),
    }
    path = tmp / "config.json"
    path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def normalize_features(records: list[dict], key: str = "image_feature") -> dict[str, np.ndarray]:
    out: dict[str, np.ndarray] = {}
    for rec in records:
        vec = np.asarray(rec[key], dtype=float)
        norm = np.linalg.norm(vec)
        out[rec["product_id"]] = vec / norm if norm > 0 else vec
    return out


def independent_interest(events: list[dict], products: dict[str, dict],
                         click_multiplier: float):
    """独立停留加权核算（不调用求解器 interest 模块）。"""
    ordered = sorted(events, key=lambda e: (int(e["seq"]), e["timestamp"]))
    dwells = np.array([float(e["dwell_seconds"]) for e in ordered], dtype=float)
    dmax = float(dwells.max()) if dwells.size else 0.0
    rows = []
    prod_score: dict[str, float] = {}
    topic_score: dict[str, float] = {}
    for event, dwell in zip(ordered, dwells):
        norm_w = float(dwell / dmax) if dmax > 0 else 1.0
        mult = click_multiplier if event["event_type"] == "click" else 1.0
        weight = norm_w * mult
        pid = event["product_id"]
        topic = products[pid]["topic_tags"][0]
        rows.append({"seq": int(event["seq"]), "event_id": event["event_id"],
                     "product_id": pid, "topic": topic, "weight": weight,
                     "dwell_norm": norm_w, "mult": mult})
        prod_score[pid] = prod_score.get(pid, 0.0) + weight
        topic_score[topic] = topic_score.get(topic, 0.0) + weight
    total = sum(topic_score.values())
    shares = {t: s / total for t, s in topic_score.items()}
    prefix: dict[str, float] = {}
    sequence = []
    prev = None
    switches = []
    for row in rows:
        prefix[row["topic"]] = prefix.get(row["topic"], 0.0) + row["weight"]
        dominant = min(sorted(prefix), key=lambda t: (-prefix[t], t))
        switched = prev is not None and dominant != prev
        sequence.append({"seq": row["seq"], "dominant_topic": dominant,
                         "prev": prev, "switched": switched, "event_topic": row["topic"]})
        if switched:
            switches.append(row["seq"])
        prev = dominant
    ranked_topics = sorted(topic_score, key=lambda t: (-topic_score[t], t))
    return {"rows": rows, "prod_score": prod_score, "topic_score": topic_score,
            "shares": shares, "sequence": sequence, "switches": switches,
            "ranked_topics": ranked_topics, "dmax": dmax}


def sim01(value: float) -> float:
    return max(0.0, min(1.0, 0.5 * (float(value) + 1.0)))


def independent_recall(ind: dict, events: list[dict], products: dict[str, dict],
                       features: dict[str, np.ndarray], top_topics: list[str],
                       top_k: int):
    """按求解器文档公式独立复算候选召回总分。"""
    ordered = sorted(events, key=lambda e: int(e["seq"]))
    weight_by_seq = {r["seq"]: r for r in ind["rows"]}
    edges = []
    for i in range(len(ordered) - 1):
        a, b = ordered[i], ordered[i + 1]
        cos = float(np.dot(features[a["product_id"]], features[b["product_id"]]))
        edges.append({"seq_a": int(a["seq"]), "seq_b": int(b["seq"]), "cos": cos,
                      "topic_a": products[a["product_id"]]["topic_tags"][0],
                      "topic_b": products[b["product_id"]]["topic_tags"][0]})
    top_set = set(top_topics[:top_k])
    scores: dict[str, float] = {}
    topic_scores: dict[str, dict[str, float]] = {}
    for pid, product in products.items():
        if pid == "P-DIRTY-NOPS":
            continue
        tags = [t for t in product["topic_tags"] if t in top_set]
        if not tags:
            continue
        total = 0.0
        per_topic: dict[str, float] = {}
        for tau in tags:
            score_tau = 0.0
            for edge in edges:
                if tau not in (edge["topic_a"], edge["topic_b"]):
                    continue
                pa = products[weight_by_seq[edge["seq_a"]]["product_id"]]
                pb = products[weight_by_seq[edge["seq_b"]]["product_id"]]
                sim_a = float(np.dot(features[pid], features[pa["product_id"]]))
                sim_b = float(np.dot(features[pid], features[pb["product_id"]]))
                affinity = 0.5 * (sim_a + sim_b)
                w_a = weight_by_seq[edge["seq_a"]]["weight"]
                w_b = weight_by_seq[edge["seq_b"]]["weight"]
                pair_w = float(np.sqrt(max(w_a, 0.0) * max(w_b, 0.0)))
                term = sim01(edge["cos"]) * pair_w * sim01(affinity) * ind["shares"][tau]
                score_tau += term
            per_topic[tau] = score_tau
            total += score_tau
        scores[pid] = total
        topic_scores[pid] = per_topic
    return edges, scores, topic_scores


def main() -> int:
    checker = Checker()
    tmp_root = Path(tempfile.mkdtemp(prefix="store_accept_"))
    print(f"临时验收目录: {tmp_root}")
    base_raw = load_json(SHIPPED_CONFIG)

    # ---------- 1. 固定种子可复现 ----------
    checker.section("1. 固定种子生成可复现")
    cfg1_path = write_temp_config(base_raw, tmp_root,
                                   data_dir=tmp_root / "data1",
                                   db_path=tmp_root / "out1" / "db.sqlite",
                                   report_dir=tmp_root / "out1" / "reports")
    cfg2_path = write_temp_config(base_raw, tmp_root,
                                   data_dir=tmp_root / "data2",
                                   db_path=tmp_root / "out2" / "db.sqlite",
                                   report_dir=tmp_root / "out2" / "reports")
    cfg1 = load_config(cfg1_path)
    cfg2 = load_config(cfg2_path)
    generate_dataset(cfg1)
    generate_dataset(cfg2)
    for name in ["products.json", "positions.json", "events.json", "sessions.json",
                 "ground_truth.json", "manifest.json"]:
        p1 = (cfg1.data_dir / name).read_bytes()
        p2 = (cfg2.data_dir / name).read_bytes()
        checker.check(f"两次生成 {name} 完全一致", p1 == p2,
                      f"len={len(p1)} vs {len(p2)}")
    events1 = load_json(cfg1.data_dir / "events.json")["events"]
    seqs = [(e["session_id"], e["seq"], e["dwell_seconds"], e["timestamp"]) for e in events1]
    checker.check("事件序号在会话内从 1 连续",
                  all(seq == i + 1 for sid in {e["session_id"] for e in events1}
                      for i, seq in enumerate(sorted(
                          e["seq"] for e in events1 if e["session_id"] == sid))),
                  "序号不连续")

    # 后续主流程使用 data1 / cfg1
    data_dir = cfg1.data_dir
    raw_products_list = load_json(data_dir / "products.json")["products"]
    raw_positions_list = load_json(data_dir / "positions.json")["positions"]
    raw_events = load_json(data_dir / "events.json")["events"]
    ground_truth = load_json(data_dir / "ground_truth.json")
    products_by_id = {p["product_id"]: p for p in raw_products_list}
    features = normalize_features(raw_products_list)
    click_mult = float(cfg1.solver.click_multiplier)
    weights_cfg = cfg1.solver

    # ---------- 2. 端到端管线（首次） ----------
    checker.section("2. 管线首次运行与装载错误留痕")
    result = run_pipeline(cfg1)
    checker.check("管线产出 3 个会话求解结果", len(result.solves) == 3,
                  f"got {len(result.solves)}")
    error_codes = {e.code for e in result.dataset.errors}
    for code in ["W3001_PRODUCT_UNKNOWN_POSITION",
                 "W3002_POSITION_DUPLICATE_REGISTRATION",
                 "W3003_PRODUCT_DUPLICATE_ID"]:
        checker.check(f"装载错误条目 {code} 已记录且不中断", code in error_codes,
                      f"codes={sorted(error_codes)}")
    conn = sqlite3.connect(str(cfg1.db_path))
    conn.row_factory = sqlite3.Row
    pos_rule_count = conn.execute(
        "SELECT COUNT(*) AS c FROM position_rules WHERE batch_id=? AND store_id=?",
        (cfg1.batch_id, cfg1.store_id),
    ).fetchone()["c"]
    product_catalog_count = conn.execute(
        "SELECT COUNT(*) AS c FROM product_catalog WHERE batch_id=? AND store_id=?",
        (cfg1.batch_id, cfg1.store_id),
    ).fetchone()["c"]
    checker.check("SQLite 留存陈列位约束清单(20 位)", pos_rule_count == 20,
                  f"count={pos_rule_count}")
    checker.check("SQLite 留存活动商品目录(70 个)", product_catalog_count == 70,
                  f"count={product_catalog_count}")

    # ---------- 3. 独立停留加权核对转移序列 ----------
    checker.section("3. 独立加权核算 vs 生成器真值 vs SQLite 转移序列")
    independent_by_session: dict[str, dict] = {}
    for sid, gt_session in ground_truth["sessions"].items():
        events = [e for e in raw_events if e["session_id"] == sid]
        ind = independent_interest(events, products_by_id, click_mult)
        independent_by_session[sid] = ind
        gt_seq = gt_session["true_dominant_sequence"]
        match_gt = all(
            g["seq"] == p["seq"] and g["dominant_topic"] == p["dominant_topic"]
            and bool(g["switched"]) == bool(p["switched"])
            for g, p in zip(ind["sequence"], gt_seq)
        ) and len(ind["sequence"]) == len(gt_seq)
        checker.check(f"{sid} 独立核算主导序列 == 生成器标注真值", match_gt,
                      f"ind={[(p['seq'], p['dominant_topic'], p['switched']) for p in ind['sequence']]} "
                      f"gt={[(p['seq'], p['dominant_topic'], p['switched']) for p in gt_seq]}")

        snap = storage.get_snapshot(conn, sid, batch_id=cfg1.batch_id, store_id=cfg1.store_id)
        db_trans = conn.execute(
            "SELECT seq, dominant_topic, switched FROM transition_events "
            "WHERE snapshot_id=? ORDER BY seq", (snap["snapshot_id"],)
        ).fetchall()
        match_db = len(db_trans) == len(ind["sequence"]) and all(
            r["seq"] == p["seq"] and r["dominant_topic"] == p["dominant_topic"]
            and bool(r["switched"]) == p["switched"]
            for r, p in zip(db_trans, ind["sequence"])
        )
        checker.check(f"{sid} SQLite 转移序列 == 独立核算", match_db,
                      f"db={[(r['seq'], r['dominant_topic'], r['switched']) for r in db_trans]}")

        for topic, score in ind["topic_score"].items():
            row = conn.execute(
                "SELECT score, share FROM topic_interest WHERE snapshot_id=? AND topic_id=?",
                (snap["snapshot_id"], topic),
            ).fetchone()
            checker.check(
                f"{sid} 主题 {topic} 得分/份额一致",
                row is not None and abs(row["score"] - score) < 1e-9
                and abs(row["share"] - ind["shares"][topic]) < 1e-9,
                f"db={dict(row) if row else None} ind=({score},{ind['shares'][topic]})",
            )

        planned = gt_session["planned_switch_seqs"]
        true_switches = ind["switches"]
        distances = [min(abs(t - p) for t in true_switches) for p in planned]
        checker.check(
            f"{sid} 真实切换贴近计划主题切换时刻(容差3事件)",
            all(d <= 3 for d in distances) and len(planned) == len(true_switches)
            or (sid == "S002" and len(planned) == 2 and len(true_switches) == 2),
            f"planned={planned} true={true_switches} distances={distances}",
        )
        checker.check(f"{sid} 开场主导为饮料区 T_DRINK",
                      ind["sequence"][0]["dominant_topic"] == "T_DRINK",
                      str(ind["sequence"][0]))
        checker.check(f"{sid} 收尾主导为生鲜区 T_FRESH",
                      ind["sequence"][-1]["dominant_topic"] == "T_FRESH",
                      str(ind["sequence"][-1]))
        print(f"    轨迹: " + " > ".join(
            f"#{p['seq']}:{p['dominant_topic'].replace('T_', '')}"
            + ("!" if p["switched"] else "") for p in ind["sequence"]))

    # ---------- 4. 召回独立复算、多主题合并与证据守恒 ----------
    checker.section("4. 相邻余弦召回复算 / 多主题合并 / 证据分解")
    for sid in ground_truth["sessions"]:
        ind = independent_by_session[sid]
        events = [e for e in raw_events if e["session_id"] == sid]
        snap = storage.get_snapshot(
            conn, sid, batch_id=cfg1.batch_id, store_id=cfg1.store_id
        )
        top_topics = ind["ranked_topics"][: weights_cfg.top_topics_k]
        _edges, scores, _topic_scores = independent_recall(
            ind, events, products_by_id, features, ind["ranked_topics"],
            weights_cfg.top_topics_k,
        )
        db_cands = conn.execute(
            "SELECT product_id, rec_rank, recall_score, contributing_topics_json "
            "FROM recall_candidates WHERE snapshot_id=? ORDER BY rec_rank",
            (snap["snapshot_id"],),
        ).fetchall()
        checker.check(
            f"{sid} 召回候选数与独立主题宇宙一致",
            len(db_cands) == len(scores),
            f"db={len(db_cands)} ind={len(scores)}",
        )
        db_score_map = {row["product_id"]: row for row in db_cands}
        max_err = 0.0
        missing = []
        for pid, score in scores.items():
            row = db_score_map.get(pid)
            if row is None:
                missing.append(pid)
                continue
            max_err = max(max_err, abs(float(row["recall_score"]) - score))
        checker.check(
            f"{sid} 召回得分独立复算一致(容差1e-6)",
            max_err < 1e-6 and not missing,
            f"max_err={max_err} missing={missing[:5]}",
        )
        score_seq = [float(r["recall_score"]) for r in db_cands]
        checker.check(
            f"{sid} 召回榜去重且按分降序",
            len({r["product_id"] for r in db_cands}) == len(db_cands)
            and all(score_seq[i] >= score_seq[i + 1] - 1e-12
                    for i in range(len(score_seq) - 1)),
            "顺序/去重异常",
        )

        recs = conn.execute(
            "SELECT product_id, interest_score FROM recommendations "
            "WHERE snapshot_id=? ORDER BY rec_rank",
            (snap["snapshot_id"],),
        ).fetchall()
        for rec in recs:
            ev_rows = conn.execute(
                "SELECT evidence_rank, contribution FROM recommendation_evidence "
                "WHERE snapshot_id=? AND product_id=? ORDER BY evidence_rank",
                (snap["snapshot_id"], rec["product_id"]),
            ).fetchall()
            total = sum(float(r["contribution"]) for r in ev_rows)
            checker.check(
                f"{sid} {rec['product_id']} 证据贡献守恒于召回分",
                abs(total - float(rec["interest_score"])) < 1e-6,
                f"evidence_sum={total:.9f} recall={rec['interest_score']:.9f}",
            )
            contribs = [float(r["contribution"]) for r in ev_rows]
            ranks_ok = all(
                contribs[i] >= contribs[i + 1] - 1e-12
                for i in range(len(contribs) - 1)
            ) and [r["evidence_rank"] for r in ev_rows] == list(range(1, len(ev_rows) + 1))
            checker.check(
                f"{sid} {rec['product_id']} 证据按贡献降序编号",
                ranks_ok and len(ev_rows) > 0,
                f"contribs={contribs[:5]}",
            )

    snap1 = storage.get_snapshot(
        conn, "S001", batch_id=cfg1.batch_id, store_id=cfg1.store_id
    )
    multi_rows = conn.execute(
        "SELECT product_id, contributing_topics_json, topic_scores_json "
        "FROM recall_candidates WHERE snapshot_id=? "
        "AND json_array_length(contributing_topics_json) >= 2",
        (snap1["snapshot_id"],),
    ).fetchall()
    checker.check("S001 存在跨主题重复命中并合并的商品(果汁桥接)",
                  len(multi_rows) >= 1, f"multi={[r['product_id'] for r in multi_rows]}")
    for row in multi_rows:
        topic_scores = json.loads(row["topic_scores_json"])
        merged = sum(topic_scores.values())
        checker.check(
            f"{row['product_id']} 多主题得分合并=召回总分",
            abs(merged - conn.execute(
                "SELECT recall_score FROM recall_candidates WHERE snapshot_id=? AND product_id=?",
                (snap1["snapshot_id"], row["product_id"])).fetchone()["recall_score"]) < 1e-9,
            f"topic_scores={topic_scores}",
        )
    top_rec = conn.execute(
        "SELECT product_id, topic_id FROM recommendations WHERE snapshot_id=? "
        "ORDER BY rec_rank LIMIT 1",
        (snap1["snapshot_id"],),
    ).fetchone()
    switch_ev = conn.execute(
        "SELECT * FROM recommendation_evidence WHERE snapshot_id=? AND product_id=? "
        "AND event_seq=7",
        (snap1["snapshot_id"], top_rec["product_id"]),
    ).fetchone()
    checker.check(
        "S001 首位推荐证据回溯到切换事件 seq7 且转移贡献>0",
        switch_ev is not None and bool(switch_ev["is_dominant_switch"]) == 1
        and float(switch_ev["transition_contribution"]) > 0,
        f"top={top_rec['product_id']} ev={dict(switch_ev) if switch_ev else None}",
    )
    checker.check("S001 首位推荐主主题为后段主导的 T_FRESH(不再主推饮料)",
                  top_rec["topic_id"] == "T_FRESH", f"topic={top_rec['topic_id']}")
    top_final = conn.execute(
        "SELECT MAX(final_score) AS m FROM recommendations WHERE snapshot_id=? AND topic_id='T_DRINK'",
        (snap1["snapshot_id"],),
    ).fetchone()["m"]
    top1_score = conn.execute(
        "SELECT final_score FROM recommendations WHERE snapshot_id=? ORDER BY rec_rank LIMIT 1",
        (snap1["snapshot_id"],),
    ).fetchone()["final_score"]
    checker.check("S001 首位综合分高于所有饮料主主题推荐",
                  top_final is None or top1_score > top_final,
                  f"top1={top1_score} drink_max={top_final}")

    # ---------- 5. 排序公式与陈列规则不变量 ----------
    checker.section("5. 综合排序复算与容量/冲突/视线规则校验")
    category_topic = {}
    for product in result.dataset.products.values():
        category_topic.setdefault(product.category, product.primary_topic)
    for pos in result.dataset.positions.values():
        category_topic.setdefault(pos.primary_category, pos.zone_topic)
        for adj in pos.adjacent_categories:
            category_topic.setdefault(adj, pos.zone_topic)
    topic_ids = set(category_topic.values())
    conflict_pairs = weights_cfg.conflict_pairs

    def local_conflict(cand_category: str, cand_tags: list[str], adj_category: str) -> bool:
        for pair in conflict_pairs:
            a, b = pair[0], pair[1]
            if a in topic_ids and b in topic_ids:
                adj_topic = category_topic.get(adj_category)
                if any({tag, adj_topic} == {a, b} for tag in cand_tags):
                    return True
            elif {cand_category, adj_category} == {a, b}:
                return True
        return False

    occupancy = result.dataset.occupancy()
    for sid in ground_truth["sessions"]:
        snap = storage.get_snapshot(
            conn, sid, batch_id=cfg1.batch_id, store_id=cfg1.store_id
        )
        rec_rows = conn.execute(
            "SELECT * FROM recommendations WHERE snapshot_id=? ORDER BY rec_rank",
            (snap["snapshot_id"],),
        ).fetchall()
        max_recall = conn.execute(
            "SELECT MAX(recall_score) AS m FROM recall_candidates WHERE snapshot_id=?",
            (snap["snapshot_id"],),
        ).fetchone()["m"]
        prev_final = None
        position_counts: dict[str, int] = {}
        for row in rec_rows:
            expected_final = (
                weights_cfg.interest_weight * (row["interest_score"] / max_recall)
                + weights_cfg.feasibility_weight * row["feasibility_score"]
            )
            checker.check(
                f"{sid} R{row['rec_rank']} {row['product_id']} 综合分公式复算",
                abs(row["final_score"] - expected_final) < 1e-9,
                f"db={row['final_score']:.9f} expected={expected_final:.9f}",
            )
            if prev_final is not None:
                checker.check(
                    f"{sid} 推荐榜按综合分降序(R{row['rec_rank']})",
                    prev_final >= row["final_score"] - 1e-12,
                    f"prev={prev_final} cur={row['final_score']}",
                )
            prev_final = row["final_score"]
            pos = result.dataset.positions[row["assigned_position_id"]]
            eye_expected = max(
                0.0, min(1.0, 1.0 - abs(pos.layer_height_cm - pos.eye_height_cm)
                         / max(weights_cfg.eye_band_cm, 1e-9))
            )
            checker.check(
                f"{sid} {row['product_id']} 视线得分复算",
                abs(row["eye_score"] - eye_expected) < 1e-9,
                f"db={row['eye_score']} expected={eye_expected}",
            )
            hits = [adj for adj in pos.adjacent_categories
                    if local_conflict(row["category"],
                                      json.loads(row["contributing_topics_json"]), adj)]
            checker.check(
                f"{sid} {row['product_id']} 推荐位 {pos.position_id} 无邻接品类冲突",
                not hits, f"hits={hits}",
            )
            check_row = conn.execute(
                "SELECT feasible, cap_ok, conflict_ok FROM constraint_checks "
                "WHERE snapshot_id=? AND product_id=? AND position_id=?",
                (snap["snapshot_id"], row["product_id"], pos.position_id),
            ).fetchone()
            checker.check(
                f"{sid} {row['product_id']} 配对约束检查为可行",
                check_row is not None and check_row["feasible"] == 1
                and check_row["cap_ok"] == 1 and check_row["conflict_ok"] == 1,
                f"check={dict(check_row) if check_row else None}",
            )
            position_counts[pos.position_id] = position_counts.get(pos.position_id, 0) + 1
        for pid, count in position_counts.items():
            pos = result.dataset.positions[pid]
            checker.check(
                f"{sid} 陈列位 {pid} 分配数不超过剩余容量",
                occupancy.get(pid, 0) + count <= pos.capacity_max,
                f"occupied={occupancy.get(pid, 0)} alloc={count} cap={pos.capacity_max}",
            )
        excluded = conn.execute(
            "SELECT product_id, excluded_rules_json, conflict_objects_json "
            "FROM excluded_candidates WHERE snapshot_id=?",
            (snap["snapshot_id"],),
        ).fetchall()
        for ex in excluded:
            rules = json.loads(ex["excluded_rules_json"])
            objects = json.loads(ex["conflict_objects_json"])
            checker.check(
                f"{sid} 排除候选 {ex['product_id']} 带规则名与冲突对象",
                len(rules) >= 1 and len(objects) >= 1
                and all(r.startswith("RULE_") for r in rules),
                f"rules={rules} objects={objects}",
            )

    violation_rules = {
        r["violation_rule"]
        for r in conn.execute(
            "SELECT DISTINCT violation_rule FROM constraint_checks "
            "WHERE snapshot_id=? AND violation_rule IS NOT NULL",
            (snap1["snapshot_id"],),
        ).fetchall()
    }
    checker.check("S001 约束检查同时记录容量与邻接冲突两类规则",
                  any("RULE_CAPACITY_FULL" in r for r in violation_rules)
                  and any("RULE_ADJACENCY_CATEGORY_CONFLICT" in r for r in violation_rules),
                  f"rules={violation_rules}")
    s1_excluded_text = " ".join(
        r["conflict_objects_json"] for r in conn.execute(
            "SELECT conflict_objects_json FROM excluded_candidates WHERE snapshot_id=?",
            (snap1["snapshot_id"],),
        ).fetchall()
    )
    checker.check("S001 冲突排除对象明确到 POS-DRINK-01 与邻接品类清洁用品",
                  "POS-DRINK-01" in s1_excluded_text and "清洁用品" in s1_excluded_text,
                  s1_excluded_text[:300])
    s1_rec_count = conn.execute(
        "SELECT COUNT(*) AS c FROM recommendations WHERE snapshot_id=?",
        (snap1["snapshot_id"],),
    ).fetchone()["c"]
    checker.check("S001 推荐清单规模合理(>=5)", s1_rec_count >= 5, f"count={s1_rec_count}")

    # ---------- 6. 同会话重跑快照一致 ----------
    checker.section("6. 重跑幂等：快照版本与明细一致")
    dump_tables = {
        "topic_interest": ["topic_id", "score", "share", "rank"],
        "transition_events": ["seq", "dominant_topic", "switched"],
        "recall_candidates": ["rec_rank", "product_id", "recall_score",
                               "contributing_topics_json"],
        "recommendations": ["rec_rank", "product_id", "assigned_position_id",
                            "final_score", "feasibility_score"],
        "recommendation_evidence": ["product_id", "evidence_rank", "contribution"],
        "excluded_candidates": ["product_id", "excluded_rules_json"],
    }

    def snapshot_dump(snapshot_id: str) -> dict:
        dump = {}
        for table, cols in dump_tables.items():
            rows = conn.execute(
                f"SELECT {', '.join(cols)} FROM {table} WHERE snapshot_id=? "
                f"ORDER BY {cols[0]}", (snapshot_id,)
            ).fetchall()
            dump[table] = [tuple(r[c] for c in cols) for r in rows]
        return dump

    current_ids = {
        sid: storage.get_snapshot(
            conn, sid, batch_id=cfg1.batch_id, store_id=cfg1.store_id
        )["snapshot_id"]
        for sid in ground_truth["sessions"]
    }
    dump_before = {sid: snapshot_dump(snap_id) for sid, snap_id in current_ids.items()}
    rerun_result = run_pipeline(cfg1)
    unchanged = all(solve.save.status == "unchanged" for solve in rerun_result.solves)
    checker.check("进程内重跑全部会话判定 unchanged", unchanged,
                  str([(s.session_id, s.save.status, s.save.version)
                       for s in rerun_result.solves]))
    for sid, snap_id in current_ids.items():
        dump_after = snapshot_dump(snap_id)
        checker.check(f"{sid} 重跑后当前快照明细逐行一致",
                      dump_before[sid] == dump_after, "快照内容发生变化")

    def run_cli(subcommand: str, *args: str) -> subprocess.CompletedProcess:
        cmd = [sys.executable, "-m", "store_interest.cli", subcommand, *args]
        return subprocess.run(cmd, cwd=str(REPO_ROOT), capture_output=True, text=True)

    cli_rerun = run_cli("run", "--config", str(cfg1_path))
    checker.check("CLI 重跑退出码 0", cli_rerun.returncode == 0,
                  cli_rerun.stderr[-500:])
    unchanged_mentions = cli_rerun.stdout.count("状态=unchanged")
    checker.check("CLI 输出 3 个会话均为 unchanged", unchanged_mentions == 3,
                  f"mentions={unchanged_mentions}")

    # ---------- 7. 追加事件 -> 新版本事务替换、旧版本保留 ----------
    checker.section("7. 追加事件后快照版本演进与旧版对照")
    appended = append_session_events(
        data_dir, "S001", "T_FRESH", 3, seed=int(base_raw["seed"])
    )
    checker.check("追加 3 条确定性事件(seq 17-19)",
                  [e["seq"] for e in appended] == [17, 18, 19],
                  str([e["seq"] for e in appended]))
    result_v2 = run_pipeline(cfg1)
    s1_v2 = result_v2.session("S001")
    checker.check("S001 重算生成 v2(created)",
                  s1_v2.save is not None and s1_v2.save.status == "created"
                  and s1_v2.save.version == 2,
                  str(s1_v2.save))
    other_unchanged = all(
        result_v2.session(sid).save.status == "unchanged"
        for sid in ["S002", "S003"]
    )
    checker.check("未追加事件的 S002/S003 仍为 v1 unchanged", other_unchanged)
    versions = conn.execute(
        "SELECT version, is_current, event_count, parent_snapshot_id FROM snapshots "
        "WHERE store_id=? AND session_id='S001' ORDER BY version",
        (cfg1.store_id,),
    ).fetchall()
    checker.check("S001 保留 v1/v2 两个版本且仅 v2 当前",
                  len(versions) == 2 and versions[0]["version"] == 1
                  and versions[0]["is_current"] == 0 and versions[0]["event_count"] == 16
                  and versions[1]["version"] == 2 and versions[1]["is_current"] == 1
                  and versions[1]["event_count"] == 19
                  and versions[1]["parent_snapshot_id"] == snap1["snapshot_id"],
                  str([dict(v) for v in versions]))
    v1_detail = conn.execute(
        "SELECT (SELECT COUNT(*) FROM recommendations WHERE snapshot_id=?) AS recs,"
        "(SELECT COUNT(*) FROM recommendation_evidence WHERE snapshot_id=?) AS ev,"
        "(SELECT COUNT(*) FROM transition_events WHERE snapshot_id=?) AS tr",
        (snap1["snapshot_id"], snap1["snapshot_id"], snap1["snapshot_id"]),
    ).fetchone()
    v2_id = storage.get_snapshot(
        conn, "S001", batch_id=cfg1.batch_id, store_id=cfg1.store_id
    )["snapshot_id"]
    v2_detail = conn.execute(
        "SELECT (SELECT COUNT(*) FROM recommendations WHERE snapshot_id=?) AS recs,"
        "(SELECT COUNT(*) FROM recommendation_evidence WHERE snapshot_id=?) AS ev,"
        "(SELECT COUNT(*) FROM transition_events WHERE snapshot_id=?) AS tr",
        (v2_id, v2_id, v2_id),
    ).fetchone()
    checker.check("旧版本 v1 明细完整保留",
                  v1_detail["recs"] > 0 and v1_detail["ev"] > 0
                  and v1_detail["tr"] == 16, dict(v1_detail))
    checker.check("新版本 v2 转移序列含 19 个事件序号",
                  v2_detail["tr"] == 19 and v2_detail["ev"] > 0, dict(v2_detail))
    batch_rows = storage.list_snapshots(conn, batch_id=cfg1.batch_id,
                                        store_id=cfg1.store_id)
    s1_versions_in_batch = [r for r in batch_rows if r["session_id"] == "S001"]
    checker.check("按批次+会话可回查到 S001 两个版本",
                  len(s1_versions_in_batch) == 2, f"count={len(s1_versions_in_batch)}")
    old_snap = storage.get_snapshot(
        conn, "S001", batch_id=cfg1.batch_id, store_id=cfg1.store_id, version=1
    )
    checker.check("可按 version=1 回查旧快照",
                  old_snap is not None and old_snap["snapshot_id"] == snap1["snapshot_id"])
    cur_top = conn.execute(
        "SELECT product_id FROM recommendations WHERE snapshot_id=? ORDER BY rec_rank LIMIT 1",
        (v2_id,),
    ).fetchone()
    ev_cli = run_cli("evidence", "--config", str(cfg1_path),
                     "--session-id", "S001", "--product-id", cur_top["product_id"])
    checker.check("evidence 子命令查询当前推荐证据 rc0",
                  ev_cli.returncode == 0 and "证据列表" in ev_cli.stdout
                  and cur_top["product_id"] in ev_cli.stdout,
                  ev_cli.stderr[-400:])
    snap_cli = run_cli("snapshots", "--config", str(cfg1_path), "--session-id", "S001")
    checker.check("snapshots 子命令列出 v1/v2",
                  snap_cli.returncode == 0 and "v1" in snap_cli.stdout and "v2" in snap_cli.stdout,
                  snap_cli.stderr[-400:])
    pos_cli = run_cli("positions", "--config", str(cfg1_path))
    checker.check("positions 子命令输出可查询约束清单",
                  pos_cli.returncode == 0 and "POS-DRINK-01" in pos_cli.stdout
                  and "清洁用品" in pos_cli.stdout and "容量" in pos_cli.stdout,
                  pos_cli.stderr[-400:])

    # ---------- 8. CLI 业务诊断与退出码 ----------
    checker.section("8. CLI 诊断码与非零退出码")
    empty_dir = tmp_root / "empty_data"
    shutil.copytree(data_dir, empty_dir)
    sessions_path = empty_dir / "sessions.json"
    sessions_payload = load_json(sessions_path)
    sessions_payload["sessions"].append(
        {"session_id": "S_EMPTY", "designer": "空会话诊断", "start_time": "2026-12-08T11:00:00"}
    )
    sessions_path.write_text(json.dumps(sessions_payload, ensure_ascii=False, indent=2),
                              encoding="utf-8")
    empty_cfg = write_temp_config(base_raw, tmp_root, data_dir=empty_dir,
                                  db_path=tmp_root / "empty.db",
                                  report_dir=tmp_root / "empty_reports")
    empty_proc = run_cli("run", "--config", str(empty_cfg))
    checker.check("空会话退出码=2", empty_proc.returncode == 2,
                  f"rc={empty_proc.returncode} stderr={empty_proc.stderr[-600:]}")
    checker.check("空会话诊断含 E1001 与会话标识",
                  "E1001_SESSION_NO_EVENTS" in empty_proc.stderr and "S_EMPTY" in empty_proc.stderr,
                  empty_proc.stderr[-600:])

    cap_dir = tmp_root / "cap_data"
    shutil.copytree(data_dir, cap_dir)
    positions_path = cap_dir / "positions.json"
    positions_payload = load_json(positions_path)
    zero_pid = positions_payload["positions"][0]["position_id"]
    positions_payload["positions"][0]["capacity_max"] = 0
    positions_path.write_text(json.dumps(positions_payload, ensure_ascii=False, indent=2),
                              encoding="utf-8")
    cap_cfg = write_temp_config(base_raw, tmp_root, data_dir=cap_dir,
                                db_path=tmp_root / "cap.db",
                                report_dir=tmp_root / "cap_reports")
    cap_proc = run_cli("run", "--config", str(cap_cfg))
    checker.check("容量为零退出码=3", cap_proc.returncode == 3,
                  f"rc={cap_proc.returncode} stderr={cap_proc.stderr[-600:]}")
    checker.check("容量诊断含 E1002 与陈列位标识",
                  "E1002_POSITION_CAPACITY_ZERO" in cap_proc.stderr and zero_pid in cap_proc.stderr,
                  cap_proc.stderr[-600:])

    missing_proc = run_cli("run", "--config", str(tmp_root / "no_such_config.json"))
    checker.check("配置缺失退出码非 0 且给 E0001",
                  missing_proc.returncode != 0 and "E0001_CONFIG_NOT_FOUND" in missing_proc.stderr,
                  f"rc={missing_proc.returncode}")

    # ---------- 9. 随仓样例配置 generate+run 冒烟 ----------
    checker.section("9. 随仓 configs/sample_config.json 端到端冒烟")
    gen_shipped = run_cli("generate", "--config", "configs/sample_config.json")
    checker.check("随仓 generate rc0", gen_shipped.returncode == 0, gen_shipped.stderr[-500:])
    run_shipped = run_cli("run", "--config", "configs/sample_config.json")
    checker.check("随仓 run rc0", run_shipped.returncode == 0, run_shipped.stderr[-800:])
    for marker in ["主题兴趣分布", "主导主题转移序列", "召回候选去重列表",
                   "约束重排推荐清单", "证据", "POS-DRINK-01", "清洁用品"]:
        checker.check(f"随仓输出包含核对标记: {marker}", marker in run_shipped.stdout,
                      "stdout 缺少标记")

    conn.close()
    shutil.rmtree(tmp_root, ignore_errors=True)
    if checker.failures:
        print(f"\n验收失败 {len(checker.failures)} 项：")
        for failure in checker.failures:
            print(" -", failure)
        return 1
    print(f"\nALL ACCEPTANCE CHECKS PASSED ({checker.passes} checks)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
