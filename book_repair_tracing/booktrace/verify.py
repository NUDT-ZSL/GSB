from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from .config import ANCHOR_SAMPLE_ID, DATA_DIR, OUTPUT_DIR, SEED, TARGET_PAGE_ID
from .features import read_jsonl, write_json
from .generator import build_records
from .pipeline import load_current_dataset
from .storage import (
    connect,
    load_stored_attribution,
    load_stored_influence,
    latest_batch_id,
    annotate_version_drift,
)


def _check(checks: list[dict[str, Any]], name: str, ok: bool, detail: str) -> bool:
    checks.append({"name": name, "ok": bool(ok), "detail": detail})
    return bool(ok)


def _rank_average(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda index: values[index])
    ranks = [0.0] * len(values)
    start = 0
    while start < len(order):
        end = start + 1
        while end < len(order) and values[order[end]] == values[order[start]]:
            end += 1
        average_rank = (start + end - 1) / 2.0 + 1.0
        for index in range(start, end):
            ranks[order[index]] = average_rank
        start = end
    return ranks


def spearman_correlation(left: list[float], right: list[float]) -> float | None:
    if len(left) < 3:
        return None
    rank_left = _rank_average(left)
    rank_right = _rank_average(right)
    mean_left = sum(rank_left) / len(rank_left)
    mean_right = sum(rank_right) / len(rank_right)
    numerator = sum((a - mean_left) * (b - mean_right) for a, b in zip(rank_left, rank_right))
    denom_left = math.sqrt(sum((a - mean_left) ** 2 for a in rank_left))
    denom_right = math.sqrt(sum((b - mean_right) ** 2 for b in rank_right))
    if denom_left == 0 or denom_right == 0:
        return None
    return numerator / (denom_left * denom_right)


