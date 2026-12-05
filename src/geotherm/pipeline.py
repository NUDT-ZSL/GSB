"""管线编排：读取清单/配置 → 场分离 → 双假设裁定 → 行序重建 →
自适应去交错 → 质量核验 → 快照 → 标记修订增量重算 → 全量对照。"""
from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .common import (
    ROOT, dump_json, frame_hash, load_config, load_json, load_npy, read_csv,
    resolve, save_npy, write_csv, write_png,
)
from .deinterlace import (
    METHOD_MC_SPATIAL, METHOD_MERGE, estimate_frame_motion, mc_spatial_deinterlace,
)
from .motion import residual_energy
from .order import ORDER_LABELS, assemble_frame, confidence_from_margin, decide_order
from .quality import Region, evaluate_quality


# ---------------------------------------------------------------------------
# 标记表
# ---------------------------------------------------------------------------

@dataclass
class MarkerSeg:
    clip_id: str
    seg_id: str
    frame_start: int
    frame_end: int
    declared_field_order: str
    is_injected_wrong: bool = False
    note: str = ""


def load_markers(root: Path, rel_path: str) -> dict[str, list[MarkerSeg]]:
    rows = read_csv(resolve(root, rel_path))
    by_clip: dict[str, list[MarkerSeg]] = {}
    for row in rows:
        seg = MarkerSeg(
            clip_id=row["clip_id"],
            seg_id=row["seg_id"],
            frame_start=int(row["frame_start"]),
            frame_end=int(row["frame_end"]),
            declared_field_order=row["declared_field_order"],
            is_injected_wrong=str(row.get("is_injected_wrong", "0")) in ("1", "true", "True"),
            note=row.get("note", ""),
        )
        by_clip.setdefault(seg.clip_id, []).append(seg)
    for segs in by_clip.values():
        segs.sort(key=lambda s: s.frame_start)
    return by_clip


def marker_order_at(segs: list[MarkerSeg] | None, frame: int) -> str:
    if not segs:
        return "odd_first"
    for seg in segs:
        if seg.frame_start <= frame < seg.frame_end:
            return seg.declared_field_order
    return segs[-1].declared_field_order


def write_markers_csv(path: Path, markers: dict[str, list[MarkerSeg]]) -> None:
    rows = []
    for cid in sorted(markers):
        for seg in sorted(markers[cid], key=lambda s: s.frame_start):
            rows.append({
                "clip_id": seg.clip_id,
                "seg_id": seg.seg_id,
                "frame_start": seg.frame_start,
                "frame_end": seg.frame_end,
                "declared_field_order": seg.declared_field_order,
                "is_injected_wrong": int(seg.is_injected_wrong),
                "note": seg.note,
            })
    write_csv(path, rows)


# ---------------------------------------------------------------------------
# 单帧结果
# ---------------------------------------------------------------------------

@dataclass
class FrameResult:
    frame: int
    r_odd_first: float
    r_even_first: float
    comp_intra_odd: float
    comp_inter_odd: float
    comp_intra_even: float
    comp_inter_even: float
    decision_code: int
    decision: str
    confidence: float
    declared_marker: str
    marker_matches_decision: bool
    motion_px: float
    motion_field_rows: float
    motion_gt_px: float
    threshold: float
    threshold_compare: str
    method_code: int
    method: str
    comb_recon: float
    jag_recon_abs: float
    jag_recon_ratio: float
    comb_deint: float
    jag_deint_abs: float
    jag_deint_ratio: float
    comb_marker: float
    jag_marker_ratio: float
    over_comb: bool
    over_jag: bool
    over_threshold: bool
    regions: list[Region] = field(default_factory=list)
    marker_regions: list[Region] = field(default_factory=list)
    recon: np.ndarray | None = None
    deint: np.ndarray | None = None
    marker_recon: np.ndarray | None = None


def _region_json(regions: list[Region]) -> str:
    return json.dumps([r.as_dict() for r in regions], ensure_ascii=False)


def _region_ranges(regions: list[Region]) -> str:
    return ";".join(f"[{r.row_start},{r.row_end})" for r in regions)


