"""Ground-truth checks for synthetic datasets."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import Dataset


def _load_truth(path: str | Path) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError("truth.json must contain a JSON object")
    return value


def _check(name: str, passed: bool, details: dict[str, Any]) -> dict[str, Any]:
    return {"check": name, "passed": bool(passed), "details": details}


def verify_truth(
    dataset: Dataset,
    snapshot: dict[str, Any],
    truth_path: str | Path,
) -> dict[str, Any]:
    """Compare matching, attribution, branches, and ranking with truth labels."""

    truth = _load_truth(truth_path)
    refs = truth.get("box_truth_refs", {})
    checks: list[dict[str, Any]] = []

    anomalies = snapshot.get("parse_anomalies", [])
    expected_rejections = truth.get("injected", {}).get("expected_rejections", [])
    anomaly_map = {
        (row.get("box_id"), row.get("code")) for row in anomalies
    }
    missing_rejections = [
        item
        for item in expected_rejections
        if (item.get("box_id"), item.get("code")) not in anomaly_map
    ]
    checks.append(
        _check(
            "validation_rejections",
            not missing_rejections,
            {
                "expected_count": len(expected_rejections),
                "actual_count": len(anomalies),
                "missing": missing_rejections,
            },
        )
    )

    match_violations: list[dict[str, Any]] = []
    matched_truth_ids: list[str] = []
    for row in snapshot.get("matches", []):
        baseline_ref = refs.get(row["baseline_box_id"], {})
        peer_ref = refs.get(row["peer_box_id"], {})
        baseline_truth = baseline_ref.get("truth_box_id")
        peer_truth = peer_ref.get("truth_box_id")
        valid = (
            baseline_truth is not None
            and peer_truth is not None
            and baseline_truth == peer_truth
            and bool(baseline_ref.get("label_correct"))
            and bool(peer_ref.get("label_correct"))
            and row["baseline_label"] == baseline_ref.get("truth_label")
            and row["peer_label"] == peer_ref.get("truth_label")
        )
        if not valid:
            match_violations.append(row)
        elif baseline_truth:
            matched_truth_ids.append(baseline_truth)
    match_precision = (
        1.0
        if not snapshot.get("matches")
        else (len(snapshot["matches"]) - len(match_violations)) / len(snapshot["matches"])
    )
    checks.append(
        _check(
            "match_truth_consistency",
            not match_violations,
            {
                "match_count": len(snapshot.get("matches", [])),
                "violation_count": len(match_violations),
                "precision": round(match_precision, 9),
                "violations": match_violations,
            },
        )
    )

    photo_results = {
        row["photo_id"]: row for row in snapshot.get("photo_baselines", [])
    }
    actual_match_counts: dict[tuple[str, str, str], int] = {}
    for row in snapshot.get("matches", []):
        key = (row["photo_id"], row["baseline_annotator"], row["peer_annotator"])
        actual_match_counts[key] = actual_match_counts.get(key, 0) + 1
    expected_match_counts: dict[tuple[str, str, str], int] = {}
    expected_baseline_denominators: dict[str, int] = {}
    expected_union_denominators: dict[str, int] = {}
    counts_mismatches: list[dict[str, Any]] = []
    for photo_id, result in sorted(photo_results.items()):
        baseline = result["baseline_annotator"]
        annotator_ids = result["annotator_ids"]
        if baseline is None or len(annotator_ids) < 2:
            expected_baseline_denominators[photo_id] = 0
            expected_union_denominators[photo_id] = 0
            continue
        baseline_refs = {
            ref["truth_box_id"]
            for box_id, ref in refs.items()
            if ref["photo_id"] == photo_id
            and ref["annotator_id"] == baseline
            and ref["label_correct"]
            and ref["truth_box_id"] is not None
        }
        total_baseline_boxes = 0
        total_union = 0
        for peer in annotator_ids:
            if peer == baseline:
                continue
            peer_refs = {
                ref["truth_box_id"]
                for box_id, ref in refs.items()
                if ref["photo_id"] == photo_id
                and ref["annotator_id"] == peer
                and ref["label_correct"]
                and ref["truth_box_id"] is not None
            }
            expected_count = len(baseline_refs & peer_refs)
            key = (photo_id, baseline, peer)
            expected_match_counts[key] = expected_count
            actual_count = actual_match_counts.get(key, 0)
            if actual_count != expected_count:
                counts_mismatches.append(
                    {
                        "photo_id": photo_id,
                        "baseline_annotator": baseline,
                        "peer_annotator": peer,
                        "expected": expected_count,
                        "actual": actual_count,
                    }
                )
            baseline_count = sum(
                1
                for box in dataset.boxes_by_photo[photo_id]
                if box.annotator_id == baseline
            )
            peer_count = sum(
                1
                for box in dataset.boxes_by_photo[photo_id]
                if box.annotator_id == peer
            )
            total_baseline_boxes += baseline_count
            total_union += baseline_count + peer_count - expected_count
        expected_baseline_denominators[photo_id] = total_baseline_boxes
        expected_union_denominators[photo_id] = total_union
    checks.append(
        _check(
            "match_count_against_truth",
            not counts_mismatches,
            {
                "expected_match_pairs": sum(expected_match_counts.values()),
                "actual_match_pairs": len(snapshot.get("matches", [])),
                "mismatches": counts_mismatches,
            },
        )
    )

    denominator_mode = snapshot["config"]["denominator_mode"]
    rate_mismatches: list[dict[str, Any]] = []
    for row in snapshot.get("photo_metrics", []):
        photo_id = row["photo_id"]
        numerator = sum(
            count
            for (match_photo_id, _baseline, _peer), count in expected_match_counts.items()
            if match_photo_id == photo_id
        )
        denominator = (
            expected_baseline_denominators.get(photo_id, 0)
            if denominator_mode == "baseline"
            else expected_union_denominators.get(photo_id, 0)
        )
        expected_rate = round(numerator / denominator, 9) if denominator else None
        if (
            row["numerator_matched_pairs"] != numerator
            or row["denominator_boxes"] != denominator
            or row["consistency_rate"] != expected_rate
        ):
            rate_mismatches.append(
                {
                    "photo_id": photo_id,
                    "expected_numerator": numerator,
                    "actual_numerator": row["numerator_matched_pairs"],
                    "expected_denominator": denominator,
                    "actual_denominator": row["denominator_boxes"],
                    "expected_rate": expected_rate,
                    "actual_rate": row["consistency_rate"],
                }
            )
    checks.append(
        _check(
            "consistency_against_truth",
            not rate_mismatches,
            {
                "denominator_mode": denominator_mode,
                "checked_photo_count": len(snapshot.get("photo_metrics", [])),
                "mismatches": rate_mismatches,
            },
        )
    )

    cluster_membership: dict[str, list[dict[str, Any]]] = {}
    for cluster in snapshot.get("clusters", []):
        for member in cluster["members"]:
            cluster_membership.setdefault(member["box_id"], []).append(cluster)
    systematic_injections = truth.get("injected", {}).get(
        "systematic_caliber_disagreements", []
    )
    systematic_errors: list[dict[str, Any]] = []
    covered_systematic_cluster_ids: set[str] = set()
    for injection in systematic_injections:
        clusters = {
            cluster["cluster_id"]: cluster
            for box_id in injection["wrong_box_ids"]
            for cluster in cluster_membership.get(box_id, [])
        }
        for box_id in injection["wrong_box_ids"]:
            found = cluster_membership.get(box_id, [])
            if not found:
                systematic_errors.append({"box_id": box_id, "reason": "not clustered"})
            elif any(
                cluster["attribution"] != "systematic_caliber_disagreement"
                for cluster in found
            ):
                systematic_errors.append(
                    {"box_id": box_id, "reason": "wrong attribution"}
                )
        for cluster in clusters.values():
            if cluster["attribution"] == "systematic_caliber_disagreement":
                covered_systematic_cluster_ids.add(cluster["cluster_id"])
    systematic_clusters = [
        cluster
        for cluster in snapshot.get("clusters", [])
        if cluster["attribution"] == "systematic_caliber_disagreement"
        and cluster["cluster_id"] in covered_systematic_cluster_ids
    ]
    systematic_photo_ids = sorted(
        {
            photo_id
            for cluster in systematic_clusters
            for photo_id in cluster["photo_ids"]
        }
    )
    expected_systematic_photos = sorted(
        {
            photo_id
            for injection in systematic_injections
            for photo_id in injection["photo_ids"]
        }
    )
    systematic_ok = (
        not systematic_errors
        and len(systematic_photo_ids) >= len(expected_systematic_photos)
    )
    checks.append(
        _check(
            "systematic_cluster_attribution",
            systematic_ok,
            {
                "expected_photo_ids": expected_systematic_photos,
                "clustered_photo_ids": systematic_photo_ids,
                "cluster_ids": sorted(covered_systematic_cluster_ids),
                "errors": systematic_errors,
            },
        )
    )

    typo_errors: list[dict[str, Any]] = []
    for injection in truth.get("injected", {}).get("isolated_typos", []):
        clusters = cluster_membership.get(injection["box_id"], [])
        if len(clusters) != 1:
            typo_errors.append(
                {
                    "box_id": injection["box_id"],
                    "reason": f"expected one cluster, found {len(clusters)}",
                }
            )
            continue
        cluster = clusters[0]
        if cluster["attribution"] != "random_typo":
            typo_errors.append(
                {"box_id": injection["box_id"], "reason": "wrong attribution"}
            )
        if cluster["member_count"] != 1:
            typo_errors.append(
                {
                    "box_id": injection["box_id"],
                    "reason": f"expected singleton, found {cluster['member_count']}",
                }
            )
    checks.append(
        _check(
            "isolated_typo_attribution",
            not typo_errors,
            {
                "expected_count": len(
                    truth.get("injected", {}).get("isolated_typos", [])
                ),
                "errors": typo_errors,
            },
        )
    )

    single_errors: list[dict[str, Any]] = []
    expected_single = truth.get("expected", {}).get(
        "single_annotator_branch_photo_ids", []
    )
    ranking_by_photo = {
        row["photo_id"]: row for row in snapshot.get("photo_rankings", [])
    }
    for photo_id in expected_single:
        result = photo_results.get(photo_id, {})
        if not result.get("single_annotator_branch"):
            single_errors.append({"photo_id": photo_id, "reason": "branch flag missing"})
        if any(row["photo_id"] == photo_id for row in snapshot.get("matches", [])):
            single_errors.append({"photo_id": photo_id, "reason": "unexpected matches"})
        row = ranking_by_photo.get(photo_id, {})
        if row.get("suggested_action") != "supplemental_labeling":
            single_errors.append(
                {"photo_id": photo_id, "reason": "wrong suggested action"}
            )
        sources = {
            trigger.get("source") for trigger in row.get("trigger_sources", [])
        }
        if "single_annotator" not in sources:
            single_errors.append(
                {"photo_id": photo_id, "reason": "single_annotator trigger missing"}
            )
    checks.append(
        _check(
            "single_annotator_branch",
            not single_errors,
            {"photo_ids": expected_single, "errors": single_errors},
        )
    )

    action_errors: list[dict[str, Any]] = []
    expected_expert = truth.get("expected", {}).get(
        "expert_arbitration_photo_ids", []
    )
    for photo_id in expected_expert:
        row = ranking_by_photo.get(photo_id, {})
        if row.get("suggested_action") != "expert_arbitration":
            action_errors.append(
                {
                    "photo_id": photo_id,
                    "expected": "expert_arbitration",
                    "actual": row.get("suggested_action"),
                }
            )
    expected_supplemental = truth.get("expected", {}).get(
        "supplemental_labeling_photo_ids", []
    )
    for photo_id in expected_supplemental:
        row = ranking_by_photo.get(photo_id, {})
        if row.get("suggested_action") not in {
            "supplemental_labeling",
            "expert_arbitration",
        }:
            action_errors.append(
                {
                    "photo_id": photo_id,
                    "expected": "supplemental_labeling",
                    "actual": row.get("suggested_action"),
                }
            )
    checks.append(
        _check(
            "recommended_actions",
            not action_errors,
            {
                "expert_photo_ids": expected_expert,
                "supplemental_photo_ids": expected_supplemental,
                "errors": action_errors,
            },
        )
    )

    photo_truth = truth.get("photos", {})
    clean_photo_ids = [
        photo_id
        for photo_id, info in photo_truth.items()
        if not info.get("systematic_disagreement")
        and not info.get("typo_photo")
        and not info.get("missing_photo")
        and not info.get("single_annotator")
    ]
    expert_ranks = [
        ranking_by_photo[photo_id]["difficulty_rank"]
        for photo_id in expected_expert
        if photo_id in ranking_by_photo
    ]
    clean_ranks = [
        ranking_by_photo[photo_id]["difficulty_rank"]
        for photo_id in clean_photo_ids
        if photo_id in ranking_by_photo
    ]
    ranking_ok = (
        bool(expert_ranks)
        and bool(clean_ranks)
        and max(expert_ranks) < min(clean_ranks)
    )
    checks.append(
        _check(
            "difficulty_ranking",
            ranking_ok,
            {
                "expert_photo_ids": expected_expert,
                "expert_ranks": expert_ranks,
                "clean_photo_count": len(clean_photo_ids),
                "best_clean_rank": min(clean_ranks) if clean_ranks else None,
            },
        )
    )

    passed = all(check["passed"] for check in checks)
    return {
        "passed": passed,
        "check_count": len(checks),
        "passed_check_count": sum(1 for check in checks if check["passed"]),
        "checks": checks,
        "truth_path": str(Path(truth_path)),
    }
