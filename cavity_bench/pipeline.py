"""End-to-end processing orchestration: full run and cache-aware incremental run."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .bilateral import bilateral_filter
from .config import PipelineConfig
from .gain import adaptive_gain, apply_gain
from .imaging import (
    load_gray_u8,
    resize_mask_nearest,
    save_gray_u8,
    sha256_array,
    sha256_file,
)
from .metrics import build_region_masks, global_quality_metrics, level_variance_stats
from .pyramid import LevelInfo, build_pyramid, identity_baseline, quantize_output, reconstruct
from .report import build_report, write_report
from .snapshot import SnapshotStore, reconcile_cache, write_snapshot


@dataclass
class LevelResult:
    index: int
    info: LevelInfo
    approx: np.ndarray
    detail: np.ndarray
    filtered: np.ndarray
    gain_map: np.ndarray
    gain_record: dict
    enhanced: np.ndarray
    bf_stats: dict
    flat_mean_gain: float
    edge_mean_gain: float
    bf_params: dict


@dataclass
class RunResult:
    cfg: PipelineConfig
    pyramid: Any
    levels: list[LevelResult]
    enhanced_u8: np.ndarray
    enhanced_float: np.ndarray
    identity: dict
    metrics: dict
    report: dict
    regions: dict
    dataset_sha: str
    reuse_plan: dict | None = None


def _dataset_sha(data_dir: str | Path | None, data) -> str:
    if data_dir is not None and (Path(data_dir) / "cavity_gray.png").exists():
        return sha256_file(Path(data_dir) / "cavity_gray.png")
    return sha256_array(data.cavity)


def _process_level(k: int, detail: np.ndarray, cfg: PipelineConfig,
                   regions: dict, boundary: str,
                   reused_filtered: np.ndarray | None = None) -> LevelResult:
    bf_cfg = cfg.bf(k)
    if reused_filtered is None:
        filtered = bilateral_filter(detail, bf_cfg, boundary=boundary)
    else:
        filtered = np.asarray(reused_filtered, dtype=np.float64)

    gain_result = adaptive_gain(filtered, cfg.gain)
    gain_map = gain_result.gain
    enhanced = apply_gain(filtered, gain_map, cfg.gain.enabled)

    bf_stats = level_variance_stats(detail, filtered, regions, detail.shape, window=5)
    flat_k = resize_mask_nearest(regions["flat"], detail.shape)
    edge_k = resize_mask_nearest(regions["edge_band"], detail.shape)
    flat_mean_gain = float(gain_map[flat_k].mean()) if int(flat_k.sum()) else float("nan")
    edge_mean_gain = float(gain_map[edge_k].mean()) if int(edge_k.sum()) else float("nan")

    info = LevelInfo(
        level=k,
        scale=float(cfg.pyramid.scale_factor),
        approx_shape=tuple(detail.shape),
        next_approx_shape=tuple(
            (max(1, detail.shape[0] // cfg.pyramid.scale_factor),
             max(1, detail.shape[1] // cfg.pyramid.scale_factor))
        ),
        downsample_method=cfg.pyramid.downsample_method,
        upsample_method=cfg.pyramid.upsample_method,
        blur_sigma=cfg.pyramid.blur_sigma,
        boundary=boundary,
        stride=cfg.pyramid.scale_factor,
    )
    return LevelResult(
        index=k,
        info=info,
        approx=None,  # filled by caller when available
        detail=detail,
        filtered=filtered,
        gain_map=gain_map,
        gain_record=gain_result.record,
        enhanced=enhanced,
        bf_stats=bf_stats,
        flat_mean_gain=flat_mean_gain,
        edge_mean_gain=edge_mean_gain,
        bf_params={
            "sigma_spatial": bf_cfg.sigma_spatial,
            "sigma_range": bf_cfg.sigma_range,
            "radius": bf_cfg.effective_radius(),
        },
    )


def _assemble(cfg: PipelineConfig, data, approxs: list[np.ndarray],
              details: list[np.ndarray], infos: list[LevelInfo],
              dataset_sha: str, reused_filters: dict[int, np.ndarray] | None = None,
              reuse_plan: dict | None = None) -> RunResult:
    cfg.validate()
    identity = identity_baseline(data.cavity, cfg.pyramid)
    regions = build_region_masks(data.clean, data.edge_mask, cfg.metrics)

    levels: list[LevelResult] = []
    for k in range(cfg.pyramid.levels):
        lv = _process_level(
            k, details[k], cfg, regions, cfg.pyramid.boundary,
            reused_filtered=(reused_filters or {}).get(k),
        )
        lv.info = infos[k]
        lv.approx = approxs[k]
        levels.append(lv)

    enhanced_float = reconstruct([lv.enhanced for lv in levels], approxs[-1], cfg.pyramid)
    enhanced_u8 = quantize_output(enhanced_float, cfg.pyramid.boundary)
    metrics = global_quality_metrics(enhanced_u8, data.cavity, data.clean, regions, cfg.metrics)

    per_level_report = [
        {
            "index": lv.index,
            "bf_params": lv.bf_params,
            "bf_stats": lv.bf_stats,
            "gain_record": lv.gain_record,
            "flat_mean_gain": lv.flat_mean_gain,
            "edge_mean_gain": lv.edge_mean_gain,
        }
        for lv in levels
    ]
    report = build_report(
        cfg,
        param_version=cfg.param_version(),
        dataset_sha=dataset_sha,
        identity=identity,
        decomposition=[info.to_dict() for info in infos],
        per_level=per_level_report,
        metrics=metrics,
        extra={"reuse_plan_summary": (reuse_plan or {}).get("summary")},
    )
    pyramid_like = type("PyramidView", (), {
        "approxs": approxs, "details": details, "infos": infos,
    })()
    return RunResult(
        cfg=cfg,
        pyramid=pyramid_like,
        levels=levels,
        enhanced_u8=enhanced_u8,
        enhanced_float=enhanced_float,
        identity=identity,
        metrics=metrics,
        report=report,
        regions=regions,
        dataset_sha=dataset_sha,
        reuse_plan=reuse_plan,
    )


def run_full_pipeline(cfg: PipelineConfig, data, data_dir: str | Path | None = None) -> RunResult:
    dataset_sha = _dataset_sha(data_dir, data)
    pyramid = build_pyramid(data.cavity.astype(np.float64), cfg.pyramid)
    return _assemble(
        cfg, data, pyramid.approxs, pyramid.details, pyramid.infos, dataset_sha
    )


def run_incremental_pipeline(cfg_new: PipelineConfig, parent_snapshot: str | Path,
                             data, data_dir: str | Path | None = None
                             ) -> tuple[RunResult, dict]:
    """Reuse hash-matched layers from the parent snapshot; recompute the rest."""
    parent_snapshot = Path(parent_snapshot)
    dataset_sha = _dataset_sha(data_dir, data)
    plan = reconcile_cache(parent_snapshot, cfg_new, dataset_sha)
    n_new = cfg_new.pyramid.levels
    scale = cfg_new.pyramid.scale_factor
    boundary = cfg_new.pyramid.boundary
    sigma = cfg_new.pyramid.blur_sigma

    approxs: list[np.ndarray] = [data.cavity.astype(np.float64)]
    reused_filters: dict[int, np.ndarray] = {}

    for k in range(n_new):
        # Build A_{k+1}: reuse cached approx when its per-layer hash matches.
        top_entry = plan["levels"][k]["approx"] if k < n_new else plan["top_approx"]
        next_level = k + 1
        next_entry = (
            plan["top_approx"] if next_level == n_new
            else plan["levels"][next_level]["approx"]
        )
        if next_entry["status"] == "reuse":
            approxs.append(np.load(next_entry["parent_file"]))
        else:
            from .imaging import downsample_decimate
            approxs.append(downsample_decimate(approxs[k], scale=scale, sigma=sigma,
                                              boundary=boundary))

    details: list[np.ndarray] = []
    infos: list[LevelInfo] = []
    from .pyramid import expand_like
    for k in range(n_new):
        expanded = expand_like(approxs[k + 1], approxs[k].shape, cfg_new.pyramid)
        details.append(np.ascontiguousarray(approxs[k] - expanded))
        h0, w0 = approxs[k].shape
        h1, w1 = approxs[k + 1].shape
        infos.append(LevelInfo(
            level=k, scale=float(scale), approx_shape=(h0, w0),
            next_approx_shape=(h1, w1),
            downsample_method=cfg_new.pyramid.downsample_method,
            upsample_method=cfg_new.pyramid.upsample_method,
            blur_sigma=sigma, boundary=boundary, stride=scale,
        ))

    for k in range(n_new):
        fentry = plan["levels"][k]["filtered_detail"]
        if fentry["status"] == "reuse":
            reused_filters[k] = np.load(fentry["parent_file"])

    result = _assemble(
        cfg_new, data, approxs, details, infos, dataset_sha,
        reused_filters=reused_filters, reuse_plan=plan,
    )
    return result, plan


def make_contact_sheet(data, enhanced_u8: np.ndarray, path: str | Path,
                        title: str = "") -> None:
    panels = [
        ("cavity (noisy)", data.cavity),
        ("clean reference", data.clean),
        ("edge mask", (data.edge_mask * 255).astype(np.uint8)),
        ("enhanced", enhanced_u8),
    ]
    h, w = data.cavity.shape
    pad = 26
    sheet = Image.new("RGB", (w * 2 + pad * 3, h * 2 + pad * 3 + 22),
                      color=(24, 24, 24))
    from PIL import ImageDraw

    draw = ImageDraw.Draw(sheet)
    for i, (label, arr) in enumerate(panels):
        col = i % 2
        row = i // 2
        x = pad + col * (w + pad)
        y = 22 + pad + row * (h + pad)
        panel = Image.fromarray(arr if arr.ndim == 2 and arr.dtype == np.uint8
                                 else np.clip(arr, 0, 255).astype(np.uint8), mode="L")
        sheet.paste(panel.convert("RGB"), (x, y))
        draw.text((x, y - 16), label + (f"  |  {title}" if title and i == 3 else ""),
                  fill=(230, 230, 230))
    sheet.save(path)


def execute_full_run(cfg: PipelineConfig, data, *, snapshot_root: str | Path = "snapshots",
                     report_dir: str | Path = "reports", tag: str | None = None,
                     parent_dir: str | Path | None = None,
                     data_dir: str | Path | None = None,
                     write_latest: bool = True) -> tuple[RunResult, Path, dict]:
    cfg.tag = tag or cfg.tag
    result = run_full_pipeline(cfg, data, data_dir=data_dir)
    store = SnapshotStore(snapshot_root)
    snap = write_snapshot(store, cfg, result, tag=cfg.tag, parent_dir=parent_dir)
    report_dir = Path(report_dir)
    json_path = report_dir / f"report_{cfg.tag}.json"
    md_path = report_dir / f"report_{cfg.tag}.md"
    write_report(result.report, json_path, md_path)
    contact = report_dir / f"contact_sheet_{cfg.tag}.png"
    make_contact_sheet(data, result.enhanced_u8, contact, title=cfg.tag)
    if write_latest:
        (report_dir / "latest_report.json").write_text(
            json.dumps(result.report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        save_gray_u8(report_dir / "latest_enhanced.png", result.enhanced_u8)
    return result, snap, {"report_json": str(json_path), "report_md": str(md_path),
                          "contact_sheet": str(contact)}


def execute_incremental_run(cfg: PipelineConfig, parent_snapshot: str | Path, data,
                            *, snapshot_root: str | Path = "snapshots",
                            report_dir: str | Path = "reports",
                            tag: str | None = None,
                            data_dir: str | Path | None = None) -> tuple[RunResult, Path, dict]:
    cfg.tag = tag or cfg.tag
    result, plan = run_incremental_pipeline(cfg, parent_snapshot, data, data_dir=data_dir)
    store = SnapshotStore(snapshot_root)
    snap = write_snapshot(store, cfg, result, tag=cfg.tag,
                          parent_dir=parent_snapshot, reuse_plan=plan)
    report_dir = Path(report_dir)
    write_report(result.report, report_dir / f"report_{cfg.tag}.json",
                 report_dir / f"report_{cfg.tag}.md")
    make_contact_sheet(data, result.enhanced_u8,
                        report_dir / f"contact_sheet_{cfg.tag}.png", title=cfg.tag)
    (report_dir / "latest_report.json").write_text(
        json.dumps(result.report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    save_gray_u8(report_dir / "latest_enhanced.png", result.enhanced_u8)
    return result, snap, {"reuse_plan": plan}
