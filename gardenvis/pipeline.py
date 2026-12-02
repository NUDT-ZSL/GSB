"""端到端流水线：生成场景 → 全量预演 → 差异清单 → 地图 → 快照 → 对照演示。"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from . import DIFF_REF_OCCLUDED_RETAINED, DIFF_REF_VISIBLE_CULLED
from .config import Config
from .diff import (
    build_diff_report, write_diff_csv, write_diff_json,
)
from .engine import PipelineEngine
from .generator import generate_scene
from .model import Scene, ViewResult
from .snapshot import (
    StaleSnapshotError, assert_fresh, compare_snapshots, load_snapshot,
    save_snapshot, write_comparison,
)
from .visualize import (
    plot_diff_map, plot_overview, plot_view_map, stats_table_html,
    write_gallery_html,
)


@dataclass
class ProfileArtifacts:
    profile: str
    scene: Scene
    engine: PipelineEngine
    results: dict[str, ViewResult]
    diff_report: Any
    paths: dict[str, Path] = field(default_factory=dict)
    snapshot: Any = None
    map_paths: list[Path] = field(default_factory=list)
    gallery: Path | None = None
    elapsed_s: float = 0.0


def _view_stats_rows(scene: Scene, results: dict[str, ViewResult]) -> list[dict[str, Any]]:
    rows = []
    for view in sorted(scene.views, key=lambda v: v.index):
        s = results[view.view_id].summary()
        rows.append(s)
    return rows


def process_profile(cfg: Config, profile: str, *, make_maps: bool = True) -> ProfileArtifacts:
    t_start = time.perf_counter()
    out = Path(cfg.output_dir)
    scene = generate_scene(profile, cfg)  # 固定种子、写场景与解析参考
    engine = PipelineEngine(scene, cfg, quality="hierarchical")
    results = engine.run_all()
    diff_report = build_diff_report(scene, results)

    paths: dict[str, Path] = {}
    diff_csv = out / "diffs" / f"{profile}_visibility_diff.csv"
    diff_json = out / "diffs" / f"{profile}_visibility_diff.json"
    write_diff_csv(diff_report, diff_csv)
    write_diff_json(diff_report, diff_json)
    paths["diff_csv"] = diff_csv
    paths["diff_json"] = diff_json

    map_paths: list[Path] = []
    gallery = None
    if make_maps:
        map_dir = out / "maps" / profile
        entries: list[dict[str, str]] = []
        overview_path = map_dir / "overview.png"
        plot_overview(scene, results, overview_path, dpi=int(cfg.map_dpi * 0.85))
        map_paths.append(overview_path)
        entries.append({
            "src": overview_path.name,
            "caption": f"{profile} 全部 {len(scene.views)} 个机位俯视总览",
        })
        for view in sorted(scene.views, key=lambda v: v.index):
            vr = results[view.view_id]
            recs = [r for r in diff_report.records if r["view_id"] == view.view_id]
            png = map_dir / f"{view.view_id}_topdown.png"
            plot_view_map(scene, vr, png, diff_records=recs,
                          dpi=int(cfg.map_dpi), color_mode="batch")
            map_paths.append(png)
            oc = vr.occlusion.counts() if vr.occlusion else {}
            entries.append({
                "src": png.name,
                "caption": (f"{view.view_id} {view.note}｜候选 {vr.frustum.counts()['n_candidate']} "
                            f"完全遮挡 {oc.get('n_full', 0)} 保留 {vr.visible_ids.size} "
                            f"批次 {len(vr.batches)}"),
            })
        rows = _view_stats_rows(scene, results)
        cols = [
            ("view_id", "视角"), ("n_total", "实例总数"), ("n_candidate", "粗剔除候选"),
            ("n_full", "完全遮挡"), ("n_partial", "部分可见"), ("n_none", "无遮挡"),
            ("n_visible", "最终保留"), ("n_batches", "批次数"),
            ("n_coarse_early_terminated", "粗层提前终止"),
        ]
        tables = stats_table_html(rows, cols)
        gallery = write_gallery_html(
            map_dir / "gallery.html",
            f"园林植被可见性预演 · {profile}（种子 {cfg.seed}）",
            entries, tables_html=tables,
            badges=[
                {"label": "遮挡体版本", "value": scene.occluder_version, "tone": "ok"},
                {"label": "视角集合", "value": scene.view_set_id[:12], "tone": ""},
                {"label": "差异总数", "value": str(diff_report.totals["total"]),
                 "tone": "ok" if diff_report.totals["total"] == 0 else "bad"},
            ],
        )
        paths["gallery"] = gallery

    snap_dir = out / "snapshots" / "runs" / f"{profile}_{scene.occluder_version}_{int(time.time())}"
    snap = save_snapshot(snap_dir, scene, results, cfg_dict=cfg.to_dict())
    paths["snapshot"] = snap.directory / "snapshot.json"

    report = {
        "profile": profile,
        "seed": cfg.seed,
        "scene_id": scene.scene_id,
        "view_set_id": scene.view_set_id,
        "occluder_version": scene.occluder_version,
        "n_instances": len(scene.instances),
        "n_views": len(scene.views),
        "diff_totals": diff_report.totals,
        "per_view": _view_stats_rows(scene, results),
        "batch_tradeoff_example": _tradeoff_summary(scene, results),
        "timing_s": {
            "total": round(time.perf_counter() - t_start, 3),
            "per_view_ms": {
                vid: {k: round(v, 2) for k, v in results[vid].timing.items()}
                for vid in results
            },
        },
        "artifacts": {k: str(v) for k, v in paths.items()},
    }
    report_path = out / "reports" / f"{profile}_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    paths["report"] = report_path

    return ProfileArtifacts(
        profile=profile, scene=scene, engine=engine, results=results,
        diff_report=diff_report, paths=paths, snapshot=snap,
        map_paths=map_paths, gallery=gallery,
        elapsed_s=time.perf_counter() - t_start,
    )


def _tradeoff_summary(scene: Scene, results: dict[str, ViewResult]) -> dict[str, Any]:
    from .batches import batch_tradeoff_table

    first_vid = sorted(results)[0]
    return {
        "view_id": first_vid,
        "table": batch_tradeoff_table(scene.instances, results[first_vid].visible_ids),
        "default_cap": "batch_max_instances=8192（每键至少一批，切块仅在超容量时发生）",
    }


def run_naive_demo(cfg: Config, garden: ProfileArtifacts) -> dict[str, Any]:
    """用粗糙基线（球心视锥 + 无遮挡查询）复现任务描述的两类错误并产出差异清单。"""
    out = Path(cfg.output_dir)
    scene = garden.scene
    naive = PipelineEngine(scene, cfg, quality="naive_center_frustum")
    results = naive.run_all()
    report = build_diff_report(scene, results)
    diff_csv = out / "diffs" / "garden_naive_visibility_diff.csv"
    diff_json = out / "diffs" / "garden_naive_visibility_diff.json"
    write_diff_csv(report, diff_csv)
    write_diff_json(report, diff_json)

    map_dir = out / "maps" / "naive_garden"
    entries = []
    for view in sorted(scene.views, key=lambda v: v.index):
        vr = results[view.view_id]
        recs = [r for r in report.records if r["view_id"] == view.view_id]
        png = map_dir / f"{view.view_id}_naive_diff.png"
        plot_diff_map(scene, vr, recs, png)
        entries.append({"src": png.name,
                        "caption": f"{view.view_id} 粗糙基线差异位置（{len(recs)} 条）"})
    write_gallery_html(
        map_dir / "gallery.html", "粗糙剔除基线差异复核（球心视锥 + 无遮挡）",
        entries,
        badges=[{"label": "差异总数", "value": str(report.totals["total"]), "tone": "bad"}],
    )
    summary = {
        "diff_totals": report.totals,
        "per_view": report.per_view,
        "diff_csv": str(diff_csv),
        "diff_json": str(diff_json),
        "map_dir": str(map_dir),
    }
    (out / "reports" / "naive_demo.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def run_incremental_demo(cfg: Config) -> dict[str, Any]:
    """相机路径调整 + 遮挡体移动/缩放的增量重算与全量等价核对。"""
    out = Path(cfg.output_dir)
    inc_dir = out / "snapshots" / "incremental"
    inc_dir.mkdir(parents=True, exist_ok=True)
    scene = generate_scene("garden", cfg, compute_reference=False, write=False)
    first_vid = sorted(scene.views, key=lambda v: v.index)[0].view_id
    engine = PipelineEngine(scene, cfg, quality="hierarchical")
    engine.run_all()
    snap_a = save_snapshot(inc_dir / "run_A_camera_v1", scene, engine.results,
                           cfg_dict=cfg.to_dict(), run_id="inc-A-camera-v1")

    # 阶段 B：只改第一个视角（garden 为 g_v00）相机参数（机位沿路径前移 + 朝向微调）
    cam_change = {
        "eye": np.array([float(scene.get_view(first_vid).eye[0]) + 1.2,
                         1.72, float(scene.get_view(first_vid).eye[2]) + 1.0]),
        "target": np.array([float(scene.get_view(first_vid).target[0]) + 0.6,
                            1.35, float(scene.get_view(first_vid).target[2]) + 0.8]),
    }
    engine.apply_camera_change(first_vid, **cam_change)
    plan_b = engine.incremental_update(changed_camera_ids=[first_vid])
    snap_b = save_snapshot(inc_dir / "run_B_camera_v2", scene, engine.results,
                           cfg_dict=cfg.to_dict(), run_id="inc-B-camera-v2")
    comp_ab = compare_snapshots(snap_a, snap_b)
    write_comparison(comp_ab, out / "reports" / "camera_path_comparison.json")

    # 阶段 B 等价核对：对相机改动后的场景做全新全量
    fresh_b = PipelineEngine(scene, cfg).run_all()
    equiv_b = _compare_results(engine.results, fresh_b, scene)

    # 阶段 C：移动并缩放 low_wall 遮挡体
    old_wall_center, old_wall_radius = scene.get_occluder("low_wall").bounding_sphere()
    engine.apply_occluder_transform(
        "low_wall", translation=np.array([12.8, 0.7425, 10.0]), scale=1.35)
    plan_c = engine.incremental_update(changed_occ_ids=["low_wall"])
    snap_c = save_snapshot(inc_dir / "run_C_occ_moved", scene, engine.results,
                          cfg_dict=cfg.to_dict(), run_id="inc-C-occ-moved")
    comp_bc = compare_snapshots(snap_b, snap_c)
    write_comparison(comp_bc, out / "reports" / "occluder_change_comparison.json")

    fresh_c = PipelineEngine(scene, cfg).run_all()
    equiv_c = _compare_results(engine.results, fresh_c, scene)

    # 快照版本校验演示
    version_check = _snapshot_version_checks(cfg, snap_a, snap_b, snap_c, scene)

    result = {
        "stage_B_camera": {
            "affected_views": plan_b.affected_views,
            "reasons": plan_b.reasons,
            "changed_view": first_vid,
            "expected_affected": [first_vid],
            "affected_exact": plan_b.affected_views == [first_vid],
            "equivalent_to_full": equiv_b["equivalent"],
            "per_view": equiv_b["per_view"],
        },
        "stage_C_occluder": {
            "changed_occ": "low_wall",
            "old_bounding_sphere": {"center": [round(float(x), 3) for x in old_wall_center],
                                    "radius": round(float(old_wall_radius), 3)},
            "affected_views": plan_c.affected_views,
            "reasons": plan_c.reasons,
            "n_views": len(scene.views),
            "affected_is_subset": len(plan_c.affected_views) < len(scene.views),
            "equivalent_to_full": equiv_c["equivalent"],
            "per_view": equiv_c["per_view"],
        },
        "camera_path_comparison": {
            "file": str(out / "reports" / "camera_path_comparison.json"),
            "total_added": comp_ab["total_added"], "total_removed": comp_ab["total_removed"],
        },
        "occluder_change_comparison": {
            "file": str(out / "reports" / "occluder_change_comparison.json"),
            "total_added": comp_bc["total_added"], "total_removed": comp_bc["total_removed"],
        },
        "snapshot_version_check": version_check,
        "snapshot_dirs": {
            "A": str(snap_a.directory), "B": str(snap_b.directory), "C": str(snap_c.directory),
        },
    }
    report_path = out / "reports" / "incremental_equivalence.json"
    report_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def _compare_results(inc: dict[str, ViewResult], full: dict[str, ViewResult],
                     scene: Scene) -> dict[str, Any]:
    per_view: dict[str, Any] = {}
    all_eq = True
    for view in sorted(scene.views, key=lambda v: v.index):
        vid = view.view_id
        a = inc[vid]
        b = full[vid]
        set_eq = set(int(i) for i in a.visible_ids) == set(int(i) for i in b.visible_ids)
        cand_eq = set(int(i) for i in a.frustum.candidate_ids) == \
            set(int(i) for i in b.frustum.candidate_ids)
        batch_eq = _batch_signature(a) == _batch_signature(b)
        ok = set_eq and cand_eq and batch_eq
        all_eq &= ok
        per_view[vid] = {
            "visible_set_equal": set_eq,
            "candidate_set_equal": cand_eq,
            "batch_signature_equal": batch_eq,
            "n_visible_inc": int(a.visible_ids.size),
            "n_visible_full": int(b.visible_ids.size),
        }
    return {"equivalent": all_eq, "per_view": per_view}


def _batch_signature(vr: ViewResult) -> list[tuple[int, int, tuple[int, ...]]]:
    return sorted(
        (b.species_id, b.material_id, tuple(int(i) for i in np.sort(b.instance_ids)))
        for b in vr.batches
    )


def _snapshot_version_checks(cfg: Config, snap_a, snap_b, snap_c, scene_current: Scene) -> dict:
    out: dict[str, Any] = {}
    # 当前场景 = 相机改 + 墙移动缩放后的 S2；snap_b 对应 S1（遮挡版本旧）
    try:
        assert_fresh(snap_b, scene_current)
        out["stale_occ_rejected"] = False
        out["stale_occ_message"] = "未拒绝（异常）"
    except StaleSnapshotError as exc:
        out["stale_occ_rejected"] = True
        out["stale_occ_message"] = str(exc)
    try:
        assert_fresh(snap_c, scene_current)
        out["fresh_current_accepted"] = True
    except StaleSnapshotError as exc:
        out["fresh_current_accepted"] = False
        out["fresh_current_message"] = str(exc)
    # 相机路径集合变化：snap_a 与当前 view_set 不同，开启 view_set 校验应拒绝
    try:
        assert_fresh(snap_a, scene_current, check_view_set=True)
        out["viewset_change_rejected"] = False
    except StaleSnapshotError as exc:
        out["viewset_change_rejected"] = True
        out["viewset_message"] = str(exc)
    # 旧快照文件仍在磁盘上（保留上一轮）
    out["previous_snapshots_retained"] = all(
        (s.directory / "snapshot.json").exists() for s in (snap_a, snap_b, snap_c))
    return out


def run_full_pipeline(cfg: Config) -> dict[str, Any]:
    Path(cfg.output_dir).mkdir(parents=True, exist_ok=True)
    artifacts: dict[str, ProfileArtifacts] = {}
    for profile in cfg.profiles:
        artifacts[profile] = process_profile(cfg, profile)
        print(f"[pipeline] {profile}: {len(artifacts[profile].scene.instances)} 实例, "
              f"差异 {artifacts[profile].diff_report.totals['total']}, "
              f"用时 {artifacts[profile].elapsed_s:.1f}s")

    naive_summary = None
    if cfg.run_naive_demo and "garden" in artifacts:
        naive_summary = run_naive_demo(cfg, artifacts["garden"])
        print(f"[naive] 粗糙基线差异总数 {naive_summary['diff_totals']['total']}")

    incremental_summary = None
    if cfg.run_incremental_demo:
        incremental_summary = run_incremental_demo(cfg)
        print(f"[incremental] 相机阶段等价={incremental_summary['stage_B_camera']['equivalent_to_full']} "
              f"受影响={incremental_summary['stage_B_camera']['affected_views']}; "
              f"遮挡阶段等价={incremental_summary['stage_C_occluder']['equivalent_to_full']} "
              f"受影响={incremental_summary['stage_C_occluder']['affected_views']}")

    index = _write_top_index(cfg, artifacts, naive_summary, incremental_summary)
    return {
        "artifacts": artifacts,
        "naive": naive_summary,
        "incremental": incremental_summary,
        "index": index,
    }


def _write_top_index(cfg: Config, artifacts: dict[str, ProfileArtifacts],
                     naive: dict | None, incremental: dict | None) -> Path:
    out = Path(cfg.output_dir)
    cards = []
    for profile, art in artifacts.items():
        cards.append({
            "src": f"maps/{profile}/gallery.html",
            "caption": f"{profile} 可视化图库（{len(art.scene.views)} 视角 / "
                       f"{len(art.scene.instances)} 实例 / 差异 {art.diff_report.totals['total']}）",
        })
    if naive:
        cards.append({"src": "maps/naive_garden/gallery.html",
                      "caption": "粗糙剔除基线差异复核图库"})
    entries = [{"src": c["src"], "caption": c["caption"]} for c in cards]
    badges = [{"label": "输出目录", "value": str(out)}]
    if incremental:
        ok = incremental["stage_B_camera"]["equivalent_to_full"] and \
            incremental["stage_C_occluder"]["equivalent_to_full"]
        badges.append({"label": "增量=全量", "value": "一致" if ok else "不一致",
                        "tone": "ok" if ok else "bad"})
    path = write_gallery_html(out / "index.html", "园林植被可见性预演系统 · 总览",
                              entries, badges=badges)
    return path
