from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .config import SOURCE_LABELS, clone_config
from .diagnostics import DiagnosticsResult, compute_diagnostics
from .displacement import DisplacementMapSet, DisplacementResult, compute_displacements
from .generator import generate_sample
from .holes import HoleRecord, extract_holes
from .io import write_binary_array, write_mesh_binary
from .mesh import Mesh
from .patches import PatchMesh, build_candidate_catalog
from .rendering import render_views
from .stitching import StitchedResult, stitch_patches
from .storage import Repository
from .util import ensure_dir, read_json, sha256_file, stable_hash, write_json


@dataclass
class PipelineResult:
    snapshot_id: str
    sequence: int
    label: str
    run_dir: Path
    config: dict
    sample_dir: Path
    scan_mesh: Mesh
    holes: list[HoleRecord]
    candidate_records: list[dict]
    patches: list[PatchMesh]
    stitched: StitchedResult
    displacement: DisplacementResult
    diagnostics: DiagnosticsResult
    render_records: list[dict]
    summary: dict
    file_manifest: dict[str, dict]
    recompute_history: list[dict] = field(default_factory=list)
    cached_region_payloads: dict[str, dict] = field(default_factory=dict)

    def summary_path(self) -> Path:
        return self.run_dir / "summary.json"


@dataclass
class CoreResult:
    holes: list[HoleRecord]
    candidate_records: list[dict]
    patches: list[PatchMesh]
    stitched: StitchedResult
    displacement: DisplacementResult
    diagnostics: DiagnosticsResult


def _role_for_path(relative_path: str) -> str:
    if relative_path.startswith("renders/"):
        return "render"
    if relative_path.startswith("stitch/"):
        return "stitch"
    if relative_path.startswith("displacement/"):
        return "displacement"
    if relative_path.startswith("diagnostics/"):
        return "diagnostics"
    if relative_path.startswith("analysis/"):
        return "analysis"
    if relative_path.startswith("patches/"):
        return "patch"
    if relative_path.startswith("summary"):
        return "summary"
    return "artifact"


def collect_file_manifest(run_dir: Path, *, include: set[str] | None = None) -> dict[str, dict]:
    manifest: dict[str, dict] = {}
    for path in sorted(run_dir.rglob("*")):
        if not path.is_file():
            continue
        relative = str(path.relative_to(run_dir))
        if include is not None and relative not in include:
            continue
        manifest[relative] = {
            "size": int(path.stat().st_size),
            "sha256": sha256_file(path),
            "role": _role_for_path(relative),
        }
    return manifest