def evaluate_frame(i: int, O: np.ndarray, E: np.ndarray, motion_gt: float,
                   declared_order: str, proc: dict[str, Any],
                   clip_id: str) -> FrameResult:
    """对第 i 帧执行完整裁定/重建/自适应去交错/质量核验。"""
    radius_order = int(proc["order_search_radius_field_rows"])
    radius_motion = int(proc["motion_search_radius_field_rows"])
    block = int(proc["block_size"])
    threshold = float(proc["motion_threshold_recon_px"])
    inter_w = float(proc["order_score_inter_weight"])
    blend_w = float(proc["mc_blend_earlier_weight"])

    oi, ei = O[i].astype(np.float64), E[i].astype(np.float64)

    # --- 要求 1：两种场序假设下的逐帧残差能量（含组成项，供复核） ---
    intra_of, _ = residual_energy(O[i], E[i], radius=radius_order)
    intra_ef, _ = residual_energy(E[i], O[i], radius=radius_order)
    if i < O.shape[0] - 1:
        inter_of, _ = residual_energy(E[i], O[i + 1], radius=radius_order)
        inter_ef, _ = residual_energy(O[i], E[i + 1], radius=radius_order)
    else:
        inter_of, _ = residual_energy(E[i - 1], O[i], radius=radius_order)
        inter_ef, _ = residual_energy(O[i - 1], E[i], radius=radius_order)
    r_of = (1.0 - inter_w) * intra_of + inter_w * inter_of
    r_ef = (1.0 - inter_w) * intra_ef + inter_w * inter_ef

    code = decide_order(r_of, r_ef)
    decision = ORDER_LABELS[code]
    confidence = confidence_from_margin(r_of, r_ef)

    # --- 要求 3：按判定场序重组行序 ---
    h_px = O[i].shape[0] * 2
    recon = assemble_frame(O[i], E[i], code, h_px)

    # 按当前标记（修订前后）组装的基线帧，用于对照“按标记反交错”的伪影
    marker_code = 0 if declared_order == "odd_first" else 1
    marker_recon = assemble_frame(O[i], E[i], marker_code, h_px)

    # --- 要求 4：正确行序帧上的场内运动量与自适应方式选择 ---
    fm = estimate_frame_motion(O[i], E[i], code, block_size=block,
                                radius=radius_motion)
    motion_px = float(fm.motion_recon_px)
    if motion_px <= threshold:
        deint = np.ascontiguousarray(recon)
        method = METHOD_MERGE
        threshold_compare = f"motion {motion_px:.6f} <= threshold {threshold:.6f}"
    else:
        deint = mc_spatial_deinterlace(O[i], E[i], code, fm, blend_w)
        method = METHOD_MC_SPATIAL
        threshold_compare = f"motion {motion_px:.6f} > threshold {threshold:.6f}"
    method_code = 0 if method == METHOD_MERGE else 1

    # --- 要求 5：质量指标与行区（去交错结果 + 重建/标记基线对照） ---
    q_deint = evaluate_quality(deint, proc, clip_id, i)
    q_recon = evaluate_quality(recon, proc, clip_id, i)
    q_marker = evaluate_quality(marker_recon, proc, clip_id, i)

    return FrameResult(
        frame=i,
        r_odd_first=float(r_of),
        r_even_first=float(r_ef),
        comp_intra_odd=float(intra_of),
        comp_inter_odd=float(inter_of),
        comp_intra_even=float(intra_ef),
        comp_inter_even=float(inter_ef),
        decision_code=code,
        decision=decision,
        confidence=confidence,
        declared_marker=declared_order,
        marker_matches_decision=(declared_order == decision),
        motion_px=motion_px,
        motion_field_rows=float(fm.motion_field_rows) if fm is not None else 0.0,
        motion_gt_px=float(motion_gt),
        threshold=threshold,
        threshold_compare=threshold_compare,
        method_code=method_code,
        method=method,
        comb_recon=q_recon["comb_residual"],
        jag_recon_abs=q_recon["jaggedness_abs"],
        jag_recon_ratio=q_recon["jag_ratio"],
        comb_deint=q_deint["comb_residual"],
        jag_deint_abs=q_deint["jaggedness_abs"],
        jag_deint_ratio=q_deint["jag_ratio"],
        comb_marker=q_marker["comb_residual"],
        jag_marker_ratio=q_marker["jag_ratio"],
        over_comb=q_deint["over_comb"],
        over_jag=q_deint["over_jag"],
        over_threshold=q_deint["over_threshold"],
        regions=q_deint["regions"],
        marker_regions=q_marker["regions"],
        recon=recon,
        deint=deint,
        marker_recon=marker_recon,
    )


def load_clip_arrays(root: Path, meta: dict[str, Any]) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    inter = load_npy(resolve(root, meta["interlaced_path"]))
    n, h_px, w = inter.shape
    assert h_px % 2 == 0
    odd = np.ascontiguousarray(inter[:, 0::2, :])
    even = np.ascontiguousarray(inter[:, 1::2, :])
    motion_rows = read_csv(resolve(root, meta["motion_gt_path"]))
    motion_gt = np.array([float(r["motion_gt_recon_px"]) for r in motion_rows], dtype=np.float64)
    return inter, odd, even, motion_gt


def compute_clip_frames(root: Path, cfg: dict[str, Any], meta: dict[str, Any],
                        markers: dict[str, list[MarkerSeg]],
                        frame_range: tuple[int, int] | None = None) -> list[FrameResult]:
    """计算整段或仅 [lo,hi) 帧区间（区间边界帧所需邻域数组已全部载入）。"""
    proc = cfg["processing"]
    _, odd, even, motion_gt = load_clip_arrays(root, meta)
    n = meta["n_frames"]
    segs = markers.get(meta["clip_id"], [])
    if frame_range is None:
        indices = list(range(n))
    else:
        lo, hi = frame_range
        indices = list(range(lo, hi))
    results = []
    for i in indices:
        declared = marker_order_at(segs, i)
        results.append(evaluate_frame(i, odd, even, motion_gt[i], declared, proc,
                                       meta["clip_id"]))
    return results


