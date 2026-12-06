#!/usr/bin/env python3
"""独立验收脚本（不导入 swimret 包，仅用标准库）。

复算内容：
1. 以 data/swim_queries.json 的人工等级 + output/rankings.json 的排序账目，
   独立重算 Precision@k/Recall@k/Hit@k/MRR/NDCG@k/AP@k 并与 metrics.json 比对；
2. 按文档化规则独立重算低置信查询清单（含主导字段分量）并比对；
3. 以 data/ground_truth.json 的方向配对核对 output/components.json 分量方向；
4. 独立复算等权基线、融合排序与位置变动驱动字段归因；
5. 核对 SQLite 账目与 JSON 逐字段一致；
6. 黑盒调用 CLI 验证 E_FIELD / E_QUERY / E_WEIGHT 错误码。

用法：
  python3 scripts/verify_acceptance.py                # 检查当前 output/
  python3 scripts/verify_acceptance.py --ensure-run   # 先跑一次 run 再核对
  python3 scripts/verify_acceptance.py --root /path/to/task
"""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

FIELD_ORDER = ["stroke", "cycle", "split", "cadence_turn"]
LOW_CONF_GAP = 2
METRIC_TOL = 1e-5
SCORE_TOL = 1e-6


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


class Reporter:
    def __init__(self):
        self.checks = []

    def check(self, check_id: str, passed: bool, details=None):
        self.checks.append({"check_id": check_id, "passed": bool(passed),
                            "details": details or {}})
        print(f"[{'PASS' if passed else 'FAIL'}] {check_id}")
        if not passed:
            print("       ", json.dumps(details, ensure_ascii=False)[:1200])

    def summary(self):
        failed = [c["check_id"] for c in self.checks if not c["passed"]]
        return {"passed": not failed, "total": len(self.checks),
                "passed_count": sum(c["passed"] for c in self.checks),
                "failed": failed}


def dcg(grades, k):
    return sum(((2 ** g) - 1) / math.log2(rank + 1)
               for rank, g in enumerate(grades[:k], start=1))


def recompute_metrics(labels, order, k, rel_thresh=1):
    k = max(1, min(int(k), len(order)))
    grades = [int(labels.get(cid, 0)) for cid in order]
    top = grades[:k]
    rel_total = sum(1 for g in labels.values() if int(g) >= rel_thresh)
    top_rel = sum(1 for g in top if g >= rel_thresh)
    first_rel = next((i + 1 for i, g in enumerate(grades) if g >= rel_thresh), None)
    idcg = dcg(sorted((int(g) for g in labels.values()), reverse=True), k)
    ap_hits = 0
    ap_sum = 0.0
    for rank, g in enumerate(top, start=1):
        if g >= rel_thresh:
            ap_hits += 1
            ap_sum += ap_hits / rank
    return {
        "k": k,
        "precision_at_k": round(top_rel / k, 6),
        "recall_at_k": round(top_rel / rel_total, 6) if rel_total else 0.0,
        "hit_at_k": round(1.0 if top_rel else 0.0, 6),
        "mrr": round(1.0 / first_rel if first_rel else 0.0, 6),
        "ndcg_at_k": round(dcg(grades, k) / idcg if idcg else 0.0, 6),
        "ap_at_k": round(ap_sum / rel_total if rel_total else 0.0, 6),
    }


