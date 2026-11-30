from __future__ import annotations

import copy
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .config import AssociationConfig
from .cross import build_cross_links
from .dataset import Dataset, DatasetLoader
from .tracking import run_intra_shot
from .util import (
    clamp01,
    cosine_similarity,
    normalize,
    read_json,
    sha256_of,
    write_json,
)


STATE_SCHEMA_VERSION = 1


class WorkspaceAnalyzer:
    def __init__(
        self,
        data_dir: str | Path,
        state_path: str | Path,
        config: AssociationConfig | None = None,
    ):
        self.data_dir = Path(data_dir).resolve()
        self.state_path = Path(state_path).resolve()
        self.config = config or AssociationConfig()
        self.loader = DatasetLoader(self.data_dir)
        self.state = self._load_state()

    def _load_state(self) -> dict[str, Any]:
        if not self.state_path.exists():
            return {
                "schema_version": STATE_SCHEMA_VERSION,
                "human_decisions": [],
                "shot_results": {},
                "cross_links": [],
            }
        try:
            state = read_json(self.state_path)
        except (OSError, ValueError):
            return {
                "schema_version": STATE_SCHEMA_VERSION,
                "human_decisions": [],
                "shot_results": {},
                "cross_links": [],
                "state_load_warning": "状态文件损坏，已从空状态开始",
            }
        state.setdefault("human_decisions", [])
        state.setdefault("shot_results", {})
        state.setdefault("cross_links", [])
        return state

    def _save_state(self) -> None:
        write_json(self.state_path, self.state)

    def analyze(
        self,
        incremental: bool = True,
        clear_cache: bool = False,
        persist: bool = True,
    ) -> dict[str, Any]:
        dataset = self.loader.load()
        old_state = {} if clear_cache else self.state
        old_shot_results = old_state.get("shot_results", {})
        old_links = old_state.get("cross_links", [])
        old_library = old_state.get("library_snapshot")
        old_boundaries = {
            str(item.get("shot_id")): item
            for item in old_state.get("boundaries_snapshot", [])
            if item.get("shot_id")
        }
        old_config = old_state.get("config")
        current_config = self.config.to_dict()
        config_changed = bool(old_config) and old_config != current_config
        first_run = not old_state or not old_shot_results
        full_recompute = first_run or not incremental or clear_cache

        current_boundaries = {
            str(boundary["shot_id"]): boundary for boundary in dataset.boundaries
        }
        changed_boundary_shots = sorted(
            shot_id
            for shot_id in set(old_boundaries) | set(current_boundaries)
            if old_boundaries.get(shot_id) != current_boundaries.get(shot_id)
        )
        changed_raw_shots = sorted(
            shot_id
            for shot_id, shot in dataset.shots.items()
            if shot_id not in old_shot_results
            or old_shot_results.get(shot_id, {}).get("fingerprint") != shot.signature
        )
        changed_subjects = self._changed_subjects(
            old_library,
            dataset.library,
        )
        changed_subject_set = set(changed_subjects)
        affected_library_shots = {
            shot_id
            for shot_id, shot in dataset.shots.items()
            if self._shot_touches_subjects(shot, changed_subject_set)
        }
        for shot_id, cached in old_shot_results.items():
            if shot_id not in dataset.shots:
                continue
            if any(
                track.get("subject_id") in changed_subject_set
                for track in cached.get("tracks", [])
            ):
                affected_library_shots.add(shot_id)
        affected_library_shots = sorted(affected_library_shots)

        if full_recompute or config_changed:
            affected_shots = sorted(dataset.shots)
        else:
            affected_shots = sorted(
                set(changed_raw_shots)
                | set(changed_boundary_shots)
                | set(affected_library_shots)
            )
        affected_shots = [shot_id for shot_id in affected_shots if shot_id in dataset.shots]
        preserved_shots = sorted(set(dataset.shots) - set(affected_shots))

        tracks_by_shot: dict[str, list[dict[str, Any]]] = {}
        recomputed_tracks: dict[str, list[dict[str, Any]]] = {}
        for shot_id, shot in dataset.shots.items():
            if shot_id in preserved_shots:
                cached = old_shot_results.get(shot_id, {}).get("tracks")
                if isinstance(cached, list):
                    tracks_by_shot[shot_id] = copy.deepcopy(cached)
                    continue
            tracks = run_intra_shot(
                shot,
                dataset.subjects,
                self._library_matrix(dataset),
                self.config,
            )
            tracks_by_shot[shot_id] = tracks
            recomputed_tracks[shot_id] = tracks

        all_tracks = [
            track
            for shot_id in sorted(
                tracks_by_shot,
                key=lambda value: (
                    int(current_boundaries[value]["order"]),
                    value,
                ),
            )
            for track in tracks_by_shot[shot_id]
        ]

        valid_shot_ids = set(dataset.shots)
        all_pairs = _shot_pairs(dataset)
        if full_recompute or config_changed:
            recompute_pairs = set(all_pairs)
            preserved_links: list[dict[str, Any]] = []
        else:
            recompute_pairs = {
                pair
                for pair in all_pairs
                if pair[0] in affected_shots or pair[1] in affected_shots
            }
            track_lookup = {track["track_id"]: track for track in all_tracks}
            preserved_links = [
                copy.deepcopy(link)
                for link in old_links
                if link.get("source_shot_id") in valid_shot_ids
                and link.get("target_shot_id") in valid_shot_ids
                and (link.get("source_shot_id"), link.get("target_shot_id"))
                not in recompute_pairs
                and link.get("source_track_id") in track_lookup
                and link.get("target_track_id") in track_lookup
            ]

        auto_recomputed_links = build_cross_links(
            dataset,
            all_tracks,
            self.config,
            shot_pairs=recompute_pairs,
        )
        auto_links = _deduplicate_links(preserved_links + auto_recomputed_links)
        decisions = list(self.state.get("human_decisions", []))
        effective_links, decision_warnings, decisions_applied = self._apply_decisions(
            auto_links,
            decisions,
            dataset,
            {track["track_id"]: track for track in all_tracks},
        )

        skipped_by_shot = {
            str(error.get("shot_id")): error for error in dataset.skipped_shots
        }
        errors = list(dataset.skipped_shots)
        for shot_id in set(self.state.get("shot_results", {})) - set(dataset.shots):
            if shot_id not in skipped_by_shot:
                errors.append(
                    {
                        "code": "E_SHOT_SKIPPED",
                        "shot_id": shot_id,
                        "reason": "镜头已不在当前有效边界/数据范围内",
                        "message": "该镜头未参与本次计算",
                        "severity": "warning",
                        "skipped": True,
                        "details": [],
                    }
                )

        summary = self._build_run_summary(
            full_recompute=full_recompute,
            config_changed=config_changed,
            dataset=dataset,
            affected_shots=affected_shots,
            preserved_shots=preserved_shots,
            recompute_pairs=recompute_pairs,
            preserved_links=preserved_links,
            changed_boundary_shots=changed_boundary_shots,
            changed_raw_shots=changed_raw_shots,
            changed_subjects=changed_subjects,
            old_shot_results=old_shot_results,
            old_links=old_links,
            tracks=all_tracks,
            links=effective_links,
        )

        analysis = self._build_analysis_payload(
            dataset=dataset,
            tracks=all_tracks,
            links=effective_links,
            decisions=decisions,
            errors=errors,
            summary=summary,
            decision_warnings=decision_warnings,
            decisions_applied=decisions_applied,
        )

        self.state = {
            "schema_version": STATE_SCHEMA_VERSION,
            "data_dir": str(self.data_dir),
            "library_snapshot": copy.deepcopy(dataset.library),
            "boundaries_snapshot": copy.deepcopy(dataset.boundaries),
            "library_signature": dataset.library_signature,
            "boundary_signature": dataset.boundary_signature,
            "config": current_config,
            "shot_results": {
                shot_id: {
                    "fingerprint": dataset.shots[shot_id].signature,
                    "tracks": tracks_by_shot.get(shot_id, []),
                }
                for shot_id in dataset.shots
            },
            "cross_links": auto_links,
            "human_decisions": decisions,
            "last_run": summary,
            "last_analysis_at": datetime.now(timezone.utc).isoformat(),
        }
        if persist:
            self._save_state()
        return analysis

    @staticmethod
    def _library_matrix(dataset: Dataset):
        if not dataset.subjects:
            return np.empty((0, dataset.feature_dim))
        return np.stack(
            [normalize(subject["feature"]) for subject in dataset.subjects]
        )

    @staticmethod
    def _changed_subjects(
        old_library: dict[str, Any] | None,
        current_library: dict[str, Any],
    ) -> list[str]:
        if not old_library:
            return [subject["subject_id"] for subject in current_library["subjects"]]
        old_subjects = {
            subject["subject_id"]: subject
            for subject in old_library.get("subjects", [])
        }
        current_subjects = {
            subject["subject_id"]: subject
            for subject in current_library.get("subjects", [])
        }
        changed: list[str] = []
        for subject_id in sorted(set(old_subjects) | set(current_subjects)):
            old = old_subjects.get(subject_id)
            current = current_subjects.get(subject_id)
            if old is None or current is None:
                changed.append(subject_id)
                continue
            if sha256_of(old) != sha256_of(current):
                changed.append(subject_id)
        return changed

    @staticmethod
    def _shot_touches_subjects(shot: Any, subject_ids: set[str]) -> bool:
        if not subject_ids:
            return False
        total = 0
        matches = 0
        for frame in shot.frames:
            for candidate in frame["candidates"]:
                total += 1
                if candidate.get("initial_subject") in subject_ids:
                    matches += 1
        return matches >= max(2, int(math.ceil(total * 0.05)))

    def _apply_decisions(
        self,
        auto_links: list[dict[str, Any]],
        decisions: list[dict[str, Any]],
        dataset: Dataset,
        tracks_by_id: dict[str, dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], list[str], int]:
        links = copy.deepcopy(auto_links)
        link_by_id = {link["link_id"]: link for link in links}
        applied = 0
        warnings: list[str] = []
        for decision in decisions:
            action = decision.get("action")
            source_id = decision.get("source_track_id")
            target_id = decision.get("target_track_id")
            decision_id = decision.get("decision_id")
            if action == "rebind":
                new_target_id = decision.get("new_target_track_id")
                if source_id not in tracks_by_id or new_target_id not in tracks_by_id:
                    warnings.append(
                        f"决策 {decision_id} 的目标轨迹已不存在，未强制改绑"
                    )
                    continue
                new_target_shot = tracks_by_id[new_target_id]["shot_id"]
                for existing in links:
                    if (
                        existing["source_track_id"] == source_id
                        and existing["target_shot_id"] == new_target_shot
                        and existing["target_track_id"] != new_target_id
                    ):
                        existing["status"] = "superseded"
                        existing["needs_review"] = False
                        existing["effective"] = False
                target_link_id = f"X-{source_id}--{new_target_id}"
                link = link_by_id.get(target_link_id)
                if link is None:
                    link = self._manual_link(
                        dataset,
                        tracks_by_id[source_id],
                        tracks_by_id[new_target_id],
                        decision,
                    )
                    links.append(link)
                    link_by_id[target_link_id] = link
                link["manual"] = True
                link["manual_decision_id"] = decision_id
                link["status"] = "confirmed"
                link["needs_review"] = False
                link["effective"] = True
                link["manual_note"] = decision.get("note", "")
                applied += 1
                continue

            link_id = f"X-{source_id}--{target_id}"
            link = link_by_id.get(link_id)
            if link is None:
                warnings.append(f"决策 {decision_id} 对应的关联已不存在")
                continue
            if action == "confirm":
                link["manual"] = True
                link["manual_decision_id"] = decision_id
                link["status"] = "confirmed"
                link["needs_review"] = False
                link["effective"] = True
                link["manual_note"] = decision.get("note", "")
                applied += 1
            elif action == "reject":
                link["manual"] = True
                link["manual_decision_id"] = decision_id
                link["status"] = "rejected"
                link["needs_review"] = False
                link["effective"] = False
                link["manual_note"] = decision.get("note", "")
                applied += 1
            else:
                warnings.append(f"决策 {decision_id} 的动作 {action!r} 不受支持")
        for link in links:
            link.setdefault("effective", link.get("status") not in {"rejected", "superseded"})
            link.setdefault("manual", False)
            link.setdefault("manual_decision_id", None)
        return links, warnings, applied

    def _manual_link(
        self,
        dataset: Dataset,
        source: dict[str, Any],
        target: dict[str, Any],
        decision: dict[str, Any],
    ) -> dict[str, Any]:
        boundaries = {
            str(boundary["shot_id"]): boundary for boundary in dataset.boundaries
        }
        source_shot = boundaries[source["shot_id"]]
        target_shot = boundaries[target["shot_id"]]
        gap = max(0.0, float(target_shot["start_time"]) - float(source_shot["end_time"]))
        similarity = cosine_similarity(source["mean_feature"], target["mean_feature"])
        label_match = source.get("subject_id") == target.get("subject_id")
        time_score = math.exp(-gap / max(0.1, self.config.cross_time_falloff))
        combined = 0.72 * similarity + 0.18 * (1.0 if label_match else 0.0) + 0.10 * time_score
        return {
            "link_id": f"X-{source['track_id']}--{target['track_id']}",
            "source_track_id": source["track_id"],
            "target_track_id": target["track_id"],
            "source_shot_id": source["shot_id"],
            "target_shot_id": target["shot_id"],
            "source_subject_id": source.get("subject_id"),
            "target_subject_id": target.get("subject_id"),
            "similarity": round(similarity, 6),
            "combined_score": round(combined, 6),
            "confidence": round(clamp01(combined), 6),
            "confidence_label": "manual",
            "time_gap_seconds": round(gap, 6),
            "time_score": round(time_score, 6),
            "competition_margin": 1.0,
            "needs_review": False,
            "review_reasons": [],
            "status": "confirmed",
            "manual": True,
            "manual_decision_id": decision.get("decision_id"),
            "candidate_associations": [],
            "evidence_summary": (
                f"人工改绑确认；外观相似度 {similarity:.3f}；时间差 {gap:.3f}s"
            ),
            "evidence": {
                "appearance_similarity": round(similarity, 6),
                "subject_label_match": label_match,
                "time_gap_seconds": round(gap, 6),
                "time_score": round(time_score, 6),
                "combined_score": round(combined, 6),
                "runner_up_margin": None,
                "source_track_confidence": source.get("confidence"),
                "target_track_confidence": target.get("confidence"),
                "source_occlusion_ratio": source.get("occlusion_ratio"),
                "target_occlusion_ratio": target.get("occlusion_ratio"),
            },
            "effective": True,
            "manual_note": decision.get("note", ""),
        }

    def record_decision(
        self,
        action: str,
        source_track_id: str,
        target_track_id: str | None = None,
        new_target_track_id: str | None = None,
        note: str = "",
        actor: str = "analyst",
    ) -> dict[str, Any]:
        if action not in {"confirm", "reject", "rebind"}:
            raise ValueError("action must be confirm, reject, or rebind")
        if not source_track_id:
            raise ValueError("source_track_id is required")
        if action == "rebind" and not new_target_track_id:
            raise ValueError("new_target_track_id is required for rebind")
        decisions = self.state.setdefault("human_decisions", [])
        decision_id = f"D{len(decisions) + 1:05d}"
        decision = {
            "decision_id": decision_id,
            "action": action,
            "source_track_id": source_track_id,
            "target_track_id": target_track_id,
            "new_target_track_id": new_target_track_id if action == "rebind" else None,
            "note": note,
            "actor": actor,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        decisions.append(decision)
        self._save_state()
        return decision

    def _build_run_summary(
        self,
        *,
        full_recompute: bool,
        config_changed: bool,
        dataset: Dataset,
        affected_shots: list[str],
        preserved_shots: list[str],
        recompute_pairs: set[tuple[str, str]],
        preserved_links: list[dict[str, Any]],
        changed_boundary_shots: list[str],
        changed_raw_shots: list[str],
        changed_subjects: list[str],
        old_shot_results: dict[str, Any],
        old_links: list[dict[str, Any]],
        tracks: list[dict[str, Any]],
        links: list[dict[str, Any]],
    ) -> dict[str, Any]:
        old_track_count = sum(
            len(value.get("tracks", [])) for value in old_shot_results.values()
        )
        effective_links = [link for link in links if link.get("effective", True)]
        return {
            "mode": "full" if full_recompute else "incremental",
            "config_changed": config_changed,
            "affected_shots": affected_shots,
            "preserved_shots": preserved_shots,
            "recomputed_shot_count": len(affected_shots),
            "preserved_shot_count": len(preserved_shots),
            "changed_boundary_shots": changed_boundary_shots,
            "changed_raw_shots": changed_raw_shots,
            "changed_library_subjects": changed_subjects,
            "recomputed_cross_pairs": [
                {"source_shot_id": pair[0], "target_shot_id": pair[1]}
                for pair in sorted(recompute_pairs)
            ],
            "preserved_cross_links": len(preserved_links),
            "skipped_shots": [
                {
                    "shot_id": error.get("shot_id"),
                    "code": error.get("code"),
                    "reason": error.get("reason"),
                }
                for error in dataset.skipped_shots
            ],
            "old_track_count": old_track_count,
            "new_track_count": len(tracks),
            "track_count_delta": len(tracks) - old_track_count,
            "old_effective_link_count": len(
                [link for link in old_links if link.get("effective", True)]
            ),
            "new_effective_link_count": len(effective_links),
            "link_count_delta": len(effective_links)
            - len([link for link in old_links if link.get("effective", True)]),
            "human_decision_count": len(self.state.get("human_decisions", [])),
            "change_summary": self._change_summary(
                full_recompute,
                affected_shots,
                preserved_shots,
                changed_boundary_shots,
                changed_subjects,
                dataset,
            ),
        }

    def _change_summary(
        self,
        full_recompute: bool,
        affected_shots: list[str],
        preserved_shots: list[str],
        changed_boundary_shots: list[str],
        changed_subjects: list[str],
        dataset: Dataset,
    ) -> str:
        if full_recompute:
            return f"全量计算：处理 {len(dataset.shots)} 个有效镜头。"
        pieces: list[str] = []
        if changed_boundary_shots:
            pieces.append(f"边界变更 {', '.join(changed_boundary_shots)}")
        if changed_subjects:
            pieces.append(f"特征库变更 {', '.join(changed_subjects)}")
        if not pieces:
            pieces.append("未发现输入变更")
        return (
            "；".join(pieces)
            + f"。重算镜头 {', '.join(affected_shots) or '无'}；"
            + f"沿用镜头 {', '.join(preserved_shots) or '无'}。"
        )

    def _build_analysis_payload(
        self,
        *,
        dataset: Dataset,
        tracks: list[dict[str, Any]],
        links: list[dict[str, Any]],
        decisions: list[dict[str, Any]],
        errors: list[dict[str, Any]],
        summary: dict[str, Any],
        decision_warnings: list[str],
        decisions_applied: int,
    ) -> dict[str, Any]:
        shot_payloads = []
        candidates: list[dict[str, Any]] = []
        for shot_id in sorted(
            dataset.shots,
            key=lambda value: (
                int(dataset.shots[value].boundary["order"]),
                value,
            ),
        ):
            shot = dataset.shots[shot_id]
            frames_payload = []
            for frame in shot.frames:
                frame_candidates = []
                for candidate in frame["candidates"]:
                    public = {
                        "candidate_id": candidate["candidate_id"],
                        "bbox": candidate["bbox"],
                        "score": candidate["score"],
                        "initial_subject": candidate["initial_subject"],
                        "initial_similarity": candidate["initial_similarity"],
                        "initial_candidates": candidate["initial_candidates"],
                    }
                    frame_candidates.append(public)
                    candidates.append(
                        {
                            **public,
                            "shot_id": shot_id,
                            "frame_index": frame["frame_index"],
                            "global_frame_index": frame["global_frame_index"],
                        }
                    )
                frames_payload.append(
                    {
                        "frame_id": frame.get("frame_id"),
                        "frame_index": frame["frame_index"],
                        "global_frame_index": frame["global_frame_index"],
                        "timestamp": frame["timestamp"],
                        "candidates": frame_candidates,
                    }
                )
            shot_payloads.append(
                {
                    "shot_id": shot_id,
                    "fps": shot.payload.get("fps"),
                    "width": shot.width,
                    "height": shot.height,
                    "boundary": shot.boundary,
                    "frames": frames_payload,
                }
            )
        subjects_public = [
            {
                "subject_id": subject["subject_id"],
                "display_name": subject.get("display_name", subject["subject_id"]),
                "notes": subject.get("notes", ""),
            }
            for subject in dataset.subjects
        ]
        effective_links = [link for link in links if link.get("effective", True)]
        low_confidence_tracks = [
            track for track in tracks if track.get("needs_review")
        ]
        pending_links = [
            link
            for link in effective_links
            if link.get("needs_review") and link.get("status") == "pending_review"
        ]
        return {
            "schema_version": 1,
            "dataset": {
                "name": dataset.manifest.get("name", dataset.root.name),
                "seed": dataset.manifest.get("seed"),
                "library_version": dataset.library_version,
                "boundary_version": dataset.boundary_version,
                "feature_dim": dataset.feature_dim,
                "subjects": subjects_public,
            },
            "config": self.config.to_dict(),
            "boundaries": dataset.boundaries,
            "shots": shot_payloads,
            "candidates": candidates,
            "candidate_count": len(candidates),
            "tracks": tracks,
            "cross_links": links,
            "effective_cross_links": effective_links,
            "decisions": decisions,
            "decision_warnings": decision_warnings,
            "decisions_applied": decisions_applied,
            "errors": errors,
            "skipped_shots": errors,
            "run_summary": summary,
            "stats": {
                "shot_count": len(dataset.shots),
                "candidate_count": len(candidates),
                "track_count": len(tracks),
                "cross_link_count": len(effective_links),
                "pending_review_link_count": len(pending_links),
                "track_review_count": len(low_confidence_tracks),
                "skipped_shot_count": len(errors),
            },
        }


def _deduplicate_links(links: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for link in links:
        result[str(link["link_id"])] = link
    return sorted(
        result.values(),
        key=lambda item: (
            item["source_shot_id"],
            item["source_track_id"],
            item["target_shot_id"],
            item["target_track_id"],
        ),
    )


def _shot_pairs(dataset: Dataset) -> list[tuple[str, str]]:
    boundaries = {
        str(boundary["shot_id"]): boundary for boundary in dataset.boundaries
    }
    ordered = sorted(
        dataset.shots,
        key=lambda shot_id: (int(boundaries[shot_id]["order"]), shot_id),
    )
    return [
        (ordered[first], ordered[second])
        for first in range(len(ordered))
        for second in range(first + 1, len(ordered))
    ]