# ---------------------------------------------------------------------------
# 表格行序列化
# ---------------------------------------------------------------------------

def order_table_row(fr: FrameResult, title: str = "") -> dict[str, Any]:
    return {
        "clip_id": "",  # 由写出方填充
        "title": title,
        "frame": fr.frame,
        "residual_odd_first": f"{fr.r_odd_first:.10f}",
        "residual_even_first": f"{fr.r_even_first:.10f}",
        "intra_odd_first": f"{fr.comp_intra_odd:.10f}",
        "inter_odd_first": f"{fr.comp_inter_odd:.10f}",
        "intra_even_first": f"{fr.comp_intra_even:.10f}",
        "inter_even_first": f"{fr.comp_inter_even:.10f}",
        "decision": fr.decision,
        "decision_code": fr.decision_code,
        "confidence": f"{fr.confidence:.6f}",
        "declared_marker": fr.declared_marker,
        "marker_matches_decision": int(fr.marker_matches_decision),
        "energy_ratio_max_over_min": f"{max(fr.r_odd_first, fr.r_even_first) / (min(fr.r_odd_first, fr.r_even_first) + 1e-12):.6f}",
    }


def method_table_row(fr: FrameResult) -> dict[str, Any]:
    return {
        "frame": fr.frame,
        "motion_est_recon_px": f"{fr.motion_px:.6f}",
        "motion_field_rows": f"{fr.motion_field_rows:.6f}",
        "motion_gt_recon_px": f"{fr.motion_gt_px:.6f}",
        "motion_threshold_recon_px": f"{fr.threshold:.6f}",
        "threshold_compare": fr.threshold_compare,
        "selected_method": fr.method,
        "method_code": fr.method_code,
    }


def quality_table_row(fr: FrameResult) -> dict[str, Any]:
    return {
        "frame": fr.frame,
        "comb_residual_recon": f"{fr.comb_recon:.6f}",
        "jag_ratio_recon": f"{fr.jag_recon_ratio:.6f}",
        "comb_residual_deint": f"{fr.comb_deint:.6f}",
        "jaggedness_abs_deint": f"{fr.jag_deint_abs:.6f}",
        "jag_ratio_deint": f"{fr.jag_deint_ratio:.6f}",
        "comb_residual_marker_baseline": f"{fr.comb_marker:.6f}",
        "jag_ratio_marker_baseline": f"{fr.jag_marker_ratio:.6f}",
        "comb_threshold": "",
        "over_comb": int(fr.over_comb),
        "over_jag": int(fr.over_jag),
        "over_threshold": int(fr.over_threshold),
        "jaggy_regions": _region_ranges(fr.regions),
        "jaggy_regions_json": _region_json(fr.regions),
        "marker_baseline_regions_json": _region_json(fr.marker_regions),
    }


def diagnostic_row(cid: str, title: str, role: str, fr: FrameResult,
                   scratch_hint: str = "",
                   scratch_track_row: int | None = None) -> dict[str, Any]:
    q = quality_table_row(fr)
    return {
        "clip_id": cid,
        "title": title,
        "sample_role": role,
        "frame": fr.frame,
        "decided_field_order": fr.decision,
        "order_confidence": f"{fr.confidence:.6f}",
        "residual_odd_first": f"{fr.r_odd_first:.10f}",
        "residual_even_first": f"{fr.r_even_first:.10f}",
        "declared_marker": fr.declared_marker,
        "marker_vs_decision": "same" if fr.marker_matches_decision else "OPPOSITE",
        "motion_est_recon_px": f"{fr.motion_px:.6f}",
        "motion_gt_recon_px": f"{fr.motion_gt_px:.6f}",
        "motion_threshold_recon_px": f"{fr.threshold:.6f}",
        "threshold_comparison": fr.threshold_compare,
        "deinterlace_method": fr.method,
        "comb_residual_deint": f"{fr.comb_deint:.6f}",
        "jag_ratio_deint": f"{fr.jag_deint_ratio:.6f}",
        "over_threshold": int(fr.over_threshold),
        "jaggy_region_ranges_0based": q["jaggy_regions"],
        "jaggy_regions_json": q["jaggy_regions_json"],
        "marker_baseline_region_ranges": _region_ranges(fr.marker_regions),
        "scratch_feature_hint_rows": scratch_hint,
        "scratch_track_recon_row_0based": "" if scratch_track_row is None else scratch_track_row,
    }


# ---------------------------------------------------------------------------
# 产物写出与快照
# ---------------------------------------------------------------------------

