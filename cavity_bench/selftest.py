"""Fast built-in checks for the correctness-critical chain links."""

from __future__ import annotations

import tempfile
from pathlib import Path

import numpy as np

from .bilateral import bilateral_filter
from .config import LevelBFConfig, PipelineConfig, config_from_dict
from .gain import adaptive_gain
from .imaging import localize_regions, pixel_diff
from .generator import DatasetArrays
from .pipeline import execute_full_run, execute_incremental_run
from .pyramid import identity_baseline
from .snapshot import SnapshotVersionError, equivalence_check, strict_load_for_reconstruction


def _tiny_dataset(seed: int = 7) -> DatasetArrays:
    rng = np.random.default_rng(seed)
    h, w = 64, 80
    yy, xx = np.mgrid[0:h, 0:w]
    clean = (60 + 18 * np.sin(xx / 9.0) + 12 * np.cos(yy / 7.0)).clip(0, 255)
    clean[18:46, 24:56] = 42
    clean[28:38, 34:46] = 16
    mask = np.zeros((h, w), dtype=bool)
    mask[18, 24:56] = True
    mask[45, 24:56] = True
    mask[18:46, 24] = True
    mask[18:46, 55] = True
    mask[28, 34:46] = True
    mask[37, 34:46] = True
    cavity = np.clip(np.rint(clean + rng.normal(0, 4.0, (h, w))), 0, 255).astype(np.uint8)
    clean_u8 = np.clip(np.rint(clean), 0, 255).astype(np.uint8)
    return DatasetArrays(cavity=cavity, clean=clean_u8, edge_mask=mask, meta={"seed": seed})


def _tiny_config(levels: int = 2, bf0_range: float = 3.0) -> PipelineConfig:
    raw = {
        "seed": 7, "width": 80, "height": 64, "tag": "selftest",
        "pyramid": {"levels": levels, "scale_factor": 2, "blur_sigma": 1.0,
                    "boundary": "edge", "downsample_method": "gaussian_decimate",
                    "upsample_method": "bilinear_interpolate"},
        "bilateral": [
            {"sigma_spatial": round(1.1 + 0.15 * k, 2),
             "sigma_range": bf0_range if k == 0 else round(3.0 + 1.0 * k, 2),
             "radius": 2}
            for k in range(levels)
        ],
        "gain": {"enabled": True, "window": 5, "tau": 1.0, "ref_percentile": 90,
                 "flat_weight": 0.4, "edge_weight": 1.6, "clip_low": 0.35,
                 "clip_high": 2.0},
        "metrics": {"edge_dilate": 1, "flat_window": 5, "flat_std_max": 20.0,
                    "edge_retention_min": 0.8, "flat_amp_max": 3.0},
    }
    return config_from_dict(raw)