def recompute_low_conf(qid, raw_text, labels, order, clip_comp, weight_rows, k):
    if not labels or not order:
        return None
    top1 = order[0]
    g1 = int(labels.get(top1, 0))
    best = max(int(g) for g in labels.values())
    gap = best - g1
    first_rel = next((i + 1 for i, cid in enumerate(order)
                      if int(labels.get(cid, 0)) >= 1), None)
    reasons = []
    if gap >= LOW_CONF_GAP:
        reasons.append("grade_gap")
    if first_rel is None or first_rel > k:
        reasons.append("no_relevant_in_topk")
    if not reasons:
        return None
    wmap = {r["field"]: float(r["weight"]) for r in weight_rows}
    dominant = max(FIELD_ORDER, key=lambda f: wmap.get(f, 0.0))
    return {"query_id": qid, "top1_clip_id": top1, "top1_grade": g1,
            "best_grade": best, "grade_gap": gap, "reasons": reasons,
            "dominant_field": dominant,
            "dominant_component_top1": clip_comp[top1]["scores"][dominant]}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--ensure-run", action="store_true")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    data_dir = root / "data"
    out_dir = root / "output"
    reporter = Reporter()

    if args.ensure_run:
        proc = subprocess.run([sys.executable, str(root / "swim_search.py"), "run",
                               "--data-dir", str(data_dir), "--out-dir", str(out_dir)],
                              cwd=str(root), capture_output=True, text=True, timeout=600)
        if proc.returncode != 0:
            print(proc.stdout[-2000:])
            print(proc.stderr[-3000:])
            return 2

    required_accounts = ["metrics.json", "rankings.json", "weights.json", "components.json",
                          "normalization_report.json", "swim_retrieval.sqlite3"]
    missing = [name for name in required_accounts if not (out_dir / name).exists()]
    if missing:
        print(json.dumps({"passed": False,
                          "error": "missing_accounts",
                          "missing": missing,
                          "hint": "先运行 `python3 swim_search.py run`，或使用 "
                                  "`python3 scripts/verify_acceptance.py --ensure-run`"},
                         ensure_ascii=False, indent=2))
        return 2

    queries_doc = load_json(data_dir / "swim_queries.json")
    truth_doc = load_json(data_dir / "ground_truth.json")
    clips_doc = load_json(data_dir / "swim_clips.json")
    metrics_doc = load_json(out_dir / "metrics.json")
    rankings_doc = load_json(out_dir / "rankings.json")
    weights_doc = load_json(out_dir / "weights.json")
    components_doc = load_json(out_dir / "components.json")
    norm_report = load_json(out_dir / "normalization_report.json")

    # 0) 数据集与清单哈希一致
    manifest = load_json(data_dir / "generation_manifest.json")
    import hashlib
    hash_ok = True
    hash_detail = {}
    for name, meta in manifest["files"].items():
        actual = hashlib.sha256((data_dir / name).read_bytes()).hexdigest()
        hash_detail[name] = actual == meta["sha256"]
        hash_ok &= actual == meta["sha256"]
    reporter.check("dataset_manifest_hashes", hash_ok, hash_detail)
    reporter.check("dataset_shape",
                   clips_doc["clip_count"] == len(clips_doc["clips"]) == 56 and
                   len(queries_doc["queries"]) == 18,
                   {"clips": len(clips_doc["clips"]), "queries": len(queries_doc["queries"])})

    # 1) 指标独立复算
    metric_failures = []
    lc_recomputed = {}
    lc_persisted = {item["query_id"]: item for item in metrics_doc["low_confidence_queries"]}
    for entry in queries_doc["queries"]:
        qid = entry["query_id"]
        labels = entry.get("labels")
        ranking = rankings_doc["queries"].get(qid)
        row = next((r for r in metrics_doc["per_query"] if r["query_id"] == qid), None)
        if not labels:
            if row and row["evaluated"]:
                metric_failures.append({"qid": qid, "reason": "unlabeled_but_evaluated"})
            continue
        if not ranking or not row or not row["metrics"]:
            metric_failures.append({"qid": qid, "reason": "missing_account"})
            continue
        order = [r["clip_id"] for r in ranking["ranking"]]
        k = ranking["top_k_policy"]["effective"]
        recomputed = recompute_metrics(labels, order, k)
        for key, value in recomputed.items():
            if isinstance(value, float) and abs(value - float(row["metrics"][key])) > METRIC_TOL:
                metric_failures.append({"qid": qid, "metric": key, "recomputed": value,
                                        "persisted": row["metrics"][key]})
        clip_comp = {c["clip_id"]: c for c in components_doc["queries"][qid]["clip_components"]}
        lc = recompute_low_conf(qid, entry["raw_text"], labels, order, clip_comp,
                                 weights_doc["queries"][qid]["weights"], k)
        if lc:
            lc_recomputed[qid] = lc
    reporter.check("metrics_independent_recompute", not metric_failures,
                    {"failures": metric_failures[:15]})

    # 2) 低置信清单复算
    lc_failures = []
    if set(lc_recomputed) != set(lc_persisted):
        lc_failures.append({"recomputed_ids": sorted(lc_recomputed),
                            "persisted_ids": sorted(lc_persisted)})
    for qid, lc in lc_recomputed.items():
        persisted = lc_persisted.get(qid)
        if not persisted:
            continue
        for key in ("top1_clip_id", "top1_grade", "best_grade", "grade_gap",
                    "dominant_field", "dominant_component_top1"):
            if lc[key] != persisted.get(key):
                lc_failures.append({"qid": qid, "key": key, "recomputed": lc[key],
                                    "persisted": persisted.get(key)})
        if "dominant_field" not in persisted or persisted.get("dominant_component_top1") is None:
            lc_failures.append({"qid": qid, "reason": "missing_dominant_component_payload"})
    reporter.check("low_confidence_list_independent_recompute", not lc_failures,
                    {"failures": lc_failures, "low_conf_ids": sorted(lc_recomputed)})

    # 3) 分量方向真值核对
    dir_failures = []
    for pair in truth_doc["direction_pairs"]:
        qid = pair["query_id"]
        bundle = components_doc["queries"][qid]
        matrix = bundle["scores_matrix"]
        field = pair["channel"]
        pos = matrix[field][bundle["clip_ids"].index(pair["positive_clip_id"])]
        neg = matrix[field][bundle["clip_ids"].index(pair["negative_clip_id"])]
        margin = 0.0 if pair["subfield"] == "turn" else 0.15
        if pos - neg < margin:
            dir_failures.append({"pair": pair["pair_id"], "qid": qid, "field": field,
                                 "positive": pos, "negative": neg})
    reporter.check("component_direction_vs_generator_truth", not dir_failures,
                    {"failures": dir_failures, "pairs": len(truth_doc["direction_pairs"])})

    # 3b) 挑战场景：头名误导片段必须正是 ground_truth 登记的片段
    challenge_failures = []
    for challenge in truth_doc["challenges"]:
        qid = challenge["query_id"]
        top1 = rankings_doc["queries"][qid]["ranking"][0]["clip_id"]
        if top1 != challenge["misleading_rank1_clip_id"]:
            challenge_failures.append({"qid": qid, "top1": top1,
                                       "expected": challenge["misleading_rank1_clip_id"]})
    reporter.check("low_confidence_challenge_scenarios_reproduced", not challenge_failures,
                    {"failures": challenge_failures})

    # 4) 排序与驱动归因独立复算
    rank_failures = []
    shift_checked = 0
    for qid, waccount in weights_doc["queries"].items():
        if waccount.get("status") == "E_WEIGHT":
            continue
        wmap = waccount["weight_map"]
        if abs(sum(wmap.values()) - 1.0) > 1e-8 or any(w < 0 for w in wmap.values()):
            rank_failures.append({"qid": qid, "reason": "weights_not_normalized"})
        bundle = components_doc["queries"][qid]
        matrix = bundle["scores_matrix"]
        ids = bundle["clip_ids"]
        eq_order = sorted(ids, key=lambda cid: (
            -sum(matrix[f][ids.index(cid)] for f in FIELD_ORDER) / 4.0, cid))
        fused = []
        for cid in ids:
            idx = ids.index(cid)
            total = sum(wmap[f] * matrix[f][idx] for f in FIELD_ORDER)
            fused.append((cid, total))
        fused.sort(key=lambda item: (-item[1], item[0]))
        fused_order_ids = [cid for cid, _ in fused]
        persisted = rankings_doc["queries"][qid]
        if eq_order != persisted["equal_weight_ranking"]:
            rank_failures.append({"qid": qid, "reason": "equal_baseline_order"})
        if fused_order_ids != [r["clip_id"] for r in persisted["ranking"]]:
            rank_failures.append({"qid": qid, "reason": "fused_order"})
        for persisted_row, (cid, total) in zip(persisted["ranking"], fused):
            if abs(persisted_row["total_score"] - round(total, 8)) > SCORE_TOL:
                rank_failures.append({"qid": qid, "clip": cid, "reason": "total_score"})
        eq_rank = {cid: i + 1 for i, cid in enumerate(eq_order)}
        expected_shifts = []
        active_fields = [f for f in FIELD_ORDER
                         if bundle["provenance"].get(f, {}).get("active")] or FIELD_ORDER
        for rank, (cid, _) in enumerate(fused, start=1):
            if rank == eq_rank[cid]:
                continue
            deltas = {f: abs((wmap[f] - 0.25) * matrix[f][ids.index(cid)]) for f in FIELD_ORDER}
            driver = max(active_fields, key=lambda f: deltas[f])
            expected_shifts.append((cid, driver))
        persisted_shifts = [(s["clip_id"], s["driver_field"]) for s in persisted["shifts"]]
        shift_checked += len(expected_shifts)
        if sorted(expected_shifts) != sorted(persisted_shifts):
            rank_failures.append({"qid": qid, "reason": "shift_attribution",
                                  "expected": expected_shifts, "persisted": persisted_shifts})
        for shift in persisted["shifts"]:
            cid = shift["clip_id"]
            idx = ids.index(cid)
            driver = shift["driver_field"]
            expected_delta = (wmap[driver] - 0.25) * matrix[driver][idx]
            if abs(shift["driver_component"] - matrix[driver][idx]) > 1e-6:
                rank_failures.append({"qid": qid, "clip": cid, "reason": "driver_component"})
            if abs(shift["driver_component_delta_vs_equal_weighting"] - round(expected_delta, 8)) > 1e-6:
                rank_failures.append({"qid": qid, "clip": cid, "reason": "driver_delta"})
        policy = persisted["top_k_policy"]
        n = len(ids)
        if policy["effective"] != min(policy["resolved_requested"], n):
            rank_failures.append({"qid": qid, "reason": "topk_policy_effective"})
        if policy["requested"] == 5 and policy["effective"] != 5:
            rank_failures.append({"qid": qid, "reason": "default_topk_not_5"})
    reporter.check("ranking_and_driver_attribution_independent", not rank_failures,
                    {"failures": rank_failures[:15], "shift_records_checked": shift_checked})

    # 4b) 权重公式独立复算：直接用权重表公布的两项来源数值
    #     coverage（6dp）与 stability_variance（10dp）按声明公式重算并归一
    weight_formula_failures = []
    variance_reference = 0.002
    for qid, waccount in weights_doc["queries"].items():
        if waccount.get("status") == "E_WEIGHT":
            continue
        rows_by_field = {row["field"]: row for row in waccount["weights"]}
        raw = {}
        for field in FIELD_ORDER:
            row = rows_by_field[field]
            coverage = float(row["coverage"])
            variance = float(row["stability_variance"] or 0.0)
            stability_factor = 1.0 / (1.0 + variance / variance_reference)
            raw[field] = coverage * stability_factor
        total_raw = sum(raw.values())
        if total_raw <= 1e-12:
            weight_formula_failures.append({"qid": qid, "reason": "E_WEIGHT_expected"})
            continue
        recomputed_w = {field: raw[field] / total_raw for field in FIELD_ORDER}
        for field, persisted_w in waccount["weight_map"].items():
            if abs(recomputed_w[field] - float(persisted_w)) > 1e-8:
                weight_formula_failures.append({"qid": qid, "field": field,
                                                "recomputed": recomputed_w[field],
                                                "persisted": persisted_w})
    reporter.check("weights_formula_independent_recompute", not weight_formula_failures,
                    {"failures": weight_formula_failures[:15]})

    # 5) 归一账目完整性
    norm_failures = []
    for clip in norm_report["clips"]:
        for field in ("stroke", "cycle", "split", "cadence", "turn"):
            if field not in clip["sources"]:
                norm_failures.append({"clip": clip["clip_id"], "missing_source": field})
        if not clip["traces"]:
            norm_failures.append({"clip": clip["clip_id"], "missing_traces": True})
        record = clip["normalized"]
        for missing_field in record["missing_fields"]:
            if missing_field == "cadence" and record["cadence"] != None:  # noqa: E711
                norm_failures.append({"clip": clip["clip_id"], "reason": "missing_cadence_is_zero"})
            if missing_field == "turn" and record["turn"] is not None:
                norm_failures.append({"clip": clip["clip_id"], "reason": "missing_turn_not_null"})
    reporter.check("normalization_traces_and_missing_markers", not norm_failures,
                    {"failures": norm_failures[:10], "clips": len(norm_report["clips"])})

    # 6) SQLite 回读一致
    db_failures = []
    db_path = out_dir / "swim_retrieval.sqlite3"
    if db_path.exists():
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        try:
            for qid, waccount in weights_doc["queries"].items():
                db_weights = {r["field"]: r["weight"] for r in conn.execute(
                    "SELECT field, weight FROM weight_rows WHERE query_id=?", (qid,))}
                for field, weight in waccount.get("weight_map", {}).items():
                    if field not in db_weights or abs(db_weights[field] - weight) > 1e-9:
                        db_failures.append({"qid": qid, "field": field, "reason": "weight"})
                db_order = [r["clip_id"] for r in conn.execute(
                    "SELECT clip_id FROM ranking_rows WHERE query_id=? ORDER BY rank", (qid,))]
                json_order = [r["clip_id"] for r in rankings_doc["queries"][qid]["ranking"]]
                if db_order != json_order:
                    db_failures.append({"qid": qid, "reason": "ranking_order"})
                for row in conn.execute(
                        "SELECT clip_id, stroke, cycle, split, cadence_turn FROM component_scores "
                        "WHERE query_id=? ORDER BY ord", (qid,)):
                    clip = next(c for c in components_doc["queries"][qid]["clip_components"]
                                if c["clip_id"] == row["clip_id"])
                    for col, field in (("stroke", "stroke"), ("cycle", "cycle"),
                                       ("split", "split"), ("cadence_turn", "cadence_turn")):
                        if abs(row[col] - clip["scores"][field]) > 1e-9:
                            db_failures.append({"qid": qid, "clip": row["clip_id"], "field": field})
                db_metrics = conn.execute(
                    "SELECT metrics_json, low_confidence FROM query_metrics WHERE query_id=?",
                    (qid,)).fetchone()
                json_row = next(r for r in metrics_doc["per_query"] if r["query_id"] == qid)
                if json_row["metrics"] is None:
                    if db_metrics["metrics_json"] is not None:
                        db_failures.append({"qid": qid, "reason": "metrics_should_be_null"})
                else:
                    db_m = json.loads(db_metrics["metrics_json"])
                    for key, value in json_row["metrics"].items():
                        if isinstance(value, float) and abs(db_m[key] - value) > 1e-9:
                            db_failures.append({"qid": qid, "metric": key})
        finally:
            conn.close()
    else:
        db_failures.append({"reason": "sqlite_db_missing"})
    reporter.check("sqlite_accounts_match_json", not db_failures, {"failures": db_failures[:15]})

    # 7) CLI 错误码黑盒
    cli_failures = []
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        bad = root / "tests" / "fixtures" / "bad_clips.json"
        proc = subprocess.run([sys.executable, str(root / "swim_search.py"), "load",
                               "--input", str(bad), "--out-dir", str(tmp_path)],
                              cwd=str(root), capture_output=True, text=True)
        if proc.returncode != 3 or "E_FIELD" not in proc.stdout:
            cli_failures.append({"case": "E_FIELD", "rc": proc.returncode,
                                 "stdout": proc.stdout[-300:]})
        proc = subprocess.run([sys.executable, str(root / "swim_search.py"), "parse-query",
                               "--text", ""], cwd=str(root), capture_output=True, text=True)
        if proc.returncode != 2 or "E_QUERY" not in proc.stdout:
            cli_failures.append({"case": "E_QUERY_EMPTY", "rc": proc.returncode})
        proc = subprocess.run([sys.executable, str(root / "swim_search.py"), "parse-query",
                               "--text", "帮我把今天的训练视频按日期归档"],
                              cwd=str(root), capture_output=True, text=True)
        if proc.returncode != 2 or "按日期归档" not in proc.stdout:
            cli_failures.append({"case": "E_QUERY_RESIDUAL", "rc": proc.returncode})
        edge = root / "tests" / "fixtures" / "edge_no_coverage.json"
        proc = subprocess.run([sys.executable, str(root / "swim_search.py"), "score-query",
                               "--clips", str(edge), "--text", "划频高于 50 次/分"],
                              cwd=str(root), capture_output=True, text=True)
        if proc.returncode != 4 or "E_WEIGHT" not in proc.stdout:
            cli_failures.append({"case": "E_WEIGHT", "rc": proc.returncode,
                                 "stdout": proc.stdout[-300:], "stderr": proc.stderr[-300:]})
    reporter.check("cli_error_codes_blackbox", not cli_failures, {"failures": cli_failures})

    summary = reporter.summary()
    report_path = out_dir / "independent_verification.json"
    report_path.write_text(json.dumps({"summary": summary, "checks": reporter.checks},
                                      ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("\n=== Independent verification ===")
    print(json.dumps(summary, ensure_ascii=False))
    print(f"report: {report_path}")
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