def _annotated_tile(frame_u8: np.ndarray, regions: list[Region],
                    color: tuple[int, int, int] = (255, 70, 70)) -> np.ndarray:
    from .common import draw_rectangle, gray_to_rgb

    rgb = gray_to_rgb(frame_u8)
    for reg in regions:
        rgb = draw_rectangle(rgb, reg.row_start, reg.row_end, 0, rgb.shape[1], color, thickness=1)
    return rgb


def write_clip_artifacts(out_dir: Path, meta: dict[str, Any], frames: list[FrameResult],
                         cfg: dict[str, Any], *, write_images: bool = True) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    cid = meta["clip_id"]
    proc = cfg["processing"]

    order_rows, method_rows, quality_rows, diag_rows = [], [], [], []
    for fr in frames:
        orow = order_table_row(fr, meta["title"])
        orow["clip_id"] = cid
        order_rows.append(orow)
        mrow = method_table_row(fr)
        method_rows.append(mrow)
        qrow = quality_table_row(fr)
        qrow["comb_threshold"] = f"{float(proc['comb_energy_threshold']):.4f}"
        qrow["jag_threshold"] = f"{float(proc['jag_ratio_threshold']):.4f}"
        quality_rows.append(qrow)
        hint = ""
        track_row = None
        if meta.get("scratch_feature"):
            sf = meta["scratch_feature"]
            hint = f"[{sf['recon_row_hint'][0]},{sf['recon_row_hint'][1]})"
            track_list = sf.get("recon_row_track_0based")
            if track_list is not None and fr.frame < len(track_list):
                track_row = track_list[fr.frame]
        diag_rows.append(diagnostic_row(cid, meta["title"], meta["sample_role"], fr,
                                         hint, track_row))

    write_csv(out_dir / "field_order_table.csv", order_rows)
    write_csv(out_dir / "method_selection_table.csv", method_rows)
    write_csv(out_dir / "quality_table.csv", quality_rows)
    write_csv(out_dir / "diagnostic_rows.csv", diag_rows)

    recon_stack = np.stack([fr.recon for fr in frames], axis=0)
    deint_stack = np.stack([fr.deint for fr in frames], axis=0)
    marker_stack = np.stack([fr.marker_recon for fr in frames], axis=0)
    save_npy(out_dir / "reconstructed.npy", recon_stack)
    save_npy(out_dir / "deinterlaced.npy", deint_stack)
    save_npy(out_dir / "marker_baseline.npy", marker_stack)

    flagged = [fr for fr in frames if fr.over_threshold]
    summary = {
        "clip_id": cid,
        "title": meta["title"],
        "n_frames": len(frames),
        "decisions": {lbl: sum(1 for fr in frames if fr.decision == lbl)
                       for lbl in ("odd_first", "even_first")},
        "methods": {m: sum(1 for fr in frames if fr.method == m)
                    for m in (METHOD_MERGE, METHOD_MC_SPATIAL)},
        "over_threshold_frames": [fr.frame for fr in flagged],
        "mean_confidence": float(np.mean([fr.confidence for fr in frames])) if frames else 0.0,
        "mean_motion_px": float(np.mean([fr.motion_px for fr in frames])) if frames else 0.0,
        "mean_comb_deint": float(np.mean([fr.comb_deint for fr in frames])) if frames else 0.0,
    }
    dump_json(summary, out_dir / "clip_summary.json")

    if not write_images:
        return

    from .common import contact_sheet
    from .reporting import build_compare_triplet

    tiles = [_annotated_tile(fr.deint, fr.regions) for fr in frames]
    sheet = contact_sheet(tiles, cols=4, gap=2)
    write_png(out_dir / f"contact_{cid}.png", sheet)

    ann_dir = out_dir / "annotated"
    ann_dir.mkdir(exist_ok=True)
    for old_png in ann_dir.glob("*.png"):
        old_png.unlink()
    for fr in flagged:
        tile = _annotated_tile(fr.deint, fr.regions)
        write_png(ann_dir / f"{cid}_f{fr.frame:03d}_deint_regions.png", tile)

    # 注入错误标记区间：逐帧输出 标记基线|裁定重建|去交错 三联对照图
    inj = meta.get("inject_segment")
    if inj:
        lo, hi = int(inj["frame_start"]), int(inj["frame_end"])
        for fr in frames:
            if lo <= fr.frame < hi:
                trip = build_compare_triplet(fr.marker_recon, fr.recon, fr.deint,
                                             fr.marker_regions, fr.regions)
                write_png(ann_dir / f"{cid}_f{fr.frame:03d}_compare.png", trip)


