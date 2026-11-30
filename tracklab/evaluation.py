from __future__ import annotations

import shutil
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


def evaluate_analysis(dataset: Any, analysis: dict[str, Any]) -> dict[str, Any]:
    candidate_gt = {
        candidate["candidate_id"]: {
            "subject_id": candidate.get("_gt_subject"),
            "target_id": candidate.get("_gt_target"),
        }
        for shot in dataset.shots.values()
        for frame in shot.frames
        for candidate in frame["candidates"]
    }
    initial_correct = 0
    initial_total = 0
    for shot in dataset.shots.values():
        for frame in shot.frames:
            for candidate in frame["candidates"]:
                initial_total += 1
                if (
                    candidate.get("initial_subject")
                    == candidate_gt[candidate["candidate_id"]]["subject_id"]
                ):
                    initial_correct += 1

    tracks = analysis["tracks"]
    track_subject: dict[str, str | None] = {}
    track_target: dict[str, str | None] = {}
    intra_correct = 0
    intra_total = 0
    impure_tracks: list[dict[str, Any]] = []
    for track in tracks:
        candidate_ids = [
            evidence["candidate_id"] for evidence in track.get("evidence", [])
        ]
        gt_subjects = [
            candidate_gt.get(candidate_id, {}).get("subject_id")
            for candidate_id in candidate_ids
            if candidate_gt.get(candidate_id, {}).get("subject_id")
        ]
        gt_targets = [
            candidate_gt.get(candidate_id, {}).get("target_id")
            for candidate_id in candidate_ids
            if candidate_gt.get(candidate_id, {}).get("target_id")
        ]
        dominant_subject = Counter(gt_subjects).most_common(1)[0][0] if gt_subjects else None
        dominant_target = Counter(gt_targets).most_common(1)[0][0] if gt_targets else None
        track_subject[track["track_id"]] = dominant_subject
        track_target[track["track_id"]] = dominant_target
        correct = sum(1 for value in gt_subjects if value == dominant_subject)
        intra_correct += correct
        intra_total += len(gt_subjects)
        if gt_subjects and len(set(gt_subjects)) > 1:
            impure_tracks.append(
                {
                    "track_id": track["track_id"],
                    "subjects": sorted(set(gt_subjects)),
                    "counts": dict(Counter(gt_subjects)),
                }
            )

    expected_track_count = 0
    for shot in dataset.shots.values():
        targets = {
            candidate.get("_gt_target")
            for frame in shot.frames
            for candidate in frame["candidates"]
            if candidate.get("_gt_target")
        }
        expected_track_count += len(targets)

    links = [
        link
        for link in analysis["cross_links"]
        if link.get("effective", True) and link.get("status") != "superseded"
    ]
    correct_links = [
        link
        for link in links
        if track_subject.get(link["source_track_id"]) is not None
        and track_subject.get(link["source_track_id"])
        == track_subject.get(link["target_track_id"])
    ]

    track_groups: dict[tuple[str, str], list[str]] = defaultdict(list)
    for track in tracks:
        subject = track_subject.get(track["track_id"])
        if subject:
            track_groups[(track["shot_id"], subject)].append(track["track_id"])
    boundaries = {
        str(boundary["shot_id"]): boundary for boundary in dataset.boundaries
    }
    ordered_shots = sorted(
        dataset.shots,
        key=lambda shot_id: (int(boundaries[shot_id]["order"]), shot_id),
    )
    shot_pairs = [
        (ordered_shots[first], ordered_shots[second])
        for first in range(len(ordered_shots))
        for second in range(first + 1, len(ordered_shots))
    ]
    expected_pairs: set[tuple[str, str]] = set()
    for source_shot, target_shot in shot_pairs:
        source_subjects = {
            subject for (shot, subject) in track_groups if shot == source_shot
        }
        target_subjects = {
            subject for (shot, subject) in track_groups if shot == target_shot
        }
        for subject in source_subjects & target_subjects:
            for source_track in track_groups[(source_shot, subject)]:
                for target_track in track_groups[(target_shot, subject)]:
                    expected_pairs.add((source_track, target_track))
    accepted_pairs = {
        (link["source_track_id"], link["target_track_id"]) for link in links
    }
    true_positive_pairs = accepted_pairs & expected_pairs

    low_confidence_links = [
        link
        for link in analysis["cross_links"]
        if link.get("confidence", 1.0) < analysis["config"]["cross_review_threshold"]
        and link.get("status") not in {"rejected", "superseded"}
    ]
    low_confidence_compliance = all(
        link.get("needs_review") or link.get("manual") for link in low_confidence_links
    )
    boundary_links = [
        link
        for link in links
        if "APPEARANCE_BOUNDARY_INTERVAL" in link.get("review_reasons", [])
    ]
    boundary_alternative_compliance = all(
        len(link.get("candidate_associations", [])) >= 2 for link in boundary_links
    )
    reconnected_tracks = [
        track for track in tracks if track.get("reconnect_count", 0) > 0
    ]
    termination_review_compliance = all(
        track.get("needs_review") for track in reconnected_tracks
    )

    intra_accuracy = intra_correct / intra_total if intra_total else 0.0
    cross_precision = len(correct_links) / len(links) if links else 0.0
    cross_recall = (
        len(true_positive_pairs) / len(expected_pairs) if expected_pairs else 0.0
    )
    return {
        "dataset": {
            "name": analysis["dataset"]["name"],
            "seed": analysis["dataset"]["seed"],
            "shots": len(dataset.shots),
            "candidates": initial_total,
        },
        "intra_shot": {
            "candidate_association_accuracy": round(intra_accuracy, 6),
            "correct_candidates": intra_correct,
            "total_candidates": intra_total,
            "track_count": len(tracks),
            "expected_track_count": expected_track_count,
            "impure_track_count": len(impure_tracks),
            "impure_tracks": impure_tracks,
            "initial_library_top1_accuracy": round(
                initial_correct / initial_total if initial_total else 0.0, 6
            ),
        },
        "cross_shot": {
            "link_count": len(links),
            "correct_link_count": len(correct_links),
            "precision": round(cross_precision, 6),
            "recall": round(cross_recall, 6),
            "expected_pair_count": len(expected_pairs),
            "true_positive_pair_count": len(true_positive_pairs),
        },
        "review_guards": {
            "low_confidence_link_count": len(low_confidence_links),
            "low_confidence_links_all_flagged": low_confidence_compliance,
            "boundary_link_count": len(boundary_links),
            "boundary_links_have_two_alternatives": boundary_alternative_compliance,
            "reconnected_track_count": len(reconnected_tracks),
            "reconnected_tracks_marked_review": termination_review_compliance,
        },
        "passed": (
            intra_accuracy >= 0.98
            and cross_precision >= 0.98
            and cross_recall >= 0.98
            and low_confidence_compliance
            and boundary_alternative_compliance
            and termination_review_compliance
        ),
    }


