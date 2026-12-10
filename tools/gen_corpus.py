#!/usr/bin/env python3
"""Deterministic peak-column corpus generator for the msmatch kernel.

The generator builds a self-contained mass-spectrometry matching workload that
embeds every phenomenon named in the task prompt with known ground truth:

  * batches x rounds x samples peak-column files (one TSV per batch/round),
  * a candidate panel with a measured peak-spacing reference and three window
    width notches (narrow/base/wide) derived from that spacing,
  * empty peak lists and a large population of low-intensity peaks (kept),
  * a slow season-wide position trend plus one injected calibration-drift
    episode (B008..B010, positive direction) with dominant strong samples,
  * a fixed set of records carrying close candidate doublets that trigger the
    local probability-renormalization pathology and a measurable correction,
  * degraded / noisy samples and natural multi-candidate windows.

It writes only raw inputs plus a truth/injection manifest.  The independent
reference labels are produced by tools/oracle.py from the raw files.

Stdlib only; deterministic for a fixed (seed, sizes).
"""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path
import random

N_STANDARDS = 10
MAIN_PEAKS = 14
RENORM_STANDARDS = ["STD_RN_A", "STD_RN_B"]
EPISODE_BATCH_ORDERS = [7, 8, 9]  # 0-based -> B008, B009, B010
DOMINANT_SLOTS = [0, 4, 8, 19, 32, 46]  # 0-based slots inside episode batches
RENORM_SLOT_CYCLE = [9, 29, 49, 69, 87, 17, 41, 61, 79]
STABLE_BATCH_ORDERS = [0, 1, 2, 3, 4, 5, 6, 10, 11]
LOW_INTENSITY_THRESHOLD = 5000.0
AXIS_MIN = 40
AXIS_MAX = 2250


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")


def build_panel(seed: int):
    """Return (candidate_rows, standards, doublets, d_ref, widths)."""
    rng = random.Random(seed ^ 0x51A7C0DE)
    candidates = []  # dicts: id, standard, pos, rel, group
    by_standard = {f"STD_{g + 1:02d}": [] for g in range(N_STANDARDS)}
    spacings = [10 + (g % 3) for g in range(N_STANDARDS)]

    def add(standard, pos, rel, group="main"):
        cand_id = f"C{len(candidates):04d}"
        row = {"id": cand_id, "standard": standard, "pos": int(pos),
               "rel": round(float(rel), 3), "group": group}
        candidates.append(row)
        by_standard[standard].append(row)
        return row

    for g in range(N_STANDARDS):
        standard = f"STD_{g + 1:02d}"
        spacing = spacings[g]
        # Wide, non-overlapping characteristic bands so attribution is unambiguous
        # and window collisions only come from within-series close neighbours.
        anchor = 80 + g * 175
        for k in range(MAIN_PEAKS):
            pos = anchor + k * spacing + rng.randint(-1, 1)
            rel = 0.55 + 0.45 * (rng.random() ** 0.6)
            add(standard, pos, rel)

    doublets = {}
    pair_rels = [(0.92, 0.72), (0.85, 0.65), (0.95, 0.78)]
    for rn_index, standard in enumerate(RENORM_STANDARDS):
        by_standard[standard] = []
        anchor = 1900 + rn_index * 210
        # Six well-separated main peaks for the dedicated renorm standards.
        for k in range(6):
            add(standard, anchor + k * 14 + rng.randint(-1, 1),
                0.7 + 0.3 * rng.random(), group="main")
        # Three isolated close candidate pairs used by the designed probes.
        pairs = []
        for pair_index, (rel_a, rel_b) in enumerate(pair_rels):
            base_pos = anchor + 90 + pair_index * 12
            ca = add(standard, base_pos, rel_a, group=f"doublet{pair_index}")
            cb = add(standard, base_pos + 3, rel_b, group=f"doublet{pair_index}")
            pairs.append((ca, cb))
        doublets[standard] = pairs

    d_ref = int(statistics.median(spacings))
    step = max(2, int(round(0.25 * d_ref)))
    base_width = int(round(0.8 * d_ref))
    widths = {"narrow": base_width - step, "base": base_width, "wide": base_width + step}
    return candidates, by_standard, doublets, d_ref, widths, spacings


def drift_shift(batch_order: int, round_index: int, n_batches: int) -> float:
    # Season-long slow negative calibration drift, always below the retest
    # detection threshold: a gradual quality decline the kernel should trend
    # but not flag batch-by-batch.
    global_trend = -0.03 * batch_order
    episode = 0.0
    if batch_order in EPISODE_BATCH_ORDERS:
        # Sharp positive drift event at B008..B010 (tuning/column event).
        episode = 1.6 + 0.50 * (batch_order - EPISODE_BATCH_ORDERS[0]) + 0.06 * round_index
    return global_trend + episode