def save_snapshot(snap_dir: Path, cid: str, frames: list[FrameResult], cfg: dict[str, Any]) -> None:
    snap_dir = Path(snap_dir) / cid
    snap_dir.mkdir(parents=True, exist_ok=True)
    arrays = {
        "r_odd_first": np.array([fr.r_odd_first for fr in frames], dtype=np.float64),
        "r_even_first": np.array([fr.r_even_first for fr in frames], dtype=np.float64),
        "decision_code": np.array([fr.decision_code for fr in frames], dtype=np.int8),
        "confidence": np.array([fr.confidence for fr in frames], dtype=np.float64),
        "motion_px": np.array([fr.motion_px for fr in frames], dtype=np.float64),
        "method_code": np.array([fr.method_code for fr in frames], dtype=np.int8),
        "comb_deint": np.array([fr.comb_deint for fr in frames], dtype=np.float64),
        "jag_ratio_deint": np.array([fr.jag_deint_ratio for fr in frames], dtype=np.float64),
        "over_threshold": np.array([int(fr.over_threshold) for fr in frames], dtype=np.int8),
        "recon": np.stack([fr.recon for fr in frames], axis=0).astype(np.uint8),
        "deint": np.stack([fr.deint for fr in frames], axis=0).astype(np.uint8),
        "marker_recon": np.stack([fr.marker_recon for fr in frames], axis=0).astype(np.uint8),
    }
    np.savez_compressed(snap_dir / f"{cid}_snapshot.npz", **arrays)
    manifest = {
        "clip_id": cid,
        "n_frames": len(frames),
        "processing_config": cfg["processing"],
        "frame_hashes": {
            "recon": [frame_hash(fr.recon) for fr in frames],
            "deint": [frame_hash(fr.deint) for fr in frames],
            "marker_recon": [frame_hash(fr.marker_recon) for fr in frames],
        },
    }
    dump_json(manifest, snap_dir / f"{cid}_snapshot.json")


def load_snapshot_arrays(snap_dir: Path, cid: str) -> dict[str, np.ndarray]:
    data = np.load(Path(snap_dir) / cid / f"{cid}_snapshot.npz", allow_pickle=False)
    return {k: data[k] for k in data.files}


# ---------------------------------------------------------------------------
# 轮次执行
# ---------------------------------------------------------------------------

def run_round(root: Path, cfg: dict[str, Any], manifest: dict[str, Any],
              markers_rel: str, out_rel: str, snap_rel: str) -> dict[str, Any]:
    markers = load_markers(root, markers_rel)
    out_root = resolve(root, out_rel)
    snap_root = resolve(root, snap_rel)
    out_root.mkdir(parents=True, exist_ok=True)
    snap_root.mkdir(parents=True, exist_ok=True)
    clip_summaries = []
    for meta in manifest["clips"]:
        cid = meta["clip_id"]
        frames = compute_clip_frames(root, cfg, meta, markers)
        write_clip_artifacts(out_root / cid, meta, frames, cfg)
        save_snapshot(snap_root, cid, frames, cfg)
        clip_summaries.append(
            {"clip_id": cid, "n_frames": len(frames),
             "out_dir": str(out_rel) + f"/{cid}",
             "snapshot": str(snap_rel) + f"/{cid}/{cid}_snapshot.npz"}
        )
    run_info = {
        "markers": markers_rel,
        "out_dir": out_rel,
        "snapshot_dir": snap_rel,
        "clips": clip_summaries,
        "numpy_version": np.__version__,
    }
    dump_json(run_info, out_root / "run_info.json")
    return run_info


def cmd_run(args: Any) -> None:
    root = Path(args.root) if getattr(args, "root", None) else ROOT
    cfg = load_config(root)
    manifest = load_json(root / cfg["data"]["manifest"])
    markers_rel = getattr(args, "markers", None) or cfg["data"]["markers"]
    out_rel = getattr(args, "out", None) or cfg["output"]["round1_dir"]
    snap_rel = getattr(args, "snapshot", None) or cfg["output"]["snapshot_round1"]
    info = run_round(root, cfg, manifest, markers_rel, out_rel, snap_rel)
    print(f"[run] 完成 {len(info['clips'])} 段素材 -> {out_rel}")


# ---------------------------------------------------------------------------
# 修订 + 局部增量重算
# ---------------------------------------------------------------------------

def apply_revision(root: Path, cfg: dict[str, Any]) -> tuple[dict[str, list[MarkerSeg]], list[dict]]:
    revision = load_json(root / cfg["data"]["revision"])
    markers = load_markers(root, cfg["data"]["markers"])
    applied = []
    for change in revision["changes"]:
        cid = change["clip_id"]
        seg_id = change["seg_id"]
        for seg in markers[cid]:
            if seg.seg_id == seg_id:
                old = seg.declared_field_order
                seg.declared_field_order = change["revised_field_order"]
                seg.is_injected_wrong = False
                seg.note = seg.note + f" | 已由{revision['revision_id']}修订: {old}->{seg.declared_field_order}"
                applied.append({"clip_id": cid, "seg_id": seg_id,
                                "frame_start": change["frame_start"],
                                "frame_end": change["frame_end"],
                                "old_order": old,
                                "new_order": change["revised_field_order"]})
                break
        else:
            raise KeyError(f"修订单引用的标记段不存在: {cid}/{seg_id}")
    write_markers_csv(resolve(root, cfg["data"]["markers_round2"]), markers)
    dump_json(revision, resolve(root, "state") / "revision_applied.json")
    return markers, applied