def evaluate_manual_rebind(data_dir: str | Path) -> dict[str, Any]:
    """Exercise rebind persistence in an isolated copy of the dataset."""

    from .analyzer import WorkspaceAnalyzer
    from .synthetic import mutate_boundary_time

    with tempfile.TemporaryDirectory(prefix="tracklab_rebind_") as temporary:
        root = Path(temporary)
        copied_data = root / "data"
        shutil.copytree(data_dir, copied_data)
        analyzer = WorkspaceAnalyzer(copied_data, root / "state.json")
        initial = analyzer.analyze(incremental=False, clear_cache=True)
        candidate_links = [
            link
            for link in initial["effective_cross_links"]
            if link["confidence"] < initial["config"]["cross_review_threshold"]
            and any(
                alternative["target_track_id"] != link["target_track_id"]
                for alternative in link["candidate_associations"]
            )
        ]
        if not candidate_links:
            return {
                "passed": False,
                "reason": "没有可用于验收的人工改绑低置信关联",
            }
        link = candidate_links[0]
        alternative = next(
            item
            for item in link["candidate_associations"]
            if item["target_track_id"] != link["target_track_id"]
        )
        decision = analyzer.record_decision(
            "rebind",
            link["source_track_id"],
            link["target_track_id"],
            alternative["target_track_id"],
            note="验收：人工改绑持久化检查",
            actor="acceptance",
        )

        def confirmed_with_decision(analysis: dict[str, Any]) -> bool:
            return any(
                current["source_track_id"] == link["source_track_id"]
                and current["target_track_id"] == alternative["target_track_id"]
                and current.get("manual_decision_id") == decision["decision_id"]
                and current.get("status") == "confirmed"
                and current.get("manual") is True
                for current in analysis["cross_links"]
            )

        incremental = analyzer.analyze(incremental=True)
        incremental_retained = confirmed_with_decision(incremental)
        mutate_boundary_time(copied_data, shot_id=link["target_shot_id"], shift_seconds=0.35)
        after_change = analyzer.analyze(incremental=True)
        boundary_retained = confirmed_with_decision(after_change)
        after_full = analyzer.analyze(incremental=False, clear_cache=True)
        full_retained = confirmed_with_decision(after_full)
        return {
            "passed": bool(
                incremental_retained and boundary_retained and full_retained
            ),
            "decision_id": decision["decision_id"],
            "source_track_id": link["source_track_id"],
            "original_target_track_id": link["target_track_id"],
            "new_target_track_id": alternative["target_track_id"],
            "retained_after_incremental": incremental_retained,
            "retained_after_boundary_change": boundary_retained,
            "retained_after_full_cache_reset": full_retained,
        }

