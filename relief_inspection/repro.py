"""Determinism and robustness reproduction checks (fixed seed, shuffle, outliers)."""

import json
import os
import shutil
import tempfile

import numpy as np

from .pipeline import run_batch
from .storage import iter_records

OUTLIER_PAIR_ID = "RP05"
OUTLIER_FACTOR = 1.4
OUTLIER_SCALE_TOL = 0.02


def _compare_stores(store_a, store_b):
    diffs = []
    for path_a, record_a in iter_records(store_a):
        rel = os.path.relpath(path_a, store_a)
        path_b = os.path.join(store_b, rel)
        if not os.path.isfile(path_b):
            diffs.append(f"missing {rel} in second store")
            continue
        with open(path_a, "rb") as fa, open(path_b, "rb") as fb:
            if fa.read() != fb.read():
                diffs.append(f"json mismatch {rel}")
        rec_dir = os.path.dirname(path_a)
        for name, fname in record_a.get("arrays", {}).items():
            arr_a = np.load(os.path.join(rec_dir, fname))
            arr_b = np.load(os.path.join(store_b, os.path.dirname(rel), fname))
            if not np.array_equal(arr_a, arr_b):
                diffs.append(f"array mismatch {rel}:{name}")
    return diffs


def _shuffle_meta(data_dir, seed):
    """Deterministically shuffle reference pair order and keypoint order in metas."""
    rng = np.random.default_rng(seed)
    for root, _, files in os.walk(data_dir):
        if os.path.basename(root) != "meta":
            continue
        for fname in sorted(files):
            path = os.path.join(root, fname)
            with open(path, "r", encoding="utf-8") as fh:
                meta = json.load(fh)
            pairs = list(meta["reference_pairs"])
            rng.shuffle(pairs)
            meta["reference_pairs"] = pairs
            kp_items = list(meta["keypoints"].items())
            rng.shuffle(kp_items)
            meta["keypoints"] = dict(kp_items)
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(meta, fh, sort_keys=False, indent=2)
                fh.write("\n")


def _inject_outlier(data_dir):
    for artwork in sorted(os.listdir(data_dir)):
        calib_path = os.path.join(data_dir, artwork, "calibration.json")
        if not os.path.isfile(calib_path):
            continue
        with open(calib_path, "r", encoding="utf-8") as fh:
            calib = json.load(fh)
        for pair in calib["reference_pairs"]:
            if pair["pair_id"] == OUTLIER_PAIR_ID:
                pair["distance_m"] *= OUTLIER_FACTOR
        with open(calib_path, "w", encoding="utf-8") as fh:
            json.dump(calib, fh, sort_keys=True, indent=2)
            fh.write("\n")


def run_repro(data_dir, batch_id, artwork_id=None):
    """Run all reproduction checks; returns (ok, report_lines)."""
    lines = []
    all_ok = True
    tmp = tempfile.mkdtemp(prefix="repro_")
    try:
        store_a = os.path.join(tmp, "store_a")
        store_b = os.path.join(tmp, "store_b")
        run_batch(data_dir, batch_id, store_a, artwork_id)
        run_batch(data_dir, batch_id, store_b, artwork_id)
        diffs = _compare_stores(store_a, store_b)
        ok = not diffs
        all_ok &= ok
        lines.append(f"[{'OK' if ok else 'FAIL'}] fixed-seed rerun identical (json + depth maps)")
        lines.extend(f"       {d}" for d in diffs)

        shuffled = os.path.join(tmp, "data_shuffled")
        shutil.copytree(data_dir, shuffled)
        _shuffle_meta(shuffled, seed=123)
        store_s = os.path.join(tmp, "store_shuffled")
        run_batch(shuffled, batch_id, store_s, artwork_id)
        diffs = _compare_stores(store_a, store_s)
        ok = not diffs
        all_ok &= ok
        lines.append(f"[{'OK' if ok else 'FAIL'}] shuffled reference order reproduces identical results")
        lines.extend(f"       {d}" for d in diffs)

        clean_scales = {
            rec["photo_id"]: rec["scale"]["factor"]
            for _, rec in iter_records(store_a)
            if rec["status"] == "ok"
        }
        outlier_stores = []
        for tag in ("o1", "o2"):
            data_o = os.path.join(tmp, f"data_outlier_{tag}")
            shutil.copytree(data_dir, data_o)
            _inject_outlier(data_o)
            store_o = os.path.join(tmp, f"store_outlier_{tag}")
            run_batch(data_o, batch_id, store_o, artwork_id)
            outlier_stores.append(store_o)

        diffs = _compare_stores(outlier_stores[0], outlier_stores[1])
        ok = not diffs
        all_ok &= ok
        lines.append(f"[{'OK' if ok else 'FAIL'}] outlier run reproducible across repeats")
        lines.extend(f"       {d}" for d in diffs)

        for _, rec in iter_records(outlier_stores[0]):
            if rec["status"] != "ok":
                continue
            photo_id = rec["photo_id"]
            flagged = rec["scale"]["flagged_pairs"]
            outlier_flagged = OUTLIER_PAIR_ID in flagged
            s_clean = clean_scales[photo_id]
            s_out = rec["scale"]["factor"]
            drift = abs(s_out - s_clean) / s_clean
            ok = outlier_flagged and drift <= OUTLIER_SCALE_TOL
            all_ok &= ok
            lines.append(
                f"[{'OK' if ok else 'FAIL'}] {photo_id} outlier {OUTLIER_PAIR_ID} flagged={outlier_flagged} "
                f"flagged_pairs={flagged} scale drift={drift:.4f} (tol {OUTLIER_SCALE_TOL})"
            )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    lines.append(f"REPRO: {'PASS' if all_ok else 'FAIL'}")
    return all_ok, lines
