"""进程内验收核对：生成器确定性、错误码、方向真值、归因、指标与 SQLite 回读。"""
from __future__ import annotations
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from . import DEFAULT_SEED, FIELD_ORDER
from .components import compute_components
from .generator import build_dataset, write_dataset
from .metrics import build_low_confidence_entry, compute_query_metrics
from .normalize import normalize_file
from .queryparse import parse_query_text
from .ranking import attribute_shifts, equal_weight_order, fused_order
from .storage import connect, load_query_account
from .weights import WeightError, compute_weights

ROOT = Path(__file__).resolve().parent.parent


def _check(check_id: str, passed: bool, details: Any = None) -> dict[str, Any]:
    return {"check_id": check_id, "passed": bool(passed), "details": details or {}}


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def run_acceptance_verification(data_dir: str | Path = "data",
                               out_dir: str | Path = "output",
                               seed: int = DEFAULT_SEED) -> dict[str, Any]:
    data_path = Path(data_dir)
    out_path = Path(out_dir)
    checks: list[dict[str, Any]] = []

    # 1) 生成器逐字节可复现
    try:
        doc1 = build_dataset(seed)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            write_dataset(tmp_path, seed=seed, force=True)
            files = ["swim_clips.json", "swim_queries.json", "ground_truth.json"]
            hashes_a = {name: __import__("hashlib").sha256(
                (tmp_path / name).read_bytes()).hexdigest() for name in files}
        with tempfile.TemporaryDirectory() as tmp2:
            tmp_path2 = Path(tmp2)
            write_dataset(tmp_path2, seed=seed, force=True)
            hashes_b = {name: __import__("hashlib").sha256(
                (tmp_path2 / name).read_bytes()).hexdigest() for name in files}
        on_disk = {name: __import__("hashlib").sha256(
            (data_path / name).read_bytes()).hexdigest() for name in files}
        reproducible = hashes_a == hashes_b == on_disk
        checks.append(_check("generator_byte_reproducibility", reproducible,
                            {"hashes": on_disk, "two_generation_runs_equal": hashes_a == hashes_b}))
    except Exception as exc:  # noqa: BLE001
        checks.append(_check("generator_byte_reproducibility", False, {"error": repr(exc)}))

    # 2) E_FIELD 错误夹具
    fixture_bad = ROOT / "tests" / "fixtures" / "bad_clips.json"
    if fixture_bad.exists():
        report = normalize_file(fixture_bad)
        codes = [(e.get("code"), e.get("clip_id"), e.get("field"), e.get("reason"))
                 for e in report["errors"]]
        has_stroke = any(e.get("field") == "stroke_label" and e.get("code") == "E_FIELD"
                         for e in report["errors"])
        has_negative = any(e.get("field") == "split_times"
                           and e.get("reason") == "negative_timing"
                           for e in report["errors"])
        checks.append(_check("error_code_E_FIELD", report["status"] == "E_FIELD" and
                             has_stroke and has_negative, {"errors": codes}))
    else:
        checks.append(_check("error_code_E_FIELD", False, {"missing_fixture": str(fixture_bad)}))

    # 3) E_QUERY
    empty = parse_query_text("")
    garbage = parse_query_text("帮我把今天的训练视频按日期归档")
    checks.append(_check("error_code_E_QUERY",
                         empty["status"] == "E_QUERY" and empty["raw_text"] == "" and
                         garbage["status"] == "E_QUERY" and garbage["residual"],
                         {"empty": empty["status"], "garbage_residual": garbage["residual"]}))

    # 4) E_WEIGHT 边界夹具
    fixture_now = ROOT / "tests" / "fixtures" / "edge_no_coverage.json"
    if fixture_now.exists():
        report = normalize_file(fixture_now)
        parsed = parse_query_text("划频高于 50 次/分", query_id="EW")
        bundle = compute_components(report["records"], parsed, seed=seed)
        try:
            compute_weights(bundle)
            ew = False
            detail = {}
        except WeightError as error:
            ew = True
            detail = error.envelope()["error"]
        checks.append(_check("error_code_E_WEIGHT", ew, detail))
    else:
        checks.append(_check("error_code_E_WEIGHT", False, {"missing_fixture": str(fixture_now)}))

    # 5) 解析槽位 vs 生成器真值
    queries_doc = _load_json(data_path / "swim_queries.json")
    truth_doc = _load_json(data_path / "ground_truth.json")
    truth_by_q = {item["query_id"]: item for item in truth_doc["queries"]}
    parse_mismatches = []
    for entry in queries_doc["queries"]:
        qid = entry["query_id"]
        if qid not in truth_by_q:
            continue
        parsed = parse_query_text(entry["raw_text"], query_id=qid)
        intended = truth_by_q[qid]["intended_slots"]
        slots = parsed["slots"]
        if intended.get("stroke"):
            if not slots["stroke"] or slots["stroke"]["canonical"] != intended["stroke"]:
                parse_mismatches.append({"query_id": qid, "field": "stroke"})
        if intended.get("cycle") is not None:
            if not slots["cycle"] or slots["cycle"]["value"] != intended["cycle"]:
                parse_mismatches.append({"query_id": qid, "field": "cycle",
                                         "got": slots["cycle"]})
        for idx, timing in enumerate(intended.get("timing", [])):
            got = slots["timing"][idx] if idx < len(slots["timing"]) else None
            if not got or got["target"] != timing["target"] or got["op"] != timing["op"]:
                parse_mismatches.append({"query_id": qid, "field": f"timing_{idx}",
                                         "expected": timing, "got": got})
            else:
                for key in ("threshold", "threshold2", "segment"):
                    if timing.get(key) is not None and got.get(key) != timing.get(key):
                        parse_mismatches.append({"query_id": qid, "field": f"timing_{key}",
                                                 "expected": timing.get(key), "got": got.get(key)})
        if intended.get("turn"):
            if not slots["turn"] or slots["turn"]["wanted"] != intended["turn"]["wanted"]:
                parse_mismatches.append({"query_id": qid, "field": "turn"})
    checks.append(_check("parser_slots_match_generator_truth", not parse_mismatches,
                         {"mismatches": parse_mismatches[:20], "count": len(parse_mismatches)}))

    # 6) 分量方向真值配对
    components_doc = _load_json(out_path / "components.json")
    direction_failures = []
    for pair in truth_doc["direction_pairs"]:
        qid = pair["query_id"]
        bundle = components_doc["queries"][qid]
        matrix = bundle["scores_matrix"]
        field = pair["channel"]
        pos_idx = bundle["clip_ids"].index(pair["positive_clip_id"])
        neg_idx = bundle["clip_ids"].index(pair["negative_clip_id"])
        pos_score = matrix[field][pos_idx]
        neg_score = matrix[field][neg_idx]
        if pair["subfield"] == "turn":
            ok = pos_score > neg_score
        else:
            ok = pos_score - neg_score >= 0.15
        if not ok:
            direction_failures.append({"pair_id": pair["pair_id"], "qid": qid, "field": field,
                                       "positive": pos_score, "negative": neg_score,
                                       "positive_clip": pair["positive_clip_id"],
                                       "negative_clip": pair["negative_clip_id"]})
    checks.append(_check("component_direction_matches_truth_pairs", not direction_failures,
                         {"failures": direction_failures,
                          "pairs_checked": len(truth_doc["direction_pairs"])}))

    # 7) 权重性质 + 排序/归因复算
    weights_doc = _load_json(out_path / "weights.json")
    rankings_doc = _load_json(out_path / "rankings.json")
    ranking_failures = []
    for qid, weight_account in weights_doc["queries"].items():
        if weight_account.get("status") == "E_WEIGHT":
            continue
        weight_map = weight_account["weight_map"]
        if abs(sum(weight_map.values()) - 1.0) > 1e-8 or any(w < 0 for w in weight_map.values()):
            ranking_failures.append({"qid": qid, "reason": "weights_not_normalized"})
        bundle = components_doc["queries"][qid]
        try:
            recomputed_weights = compute_weights(bundle)
            for field, persisted_weight in weight_map.items():
                if abs(recomputed_weights["weight_map"][field] - persisted_weight) > 1e-9:
                    ranking_failures.append({"qid": qid, "reason": "weights_formula_mismatch",
                                             "field": field,
                                             "recomputed": recomputed_weights["weight_map"][field],
                                             "persisted": persisted_weight})
        except WeightError:
            ranking_failures.append({"qid": qid, "reason": "unexpected_E_WEIGHT"})
        fused = fused_order(bundle, weight_map)
        persisted = rankings_doc["queries"][qid]["ranking"]
        if [row["clip_id"] for row in fused] != [row["clip_id"] for row in persisted]:
            ranking_failures.append({"qid": qid, "reason": "fused_order_mismatch"})
        if [row["total_score"] for row in fused] != [row["total_score"] for row in persisted]:
            ranking_failures.append({"qid": qid, "reason": "scores_mismatch"})
        eq = equal_weight_order(bundle)
        if eq != rankings_doc["queries"][qid]["equal_weight_ranking"]:
            ranking_failures.append({"qid": qid, "reason": "equal_baseline_mismatch"})
        active_fields = [field for field in FIELD_ORDER
                         if bundle["provenance"].get(field, {}).get("active")]
        recomputed_shifts = attribute_shifts(fused, eq, weight_map, active_fields)
        persisted_shifts = rankings_doc["queries"][qid]["shifts"]
        if [(s["clip_id"], s["driver_field"]) for s in recomputed_shifts] != \
           [(s["clip_id"], s["driver_field"]) for s in persisted_shifts]:
            ranking_failures.append({"qid": qid, "reason": "shift_attribution_mismatch"})
    checks.append(_check("weights_ranking_attribution_recomputable", not ranking_failures,
                         {"failures": ranking_failures[:20]}))

    # 8) 指标与低置信清单复算
    metrics_doc = _load_json(out_path / "metrics.json")
    metric_failures = []
    for entry in queries_doc["queries"]:
        qid = entry["query_id"]
        labels = entry.get("labels")
        ranking_account = rankings_doc["queries"].get(qid)
        if not labels or not ranking_account:
            continue
        order = [row["clip_id"] for row in ranking_account["ranking"]]
        k = ranking_account["top_k_policy"]["effective"]
        recomputed = compute_query_metrics(labels, order, k)
        persisted_row = next(row for row in metrics_doc["per_query"] if row["query_id"] == qid)
        for key, value in recomputed.items():
            if isinstance(value, float):
                if abs(value - float(persisted_row["metrics"][key])) > 1e-5:
                    metric_failures.append({"qid": qid, "metric": key,
                                            "recomputed": value, "persisted": persisted_row["metrics"][key]})
        bundle = components_doc["queries"][qid]
        clip_by_id = {item["clip_id"]: item for item in bundle["clip_components"]}
        weight_rows = weights_doc["queries"][qid]["weights"]
        lc = build_low_confidence_entry(qid, entry["raw_text"], labels, order, clip_by_id,
                                        weight_rows, k)
        persisted_lc = persisted_row.get("low_confidence_detail")
        if (lc is None) != (persisted_lc is None):
            metric_failures.append({"qid": qid, "metric": "low_confidence_presence",
                                    "recomputed": lc is not None,
                                    "persisted": persisted_lc is not None})
        elif lc and persisted_lc:
            for key in ("top1_clip_id", "top1_grade", "best_grade", "grade_gap",
                        "dominant_field", "dominant_component_top1"):
                if lc[key] != persisted_lc[key]:
                    metric_failures.append({"qid": qid, "metric": f"lc_{key}",
                                            "recomputed": lc[key], "persisted": persisted_lc[key]})
    checks.append(_check("metrics_and_low_confidence_recompute", not metric_failures,
                         {"failures": metric_failures[:20]}))

    # 9) SQLite 回读与 JSON 逐字段一致
    db_path = out_path / "swim_retrieval.sqlite3"
    db_failures = []
    if db_path.exists():
        conn = connect(db_path)
        try:
            for qid, weight_account in weights_doc["queries"].items():
                account = load_query_account(db_path, qid)
                if account is None:
                    db_failures.append({"qid": qid, "reason": "missing_account"})
                    continue
                if account.get("status") == "ok":
                    db_w = {row["field"]: row["weight"] for row in conn.execute(
                        "SELECT field, weight FROM weight_rows WHERE query_id=?", (qid,))}
                    for field, weight in weight_account["weight_map"].items():
                        if abs(db_w[field] - weight) > 1e-9:
                            db_failures.append({"qid": qid, "field": field, "reason": "weight_mismatch"})
                    db_order = [row["clip_id"] for row in conn.execute(
                        "SELECT clip_id FROM ranking_rows WHERE query_id=? ORDER BY rank", (qid,))]
                    json_order = [row["clip_id"] for row in rankings_doc["queries"][qid]["ranking"]]
                    if db_order != json_order:
                        db_failures.append({"qid": qid, "reason": "ranking_order_mismatch"})
                    for row in conn.execute(
                            "SELECT clip_id, stroke, cycle, split, cadence_turn FROM component_scores "
                            "WHERE query_id=? ORDER BY ord", (qid,)):
                        clip = next(c for c in components_doc["queries"][qid]["clip_components"]
                                    if c["clip_id"] == row["clip_id"])
                        for field, col in (("stroke", "stroke"), ("cycle", "cycle"),
                                           ("split", "split"), ("cadence_turn", "cadence_turn")):
                            if abs(row[col] - clip["scores"][field]) > 1e-9:
                                db_failures.append({"qid": qid, "clip": row["clip_id"],
                                                    "field": field, "reason": "component_mismatch"})
        finally:
            conn.close()
    else:
        db_failures.append({"reason": "database_missing"})
    checks.append(_check("sqlite_readback_matches_json", not db_failures, {"failures": db_failures[:20]}))

    # 10) 重复执行账目一致（两个临时输出目录各跑一次 CLI run）
    idem_details: dict[str, Any] = {}
    try:
        with tempfile.TemporaryDirectory() as tmp_a, tempfile.TemporaryDirectory() as tmp_b:
            cmd = [sys.executable, str(ROOT / "swim_search.py"), "run",
                   "--data-dir", str(data_path), "--seed", str(seed),
                   "--out-dir", tmp_a, "--bootstrap", "32"]
            proc_a = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=300)
            cmd_b = [sys.executable, str(ROOT / "swim_search.py"), "run",
                     "--data-dir", str(data_path), "--seed", str(seed),
                     "--out-dir", tmp_b, "--bootstrap", "32"]
            proc_b = subprocess.run(cmd_b, cwd=str(ROOT), capture_output=True, text=True, timeout=300)
            idem_details["returncodes"] = [proc_a.returncode, proc_b.returncode]
            if proc_a.returncode == 0 and proc_b.returncode == 0:
                for name in ("weights.json", "rankings.json", "metrics.json", "components.json"):
                    a = _load_json(Path(tmp_a) / name)
                    b = _load_json(Path(tmp_b) / name)
                    if a != b:
                        idem_details[name] = "differs"
                idem_ok = not any(v == "differs" for v in idem_details.values() if isinstance(v, str))
            else:
                idem_ok = False
                idem_details["stderr_a"] = proc_a.stderr[-500:]
                idem_details["stderr_b"] = proc_b.stderr[-500:]
        checks.append(_check("idempotent_rerun_accounts_identical", idem_ok, idem_details))
    except Exception as exc:  # noqa: BLE001
        checks.append(_check("idempotent_rerun_accounts_identical", False, {"error": repr(exc)}))

    passed = all(check["passed"] for check in checks)
    report = {
        "command": "verify",
        "summary": {
            "passed": passed,
            "checks_total": len(checks),
            "checks_passed": sum(1 for c in checks if c["passed"]),
            "checks_failed": sum(1 for c in checks if not c["passed"]),
            "failed_check_ids": [c["check_id"] for c in checks if not c["passed"]],
        },
        "checks": checks,
    }
    return report