class RestorationWorkflow:
    def __init__(
        self,
        *,
        sample_dir: str | Path = "artifacts/sample",
        artifacts_dir: str | Path = "artifacts",
        db_path: str | Path | None = None,
        auto_generate: bool = True,
    ):
        self.artifacts_dir = Path(artifacts_dir)
        self.sample_dir = Path(sample_dir)
        self.db_path = Path(db_path) if db_path else self.artifacts_dir / "restoration.db"
        ensure_dir(self.artifacts_dir)
        if auto_generate and not (self.sample_dir / "manifest.json").exists():
            generate_sample(self.sample_dir)
        self.sample_manifest = read_json(self.sample_dir / "manifest.json")
        self.scan_mesh = Mesh.load(self.sample_dir / "scan_mesh.json", name="scan_with_defects")
        self.symmetry = read_json(self.sample_dir / "symmetry.json")
        self.cameras = read_json(self.sample_dir / "cameras.json")
        self.truth = read_json(self.sample_dir / "truth.json")
        self.maps = DisplacementMapSet(self.sample_dir / "displacement_maps")
        self.repository = Repository(self.db_path, self.artifacts_dir)
        self._z_range = (
            float(self.sample_manifest["mesh"].get("z_min", self.scan_mesh.vertices[:, 2].min())),
            float(self.sample_manifest["mesh"].get("z_max", self.scan_mesh.vertices[:, 2].max())),
        )
        if not np.isfinite(self._z_range[0]) or not np.isfinite(self._z_range[1]):
            self._z_range = (
                float(self.scan_mesh.vertices[:, 2].min()),
                float(self.scan_mesh.vertices[:, 2].max()),
            )

    def analyze(self, config: dict) -> tuple[list[HoleRecord], list[PatchMesh], list[dict]]:
        holes = extract_holes(self.scan_mesh, sample_dir=self.sample_dir, truth=self.truth)
        patches, candidate_records = build_candidate_catalog(
            self.scan_mesh,
            holes,
            self.symmetry,
            config["stitching"],
            config["regions"],
        )
        return holes, patches, candidate_records

    def _save_patch_payloads(
        self,
        run_dir: Path,
        holes: list[HoleRecord],
        patches: list[PatchMesh],
    ) -> None:
        patch_dir = ensure_dir(run_dir / "patches")
        for hole in holes:
            write_json(
                patch_dir / f"hole_{hole.hole_id}.json",
                hole.to_dict(include_points=True),
            )
        for patch in patches:
            stem = patch.patch_id
            write_mesh_binary(
                patch_dir,
                stem,
                patch.vertices,
                patch.faces,
                extra={
                    "candidate_id": patch.candidate_id,
                    "region_id": patch.region_id,
                    "hole_id": patch.hole_id,
                    "source_kind": patch.source_kind,
                    "boundary_vertex_count": len(patch.boundary_global_indices),
                    "band_width": patch.band_width,
                },
            )
            write_binary_array(
                patch_dir / f"{stem}_vertex_normals.f32",
                patch.vertex_normals,
                "<f4",
            )
            write_json(
                patch_dir / f"{stem}_record.json",
                patch.record(selected=True),
            )

    def _save_displacement(
        self,
        run_dir: Path,
        displacement: DisplacementResult,
    ) -> tuple[list[dict], dict[str, dict]]:
        displacement_dir = ensure_dir(run_dir / "displacement")
        region_dir = ensure_dir(displacement_dir / "regions")
        source_dir = ensure_dir(displacement_dir / "sources")
        output: list[dict] = []
        extra_files: dict[str, dict] = {}

        write_mesh_binary(
            displacement_dir,
            "displaced",
            displacement.displaced_mesh.vertices,
            displacement.displaced_mesh.faces,
            extra={
                "role": "stitched mesh after unified displacement",
                "normal_recomputed": True,
            },
        )
        write_binary_array(displacement_dir / "final_displacement.f32", displacement.final_displacement, "<f4")
        write_binary_array(
            displacement_dir / "original_displacement.f32",
            displacement.original_displacement,
            "<f4",
        )
        write_binary_array(displacement_dir / "vertex_uv.f32", displacement.uv, "<f4")
        write_binary_array(displacement_dir / "normals.f32", displacement.normals, "<f4")
        write_json(
            displacement_dir / "metadata.json",
            {
                "vertex_count": int(len(displacement.final_displacement)),
                "normal_count": int(len(displacement.normals)),
                "final_displacement_file": "final_displacement.f32",
                "original_displacement_file": "original_displacement.f32",
                "vertex_uv_file": "vertex_uv.f32",
                "normals_file": "normals.f32",
                "displaced_mesh": "displaced_mesh.json",
                "baseline": displacement.baseline_params,
                "boundary_blend": displacement.metadata["boundary_blend"],
            },
        )

        for region_id in sorted(displacement.regions):
            region = displacement.regions[region_id]
            base = f"{region_id}"
            raw_file = region_dir / f"{base}_raw.f32"
            final_file = region_dir / f"{base}_final.f32"
            write_binary_array(raw_file, region.raw_values, "<f4")
            write_binary_array(final_file, region.final_values, "<f4")
            record = region.record()
            record["values_file"] = (
                f"displacement/regions/{base}_final.f32"
            )
            record["raw_values_file"] = (
                f"displacement/regions/{base}_raw.f32"
            )
            record["final_values_file"] = (
                f"displacement/regions/{base}_final.f32"
            )
            record["vertex_values_count"] = int(len(region.vertex_indices))
            for index, (source, layer_values) in enumerate(
                zip(record["sources"], region.source_layers)
            ):
                operation = source["operation_id"].replace("/", "_")
                layer_file = source_dir / f"{base}_{index:02d}_{operation}.f32"
                write_binary_array(layer_file, layer_values, "<f4")
                source["layer_file"] = (
                    f"displacement/sources/{layer_file.name}"
                )
                source["vertex_values_count"] = int(len(layer_values))
            output.append(record)
            extra_files[f"displacement/regions/{raw_file.name}"] = {
                "nan_count": int(np.count_nonzero(~np.isfinite(region.raw_values)))
            }
            extra_files[f"displacement/regions/{final_file.name}"] = {
                "nan_count": int(np.count_nonzero(~np.isfinite(region.final_values)))
            }
        write_json(displacement_dir / "regions.json", {"regions": output})
        return output, extra_files

    def compute_core(self, config: dict) -> CoreResult:
        config = clone_config(config)
        holes, patches, candidates = self.analyze(config)
        stitched = stitch_patches(
            self.scan_mesh,
            patches,
            holes,
            stitching=config["stitching"],
        )
        displacement = compute_displacements(
            stitched,
            self.maps,
            config,
            sample_z_range=self._z_range,
        )
        diagnostics = compute_diagnostics(stitched, displacement, config)
        return CoreResult(
            holes=holes,
            candidate_records=candidates,
            patches=patches,
            stitched=stitched,
            displacement=displacement,
            diagnostics=diagnostics,
        )

    def materialize_core(
        self,
        core: CoreResult,
        config: dict,
        *,
        run_dir: str | Path,
        snapshot_id: str,
        sequence: int,
        label: str,
        render: bool = True,
        view_ids: list[str] | None = None,
        recompute_history: list[dict] | None = None,
        reused_renders: dict[str, dict] | None = None,
        previous_run_dir: str | Path | None = None,
        previous_snapshot_id: str | None = None,
    ) -> PipelineResult:
        config = clone_config(config)
        run_dir = ensure_dir(run_dir)
        recompute_history = list(recompute_history or [])
        reused_renders = reused_renders or {}
        write_json(run_dir / "config.json", config)

        holes = core.holes
        patches = core.patches
        candidates = core.candidate_records
        stitched = core.stitched
        displacement = core.displacement
        diagnostics = core.diagnostics

        write_json(run_dir / "analysis" / "holes.json", {"holes": [hole.to_dict() for hole in holes]})
        write_json(
            run_dir / "analysis" / "patch_candidates.json",
            {
                "format": "symmetric-patch-candidate-list-v1",
                "candidate_count": len(candidates),
                "candidates": candidates,
            },
        )
        self._save_patch_payloads(run_dir, holes, patches)

        write_mesh_binary(
            run_dir / "stitch",
            "stitched",
            stitched.mesh.vertices,
            stitched.mesh.faces,
            extra={
                "role": "complete mesh after normal-constrained stitching",
                "watertight": stitched.summary["watertight_after_stitch"],
            },
        )
        write_json(
            run_dir / "stitch" / "boundary_angle_report.json",
            stitched.edge_report_document(),
        )
        write_json(run_dir / "stitch" / "summary.json", stitched.summary)

        displacement_records, _ = self._save_displacement(run_dir, displacement)
        write_json(
            run_dir / "diagnostics" / "continuity.json",
            diagnostics.document(),
        )

        render_records: list[dict] = []
        requested_views = set(view_ids) if view_ids is not None else None
        if render:
            renders = render_views(
                stitched,
                displacement,
                self.maps,
                config,
                run_dir / "renders",
                view_ids=view_ids,
            )
            for record in renders.values():
                record["image_file"] = f"renders/{record['image_file']}"
                record["depth_file"] = f"renders/{record['depth_file']}"
                record["normal_file"] = f"renders/{record['normal_file']}"
                record["band_mask_file"] = f"renders/{record['band_mask_file']}"
                record["reused_from_snapshot"] = None
                render_records.append(record)

            if requested_views is not None and previous_run_dir is not None:
                previous_run_dir = Path(previous_run_dir)
                for view_id, previous_record in reused_renders.items():
                    if view_id in requested_views:
                        continue
                    copied = dict(previous_record)
                    for key in ("image_file", "depth_file", "normal_file", "band_mask_file"):
                        source = previous_run_dir / previous_record[key]
                        target = run_dir / previous_record[key]
                        ensure_dir(target.parent)
                        if not source.exists():
                            raise FileNotFoundError(f"cannot reuse render artifact {source}")
                        shutil.copy2(source, target)
                    copied["reused_from_snapshot"] = (
                        previous_snapshot_id or previous_record.get("reused_from_snapshot")
                    )
                    copied["reuse_status"] = "reused_unchanged"
                    copied["source_view_id"] = previous_record["view_id"]
                    render_records.append(copied)
        render_records.sort(key=lambda item: item["view_id"])

        provisional_manifest = collect_file_manifest(run_dir)
        summary = self._build_summary(
            snapshot_id=snapshot_id,
            sequence=sequence,
            label=label,
            config=config,
            holes=holes,
            candidates=candidates,
            patches=patches,
            stitched=stitched,
            displacement=displacement,
            diagnostics=diagnostics,
            render_records=render_records,
            provisional_manifest=provisional_manifest,
            recompute_history=recompute_history,
        )
        write_json(run_dir / "summary.json", summary)
        write_json(run_dir / "displacement" / "regions.json", {"regions": displacement_records})
        self._write_summary_markdown(run_dir / "summary.md", summary)
        file_manifest = collect_file_manifest(run_dir)
        return PipelineResult(
            snapshot_id=snapshot_id,
            sequence=sequence,
            label=label,
            run_dir=run_dir,
            config=config,
            sample_dir=self.sample_dir,
            scan_mesh=self.scan_mesh,
            holes=holes,
            candidate_records=candidates,
            patches=patches,
            stitched=stitched,
            displacement=displacement,
            diagnostics=diagnostics,
            render_records=render_records,
            summary=summary,
            file_manifest=file_manifest,
            recompute_history=recompute_history,
        )

    def build(
        self,
        config: dict,
        *,
        run_dir: str | Path,
        snapshot_id: str,
        sequence: int,
        label: str,
        render: bool = True,
        view_ids: list[str] | None = None,
        recompute_history: list[dict] | None = None,
    ) -> PipelineResult:
        core = self.compute_core(config)
        return self.materialize_core(
            core,
            config,
            run_dir=run_dir,
            snapshot_id=snapshot_id,
            sequence=sequence,
            label=label,
            render=render,
            view_ids=view_ids,
            recompute_history=recompute_history,
        )

    def _build_summary(
        self,
        *,
        snapshot_id: str,
        sequence: int,
        label: str,
        config: dict,
        holes: list[HoleRecord],
        candidates: list[dict],
        patches: list[PatchMesh],
        stitched: StitchedResult,
        displacement: DisplacementResult,
        diagnostics: DiagnosticsResult,
        render_records: list[dict],
        provisional_manifest: dict[str, dict],
        recompute_history: list[dict],
    ) -> dict:
        patch_by_region = {patch.region_id: patch for patch in patches}
        candidate_by_region = {record["region_id"]: record for record in candidates}
        region_summaries: list[dict] = []
        for region_id in sorted(displacement.regions):
            region_disp = displacement.regions[region_id]
            patch = patch_by_region[region_id]
            candidate = candidate_by_region[region_id]
            edges = [
                edge for edge in stitched.edge_report if edge["region_id"] == region_id
            ]
            diag_region = next(
                (
                    item
                    for item in diagnostics.summary["regions"]
                    if item["region_id"] == region_id
                ),
                {
                    "over_threshold_count": 0,
                    "normal_max_angle_deg": 0.0,
                    "displacement_max_delta": 0.0,
                },
            )
            region_renders = [
                record["image_file"]
                for record in render_records
                if region_id in record.get("visible_regions", [])
            ]
            region_history = [
                event
                for event in recompute_history
                if region_id in event.get("affected_regions", [])
                or region_id in event.get("reused_regions", [])
            ]
            region_summaries.append(
                {
                    "region_id": region_id,
                    "region_kind": patch.metadata.get("region_kind", "unknown"),
                    "patch_id": patch.patch_id,
                    "candidate_id": patch.candidate_id,
                    "patch_source": patch.source_kind,
                    "patch_source_label": SOURCE_LABELS.get(patch.source_kind, patch.source_kind),
                    "patch_expected_coverage_area": float(candidate["expected_coverage_area"]),
                    "mapping_transform": candidate["mapping_transform"],
                    "source_region_face_count": candidate["source_region"]["face_count"],
                    "source_region_vertex_count": candidate["source_region"]["vertex_count"],
                    "boundary_vertex_count": len(patch.boundary_global_indices),
                    "transition_vertex_count": len(patch.vertices)
                    - len(patch.boundary_global_indices),
                    "transition_band_width": patch.band_width,
                    "normal_constraint_strength": patch.normal_constraint_strength,
                    "stitch_boundary_edge_count": len(edges),
                    "stitch_max_normal_angle_deg": float(
                        max((edge["normal_angle_deg"] for edge in edges), default=0.0)
                    ),
                    "stitch_max_raw_normal_angle_deg": float(
                        max((edge["raw_normal_angle_deg"] for edge in edges), default=0.0)
                    ),
                    "stitch_over_threshold_count": sum(
                        1 for edge in edges if edge["over_threshold"]
                    ),
                    "displacement_operation_sequence": region_disp.operation_sequence,
                    "displacement_sources": [
                        {
                            "operation_id": source["operation_id"],
                            "source_kind": source["source_kind"],
                            "source_label": source["source_label"],
                            "map_resolution": source["map_resolution"],
                            "parameters": source["parameters"],
                            "layer_file": source.get("layer_file"),
                            "layer_sha256": source["layer_values_sha256"],
                        }
                        for source in region_disp.sources
                    ],
                    "displacement_raw_range": [
                        region_disp.stats["raw_min"],
                        region_disp.stats["raw_max"],
                    ],
                    "displacement_final_range": [
                        region_disp.stats["final_min"],
                        region_disp.stats["final_max"],
                    ],
                    "displacement_stats": region_disp.stats,
                    "continuity_over_threshold_count": int(
                        diag_region["over_threshold_count"]
                    ),
                    "continuity_max_normal_angle_deg": float(
                        diag_region["normal_max_angle_deg"]
                    ),
                    "continuity_max_displacement_delta": float(
                        diag_region["displacement_max_delta"]
                    ),
                    "render_views": region_renders,
                    "recompute_history": region_history,
                    "sqlite_record_keys": {
                        "patch": {"snapshot_id": snapshot_id, "patch_id": patch.patch_id},
                        "displacement_region": {
                            "snapshot_id": snapshot_id,
                            "region_id": region_id,
                        },
                        "stitch_edge_count": len(edges),
                        "diagnostic_count": sum(
                            1
                            for item in diagnostics.items
                            if item["region_id"] == region_id
                        ),
                    },
                }
            )

        key_files = {
            path: descriptor
            for path, descriptor in provisional_manifest.items()
            if path
            in {
                "analysis/holes.json",
                "analysis/patch_candidates.json",
                "stitch/boundary_angle_report.json",
                "diagnostics/continuity.json",
                "displacement/regions.json",
            }
            or path.startswith("renders/")
        }
        summary = {
            "format": "ceramic-restoration-summary-v1",
            "snapshot_id": snapshot_id,
            "snapshot_sequence": sequence,
            "label": label,
            "seed": int(config["seed"]),
            "sample_content_sha256": self.sample_manifest["content_sha256"],
            "config_sha256": stable_hash(config),
            "mesh": {
                "scan_vertex_count": self.scan_mesh.vertex_count,
                "scan_face_count": self.scan_mesh.face_count,
                "complete_vertex_count": stitched.mesh.vertex_count,
                "complete_face_count": stitched.mesh.face_count,
                "hole_count": len(holes),
                "candidate_count": len(candidates),
                "residual_boundary_loop_count": stitched.summary[
                    "residual_boundary_loop_count"
                ],
                "watertight_after_stitch": stitched.summary["watertight_after_stitch"],
            },
            "regions": region_summaries,
            "global_stitch": stitched.summary,
            "global_displacement": {
                "final_min": float(displacement.final_displacement.min()),
                "final_max": float(displacement.final_displacement.max()),
                "final_mean": float(displacement.final_displacement.mean()),
                "original_min": float(displacement.original_displacement.min()),
                "original_max": float(displacement.original_displacement.max()),
                "baseline": displacement.baseline_params,
                "boundary_blend": displacement.metadata["boundary_blend"],
            },
            "global_diagnostics": diagnostics.summary,
            "diagnostic_thresholds": diagnostics.thresholds,
            "report_conflicts": diagnostics.conflicts,
            "renders": [
                {
                    "view_id": record["view_id"],
                    "image_file": record["image_file"],
                    "image_sha256": record["image_sha256"],
                    "visible_regions": record["visible_regions"],
                    "band_widths": record["band_widths"],
                }
                for record in render_records
            ],
            "recompute_history": recompute_history,
            "key_file_checksums": key_files,
            "sqlite_expectations": {
                "patch_record_count": len(patches),
                "displacement_region_count": len(displacement.regions),
                "displacement_source_count": sum(
                    len(region.sources) for region in displacement.regions.values()
                ),
                "stitch_edge_count": len(stitched.edge_report),
                "diagnostic_count": len(diagnostics.items),
                "conflict_count": len(diagnostics.conflicts),
                "render_count": len(render_records),
            },
            "provenance": {
                "sample_manifest": str(self.sample_dir / "manifest.json"),
                "sample_seed": int(self.sample_manifest["seed"]),
                "truth_file": str(self.sample_dir / "truth.json"),
                "renderer": "NumPy z-buffer, perspective, smooth normals, two lights",
                "displacement_unit": "scene units (sample interprets as metres)",
            },
        }
        return summary

    def _write_summary_markdown(self, path: Path, summary: dict) -> None:
        lines = [
            "# 陶壶修复记录摘要",
            "",
            f"- 快照: `{summary['snapshot_id']}`",
            f"- 标签: {summary['label']}",
            f"- 种子: `{summary['seed']}`",
            f"- 缝合后水密: `{summary['mesh']['watertight_after_stitch']}`",
            f"- 残存边界环: `{summary['mesh']['residual_boundary_loop_count']}`",
            "",
            "| 区域 | 补片来源 | 最大法线夹角 | 位移范围 | 连续性问题 | 渲染视图 |",
            "|---|---|---:|---|---:|---|",
        ]
        for region in summary["regions"]:
            displacement_range = (
                f"{region['displacement_final_range'][0]:.6f} … "
                f"{region['displacement_final_range'][1]:.6f}"
            )
            lines.append(
                "| {region} | {source} | {angle:.4f}° | {disp} | {issues} | {views} |".format(
                    region=region["region_id"],
                    source=region["patch_source_label"],
                    angle=region["stitch_max_normal_angle_deg"],
                    disp=displacement_range,
                    issues=region["continuity_over_threshold_count"],
                    views=", ".join(region["render_views"]),
                )
            )
        lines.extend(
            [
                "",
                "位移来源按操作序列合成；完整参数与文件校验值见 `summary.json` 和 SQLite 已发布快照。",
                "",
            ]
        )
        ensure_dir(path.parent)
        path.write_text("\n".join(lines), encoding="utf-8")

    def run_full(
        self,
        config: dict | None = None,
        *,
        label: str = "baseline restoration",
        publish: bool = True,
        snapshot_id: str | None = None,
        sequence: int | None = None,
        recompute_history: list[dict] | None = None,
    ) -> PipelineResult:
        config = clone_config(config)
        if snapshot_id is None or sequence is None:
            next_sequence, generated_id = self.repository.make_snapshot_id(config)
            sequence = next_sequence if sequence is None else sequence
            snapshot_id = generated_id if snapshot_id is None else snapshot_id
        run_dir = self.artifacts_dir / "runs" / snapshot_id
        if run_dir.exists():
            # A repeated preview with identical config gets a deterministic but
            # isolated directory rather than overwriting an archived snapshot.
            run_dir = self.artifacts_dir / "runs" / f"{snapshot_id}_{stable_hash(config)[:6]}"
        result = self.build(
            config,
            run_dir=run_dir,
            snapshot_id=snapshot_id,
            sequence=int(sequence),
            label=label,
            recompute_history=recompute_history,
        )
        if publish:
            self.publish_result(result, label=label)
        return result

    def publish_result(self, result: PipelineResult, *, label: str | None = None) -> str:
        return self.repository.publish(
            snapshot_id=result.snapshot_id,
            sequence=result.sequence,
            label=label or result.label,
            config=result.config,
            summary=result.summary,
            run_dir=result.run_dir,
            patch_records=result.candidate_records,
            displacement_records=[
                self._region_record_with_files(result, region_id)
                for region_id in sorted(result.displacement.regions)
            ],
            stitch_edges=result.stitched.edge_report,
            diagnostics=result.diagnostics.items,
            conflicts=result.diagnostics.conflicts,
            render_records=result.render_records,
            recompute_history=result.recompute_history,
            file_manifest=result.file_manifest,
        )

    def _region_record_with_files(self, result: PipelineResult, region_id: str) -> dict:
        region = result.displacement.regions[region_id]
        record = region.record()
        record["values_file"] = f"displacement/regions/{region_id}_final.f32"
        record["raw_values_file"] = f"displacement/regions/{region_id}_raw.f32"
        record["final_values_file"] = f"displacement/regions/{region_id}_final.f32"
        for index, source in enumerate(record["sources"]):
            operation = source["operation_id"].replace("/", "_")
            source["layer_file"] = (
                f"displacement/sources/{region_id}_{index:02d}_{operation}.f32"
            )
        return record

    def recover(self) -> dict | None:
        return self.repository.recover()

    def current_published(self) -> dict | None:
        return self.repository.published_payload()

    def ensure_baseline(self, config: dict | None = None) -> PipelineResult:
        latest = self.repository.latest_snapshot()
        if latest is not None:
            raise RuntimeError(
                f"database already contains published snapshot {latest['snapshot_id']}"
            )
        return self.run_full(config, label="baseline restoration", publish=True)
