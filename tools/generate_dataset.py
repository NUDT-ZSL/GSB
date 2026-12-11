#!/usr/bin/env python3
"""Generate deterministic fixed-integer peak-attribution ledgers.

The generator intentionally includes the awkward shapes named in the business
specification: one-injection groups, all-same match flags, <1% rare errors,
duplicate group ids, missing completeness flags, out-of-order arrivals,
extreme intensities, injection-sequence offsets and cumulative batch drift.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Tuple


@dataclass
class InjectionSpec:
    injection_id: int
    p: float
    scans: int
    peaks: int
    duration: int


@dataclass
class GroupSpec:
    batch: int
    group: int
    p_latent: float
    injections: List[InjectionSpec] = field(default_factory=list)
    bias_kind: str = ""
    bias_direction: str = ""
    bias_magnitude: float = 0.0


def profile_config(profile: str) -> dict:
    if profile == "base":
        return {
            "batches": 6,
            "groups": 12,
            "injections": (3, 6),
            "scans": (4, 8),
            "peaks": (20, 40),
            "drift_onset": 4,
            "drift_step": 0.025,
        }
    return {
        "batches": 6,
        "groups": 18,
        "injections": (5, 8),
        "scans": (5, 8),
        "peaks": (25, 42),
        "drift_onset": 4,
        "drift_step": 0.018,
    }


def base_proportion(group: int, rng: random.Random) -> float:
    if group == 10:
        return 0.42
    if group == 11:
        return 1.0
    if group == 12:
        return 0.0
    if group == 9:
        return 0.006
    return min(0.94, max(0.06, 0.12 + 0.072 * group + rng.uniform(-0.025, 0.025)))


def build_specs(profile: str, seed: int, no_drift: bool = False) -> Tuple[List[GroupSpec], dict]:
    cfg = profile_config(profile)
    rng = random.Random(seed)
    specs: List[GroupSpec] = []
    drift_onset = int(cfg["drift_onset"])
    for batch in range(1, int(cfg["batches"]) + 1):
        for group in range(1, int(cfg["groups"]) + 1):
            p = base_proportion(group, rng)
            # Cumulative instrument drift begins at drift_onset for most groups.
            drift = 0.0
            if not no_drift and batch >= drift_onset and group <= max(3, int(cfg["groups"]) - 3):
                drift = float(cfg["drift_step"]) * (batch - drift_onset + 1)
                p = min(0.985, p + drift)
            spec = GroupSpec(batch=batch, group=group, p_latent=p)

            if group == 10:
                injection_count = 1
            else:
                lo, hi = cfg["injections"]
                injection_count = rng.randint(int(lo), int(hi))
            first_id = 1
            trend_per_injection = 0.0

            if batch == 2 and group == 4 and profile == "base":
                first_id = 7
                spec.bias_kind = "sequence_offset"
                spec.bias_direction = "positive"
                spec.bias_magnitude = 6.0
            if batch == 4 and group == 3:
                trend_per_injection = 0.050
                injection_count = max(injection_count, 5)
                spec.bias_kind = "order_trend" if not spec.bias_kind else spec.bias_kind + "+order_trend"
                if not spec.bias_direction:
                    spec.bias_direction = "positive"
                spec.bias_magnitude = max(spec.bias_magnitude, trend_per_injection * (injection_count - 1))

            for k in range(injection_count):
                injection_id = first_id + k
                injection_p = p + trend_per_injection * k
                injection_p = min(0.995, max(0.001, injection_p))
                peaks = rng.randint(*cfg["peaks"])
                if "order_trend" in spec.bias_kind:
                    peaks = max(peaks, 420)
                spec.injections.append(
                    InjectionSpec(
                        injection_id=injection_id,
                        p=injection_p,
                        scans=rng.randint(*cfg["scans"]),
                        peaks=peaks,
                        duration=rng.randint(95, 180),
                    )
                )
            specs.append(spec)
    return specs, cfg


def generate(profile: str, seed: int, out_dir: Path, no_drift: bool = False) -> dict:
    specs, cfg = build_specs(profile, seed, no_drift)
    rng = random.Random(seed ^ 0x5EED1234)
    rows: List[Tuple[int, ...]] = []
    truth_groups: Dict[Tuple[int, int], dict] = {}
    raw: Dict[Tuple[int, int], List[int]] = defaultdict(lambda: [0, 0])
    events: List[Tuple[int, int, int]] = []

    for spec in specs:
        injection_truth = []
        for injection in spec.injections:
            # A shared injection-level random effect makes scans within one
            # injection correlated, which the clustered interval must respect.
            injection_effect = rng.gauss(0.0, 0.035)
            if "order_trend" in spec.bias_kind:
                # Make the operator's sequence bias identifiable to the
                # statistical detector while keeping ordinary groups noisy.
                injection_effect = 0.0
            matched = 0
            total = 0
            injection_truth.append(
                {
                    "injection_id": injection.injection_id,
                    "p_latent": injection.p,
                    "scans": injection.scans,
                }
            )
            for scan in range(1, injection.scans + 1):
                scan_effect = rng.gauss(0.0, 0.020)
                if "order_trend" in spec.bias_kind:
                    scan_effect *= 0.2
                p_scan = min(0.999, max(0.001, injection.p + injection_effect + scan_effect))
                for peak in range(1, injection.peaks + 1):
                    if spec.group == 11 and spec.group <= int(cfg["groups"]):
                        is_match = 1
                    elif spec.group == 12 and spec.group <= int(cfg["groups"]):
                        is_match = 0
                    else:
                        is_match = 1 if rng.random() < p_scan else 0
                    complete = 1
                    # A small, deterministic share of incomplete records.
                    if rng.random() < 0.0018:
                        complete = 0
                    intensity = int(max(1.0, rng.lognormvariate(9.1, 0.55)))
                    if rng.random() < 0.00008:
                        intensity = 10**12 + rng.randint(0, 10**6)
                    if rng.random() < 0.00003:
                        intensity = -1
                    position = int(800 + scan * 13 + peak * 7 + rng.randint(0, 5))
                    window = 1 + (peak + scan) % (3 + spec.group % 4)
                    arrival = rng.randint(1, 2_000_000_000)
                    rows.append(
                        (
                            spec.batch,
                            spec.group,
                            injection.injection_id,
                            scan,
                            position,
                            intensity,
                            window,
                            is_match,
                            injection.duration,
                            complete,
                            arrival,
                        )
                    )
                    if complete:
                        total += 1
                        matched += is_match
            raw[(spec.batch, spec.group)][0] += matched
            raw[(spec.batch, spec.group)][1] += total

        truth_groups[(spec.batch, spec.group)] = {
            "batch_id": spec.batch,
            "group_id": spec.group,
            "p_latent": spec.p_latent,
            "participating_injections": len(spec.injections),
            "injection_ids": [i.injection_id for i in spec.injections],
            "bias_kind": spec.bias_kind,
            "bias_direction": spec.bias_direction,
            "bias_magnitude": spec.bias_magnitude,
            "injections": injection_truth,
            "drift_onset": int(cfg["drift_onset"])
            if spec.batch >= int(cfg["drift_onset"]) and spec.group <= max(3, int(cfg["groups"]) - 3)
            and not no_drift
            else None,
            "drift_direction": "positive"
            if spec.batch >= int(cfg["drift_onset"]) and spec.group <= max(3, int(cfg["groups"]) - 3)
            and not no_drift
            else "none",
        }

    # Deliberately shuffle line arrival. Group ids repeat across every scan,
    # and every per-group fact is computed after this same row set is formed.
    rng.shuffle(rows)

    out_dir.mkdir(parents=True, exist_ok=True)
    ledger_path = out_dir / "ledger.txt"
    with ledger_path.open("w", encoding="ascii") as fh:
        for row in rows:
            fh.write(" ".join(str(v) for v in row) + "\n")

    facts_path = out_dir / "facts.csv"
    with facts_path.open("w", newline="", encoding="ascii") as fh:
        writer = csv.writer(fh)
        writer.writerow(["batch_id", "group_id", "proportion", "injections"])
        for (batch, group), (matched, total) in sorted(raw.items()):
            writer.writerow([batch, group, f"{matched / total:.12f}", truth_groups[(batch, group)]["participating_injections"]])

    # A latent truth file is useful for local statistical checks; the kernel
    # itself only consumes facts.csv.
    truth = {
        "profile": profile,
        "seed": seed,
        "rows": len(rows),
        "drift": {"onset_batch": None if no_drift else int(cfg["drift_onset"]),
                  "direction": "none" if no_drift else "positive"},
        "groups": [truth_groups[key] for key in sorted(truth_groups)],
    }
    (out_dir / "truth.json").write_text(json.dumps(truth, indent=2), encoding="utf-8")

    events = [(4, 1, 20260302), (5, 2, 20260317)]
    with (out_dir / "events.csv").open("w", newline="", encoding="ascii") as fh:
        writer = csv.writer(fh)
        writer.writerow(["batch_id", "kind", "date"])
        for event in events:
            writer.writerow(event)

    return {
        "profile": profile,
        "rows": len(rows),
        "groups": len(truth_groups),
        "batches": int(cfg["batches"]),
        "ledger": str(ledger_path),
        "facts": str(facts_path),
        "truth": str(out_dir / "truth.json"),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--profile", choices=["base", "scale"], default="base")
    parser.add_argument("--seed", type=int, default=20261211)
    parser.add_argument("--no-drift", action="store_true")
    args = parser.parse_args()
    summary = generate(args.profile, args.seed, args.out, no_drift=args.no_drift)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
