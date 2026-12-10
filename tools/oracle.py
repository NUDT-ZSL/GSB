#!/usr/bin/env python3
"""Independent reference calculator for the msmatch acceptance suite.

This is a clean, separate Python implementation of the documented protocol in
docs/protocol.md.  It reads ONLY the raw peak-column files, the candidate
panel and the kernel config (never the C++ outputs or the injection truth) and
emits the local independent reference labels used by verify_acceptance.py:

  reference/labels.jsonl             per (batch, round, sample, tier) metrics/grade
  reference/window_directions.jsonl  tier quality transitions
  reference/renorm_reference.jsonl   canonical r0/base renormalization labels
  reference/drift_reference.json     batch scores, episodes, intervals, dominants
  reference/archive.jsonl             signed batch/sample certificates
  reference/oracle_summary.json      counts and self-checks

Stdlib only.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter, defaultdict
from pathlib import Path


def load_json(path: Path):
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def write_jsonl(path: Path, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def parse_candidates(path: Path):
    candidates = []
    by_standard = defaultdict(list)
    standards = set()
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.rstrip("\n").rstrip("\r")
            if not line or line.startswith("#"):
                continue
            fields = line.split("\t")
            if len(fields) < 4 or fields[0] == "cand_id":
                continue
            cand = {"id": fields[0].strip(), "standard": fields[1].strip(),
                    "pos": int(fields[2]), "rel": float(fields[3])}
            index = len(candidates)
            candidates.append(cand)
            by_standard[cand["standard"]].append(index)
            standards.add(cand["standard"])
    for standard in by_standard:
        by_standard[standard].sort(key=lambda idx: candidates[idx]["pos"])
    return candidates, sorted(standards), dict(by_standard)


def parse_peak_file(path: Path, batch_id: str, round_index: int):
    """Parse the @RECORD peak-column format; returns (entries, blocks)."""
    entries = []
    blocks = []
    active = -1
    cursor = 0
    with path.open("r", encoding="utf-8") as handle:
        for raw in handle:
            line = raw.rstrip("\n").rstrip("\r")
            if not line or line.startswith("#"):
                continue
            fields = line.split("\t")
            if fields[0] == "@RECORD":
                sample_id = fields[1].strip()
                count = int(fields[2])
                block = {"sample_id": sample_id, "row_begin": len(entries),
                         "count": count, "entry_start": cursor, "entry_end": cursor}
                blocks.append(block)
                active = len(blocks) - 1
                continue
            if len(fields) < 3:
                continue
            entry = {"entry_index": int(fields[0]), "pos": int(fields[1]),
                     "intensity": float(fields[2])}
            entries.append(entry)
            if active >= 0 and len(entries) == blocks[active]["row_begin"] + 1:
                blocks[active]["entry_start"] = entry["entry_index"]
            cursor += 1
    for block in blocks:
        block["entry_end"] = block["entry_start"] + block["count"]
    return entries, blocks


def kernel_table(max_distance: int, sigma: float):
    return [math.exp(-(d * d) / (2.0 * sigma * sigma)) for d in range(max_distance + 1)]


def grade_for(quality, margin, coverage, peak_count, thresholds):
    if peak_count <= 0:
        return "D"
    if (quality >= thresholds["a_quality"] and margin >= thresholds["a_margin"]
            and coverage >= thresholds["a_coverage"]):
        return "A"
    if (quality >= thresholds["b_quality"] and margin >= thresholds["b_margin"]
            and coverage >= thresholds["b_coverage"]):
        return "B"
    if quality >= thresholds["c_quality"] or coverage >= 0.55:
        return "C"
    return "D"


def match_cell(entries, block, candidates, standards, by_standard, tier, config, table):
    width = tier["halfwidth"]
    result = {
        "tier_id": tier["id"], "tier": tier["name"], "halfwidth": width,
        "peak_count": block["count"], "low_intensity_peak_count": 0, "empty": False,
        "quality": 0.0, "quality_before_renorm": 0.0, "renorm_delta": 0.0,
        "collision_weight": 0.0, "renorm_flag": False, "attribution": "",
        "attribution_margin": 0.0, "matched_intensity_weight": 0.0,
        "multi_candidate_full_peaks": 0, "multi_candidate_attributed_peaks": 0,
        "grade": "D", "drift_weight": 0.0, "drift_sum_we": 0.0, "drift_sum_we2": 0.0,
    }
    if block["count"] == 0:
        result["empty"] = True
        result["grade"] = grade_for(0.0, 0.0, 0.0, 0, config["grade_thresholds"])
        return result

    rows = entries[block["row_begin"]:block["row_begin"] + block["count"]]
    low_threshold = config["low_intensity_threshold"]
    total_intensity = sum(peak["intensity"] for peak in rows) or 1.0
    for peak in rows:
        if peak["intensity"] < low_threshold:
            result["low_intensity_peak_count"] += 1

    scores = [0.0] * len(standards)
    for peak in rows:
        weight = peak["intensity"] / total_intensity
        full_count = 0
        for g, standard in enumerate(standards):
            best = 0.0
            for ci in by_standard[standard]:
                cand = candidates[ci]
                distance = abs(peak["pos"] - cand["pos"])
                if distance <= width:
                    full_count += 1
                    compatibility = table[distance]
                    if compatibility > best:
                        best = compatibility
            scores[g] += weight * best
        if full_count >= 2:
            result["multi_candidate_full_peaks"] += 1

    winner = max(range(len(standards)), key=lambda g: (scores[g], -g))
    # Deterministic tie-break: lexicographically smallest standard id.
    best_score = max(scores)
    winner = min((g for g, score in enumerate(scores) if score == best_score),
                 key=lambda g: standards[g])
    second = max(score for g, score in enumerate(scores) if g != winner)
    result["attribution"] = standards[winner]
    result["quality"] = scores[winner]
    result["attribution_margin"] = result["quality"] - second

    pre_sum = 0.0
    coverage = 0.0
    collision_weight = 0.0
    attributed_multi = 0
    winner_indices = by_standard[result["attribution"]]
    residual_max = config["drift"]["residual_max"]
    for peak in rows:
        weight = peak["intensity"] / total_intensity
        max_u = 0.0
        sum_u = 0.0
        sum_u2 = 0.0
        count_in_window = 0
        best_cand = None
        best_u = -1.0
        best_distance = 0
        for ci in winner_indices:
            cand = candidates[ci]
            distance = abs(peak["pos"] - cand["pos"])
            if distance > width:
                continue
            count_in_window += 1
            u = table[distance]
            sum_u += u
            sum_u2 += u * u
            if u > max_u:
                max_u = u
            if u > best_u:
                best_u = u
                best_cand = cand
                best_distance = distance
        if count_in_window >= 2:
            attributed_multi += 1
            collision_weight += weight
        if max_u > 0.0:
            coverage += weight
        pre_sum += weight * (sum_u2 / sum_u if sum_u > 0.0 else 0.0)
        if best_cand is not None and best_u > 0.0 and best_distance <= residual_max:
            residual = float(peak["pos"] - best_cand["pos"])
            drift_weight = float(peak["intensity"])
            result["drift_weight"] += drift_weight
            result["drift_sum_we"] += drift_weight * residual
            result["drift_sum_we2"] += drift_weight * residual * residual

    result["quality_before_renorm"] = pre_sum
    result["renorm_delta"] = result["quality"] - pre_sum
    result["collision_weight"] = collision_weight
    result["matched_intensity_weight"] = coverage
    result["multi_candidate_attributed_peaks"] = attributed_multi
    renorm_cfg = config["renorm"]
    result["renorm_flag"] = (
        result["renorm_delta"] >= renorm_cfg["flag_delta"]
        and collision_weight >= renorm_cfg["min_collision_weight"]
    )
    result["grade"] = grade_for(result["quality"], result["attribution_margin"],
                                coverage, block["count"], config["grade_thresholds"])
    return result


def median5(values):
    return sorted(values) [len(values) // 2] if len(values) == 5 else sorted(values)[len(values) // 2]


def linear_slope(xs, ys):
    n = len(xs)
    if n < 2:
        return 0.0
    mx = sum(xs) / n
    my = sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den = sum((x - mx) ** 2 for x in xs)
    return num / den if den > 0 else 0.0


def select_dominant(samples):
    samples = sorted(samples, key=lambda item: (-item["contribution"], item["sample_id"]))
    if not samples:
        return []
    top = samples[0]["contribution"]
    selected = []
    for sample in samples:
        if len(selected) < 12 and sample["contribution"] >= 0.10 * top:
            selected.append(sample)
    while len(selected) < min(5, len(samples)):
        selected.append(samples[len(selected)])
    return selected


def run(data_dir: Path):
    dataset = load_json(data_dir / "dataset.json")
    config = load_json(data_dir / dataset.get("config", "config.json"))
    candidates, standards, by_standard = parse_candidates(
        data_dir / dataset.get("candidates", "candidates.tsv"))
    max_width = max(tier["halfwidth"] for tier in config["tiers"])
    table = kernel_table(max_width, config["sigma"])
    tiers = sorted(config["tiers"], key=lambda t: t["id"])
    base_tier = next(t for t in tiers if t["id"] == 0)

    parsed_files = {}
    labels = []
    directions = []
    renorm_canonical = []
    round_drift = defaultdict(lambda: {"w": 0.0, "we": 0.0, "we2": 0.0})
    tier_drift = defaultdict(lambda: {"w": 0.0, "we": 0.0, "we2": 0.0})
    sample_drift = defaultdict(lambda: {"w": 0.0, "we": 0.0, "we2": 0.0})
    batch_quality = defaultdict(list)
    grid_cells = {}  # (batch, round, sample) -> {tier_id: cell}
    ranges = {}      # (batch, round, sample) -> range dict

    for ref in dataset["peak_files"]:
        path = data_dir / ref["path"]
        entries, blocks = parse_peak_file(path, ref["batch_id"], ref["round"])
        parsed_files[(ref["batch_id"], ref["round"])] = (entries, blocks)
        for block in blocks:
            key = (ref["batch_id"], ref["round"], block["sample_id"])
            cell_map = {}
            for tier in tiers:
                cell = match_cell(entries, block, candidates, standards, by_standard,
                                  tier, config, table)
                cell_map[tier["id"]] = cell
                labels.append({
                    "schema": "msmatch/reference-label/v1",
                    "batch_id": ref["batch_id"], "round": ref["round"],
                    "sample_id": block["sample_id"],
                    "record_id": f"{ref['batch_id']}/{block['sample_id']}/r{ref['round']}/{tier['name']}",
                    "tier_id": tier["id"], "tier": tier["name"],
                    "halfwidth": tier["halfwidth"], "peak_count": cell["peak_count"],
                    "low_intensity_peak_count": cell["low_intensity_peak_count"],
                    "empty": cell["empty"], "quality": cell["quality"],
                    "quality_before_renorm": cell["quality_before_renorm"],
                    "renorm_delta": cell["renorm_delta"], "renorm_flag": cell["renorm_flag"],
                    "attribution": cell["attribution"],
                    "attribution_margin": cell["attribution_margin"],
                    "matched_intensity_weight": cell["matched_intensity_weight"],
                    "multi_candidate_full_peaks": cell["multi_candidate_full_peaks"],
                    "multi_candidate_attributed_peaks": cell["multi_candidate_attributed_peaks"],
                    "grade": cell["grade"],
                })
                acc_tier = tier_drift[(ref["batch_id"], tier["name"])]
                acc_tier["w"] += cell["drift_weight"]
                acc_tier["we"] += cell["drift_sum_we"]
                acc_tier["we2"] += cell["drift_sum_we2"]
                if tier["id"] == 0:
                    acc_round = round_drift[(ref["batch_id"], ref["round"])]
                    acc_round["w"] += cell["drift_weight"]
                    acc_round["we"] += cell["drift_sum_we"]
                    acc_round["we2"] += cell["drift_sum_we2"]
                    acc_sample = sample_drift[(ref["batch_id"], block["sample_id"])]
                    acc_sample["w"] += cell["drift_weight"]
                    acc_sample["we"] += cell["drift_sum_we"]
                    acc_sample["we2"] += cell["drift_sum_we2"]
                    batch_quality[ref["batch_id"]].append(cell["quality"])
            grid_cells[key] = cell_map
            ranges[key] = {
                "file": ref["path"], "round": ref["round"],
                "entry_start": block["entry_start"], "entry_end": block["entry_end"],
                "entry_count": block["count"],
            }
            narrow = cell_map[-1]
            base = cell_map[0]
            wide = cell_map[1]
            d_nb = base["quality"] - narrow["quality"]
            d_bw = wide["quality"] - base["quality"]
            directions.append({
                "batch_id": ref["batch_id"], "round": ref["round"],
                "sample_id": block["sample_id"],
                "q_narrow": narrow["quality"], "q_base": base["quality"],
                "q_wide": wide["quality"],
                "delta_narrow_to_base": d_nb,
                "direction_narrow_to_base": (1 if d_nb > 1e-9 else -1 if d_nb < -1e-9 else 0),
                "delta_base_to_wide": d_bw,
                "direction_base_to_wide": (1 if d_bw > 1e-9 else -1 if d_bw < -1e-9 else 0),
            })
            if ref["round"] == dataset["rounds"][0] and base_tier["id"] == 0:
                renorm_canonical.append({
                    "record_id": f"{ref['batch_id']}/{block['sample_id']}/r{ref['round']}/base",
                    "batch_id": ref["batch_id"], "sample_id": block["sample_id"],
                    "needs_renorm": base["renorm_flag"],
                    "quality_after_renorm": base["quality"],
                    "quality_before_renorm": base["quality_before_renorm"],
                    "delta_ref": base["renorm_delta"],
                    "collision_weight": base["collision_weight"],
                    "multi_candidate_attributed_peaks": base["multi_candidate_attributed_peaks"],
                })

    # ---- drift reference (same deterministic rules as the kernel) ----
    batches = dataset["batches"]
    rounds = dataset["rounds"]
    min_shift = config["drift"]["min_shift"]
    round_factor = config["drift"].get("round_threshold_factor", 0.7)
    consensus = config["drift"]["consensus_fraction"]
    batch_stats = []
    for order, batch_id in enumerate(batches):
        round_scores = {}
        for r in rounds:
            acc = round_drift[(batch_id, r)]
            if acc["w"] > 0:
                round_scores[str(r)] = acc["we"] / acc["w"]
        tier_scores = {}
        for tier in tiers:
            acc = tier_drift[(batch_id, tier["name"])]
            if acc["w"] > 0:
                tier_scores[tier["name"]] = acc["we"] / acc["w"]
        score_base = tier_scores.get("base", 0.0)
        sign_score = 1 if score_base > 0 else (-1 if score_base < 0 else 0)
        agreeing = sum(1 for value in round_scores.values()
                       if abs(value) >= min_shift * round_factor
                       and (1 if value > 0 else -1 if value < 0 else 0) == sign_score)
        required = max(1, math.ceil(consensus * len(rounds)))
        drifted = abs(score_base) >= min_shift and agreeing >= required and sign_score != 0
        batch_stats.append({
            "batch_id": batch_id, "order": order, "drift_score_base": score_base,
            "drifted": drifted, "direction": sign_score if drifted else 0,
            "round_scores": round_scores, "tier_scores": tier_scores,
        })

    stable_orders = [b["order"] for b in batch_stats if not b["drifted"]]
    stable_shift = [b["drift_score_base"] for b in batch_stats if not b["drifted"]]
    stable_quality = [sum(batch_quality[b["batch_id"]]) / len(batch_quality[b["batch_id"]])
                      for b in batch_stats if not b["drifted"]]
    quality_all = [sum(batch_quality[b]) / len(batch_quality[b]) for b in batches]

    episodes = []
    i = 0
    while i < len(batch_stats):
        if not batch_stats[i]["drifted"]:
            i += 1
            continue
        start = i
        while i < len(batch_stats) and batch_stats[i]["drifted"]:
            i += 1
        end = i - 1
        group = batch_stats[start:end + 1]
        direction = 1 if sum(b["direction"] for b in group) >= 0 else -1
        covered_rounds = []
        for r in rounds:
            w = we = 0.0
            for b in group:
                acc = round_drift[(b["batch_id"], r)]
                w += acc["w"]
                we += acc["we"]
            if w > 0:
                shift = we / w
                sign = 1 if shift > 0 else -1 if shift < 0 else 0
                if abs(shift) >= min_shift * round_factor and sign == direction:
                    covered_rounds.append(r)
        covered_tiers = []
        for tier in tiers:
            w = we = 0.0
            for b in group:
                acc = tier_drift[(b["batch_id"], tier["name"])]
                w += acc["w"]
                we += acc["we"]
            if w > 0 and abs(we / w) >= min_shift:
                covered_tiers.append(tier["name"])
        episode_samples = []
        group_ids = {b["batch_id"] for b in group}
        for (batch_id, sample_id), acc in sample_drift.items():
            if batch_id in group_ids:
                episode_samples.append({"sample_id": sample_id,
                                        "contribution": acc["we2"], "weight": acc["w"]})
        dominant = select_dominant(episode_samples)
        dominant_by_batch = {}
        for b in group:
            batch_samples = [
                {"sample_id": sid, "contribution": acc["we2"], "weight": acc["w"]}
                for (bid, sid), acc in sample_drift.items() if bid == b["batch_id"]
            ]
            dominant_by_batch[b["batch_id"]] = select_dominant(batch_samples)
        episode_id = f"DRIFT-E{len(episodes) + 1:02d}"
        episodes.append({
            "episode_id": episode_id,
            "interval": {"batch_from": group[0]["batch_id"], "batch_to": group[-1]["batch_id"],
                         "round_from": covered_rounds[0] if covered_rounds else rounds[0],
                         "round_to": covered_rounds[-1] if covered_rounds else rounds[-1],
                         "window_tiers": covered_tiers},
            "direction": direction,
            "affected_batch_ids": [b["batch_id"] for b in group],
            "batch_orders": [b["order"] for b in group],
            "rounds_covered": covered_rounds, "tiers_covered": covered_tiers,
            "dominant_samples": dominant, "dominant_by_batch": dominant_by_batch,
        })

    drift_reference = {
        "schema": "msmatch/drift-reference/v1",
        "direction_convention": "positive = measured positions shift to larger quantized m/z",
        "season_trend": {
            "global_shift_slope_per_batch": linear_slope(stable_orders, stable_shift),
            "global_quality_slope_per_batch": linear_slope(stable_orders, stable_quality),
            "quality_mean_first_batch": quality_all[0] if quality_all else 0.0,
            "quality_mean_last_batch": quality_all[-1] if quality_all else 0.0,
        },
        "batches": batch_stats, "episodes": episodes,
    }
    write_json(data_dir / "reference" / "drift_reference.json", drift_reference)

    # ---- signed archive certificates (median across rounds at base) ----
    batch_episode = {}
    for episode in episodes:
        for bid in episode["affected_batch_ids"]:
            batch_episode[bid] = episode
    certificates = []
    canonical_round = rounds[0]
    for batch_id in batches:
        entries0, blocks0 = parsed_files[(batch_id, canonical_round)]
        for block in blocks0:
            sample_id = block["sample_id"]
            qs, ms, cs = [], [], []
            votes = Counter()
            renorm_rounds = 0
            ranges_by_round = []
            for r in rounds:
                cell = grid_cells[(batch_id, r, sample_id)][0]
                qs.append(cell["quality"])
                ms.append(cell["attribution_margin"])
                cs.append(cell["matched_intensity_weight"])
                votes[cell["attribution"]] += 1
                if cell["renorm_flag"]:
                    renorm_rounds += 1
                ranges_by_round.append(ranges[(batch_id, r, sample_id)])
            quality = median5(qs)
            margin = median5(ms)
            coverage = median5(cs)
            grade = grade_for(quality, margin, coverage, block["count"],
                               config["grade_thresholds"])
            attribution = sorted(votes.items(), key=lambda item: (-item[1], item[0]))[0][0]
            episode = batch_episode.get(batch_id)
            if episode is not None:
                decision = "RETEST_DRIFT"
                reason = f"batch belongs to detected drift interval {episode['episode_id']}"
                episode_id = episode["episode_id"]
            elif grade in ("C", "D"):
                decision = "RETEST_GRADE"
                reason = f"aggregated confidence grade {grade} below signing threshold"
                episode_id = ""
            else:
                decision = "ISSUE"
                reason = f"grade {grade} and no active drift interval"
                episode_id = ""
            primary = ranges[(batch_id, canonical_round, sample_id)]
            certificates.append({
                "schema": "msmatch/archive-certificate/v1",
                "certificate_id": f"CERT/{batch_id}/{sample_id}",
                "batch_id": batch_id, "sample_id": sample_id,
                "quality": quality, "attribution_margin": margin,
                "matched_intensity_weight": coverage, "grade": grade,
                "attribution": attribution, "decision": decision,
                "decision_reason": reason, "renorm_corrected": renorm_rounds > 0,
                "renorm_rounds": renorm_rounds, "episode_id": episode_id,
                "peak_entry_range": primary,
                "peak_entry_ranges_by_round": ranges_by_round,
            })
    write_jsonl(data_dir / "reference" / "archive.jsonl", certificates)
    write_jsonl(data_dir / "reference" / "labels.jsonl", labels)
    write_jsonl(data_dir / "reference" / "window_directions.jsonl", directions)
    write_jsonl(data_dir / "reference" / "renorm_reference.jsonl", renorm_canonical)

    summary = {
        "schema": "msmatch/oracle-summary/v1",
        "cells": len(labels), "samples": len(certificates),
        "grade_distribution_cells": dict(Counter(row["grade"] for row in labels)),
        "archive_grade_distribution": dict(Counter(c["grade"] for c in certificates)),
        "canonical_renorm_needed": sum(1 for row in renorm_canonical if row["needs_renorm"]),
        "episodes": len(episodes),
        "empty_cells": sum(1 for row in labels if row["empty"]),
        "low_intensity_entries": sum(row["low_intensity_peak_count"] for row in labels
                                      if row["tier"] == "base"),
    }
    write_json(data_dir / "reference" / "oracle_summary.json", summary)
    print(json.dumps({"oracle": str(data_dir / "reference"), **summary}, ensure_ascii=False))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True)
    args = parser.parse_args()
    run(Path(args.data).resolve())


if __name__ == "__main__":
    main()