def _merge_range_into_round1(root: Path, cfg: dict[str, Any], meta: dict[str, Any],
                             markers2: dict[str, list[MarkerSeg]],
                             lo: int, hi: int, out_local: Path,
                             snap_local: Path) -> dict[str, Any]:
    """仅重算 [lo,hi)，其余帧从首轮快照/表格原样恢复，合并写出。"""
    cid = meta["clip_id"]
    r1_dir = resolve(root, cfg["output"]["round1_dir"]) / cid
    r1_snap = resolve(root, cfg["output"]["snapshot_round1"])
    out_local.mkdir(parents=True, exist_ok=True)
    snap_local.mkdir(parents=True, exist_ok=True)

    old_arrays = load_snapshot_arrays(r1_snap, cid)
    recomputed = compute_clip_frames(root, cfg, meta, markers2, frame_range=(lo, hi))
    new_recon = np.stack([fr.recon for fr in recomputed], axis=0)
    new_deint = np.stack([fr.deint for fr in recomputed], axis=0)
    new_marker = np.stack([fr.marker_recon for fr in recomputed], axis=0)

    merged = {k: v.copy() for k, v in old_arrays.items()}
    merged["r_odd_first"][lo:hi] = [fr.r_odd_first for fr in recomputed]
    merged["r_even_first"][lo:hi] = [fr.r_even_first for fr in recomputed]
    merged["decision_code"][lo:hi] = [fr.decision_code for fr in recomputed]
    merged["confidence"][lo:hi] = [fr.confidence for fr in recomputed]
    merged["motion_px"][lo:hi] = [fr.motion_px for fr in recomputed]
    merged["method_code"][lo:hi] = [fr.method_code for fr in recomputed]
    merged["comb_deint"][lo:hi] = [fr.comb_deint for fr in recomputed]
    merged["jag_ratio_deint"][lo:hi] = [fr.jag_deint_ratio for fr in recomputed]
    merged["over_threshold"][lo:hi] = [int(fr.over_threshold) for fr in recomputed]
    merged["recon"][lo:hi] = new_recon
    merged["deint"][lo:hi] = new_deint
    merged["marker_recon"][lo:hi] = new_marker

    # 未受影响帧与首轮快照逐字节一致校验（要求 6）
    unchanged_hash_ok = True
    hash_mismatch = []
    for key in ("recon", "deint", "marker_recon"):
        for i in range(meta["n_frames"]):
            if lo <= i < hi:
                continue
            if not np.array_equal(merged[key][i], old_arrays[key][i]):
                unchanged_hash_ok = False
                hash_mismatch.append({"key": key, "frame": i})

    np.savez_compressed(snap_local / f"{cid}_snapshot.npz", **merged)
    save_npy(out_local / "reconstructed.npy", merged["recon"])
    save_npy(out_local / "deinterlaced.npy", merged["deint"])
    save_npy(out_local / "marker_baseline.npy", merged["marker_recon"])
    dump_json({
        "clip_id": cid, "n_frames": meta["n_frames"],
        "processing_config": cfg["processing"],
        "frame_hashes": {
            "recon": [frame_hash(merged["recon"][i]) for i in range(meta["n_frames"])],
            "deint": [frame_hash(merged["deint"][i]) for i in range(meta["n_frames"])],
            "marker_recon": [frame_hash(merged["marker_recon"][i]) for i in range(meta["n_frames"])],
        },
    }, snap_local / f"{cid}_snapshot.json")

    # 合并表格：以首轮 CSV 为底，替换受影响帧行
    def merge_table(fname: str, row_builder, new_frames: list[FrameResult],
                    extra: dict | None = None) -> None:
        old_rows = read_csv(r1_dir / fname)
        by_frame = {int(r["frame"]): r for r in old_rows}
        for fr in new_frames:
            row = row_builder(fr)
            if extra:
                row.update(extra)
            by_frame[fr.frame] = row
        ordered = [by_frame[i] for i in range(meta["n_frames"])]
        write_csv(out_local / fname, ordered)

    merge_table("field_order_table.csv", order_table_row, recomputed, {"clip_id": cid, "title": meta["title"]})
    merge_table("method_selection_table.csv", method_table_row, recomputed)
    q_proc = cfg["processing"]
    q_rows_new = []
    for fr in recomputed:
        row = quality_table_row(fr)
        row["comb_threshold"] = f"{float(q_proc['comb_energy_threshold']):.4f}"
        row["jag_threshold"] = f"{float(q_proc['jag_ratio_threshold']):.4f}"
        q_rows_new.append(row)
    old_q = read_csv(r1_dir / "quality_table.csv")
    q_by = {int(r["frame"]): r for r in old_q}
    for row in q_rows_new:
        q_by[int(row["frame"])] = row
    write_csv(out_local / "quality_table.csv", [q_by[i] for i in range(meta["n_frames"])])

    diag_new = [diagnostic_row(cid, meta["title"], meta["sample_role"], fr,
                               f"[{meta['scratch_feature']['recon_row_hint'][0]},"
                               f"{meta['scratch_feature']['recon_row_hint'][1]})"
                               if meta.get("scratch_feature") else "",
                               (meta["scratch_feature"].get("recon_row_track_0based", [None] * meta["n_frames"])[fr.frame]
                                if meta.get("scratch_feature") else None))
               for fr in recomputed]
    old_diag = read_csv(r1_dir / "diagnostic_rows.csv")
    d_by = {int(r["frame"]): r for r in old_diag}
    for row in diag_new:
        d_by[int(row["frame"])] = row
    write_csv(out_local / "diagnostic_rows.csv", [d_by[i] for i in range(meta["n_frames"])])

    # 图像按合并后的数组与表格重绘（行区坐标来自合并质量表）
    merged_frames = _frames_from_merged(merged, out_local, cid, meta, cfg)
    write_clip_artifacts_images_only(out_local, meta, merged_frames, cfg)

    log = {
        "clip_id": cid,
        "recomputed_interval": {"frame_start": lo, "frame_end": hi, "frame_count": hi - lo},
        "context_access_frames": sorted({hi}),  # 末帧出场链接需要 hi 帧邻域
        "copied_unchanged_frame_count": meta["n_frames"] - (hi - lo),
        "unchanged_frames_byte_identical_to_round1": unchanged_hash_ok,
        "hash_mismatches": hash_mismatch,
    }
    return log


