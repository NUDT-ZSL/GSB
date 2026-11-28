from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import numpy as np

from .config import clone_config
from .diagnostics import compute_diagnostics
from .displacement import compute_displacements_partial
from .holes import HoleRecord
from .patches import PatchMesh, build_symmetry_patch
from .stitching import stitch_patches
from .storage import utc_now
from .util import angle_between_deg
from .workflow import CoreResult, PipelineResult, RestorationWorkflow


class RestorationService:
    """Application-level state for staging, publishing and local recompute."""

    def __init__(
        self,
        *,
        sample_dir: str | Path = "artifacts/sample",
        artifacts_dir: str | Path = "artifacts",
        db_path: str | Path | None = None,
        auto_generate: bool = True,
    ):
        self.workflow = RestorationWorkflow(
            sample_dir=sample_dir,
            artifacts_dir=artifacts_dir,
            db_path=db_path,
            auto_generate=auto_generate,
        )
        self.repository = self.workflow.repository
        self.last_core: CoreResult | None = None
        self.last_result: PipelineResult | None = None
        self.last_config: dict | None = None
        self.working_config: dict | None = None
        self.last_snapshot_id: str | None = None
        self.last_run_dir: Path | None = None
        self.last_render_records: list[dict] = []
        self.recompute_history: list[dict] = []
        self.staged_edits: list[dict] = []
        self.started = False

    def bootstrap(self, config: dict | None = None) -> dict:
        latest = self.repository.latest_snapshot()
        if latest is not None:
            payload = self.repository.published_payload(latest["snapshot_id"])
            working = self.repository.working_state()
            if (
                working is not None
                and working["base_snapshot_id"] == latest["snapshot_id"]
                and working["dirty"]
            ):
                working_config = working["config"]
                staged_edits = list(working["staged_edits"])
            else:
                working_config = latest["config"]
                staged_edits = []
            self._hydrate(payload, working_config=working_config, staged_edits=staged_edits)
            return self.state()
        requested = clone_config(config)
        result = self.workflow.run_full(requested, label="baseline restoration", publish=True)
        self._set_from_result(result)
        self.started = True
        return self.state()

    def _hydrate(
        self,
        payload: dict,
        *,
        working_config: dict,
        staged_edits: list[dict],
    ) -> None:
        snapshot = payload["snapshot"]
        config = deepcopy(snapshot["config"])
        core = self.workflow.compute_core(config)
        self.last_core = core
        self.last_result = None
        self.last_config = config
        self.working_config = deepcopy(working_config)
        self.staged_edits = list(staged_edits)
        self.last_snapshot_id = snapshot["snapshot_id"]
        self.last_run_dir = Path(snapshot["artifact_root"])
        self.last_render_records = []
        for row in payload["renders"]:
            record = json.loads(row["metadata_json"])
            record["image_file"] = row["image_file"]
            record["depth_file"] = row["depth_file"]
            record["normal_file"] = row["normal_file"]
            record["band_mask_file"] = row["band_mask_file"]
            record["reused_from_snapshot"] = row["reused_from_snapshot"]
            self.last_render_records.append(record)
        self.recompute_history = list(snapshot["summary"].get("recompute_history", []))
        self.started = True

    def _set_from_result(self, result: PipelineResult) -> None:
        self.last_result = result
        self.last_core = CoreResult(
            holes=result.holes,
            candidate_records=result.candidate_records,
            patches=result.patches,
            stitched=result.stitched,
            displacement=result.displacement,
            diagnostics=result.diagnostics,
        )
        self.last_config = deepcopy(result.config)
        self.working_config = deepcopy(result.config)
        self.last_snapshot_id = result.snapshot_id
        self.last_run_dir = result.run_dir
        self.last_render_records = list(result.render_records)
        self.recompute_history = list(result.recompute_history)
        self.staged_edits = []
        self.started = True

    def recover(self) -> dict:
        payload = self.repository.recover()
        if payload is None:
            raise RuntimeError("no published snapshot available for recovery")
        config = deepcopy(payload["snapshot"]["config"])
        self._hydrate(payload, working_config=config, staged_edits=[])
        return {
            **payload,
            "service_state": self.state(),
            "recovery_status": "published_snapshot_restored",
        }

    def state(self) -> dict:
        if self.last_config is None:
            return {"started": False}
        snapshot = self.repository.latest_snapshot()
        return {
            "started": self.started,
            "snapshot_id": self.last_snapshot_id,
            "latest_published_snapshot_id": snapshot["snapshot_id"] if snapshot else None,
            "last_run_dir": str(self.last_run_dir) if self.last_run_dir else None,
            "working_config": self.working_config,
            "published_config": self.last_config,
            "staged_edits": self.staged_edits,
            "dirty": bool(self.staged_edits),
            "recompute_history": self.recompute_history,
            "summary": snapshot["summary"] if snapshot else None,
            "render_records": self.last_render_records,
        }

    def _parse_changes(
        self,
        changes: list[dict] | dict,
        *,
        base_config: dict | None = None,
    ) -> tuple[list[dict], set[str], dict]:
        if isinstance(changes, dict):
            changes = [changes]
        if not isinstance(changes, list):
            raise ValueError("changes must be an object or list of objects")
        if self.last_config is None and base_config is None:
            raise RuntimeError("service is not bootstrapped")
        config = deepcopy(base_config if base_config is not None else self.last_config)
        affected: set[str] = set()
        normalized: list[dict] = []
        for change in changes:
            if not isinstance(change, dict):
                raise ValueError("each change must be an object")
            kind = change.get("kind") or change.get("type")
            region_id = change.get("region_id")
            if not region_id:
                raise ValueError("each change requires region_id")
            if region_id not in config["regions"]:
                raise KeyError(f"unknown region_id: {region_id}")
            if kind in {"symmetry_mapping", "symmetry_angle", "patch_symmetry"}:
                params = dict(change.get("parameters", {}))
                if "mirror_angle_deg" in params:
                    angle = float(params["mirror_angle_deg"])
                elif "symmetry_angle_deg" in params:
                    angle = float(params["symmetry_angle_deg"])
                elif "angle_deg" in change:
                    angle = float(change["angle_deg"])
                else:
                    angle = float(
                        config["regions"][region_id].get(
                            "symmetry_angle_deg",
                            config["symmetry"].get("mirror_angle_deg", 0.0),
                        )
                    )
                config["regions"][region_id]["symmetry_angle_deg"] = angle
                normalized.append(
                    {
                        "kind": "symmetry_mapping",
                        "region_id": region_id,
                        "symmetry_angle_deg": angle,
                    }
                )
                affected.add(region_id)
            elif kind in {
                "displacement_resolution",
                "texture_resolution",
                "resolution",
            }:
                parameters = change.get("parameters", {})
                resolution_value = change.get(
                    "resolution",
                    change.get(
                        "map_resolution",
                        parameters.get("resolution", parameters.get("map_resolution")),
                    ),
                )
                if resolution_value is None:
                    raise ValueError("resolution change requires resolution")
                resolution = int(resolution_value)
                if resolution not in self.workflow.maps.resolutions:
                    raise ValueError(
                        f"resolution {resolution} unavailable; choose {self.workflow.maps.resolutions}"
                    )
                operation_id = change.get("operation_id")
                source_kind = change.get("source_kind")
                matched = False
                for source in config["regions"][region_id].get("displacement_sources", []):
                    if operation_id and source.get("operation_id") != operation_id:
                        continue
                    if source_kind and source.get("source_kind") != source_kind:
                        continue
                    source["map_resolution"] = resolution
                    matched = True
                    if operation_id:
                        break
                if not matched:
                    raise ValueError(
                        f"no matching displacement source for change in {region_id}"
                    )
                normalized.append(
                    {
                        "kind": "displacement_resolution",
                        "region_id": region_id,
                        "operation_id": operation_id,
                        "source_kind": source_kind,
                        "resolution": resolution,
                    }
                )
                affected.add(region_id)
            else:
                raise ValueError(f"unsupported change kind: {kind}")
        return normalized, affected, config

    def stage_edit(self, changes: list[dict] | dict) -> dict:
        normalized, affected, config = self._parse_changes(
            changes,
            base_config=self.working_config,
        )
        self.working_config = config
        self.staged_edits.extend(normalized)
        self.repository.save_working_state(
            config,
            base_snapshot_id=self.last_snapshot_id,
            staged_edits=self.staged_edits,
            dirty=True,
        )
        return {
            "staged": True,
            "affected_regions": sorted(affected),
            "staged_edits": self.staged_edits,
            "published_snapshot_id": self.last_snapshot_id,
        }

    def _rebuild_patch(
        self,
        hole: HoleRecord,
        config: dict,
        old_patch: PatchMesh,
    ) -> PatchMesh:
        region_id = hole.hole_id
        region_cfg = config["regions"][region_id]
        return build_symmetry_patch(
            self.workflow.scan_mesh,
            hole,
            self.workflow.symmetry,
            stitching=config["stitching"],
            symmetry_angle_deg=float(
                region_cfg.get(
                    "symmetry_angle_deg",
                    config["symmetry"].get("mirror_angle_deg", 0.0),
                )
            ),
            patch_suffix="symmetry_mirror",
        )

    def _local_core(
        self,
        config: dict,
        affected_regions: set[str],
    ) -> tuple[CoreResult, list[str], list[str]]:
        if self.last_core is None:
            raise RuntimeError("no committed core state")
        holes = self.last_core.holes
        hole_by_id = {hole.hole_id: hole for hole in holes}
        old_patch_by_region = {
            patch.region_id: patch for patch in self.last_core.patches
        }
        patches: list[PatchMesh] = []
        candidates: list[dict] = []
        recomputed: list[str] = []
        for patch in self.last_core.patches:
            region_id = patch.region_id
            if region_id in affected_regions:
                rebuilt = self._rebuild_patch(hole_by_id[region_id], config, patch)
                patches.append(rebuilt)
                candidates.append(rebuilt.record(selected=True))
                recomputed.append(region_id)
            else:
                patches.append(patch)
                candidate = next(
                    record
                    for record in self.last_core.candidate_records
                    if record["region_id"] == region_id
                )
                candidates.append(deepcopy(candidate))
        stitched = stitch_patches(
            self.workflow.scan_mesh,
            patches,
            holes,
            stitching=config["stitching"],
        )
        displacement, actually_recomputed = compute_displacements_partial(
            stitched,
            self.workflow.maps,
            config,
            self.last_core.displacement,
            affected_regions,
            sample_z_range=self.workflow._z_range,
        )
        diagnostics = compute_diagnostics(stitched, displacement, config)
        core = CoreResult(
            holes=holes,
            candidate_records=candidates,
            patches=patches,
            stitched=stitched,
            displacement=displacement,
            diagnostics=diagnostics,
        )
        reused = sorted(set(displacement.regions) - set(actually_recomputed))
        return core, sorted(actually_recomputed), reused

    def _verify_local_against_full(
        self,
        local_core: CoreResult,
        full_core: CoreResult,
        config: dict,
    ) -> dict:
        local_disp = local_core.displacement.final_displacement
        full_disp = full_core.displacement.final_displacement
        local_normals = local_core.displacement.normals
        full_normals = full_core.displacement.normals
        if local_disp.shape != full_disp.shape or local_normals.shape != full_normals.shape:
            return {
                "passed": False,
                "reason": "topology or vertex count mismatch",
                "max_displacement_delta": None,
                "max_normal_delta": None,
                "max_normal_angle_delta_deg": None,
            }
        displacement_delta = float(np.max(np.abs(local_disp - full_disp)))
        normal_delta = float(np.max(np.abs(local_normals - full_normals)))
        normal_angle_delta = float(
            np.max(angle_between_deg(local_normals, full_normals))
        )
        tolerances = config.get("incremental", {})
        displacement_tol = float(tolerances.get("displacement_tolerance", 1.0e-9))
        normal_tol = float(tolerances.get("normal_tolerance", 1.0e-9))
        angle_tol = float(tolerances.get("normal_angle_tolerance_deg", 1.0e-6))
        passed = (
            displacement_delta <= displacement_tol
            and normal_delta <= normal_tol
            and normal_angle_delta <= angle_tol
        )
        return {
            "passed": bool(passed),
            "max_displacement_delta": displacement_delta,
            "max_normal_delta": normal_delta,
            "max_normal_angle_delta_deg": normal_angle_delta,
            "displacement_tolerance": displacement_tol,
            "normal_tolerance": normal_tol,
            "normal_angle_tolerance_deg": angle_tol,
            "local_vertex_count": int(len(local_disp)),
            "full_vertex_count": int(len(full_disp)),
        }

    def incremental_recompute(
        self,
        changes: list[dict] | dict,
        *,
        label: str = "incremental restoration recompute",
        publish: bool = True,
    ) -> dict:
        if self.last_core is None or self.last_config is None:
            raise RuntimeError("service is not bootstrapped")
        normalized, affected_regions, config = self._parse_changes(changes)
        local_core, recomputed, reused = self._local_core(config, affected_regions)
        full_core = self.workflow.compute_core(config)
        verification = self._verify_local_against_full(local_core, full_core, config)

        all_views = [view["view_id"] for view in config["rendering"]["views"]]
        if self.last_render_records:
            affected_views = [
                record["view_id"]
                for record in self.last_render_records
                if set(record.get("visible_regions", [])).intersection(affected_regions)
            ]
        else:
            affected_views = list(all_views)
        reused_views = [view_id for view_id in all_views if view_id not in affected_views]

        sequence, snapshot_id = self.repository.make_snapshot_id(config)
        run_dir = self.workflow.artifacts_dir / "runs" / snapshot_id
        event = {
            "event_id": f"recompute-{sequence:04d}",
            "kind": "incremental",
            "changed": normalized,
            "affected_regions": recomputed,
            "reused_regions": reused,
            "affected_views": affected_views,
            "reused_views": reused_views,
            "max_displacement_delta": verification["max_displacement_delta"],
            "max_normal_delta": verification["max_normal_delta"],
            "max_normal_angle_delta_deg": verification["max_normal_angle_delta_deg"],
            "tolerance": verification.get("displacement_tolerance"),
            "verification_passed": verification["passed"],
            "verification": verification,
            "created_at": utc_now(),
        }
        history = list(self.recompute_history) + [event]
        reused_by_view = {
            record["view_id"]: record for record in self.last_render_records
        }
        result = self.workflow.materialize_core(
            local_core,
            config,
            run_dir=run_dir,
            snapshot_id=snapshot_id,
            sequence=sequence,
            label=label,
            view_ids=affected_views,
            recompute_history=history,
            reused_renders=reused_by_view,
            previous_run_dir=self.last_run_dir,
            previous_snapshot_id=self.last_snapshot_id,
        )
        if publish:
            self.workflow.publish_result(result, label=label)
        self._set_from_result(result)
        return {
            "snapshot_id": snapshot_id,
            "sequence": sequence,
            "run_dir": str(run_dir),
            "changed": normalized,
            "affected_regions": recomputed,
            "reused_regions": reused,
            "affected_views": affected_views,
            "reused_views": reused_views,
            "local_full_verification": verification,
            "summary": result.summary,
        }

    def publish_working(self, *, label: str = "publish staged edits") -> dict:
        if not self.staged_edits:
            raise RuntimeError("there are no staged edits to publish")
        changes = list(self.staged_edits)
        result = self.incremental_recompute(changes, label=label, publish=True)
        self.repository.save_working_state(
            self.last_config,
            base_snapshot_id=self.last_snapshot_id,
            staged_edits=[],
            dirty=False,
        )
        self.staged_edits = []
        return result

    def full_recompute_and_publish(
        self,
        config: dict | None = None,
        *,
        label: str = "full restoration recompute",
    ) -> dict:
        requested = clone_config(config or self.last_config)
        result = self.workflow.run_full(requested, label=label, publish=True)
        self._set_from_result(result)
        return {
            "snapshot_id": result.snapshot_id,
            "summary": result.summary,
            "run_dir": str(result.run_dir),
        }