def run_verification() -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    ground_truth = json.loads((DATA_DIR / "ground_truth.json").read_text(encoding="utf-8"))
    expectations = ground_truth["acceptance_expectations"]
    bundle = json.loads((OUTPUT_DIR / "latest_bundle.json").read_text(encoding="utf-8"))

    regenerated = build_records(SEED)
    current_records = read_jsonl(DATA_DIR / "book_pages.jsonl")
    reproducible = json.dumps(regenerated, ensure_ascii=False, sort_keys=True, default=str) == json.dumps(
        current_records, ensure_ascii=False, sort_keys=True, default=str
    )
    _check(
        checks,
        "fixed_seed_generation_reproducible",
        reproducible,
        f"seed={SEED}; regenerated records={len(regenerated)}, file records={len(current_records)}",
    )

    manifest = json.loads((DATA_DIR / "manifest.json").read_text(encoding="utf-8"))
    hash_ok = True
    hash_details = []
    for filename, meta in manifest["files"].items():
        path = DATA_DIR / filename
        import hashlib

        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        same = actual == meta["sha256"]
        hash_ok &= same
        hash_details.append(f"{filename}:{'ok' if same else 'mismatch'}")
    _check(checks, "generated_file_hashes", hash_ok, "; ".join(hash_details))

    v1_target_label = bundle["attribution"]["prediction_comparison"]["v1"]["predicted_label"]
    v2_target_label = bundle["attribution"]["prediction_comparison"]["v2"]["predicted_label"]
    _check(
        checks,
        "two_version_labels_match_embedded_truth",
        v1_target_label == expectations["v1_expected_predicted_label"]
        and v2_target_label == expectations["v2_expected_predicted_label"]
        and bundle["attribution"]["flipped"],
        f"actual v1={v1_target_label}, v2={v2_target_label}; expected "
        f"v1={expectations['v1_expected_predicted_label']}, v2={expectations['v2_expected_predicted_label']}",
    )

    v1_rows = bundle["influence"]["v1"]["influence_records"]
    v2_rows = bundle["influence"]["v2"]["influence_records"]
    anchor = next(row for row in v1_rows if row["sample_id"] == ANCHOR_SAMPLE_ID)
    anchor_ok = (
        anchor["rank"] == expectations["anchor_v1_abs_rank_expected"]
        and anchor["constructed_single_removal_flip"]
        and anchor["loo_flips_target_label"]
        and anchor["loo_predicted_label"] == expectations["anchor_v1_removal_expected_label"]
    )
    _check(
        checks,
        "constructed_single_sample_removal_flip_top_rank",
        anchor_ok,
        f"anchor rank={anchor['rank']}, delta={anchor['influence_delta']:.6f}, "
        f"full_label={bundle['influence']['v1']['baseline_predicted_label']}, "
        f"loo_label={anchor['loo_predicted_label']}",
    )

    truth_by_id = {row["page_id"]: row for row in ground_truth["embedded_truth_records"]}
    correlations: dict[str, float | None] = {}
    for version, rows, truth_field, minimum_corr in [
        ("v1", v1_rows, "oracle_v1_water_delta", 0.35),
        ("v2", v2_rows, "oracle_v2_water_delta", 0.55),
    ]:
        oracle_values: list[float] = []
        actual_values: list[float] = []
        for row in rows:
            truth_value = truth_by_id[row["sample_id"]].get(truth_field)
            if truth_value not in (None, ""):
                oracle_values.append(float(truth_value))
                actual_values.append(float(row["influence_delta"]))
        correlation = spearman_correlation(oracle_values, actual_values)
        correlations[version] = correlation
        _check(
            checks,
            f"{version}_influence_ranking_correlates_with_embedded_truth",
            correlation is not None and correlation >= minimum_corr,
            f"Spearman(signed oracle delta, actual LOO delta)={correlation:.4f}; "
            f"threshold>={minimum_corr}; n={len(oracle_values)}",
        )

    actual_v1_top5 = [row["sample_id"] for row in v1_rows[:5]]
    expected_v1_top5 = expectations["v1_top_abs_expected_ids"]
    actual_v2_top5 = [row["sample_id"] for row in v2_rows[:5]]
    _check(
        checks,
        "v1_top5_order_matches_embedded_calibrated_truth",
        actual_v1_top5 == expected_v1_top5 and v1_rows[0]["sample_id"] == ANCHOR_SAMPLE_ID,
        f"actual={actual_v1_top5}; expected={expected_v1_top5}",
    )

    actual_v2_top10_ids = [row["sample_id"] for row in v2_rows[:10]]
    expected_v2_key_ids = expectations["v2_top_abs_expected_ids"]
    v2_key_rows = {row["sample_id"]: row for row in v2_rows}
    v2_key_ok = all(
        sample_id in actual_v2_top10_ids and v2_key_rows[sample_id]["influence_delta"] < 0
        for sample_id in expected_v2_key_ids
    )
    _check(
        checks,
        "v2_new_fiber_key_samples_top10_negative",
        v2_key_ok,
        f"key_ids={expected_v2_key_ids}; actual_top10={actual_v2_top10_ids}; "
        f"ranks={[(sid, v2_key_rows[sid]['rank'], v2_key_rows[sid]['influence_delta']) for sid in expected_v2_key_ids]}",
    )

    attribution_rows = bundle["attribution"]["attribution_records"]
    top_attribution_ids = [row["sample_id"] for row in attribution_rows[:5]]
    anchor_attr = next(row for row in attribution_rows if row["sample_id"] == ANCHOR_SAMPLE_ID)
    source_ids = {source["source_id"] for source in bundle["attribution"]["top_sources"]}
    decomposition_error = bundle["attribution"]["exact_stage_decomposition"]["abs_check_error"]
    attribution_ok = (
        ANCHOR_SAMPLE_ID in top_attribution_ids
        and anchor_attr["component"] == "removed_in_v2"
        and "SRC-TR-FIB-NEW-BOUND" in source_ids
        and decomposition_error < 1e-6
    )
    _check(
        checks,
        "flip_attribution_decomposition_and_top_sources",
        attribution_ok,
        f"top5={top_attribution_ids}; anchor_rank={anchor_attr['attribution_rank']}; "
        f"top_sources={sorted(source_ids)}; decomposition_error={decomposition_error:.2e}",
    )

    co_ok = True
    co_details = []
    cluster_check_details = []
    for version in ("v1", "v2"):
        co = bundle["cooccurrence"][version]
        sample_count = len(bundle["dataset_versions"][version]["sample_ids"])
        expected_pairs = sample_count * (sample_count - 1) // 2
        cluster_edge_sum = sum(cluster["high_pair_count"] for cluster in co["clusters"])
        forbidden_sum = sum(cluster["forbidden_pair_count"] for cluster in co["clusters"])
        version_ok = (
            co["pair_count"] == expected_pairs
            and co["cluster_count"] >= 1
            and cluster_edge_sum == co["high_pair_count"]
            and forbidden_sum > 0
        )
        co_ok &= version_ok
        co_details.append(
            f"{version}: pairs={co['pair_count']}/{expected_pairs}, high={co['high_pair_count']}, "
            f"clusters={co['cluster_count']}, guarded_pairs={forbidden_sum}, threshold={co['threshold']}"
        )
        cluster_check_details.append(
            {
                "version": version,
                "clusters": [
                    {
                        "cluster_id": cluster["cluster_id"],
                        "member_count": cluster["member_count"],
                        "high_pair_count": cluster["high_pair_count"],
                        "forbidden_pair_count": cluster["forbidden_pair_count"],
                        "decision_critical_pair_count": cluster.get(
                            "decision_critical_pair_count", 0
                        ),
                    }
                    for cluster in co["clusters"]
                ],
            }
        )

    v1_co = bundle["cooccurrence"]["v1"]
    anchor_critical_pair = any(
        pair.get("pair_removal_flips_target")
        and (pair["sample_id_a"] == ANCHOR_SAMPLE_ID or pair["sample_id_b"] == ANCHOR_SAMPLE_ID)
        for cluster in v1_co["clusters"]
        for pair in cluster["forbidden_simultaneous_removal_pairs"]
    )
    _check(
        checks,
        "cooccurrence_clusters_and_guard_pairs",
        co_ok and anchor_critical_pair,
        "; ".join(co_details) + f"; anchor_decision_critical_guard={anchor_critical_pair}",
    )
    _check(checks, "all_pair_cooccurrence_pair_count", co_ok, "; ".join(co_details))

    context = load_current_dataset()
    drift_bundle = annotate_version_drift(
        json.loads(json.dumps(bundle, default=str)),
        context["v1_records"],
        context["v2_records"],
    )
    _check(
        checks,
        "current_files_match_batch_version_fingerprints",
        not drift_bundle["version_drift"]["any_changed"],
        json.dumps(drift_bundle["version_drift"], ensure_ascii=False),
    )

    conn = connect()
    try:
        batch_id = latest_batch_id(conn)
        stored_v1 = load_stored_influence(conn, batch_id, "v1")
        stored_attr = load_stored_attribution(conn, batch_id)
        stored_query = conn.execute(
            "SELECT recommendation, diagnostic_json FROM query_conclusions WHERE batch_id=? AND page_id=?",
            (batch_id, TARGET_PAGE_ID),
        ).fetchone()
        db_ok = (
            batch_id == bundle["batch_id"]
            and stored_v1[0]["sample_id"] == v1_rows[0]["sample_id"]
            and stored_v1[0]["rank"] == 1
            and stored_attr[0]["sample_id"] == attribution_rows[0]["sample_id"]
            and stored_query is not None
            and json.loads(stored_query["diagnostic_json"])["page_id"] == TARGET_PAGE_ID
        )
        _check(
            checks,
            "sqlite_batch_readback_order_and_query",
            db_ok,
            f"batch={batch_id}; stored_v1_top={stored_v1[0]['sample_id']}; "
            f"stored_attr_top={stored_attr[0]['sample_id'] if stored_attr else None}; "
            f"query_found={stored_query is not None}",
        )
        batches = conn.execute("SELECT COUNT(*) AS n FROM batches").fetchone()["n"]
    finally:
        conn.close()

    ok = all(check["ok"] for check in checks)
    report = {
        "ok": ok,
        "target_page_id": TARGET_PAGE_ID,
        "batch_id": bundle["batch_id"],
        "checks": checks,
        "summary": {
            "v1_prediction": v1_target_label,
            "v2_prediction": v2_target_label,
            "anchor_rank_v1": anchor["rank"],
            "v1_top5": actual_v1_top5,
            "v2_top5": actual_v2_top5,
            "truth_spearman": correlations,
            "cooccurrence": cluster_check_details,
            "attribution_top5": top_attribution_ids,
            "sqlite_batches": batches,
        },
    }
    write_json(OUTPUT_DIR / "verification_report.json", report)
    return report