def season_jitter_ramp(batch_order: int) -> float:
    return 0.006 * batch_order


def assign_profiles(n_batches: int, samples_per_batch: int, seed: int):
    """Return profile map keyed (b, s) and renorm schedule."""
    renorm_keys = {}
    renorm_specs = []
    k = 0
    while len(renorm_specs) < 18:
        b = STABLE_BATCH_ORDERS[k % len(STABLE_BATCH_ORDERS)]
        slot = RENORM_SLOT_CYCLE[k % len(RENORM_SLOT_CYCLE)] + (7 if k // len(RENORM_SLOT_CYCLE) else 0)
        if b >= n_batches or slot >= samples_per_batch:
            k += 1
            continue
        key = (b, slot)
        if key in renorm_keys:
            k += 1
            continue
        renorm_standard = RENORM_STANDARDS[k % len(RENORM_STANDARDS)]
        renorm_keys[key] = renorm_standard
        renorm_specs.append({"batch_order": b, "slot": slot,
                             "batch_id": f"B{b + 1:03d}",
                             "sample_id": f"B{b + 1:03d}-S{slot + 1:03d}",
                             "standard": renorm_standard})
        k += 1

    profiles = {}
    rng = random.Random(seed ^ 0xBEEF)
    for b in range(n_batches):
        for s in range(samples_per_batch):
            key = (b, s)
            if key in renorm_keys:
                profile = "renorm"
                standard = renorm_keys[key]
            elif (s * 37 + b * 13) % 100 < 6:
                profile = "empty"
                standard = None
            elif b in EPISODE_BATCH_ORDERS and s in DOMINANT_SLOTS:
                profile = "dominant"
                standard = f"STD_{((s * 7 + b * 3 + seed) % N_STANDARDS) + 1:02d}"
            elif (s * 29 + b * 7) % 100 < 8:
                profile = "degraded"
                standard = f"STD_{((s * 5 + b * 11 + seed) % N_STANDARDS) + 1:02d}"
            else:
                profile = "normal"
                standard = f"STD_{((s * 7 + b * 3 + seed) % N_STANDARDS) + 1:02d}"
            profiles[key] = (profile, standard)
            rng.random()
    return profiles, renorm_specs


def build_sample_template(rng: random.Random, profile: str, standard: str,
                         by_standard: dict, doublets: dict):
    """Stable per-sample underlying spectrum so repeated rounds vary only slightly."""
    core = []
    sigma_jitter = {"normal": 0.18, "dominant": 0.15, "renorm": 0.18,
                    "degraded": 1.05}.get(profile, 0.18)
    if profile == "empty":
        return core, sigma_jitter

    std_rows = by_standard[standard]
    keep_prob = 0.45 if profile == "degraded" else 0.93
    if profile == "dominant":
        i0_range = (7.0e4, 1.3e5)
    elif profile == "degraded":
        i0_range = (8.0e3, 4.0e4)
    else:
        i0_range = (4.0e4, 1.0e5)

    for cand in std_rows:
        if cand.get("group", "main") != "main":
            continue  # close doublets are only used by designed renorm probes
        if rng.random() > keep_prob:
            continue
        i0 = rng.uniform(*i0_range)
        low = rng.random() < (0.30 if profile == "degraded" else 0.18)
        core.append({"z": cand["pos"], "rel": cand["rel"], "i0": i0,
                     "low": low, "kind": "main"})

    if profile == "renorm" and standard in doublets:
        pairs = doublets[standard]
        probe_intensities = [rng.uniform(7.0e5, 9.0e5),
                             rng.uniform(2.0e5, 3.0e5),
                             rng.uniform(2.0e5, 3.0e5)]
        offsets = [rng.choice([0, 1]), 1, 0]
        for pair_index, ((ca, cb), intensity, offset) in enumerate(
                zip(pairs, probe_intensities, offsets)):
            core.append({"z": ca["pos"] + offset, "rel": 1.0, "i0": intensity,
                         "low": False, "kind": f"probe{pair_index}",
                         "pair_gap": cb["pos"] - ca["pos"]})
    return core, sigma_jitter


def materialize_round(template, profile, sigma_jitter, delta, round_index, seed,
                      b, r, s):
    rng = random.Random(seed + b * 100003 + r * 1009 + s * 37 + 0x5EED)
    eta = rng.gauss(0.0, 0.08)
    rows = []
    for peak in template:
        jitter_sigma = sigma_jitter + season_jitter_ramp(b)
        x = int(round(peak["z"] + delta + eta + rng.gauss(0.0, jitter_sigma)))
        if peak["low"]:
            intensity = rng.uniform(900.0, 4600.0)
        else:
            intensity_span = (0.85, 1.15) if profile == "degraded" else (0.98, 1.02)
            intensity = peak["i0"] * peak.get("rel", 1.0) * rng.uniform(*intensity_span)
        rows.append((x, round(intensity, 1)))

    if profile != "empty":
        n_noise = rng.randint(3, 8) if profile == "degraded" else rng.randint(2, 6)
        for _ in range(n_noise):
            x = rng.randint(AXIS_MIN, AXIS_MAX)
            bucket = rng.random()
            if bucket < 0.55:
                intensity = rng.uniform(200.0, 1500.0)
            elif bucket < 0.9:
                intensity = rng.uniform(1500.0, 4500.0)
            else:
                intensity = rng.uniform(5000.0, 12000.0)
            rows.append((x, round(intensity, 1)))
    rows.sort(key=lambda item: (item[0], item[1]))
    return rows


def generate(args) -> None:
    out = Path(args.out).resolve()
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"output directory not empty: {out}")
    (out / "peaks").mkdir(parents=True, exist_ok=True)
    (out / "reference").mkdir(parents=True, exist_ok=True)
    (out / "truth").mkdir(parents=True, exist_ok=True)

    candidates, by_standard, doublets, d_ref, widths, _spacings = build_panel(args.seed)
    config = {
        "schema": "msmatch-config/v1",
        "seed": args.seed,
        "sigma": 2.0,
        "position_quantum": 1,
        "spacing_reference": d_ref,
        "window_rule": "halfwidth(t)=round(0.8*d_ref)+t*max(2,round(0.25*d_ref)); t in {-1,0,1}",
        "tiers": [
            {"id": -1, "name": "narrow", "halfwidth": widths["narrow"]},
            {"id": 0, "name": "base", "halfwidth": widths["base"]},
            {"id": 1, "name": "wide", "halfwidth": widths["wide"]},
        ],
        "grade_thresholds": {
            "a_quality": 0.88, "a_margin": 0.15, "a_coverage": 0.90,
            "b_quality": 0.72, "b_margin": 0.05, "b_coverage": 0.75,
            "c_quality": 0.45,
        },
        "renorm": {"flag_delta": 0.05, "min_collision_weight": 0.20},
        "drift": {"min_shift": 1.2, "consensus_fraction": 0.6,
                  "residual_max": 3.5, "round_threshold_factor": 0.7},
        "low_intensity_threshold": LOW_INTENSITY_THRESHOLD,
        "rounds": args.rounds,
    }
    write_json(out / "config.json", config)

    with (out / "candidates.tsv").open("w", encoding="utf-8") as handle:
        handle.write("# msmatch-candidates/v1\n")
        handle.write("# cand_id\tstandard_id\tpos\trel_intensity\n")
        handle.write("cand_id\tstandard_id\tpos\trel_intensity\n")
        for cand in candidates:
            handle.write(f"{cand['id']}\t{cand['standard']}\t{cand['pos']}\t{cand['rel']:.3f}\n")

    profiles, renorm_specs = assign_profiles(args.batches, args.samples_per_batch, args.seed)

    batches = [f"B{b + 1:03d}" for b in range(args.batches)]
    rounds = list(range(args.rounds))
    peak_files = []
    injection_profiles = []
    empty_records = []
    total_entries = 0
    total_low = 0
    empty_cells = 0

    templates = {}
    for (b, s), (profile, standard) in sorted(profiles.items()):
        rng = random.Random(args.seed + b * 7919 + s * 104729 + 0x1234)
        templates[(b, s)] = build_sample_template(rng, profile, standard, by_standard, doublets)
        injection_profiles.append({
            "batch_id": f"B{b + 1:03d}", "slot": s + 1,
            "sample_id": f"B{b + 1:03d}-S{s + 1:03d}",
            "profile": profile, "standard": standard,
        })
        if profile == "empty":
            empty_records.append({"batch_id": f"B{b + 1:03d}",
                                   "sample_id": f"B{b + 1:03d}-S{s + 1:03d}"})

    for b in range(args.batches):
        batch_id = f"B{b + 1:03d}"
        batch_dir = out / "peaks" / batch_id
        batch_dir.mkdir(parents=True, exist_ok=True)
        for r in rounds:
            path = batch_dir / f"round_{r}.peak.tsv"
            cursor = 0
            with path.open("w", encoding="utf-8") as handle:
                handle.write("# msmatch-peak-column/v1\n")
                handle.write("# @RECORD <sample_id> <peak_count>; rows: entry_index\\tpos\\tintensity\n")
                for s in range(args.samples_per_batch):
                    profile, _standard = profiles[(b, s)]
                    template, sigma_jitter = templates[(b, s)]
                    delta = drift_shift(b, r, args.batches)
                    rows = materialize_round(template, profile, sigma_jitter, delta, r,
                                             args.seed, b, r, s)
                    sample_id = f"{batch_id}-S{s + 1:03d}"
                    handle.write(f"@RECORD\t{sample_id}\t{len(rows)}\n")
                    for pos, intensity in rows:
                        handle.write(f"{cursor}\t{pos}\t{intensity:.1f}\n")
                        if intensity < LOW_INTENSITY_THRESHOLD:
                            total_low += 1
                        cursor += 1
                    if not rows:
                        empty_cells += 1
            total_entries += cursor
            peak_files.append({
                "batch_id": batch_id, "round": r,
                "path": f"peaks/{batch_id}/round_{r}.peak.tsv",
                "records": args.samples_per_batch, "entries": cursor,
            })

    dataset = {
        "schema": "msmatch-dataset/v1",
        "name": args.name,
        "seed": args.seed,
        "config": "config.json",
        "candidates": "candidates.tsv",
        "batches": batches,
        "rounds": rounds,
        "samples_per_batch": args.samples_per_batch,
        "peak_files": peak_files,
    }
    write_json(out / "dataset.json", dataset)

    dominant_truth = {}
    for b in EPISODE_BATCH_ORDERS:
        if b >= args.batches:
            continue
        bid = f"B{b + 1:03d}"
        dominant_truth[bid] = [f"{bid}-S{s + 1:03d}" for s in DOMINANT_SLOTS
                               if s < args.samples_per_batch]

    injection = {
        "schema": "msmatch-injection/v1",
        "seed": args.seed,
        "name": args.name,
        "window_geometry": {"spacing_reference": d_ref, "notch_step": widths["base"] - widths["narrow"],
                            "base_halfwidth": widths["base"], "widths": widths},
        "drift_episode": {
            "batch_ids": [f"B{b + 1:03d}" for b in EPISODE_BATCH_ORDERS if b < args.batches],
            "batch_orders": [b for b in EPISODE_BATCH_ORDERS if b < args.batches],
            "direction": 1,
            "rounds": rounds,
            "tiers": ["narrow", "base", "wide"],
            "formula": "delta(b,r)=-0.03*b+[1.6+0.50*(b-7)+0.06*r] for b in 7..9; global=-0.03*b",
            "dominant_truth": dominant_truth,
        },
        "global_shift_slope_per_batch": -0.03,
        "season_jitter_ramp_per_batch": 0.015,
        "renorm_records": [
            {**spec, "record_id": f"{spec['batch_id']}/{spec['sample_id']}/r0/base"}
            for spec in renorm_specs
        ],
        "empty_records": empty_records,
        "profiles": injection_profiles,
        "low_intensity_threshold": LOW_INTENSITY_THRESHOLD,
        "counts": {
            "batches": args.batches, "rounds": args.rounds,
            "samples_per_batch": args.samples_per_batch,
            "sample_records": args.batches * args.rounds * args.samples_per_batch,
            "peak_entries": total_entries,
            "low_intensity_entries": total_low,
            "empty_sample_records": empty_cells,
            "renorm_records": len(renorm_specs),
        },
    }
    write_json(out / "truth" / "injection.json", injection)

    print(json.dumps({
        "generated": str(out),
        "candidates": len(candidates),
        "peak_files": len(peak_files),
        "sample_records": injection["counts"]["sample_records"],
        "peak_entries": total_entries,
        "low_intensity_entries": total_low,
        "empty_sample_records": empty_cells,
        "renorm_records": len(renorm_specs),
        "widths": widths,
        "drift_episode": injection["drift_episode"]["batch_ids"],
    }, ensure_ascii=False))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True)
    parser.add_argument("--seed", type=int, default=20261211)
    parser.add_argument("--name", default="msmatch-corpus")
    parser.add_argument("--batches", type=int, default=12)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--samples-per-batch", type=int, default=96)
    args = parser.parse_args()
    generate(args)


if __name__ == "__main__":
    main()
