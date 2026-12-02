"""Diagnostic views: annotated blur frames, sampling-count maps, motion maps."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .config import RunConfig
from .png import Canvas, apply_colormap, write_png
from .sampling import under_sampled_mask
from .schema import Bundle

RED = (235, 64, 64)
MAGENTA = (220, 60, 220)
CYAN = (40, 220, 230)
GREEN = (60, 200, 110)
YELLOW = (250, 210, 60)
WHITE = (255, 255, 255)
DARK = (24, 28, 36)


def _luma(rgb_u8: np.ndarray) -> np.ndarray:
    return (0.299 * rgb_u8[..., 0] + 0.587 * rgb_u8[..., 1]
            + 0.114 * rgb_u8[..., 2])


def _header_panel(image: np.ndarray, lines: list[tuple[str, int] | str],
                  bg: tuple[int, int, int] = DARK,
                  fg: tuple[int, int, int] = WHITE) -> np.ndarray:
    """Add a text header band above an HxWx3 image.

    Each line is either a string (scale 1) or ``(text, scale)``.
    """
    normalized = [(line, 1) if isinstance(line, str) else line for line in lines]
    height = image.shape[0]
    line_heights = [7 * scale + 5 for _, scale in normalized]
    band_h = sum(line_heights) + 6
    panel = np.full((height + band_h, image.shape[1], 3), bg, dtype=np.uint8)
    panel[band_h:, :, :] = image
    canvas = Canvas(panel)
    y = 3
    for (line, scale), line_h in zip(normalized, line_heights):
        canvas.text(6, y, line, fg, scale=scale)
        y += line_h
    return panel


def _sheet(panels: list[np.ndarray], cols: int, title: str,
           legend: list[str], out_path: Path, *, scale_title: int = 2) -> Path:
    gap = 8
    title_h = 10 * scale_title + 14
    legend_h = 22 + 12 * len(legend)
    ph, pw = panels[0].shape[:2]
    rows = (len(panels) + cols - 1) // cols
    sheet_w = gap + cols * (pw + gap)
    sheet_h = title_h + rows * (ph + gap) + legend_h + gap
    sheet = np.full((sheet_h, sheet_w, 3), (245, 247, 250), dtype=np.uint8)
    for i, panel in enumerate(panels):
        r, c = divmod(i, cols)
        y0 = title_h + r * (ph + gap)
        x0 = gap + c * (pw + gap)
        sheet[y0:y0 + ph, x0:x0 + pw] = panel
    canvas = Canvas(sheet)
    canvas.text(gap, 6, title, DARK, scale=scale_title)
    ly = title_h + rows * (ph + gap) + 10
    for line in legend:
        canvas.text(gap + 4, ly, line, DARK, scale=1)
        ly += 13
    write_png(out_path, sheet)
    return out_path


def _fast_boundary(fast: np.ndarray) -> np.ndarray:
    """One-pixel-ish boundary of a boolean region."""
    boundary = np.zeros_like(fast)
    boundary[1:, :] |= fast[1:, :] & ~fast[:-1, :]
    boundary[:-1, :] |= fast[:-1, :] & ~fast[1:, :]
    boundary[:, 1:] |= fast[:, 1:] & ~fast[:, :-1]
    boundary[:, :-1] |= fast[:, :-1] & ~fast[:, 1:]
    return boundary


def build_diagnostics(bundle: Bundle, arrays: dict[str, np.ndarray],
                      cfg: RunConfig, out_dir: str | Path,
                      motion_report: dict[str, Any] | None = None
                      ) -> dict[str, Any]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    diag_dir = out / "diagnostics"
    diag_dir.mkdir(parents=True, exist_ok=True)

    blur = arrays["blur"]
    counts = arrays["sampling_counts"]
    paths = arrays["path_length"]
    mv = arrays["motion_vectors"]
    conf = arrays["motion_confidence"]
    truth = bundle.truth
    n_frames = bundle.n_frames
    h, w = bundle.height, bundle.width

    fast = bundle.path_expected >= cfg.fast_path_px
    under = under_sampled_mask(paths, counts, cfg.step_px)
    channel_err = np.abs(blur.astype(np.int16) - truth.astype(np.int16))
    luma_blur = _luma(blur)
    luma_truth = _luma(truth)
    drift = np.abs(luma_blur - luma_truth) > cfg.drift_pixel_tol_255

    frame_stats: list[dict[str, Any]] = []
    blur_panels: list[np.ndarray] = []
    count_panels: list[np.ndarray] = []
    motion_panels: list[np.ndarray] = []
    conf_panels: list[np.ndarray] = []
    per_frame_files: list[str] = []

    grid_y, grid_x = np.mgrid[0:h, 0:w]
    arrow_stride = 20
    arrow_points = (np.arange(6, w, arrow_stride), np.arange(6, h, arrow_stride))

    for f in range(n_frames):
        err_f = channel_err[f]
        fast_f = fast[f]
        under_f = under[f]
        drift_f = drift[f]
        mae_fast = float(err_f[fast_f].mean()) if fast_f.any() else 0.0
        luma_diff = float(abs(luma_blur[f].mean() - luma_truth[f].mean()))
        stats = {
            "frame": f,
            "fast_pixels": int(fast_f.sum()),
            "fast_sampling_ok_pixels": int((fast_f & ~under_f).sum()),
            "under_sampled_pixels": int(under_f.sum()),
            "drift_or_error_pixels": int(drift_f.sum()),
            "blur_mae_fast_255": round(mae_fast, 3),
            "blur_max_fast_255": int(err_f[fast_f].max()) if fast_f.any() else 0,
            "luma_mean_abs_diff_255": round(luma_diff, 4),
            "single_sample_pixels": int((counts[f] == 1).sum()),
            "counts_max": int(counts[f].max()),
            "counts_mean": round(float(counts[f].mean()), 3),
            "motion_confidence_mean": round(float(conf[f].mean()), 4),
        }
        if motion_report and f < len(motion_report.get("per_frame", [])):
            stats["mv_length_max_abs_diff_px"] = motion_report["per_frame"][f][
                "length_max_abs_diff_px"]
        frame_stats.append(stats)

        # clean per-frame blur
        write_png(diag_dir / f"blur_f{f:02d}.png", blur[f])
        per_frame_files.append(f"diagnostics/blur_f{f:02d}.png")

        # annotated blur panel
        panel = blur[f].copy()
        canvas = Canvas(panel)
        canvas.overlay_mask(fast_f & ~under_f, GREEN, alpha=0.10)
        canvas.overlay_mask(under_f, RED, alpha=0.55)
        canvas.overlay_mask(drift_f, MAGENTA, alpha=0.45)
        boundary = _fast_boundary(fast_f)
        panel[boundary] = GREEN if not under_f.any() else CYAN
        header = [
            (f"F{f:02d} N{int(counts[f].max())} "
             f"AVG{counts[f].mean():.1f}", 2),
            (f"FAST {int(fast_f.sum())} OK {int((fast_f & ~under_f).sum())} "
             f"U {int(under_f.sum())} DR {int(drift_f.sum())}", 1),
            (f"MAEFAST {mae_fast:5.2f}/255 LUMA D {luma_diff:4.2f}", 1),
        ]
        blur_panels.append(_header_panel(panel, header))

        # sampling-count heatmap panel
        count_img = apply_colormap(counts[f].astype(np.float64), vmin=1,
                                    vmax=max(int(counts.max()), 2), name="viridis")
        ccanvas = Canvas(count_img)
        ccanvas.overlay_mask(under_f, RED, alpha=0.6)
        cb = _fast_boundary(fast_f)
        count_img[cb] = CYAN
        count_header = [
            (f"F{f:02d} SAMPLE COUNT", 2),
            (f"MAX {int(counts[f].max())} CAP {cfg.max_samples} "
             f"STEP {cfg.step_px}PX", 1),
            (f"UNDER-CAP {int(under_f.sum())} PX", 1),
        ]
        count_panels.append(_header_panel(count_img, count_header))
        write_png(diag_dir / f"counts_f{f:02d}.png", count_img)
        per_frame_files.append(f"diagnostics/counts_f{f:02d}.png")

        # motion arrow panel over dimmed colour
        motion_img = (bundle.color[f].astype(np.float64) * 0.45 + 40).astype(np.uint8)
        mcanvas = Canvas(motion_img)
        axs, ays = arrow_points
        for ay in ays:
            for ax in axs:
                fx = float(mv[f, ay, ax, 0])
                fy = float(mv[f, ay, ax, 1])
                mag = float(np.hypot(fx, fy))
                if mag < 0.25:
                    continue
                color = YELLOW if mag < 6 else RED
                mcanvas.arrow(ax, ay, ax + fx, ay + fy, color, thickness=1,
                              head=max(3.0, min(7.0, mag * 0.35)))
        motion_header = [
            (f"F{f:02d} MOTION VECTORS", 2),
            (f"CONF {conf[f].mean():.3f} STRIDE {arrow_stride}PX", 1),
            ("YELLOW <6PX  RED >=6PX", 1),
        ]
        motion_panels.append(_header_panel(motion_img, motion_header))
        write_png(diag_dir / f"motion_f{f:02d}.png", motion_img)
        per_frame_files.append(f"diagnostics/motion_f{f:02d}.png")

        # confidence heatmap
        conf_img = apply_colormap(conf[f], vmin=0.0, vmax=1.0, name="viridis")
        conf_panel = _header_panel(conf_img, [
            (f"F{f:02d} MV CONFIDENCE", 2),
            (f"MEAN {conf[f].mean():.4f} MIN {conf[f].min():.4f}", 1),
        ])
        conf_panels.append(conf_panel)

    _sheet(
        blur_panels, cols=4, title="ROBOTBLUR - MOTION BLUR DIAGNOSTICS",
        legend=["GREEN EDGE = FAST REGION  |  RED = UNDER-SAMPLED (CAP/STEP)",
                "MAGENTA = LUMINANCE/ERROR > "
                f"{cfg.drift_pixel_tol_255:.0f}/255 VS ANALYTIC TRUTH",
                "HEADERS: NMAX SAMPLES, FAST/OK/UNDER/DRIFT COUNTS, FAST MAE"],
        out_path=diag_dir / "blur_diagnostics.png")

    _sheet(
        count_panels, cols=4, title="ROBOTBLUR - ADAPTIVE SAMPLE COUNT MAPS",
        legend=["VIRIDIS = SAMPLES PER PIXEL (1..MAX)  |  CYAN EDGE = FAST REGION",
                f"RED = PIXELS WHERE CAP {cfg.max_samples} BREAKS STEP <= "
                f"{cfg.step_px}PX",
                "DISTRIBUTION SUMMARY IN sampling_distribution.json"],
        out_path=diag_dir / "sampling_distribution.png")

    _sheet(
        motion_panels, cols=4, title="ROBOTBLUR - REPROJECTED MOTION VECTORS",
        legend=["ARROW = DEPTH-REPROJECTED FLOW TO EXPOSURE-OPEN SUBFRAME",
                "VECTOR LENGTH CHECKED AGAINST JOINT-OMEGA ANALYTIC FIELD",
                "SEE motion_report.json FOR PER-FRAME LENGTH ERRORS"],
        out_path=diag_dir / "motion_vectors.png")

    _sheet(
        conf_panels, cols=4, title="ROBOTBLUR - MOTION VECTOR CONFIDENCE",
        legend=["VIRIDIS 0..1 = REPROJECTION ROUNDTRIP x ANALYTIC AGREEMENT",
                "HIGH CONFIDENCE ON ALL VALID BUFFER PIXELS"],
        out_path=diag_dir / "motion_confidence.png")

    # global count histogram panel
    hist_panel = _histogram_panel(counts, cfg.max_samples)
    hist_path = diag_dir / "sample_count_histogram.png"
    write_png(hist_path, hist_panel)

    total_fast = int(fast.sum())
    total_under = int(under.sum())
    total_drift = int(drift.sum())
    report = {
        "schema": "robotblur-diagnostics/v1",
        "out_dir": str(out),
        "thresholds": {
            "fast_path_px": cfg.fast_path_px,
            "step_px": cfg.step_px,
            "max_samples": cfg.max_samples,
            "drift_pixel_tol_255": cfg.drift_pixel_tol_255,
        },
        "totals": {
            "fast_pixels": total_fast,
            "fast_sampling_ok_pixels": int((fast & ~under).sum()),
            "under_sampled_pixels": total_under,
            "drift_or_error_pixels": total_drift,
            "single_sample_pixels": int((counts == 1).sum()),
            "multi_sample_pixels": int((counts > 1).sum()),
        },
        "all_fast_pixels_meet_step": bool(total_under == 0),
        "frames": frame_stats,
        "views": [
            "diagnostics/blur_diagnostics.png",
            "diagnostics/sampling_distribution.png",
            "diagnostics/motion_vectors.png",
            "diagnostics/motion_confidence.png",
            "diagnostics/sample_count_histogram.png",
        ] + per_frame_files,
    }
    (out / "diagnostic_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def _histogram_panel(counts: np.ndarray, max_samples: int) -> np.ndarray:
    values, frequencies = np.unique(counts, return_counts=True)
    width, height = 640, 260
    panel = np.full((height, width, 3), WHITE, dtype=np.uint8)
    canvas = Canvas(panel)
    canvas.text(12, 10, "SAMPLE COUNT DISTRIBUTION (ALL FRAMES)", DARK, scale=2)
    plot_x0, plot_y0, plot_x1, plot_y1 = 60, 50, width - 20, height - 46
    canvas.rect(plot_x0, plot_y0, plot_x1, plot_y1, (238, 240, 245), fill=True)
    canvas.rect(plot_x0, plot_y0, plot_x1, plot_y1, DARK, fill=False, thickness=1)
    peak = int(frequencies.max())
    n_values = len(values)
    bar_w = max(2, int((plot_x1 - plot_x0 - 10) / max(n_values, 1)))
    for i, (value, freq) in enumerate(zip(values, frequencies)):
        bx0 = plot_x0 + 6 + i * bar_w
        bh = int((freq / max(peak, 1)) * (plot_y1 - plot_y0 - 12))
        by0 = plot_y1 - 2 - bh
        color = (70, 130, 220) if value < max_samples else RED
        canvas.rect(bx0, by0, min(bx0 + bar_w - 1, plot_x1), plot_y1 - 2, color, fill=True)
        if i % max(1, n_values // 12) == 0:
            canvas.text(bx0, plot_y1 + 6, str(int(value)), DARK, scale=1)
    canvas.text(12, plot_y1 + 6, "N", DARK, scale=1)
    canvas.text(plot_x0, height - 22,
                f"MAX N={int(counts.max())} CAP={max_samples} BARS=COUNT VALUES",
                DARK, scale=1)
    return panel