def _frames_from_merged(merged: dict[str, np.ndarray], out_dir: Path, cid: str,
                         meta: dict[str, Any], cfg: dict[str, Any]) -> list[FrameResult]:
    """从合并快照数组 + 合并 CSV 重建 FrameResult 列表（仅用于重绘图像）。"""
    q_rows = {int(r["frame"]): r for r in read_csv(out_dir / "quality_table.csv")}
    m_rows = {int(r["frame"]): r for r in read_csv(out_dir / "method_selection_table.csv")}
    o_rows = {int(r["frame"]): r for r in read_csv(out_dir / "field_order_table.csv")}
    frames = []
    for i in range(meta["n_frames"]):
        q = q_rows[i]
        regions = [Region(
            region_id=r["region_id"], row_start=int(r["row_start_0based"]),
            row_end=int(r["row_end_exclusive_0based"]),
            row_first_1based=int(r["row_first_line_1based"]),
            row_last_1based=int(r["row_last_line_1based"]),
            score_max=float(r["score_max"]), score_mean=float(r["score_mean"]),
            center_row=float(r["center_row_0based"]))
            for r in json.loads(q["jaggy_regions_json"])]
        marker_regions = [Region(
            region_id=r["region_id"], row_start=int(r["row_start_0based"]),
            row_end=int(r["row_end_exclusive_0based"]),
            row_first_1based=int(r["row_first_line_1based"]),
            row_last_1based=int(r["row_last_line_1based"]),
            score_max=float(r["score_max"]), score_mean=float(r["score_mean"]),
            center_row=float(r["center_row_0based"]))
            for r in json.loads(q["marker_baseline_regions_json"])]
        frames.append(FrameResult(
            frame=i,
            r_odd_first=float(merged["r_odd_first"][i]),
            r_even_first=float(merged["r_even_first"][i]),
            comp_intra_odd=0.0, comp_inter_odd=0.0, comp_intra_even=0.0, comp_inter_even=0.0,
            decision_code=int(merged["decision_code"][i]),
            decision=o_rows[i]["decision"],
            confidence=float(merged["confidence"][i]),
            declared_marker=o_rows[i]["declared_marker"],
            marker_matches_decision=int(o_rows[i]["marker_matches_decision"]) == 1,
            motion_px=float(merged["motion_px"][i]),
            motion_field_rows=0.0,
            motion_gt_px=float(m_rows[i]["motion_gt_recon_px"]),
            threshold=float(cfg["processing"]["motion_threshold_recon_px"]),
            threshold_compare=m_rows[i]["threshold_compare"],
            method_code=int(merged["method_code"][i]),
            method=m_rows[i]["selected_method"],
            comb_recon=0.0, jag_recon_abs=0.0, jag_recon_ratio=float(q["jag_ratio_recon"]),
            comb_deint=float(merged["comb_deint"][i]),
            jag_deint_abs=float(q["jaggedness_abs_deint"]), jag_deint_ratio=float(merged["jag_ratio_deint"][i]),
            comb_marker=float(q["comb_residual_marker_baseline"]),
            jag_marker_ratio=float(q["jag_ratio_marker_baseline"]),
            over_comb=int(q["over_comb"]) == 1, over_jag=int(q["over_jag"]) == 1,
            over_threshold=int(merged["over_threshold"][i]) == 1,
            regions=regions, marker_regions=marker_regions,
            recon=merged["recon"][i], deint=merged["deint"][i],
            marker_recon=merged["marker_recon"][i],
        ))
    return frames