def run_selftest() -> tuple[bool, list[str]]:
    messages: list[str] = []
    ok_all = True

    def check(name: str, condition: bool, detail: str = "") -> None:
        nonlocal ok_all
        ok_all = ok_all and condition
        messages.append(f"[{'PASS' if condition else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))

    # 1) Identity baseline for every supported level count.
    img = _tiny_dataset().cavity
    for n in range(1, 6):
        identity = identity_baseline(img, _tiny_config(n).pyramid)
        check(f"identity baseline N={n}", identity["exact_match"],
              f"diff={identity['differing_pixels']} maxerr={identity['reconstructed_float_max_roundtrip_error']:.2e}")

    # 2) Bilateral determinism and noise reduction on a flat noisy patch.
    rng = np.random.default_rng(1)
    patch = 50 + rng.normal(0, 5, (40, 40))
    bf_cfg = LevelBFConfig(sigma_spatial=1.5, sigma_range=8.0, radius=3)
    f1 = bilateral_filter(patch, bf_cfg)
    f2 = bilateral_filter(patch, bf_cfg)
    check("bilateral deterministic", np.array_equal(f1, f2))
    check("bilateral reduces flat variance", f1.var() < patch.var(),
          f"{patch.var():.2f} -> {f1.var():.2f}")

    # 3) Gain clipping records are internally consistent.
    gres = adaptive_gain(f1, _tiny_config().gain)
    rec = gres.record
    check("gain clip counts consistent",
          rec["n_clip_low"] + rec["n_clip_high"] <= rec["total_pixels"]
          and np.all(gres.gain >= rec["clip_low"] - 1e-12)
          and np.all(gres.gain <= rec["clip_high"] + 1e-12),
          f"clip_low={rec['n_clip_low']} clip_high={rec['n_clip_high']} mean={rec['gain_mean']:.3f}")

    # 4) Diff localization finds two known regions.
    a = np.zeros((32, 32), dtype=np.uint8)
    b = a.copy()
    b[4:8, 4:8] = 10
    b[20:24, 20:24] = 20
    diff = pixel_diff(a, b)
    regions = localize_regions(b != a)
    check("diff pixel count + regions", diff.count == 32 and len(regions) == 2,
          f"count={diff.count} regions={[r['area_pixels'] for r in regions]}")

    # 5) Snapshot + incremental equivalence + version rejection in a temp root.
    with tempfile.TemporaryDirectory(prefix="cavity_selftest_") as tmp:
        root = Path(tmp)
        data = _tiny_dataset()
        cfg = _tiny_config(levels=2)
        _r1, snap_full_a, _ = execute_full_run(
            cfg, data, snapshot_root=root / "snapshots", report_dir=root / "reports",
            tag="self_full_a", data_dir=None, write_latest=False)

        # Same params: incremental reuse must be pixel-identical.
        cfg_same = _tiny_config(levels=2)
        _rinc, snap_inc_same, _ = execute_incremental_run(
            cfg_same, snap_full_a, data, snapshot_root=root / "snapshots",
            report_dir=root / "reports", tag="self_inc_same", data_dir=None)
        eq_same = equivalence_check(snap_inc_same, snap_full_a, root / "eq_same.json")
        check("incremental same-params exact", eq_same["uint8_pixel_exact"],
              f"diff={eq_same['differing_pixels']}")

        # Changed filter strength at level 0 + added level: incremental vs full.
        cfg_new = _tiny_config(levels=3, bf0_range=9.0)
        _rinc2, snap_inc_new, _ = execute_incremental_run(
            cfg_new, snap_full_a, data, snapshot_root=root / "snapshots",
            report_dir=root / "reports", tag="self_inc_new", data_dir=None)
        _rfull_new, snap_full_new, _ = execute_full_run(
            cfg_new, data, snapshot_root=root / "snapshots", report_dir=root / "reports",
            tag="self_full_new", data_dir=None, write_latest=False)
        eq_new = equivalence_check(snap_inc_new, snap_full_new, root / "eq_new.json")
        check("incremental changed-params exact", eq_new["uint8_pixel_exact"]
              and eq_new["float64_max_abs_diff"] == 0.0,
              f"diff={eq_new['differing_pixels']} floatmax={eq_new['float64_max_abs_diff']:.2e}")

        plan = _rinc2.reuse_plan
        check("reuse plan reconciles new level",
              plan["summary"]["levels_filtered_reused"] == [1]
              and plan["summary"]["levels_filtered_recomputed"] == [0, 2],
              f"reused={plan['summary']['levels_filtered_reused']} "
              f"recomputed={plan['summary']['levels_filtered_recomputed']}")

        rejected = False
        try:
            strict_load_for_reconstruction(snap_full_a, cfg_new)
        except SnapshotVersionError:
            rejected = True
        check("old snapshot strict version rejection", rejected)

    return ok_all, messages


def main() -> int:
    ok, messages = run_selftest()
    print("\n".join(messages))
    print("=" * 60)
    print("SELFTEST", "PASS" if ok else "FAIL")
    return 0 if ok else 1