def write_clip_artifacts_images_only(out_dir: Path, meta: dict[str, Any],
                                     frames: list[FrameResult], cfg: dict[str, Any]) -> None:
    from .common import contact_sheet
    from .reporting import build_compare_triplet

    cid = meta["clip_id"]
    tiles = [_annotated_tile(fr.deint, fr.regions) for fr in frames]
    write_png(out_dir / f"contact_{cid}.png", contact_sheet(tiles, cols=4, gap=2))
    ann_dir = out_dir / "annotated"
    ann_dir.mkdir(exist_ok=True)
    for old in ann_dir.glob("*.png"):
        old.unlink()
    for fr in frames:
        if fr.over_threshold:
            write_png(ann_dir / f"{cid}_f{fr.frame:03d}_deint_regions.png",
                      _annotated_tile(fr.deint, fr.regions))
    inj = meta.get("inject_segment")
    if inj:
        lo, hi = int(inj["frame_start"]), int(inj["frame_end"])
        for fr in frames:
            if lo <= fr.frame < hi:
                write_png(ann_dir / f"{cid}_f{fr.frame:03d}_compare.png",
                          build_compare_triplet(fr.marker_recon, fr.recon, fr.deint,
                                                fr.marker_regions, fr.regions))


def cmd_revise(args: Any) -> None:
    root = Path(args.root) if getattr(args, "root", None) else ROOT
    cfg = load_config(root)
    manifest = load_json(root / cfg["data"]["manifest"])
    r1_snap = resolve(root, cfg["output"]["snapshot_round1"])
    if not (r1_snap.exists() and any(r1_snap.glob("*/*_snapshot.npz"))):
        print("[revise] 未发现首轮快照，先执行首轮全量修复")
        run_round(root, cfg, manifest, cfg["data"]["markers"],
                  cfg["output"]["round1_dir"], cfg["output"]["snapshot_round1"])

    markers2, applied = apply_revision(root, cfg)
    local_dir = resolve(root, cfg["output"]["round2_local_dir"])
    snap_local = resolve(root, cfg["output"]["snapshot_round2_local"])
    if local_dir.exists():
        shutil.rmtree(local_dir)
    if snap_local.exists():
        shutil.rmtree(snap_local)
    local_dir.mkdir(parents=True)
    snap_local.mkdir(parents=True)

    revision = load_json(root / cfg["data"]["revision"])
    interval_by_clip: dict[str, tuple[int, int]] = {
        ch["clip_id"]: (int(ch["frame_start"]), int(ch["frame_end"]))
        for ch in revision["changes"]
    }

    incremental_log = {"revision_id": revision["revision_id"], "applied_changes": applied,
                        "clips": [], "copied_clips": []}
    r1_out = resolve(root, cfg["output"]["round1_dir"])
    for meta in manifest["clips"]:
        cid = meta["clip_id"]
        if cid in interval_by_clip:
            lo, hi = interval_by_clip[cid]
            log = _merge_range_into_round1(root, cfg, meta, markers2, lo, hi,
                                           local_dir / cid, snap_local / cid)
            incremental_log["clips"].append(log)
        else:
            shutil.copytree(r1_out / cid, local_dir / cid)
            (snap_local / cid).mkdir(parents=True, exist_ok=True)
            shutil.copy2(r1_snap / cid / f"{cid}_snapshot.npz",
                         snap_local / cid / f"{cid}_snapshot.npz")
            shutil.copy2(r1_snap / cid / f"{cid}_snapshot.json",
                         snap_local / cid / f"{cid}_snapshot.json")
            incremental_log["copied_clips"].append(cid)
    dump_json(incremental_log, local_dir / "incremental_log.json")
    print(f"[revise] 局部增量重算完成: {[c['clip_id'] for c in incremental_log['clips']]}")

    # 修订后全量重算（对照基准）
    full_info = run_round(root, cfg, manifest, cfg["data"]["markers_round2"],
                          cfg["output"]["round2_full_dir"],
                          cfg["output"]["snapshot_round2_full"])
    print(f"[revise] 修订后全量重算完成 -> {cfg['output']['round2_full_dir']}")

    from .compare import compare_rounds, attribution_selftest
    cmp_report = compare_rounds(root, cfg)
    selftest = attribution_selftest()
    dump_json(selftest, resolve(root, cfg["output"]["compare_dir"]) / "attribution_selftest.json")
    print(f"[revise] 对照结论: consistent={cmp_report['consistent']} "
          f"first_divergence={cmp_report['first_divergence_frame']}")


def cmd_compare(args: Any) -> None:
    root = Path(args.root) if getattr(args, "root", None) else ROOT
    cfg = load_config(root)
    from .compare import compare_rounds, attribution_selftest
    report = compare_rounds(root, cfg)
    selftest = attribution_selftest()
    dump_json(selftest, resolve(root, cfg["output"]["compare_dir"]) / "attribution_selftest.json")
    print(json.dumps({k: report[k] for k in ("consistent", "first_divergence_frame",
                                             "first_divergence_clip", "total_frames",
                                             "divergent_frames")}, ensure_ascii=False, indent=2))
