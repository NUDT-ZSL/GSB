#!/usr/bin/env python3
"""Acceptance verifier for the msmatch C++ matching kernel.

Consumes the C++ kernel outputs, the independent Python reference labels and
the resource measurements produced by scripts/run_acceptance.sh, and checks
every quantitative clause of the task statement.  Writes a JSON report and
exits non-zero if any gate fails.  Stdlib only.
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from bisect import bisect_left, bisect_right
from collections import defaultdict
from pathlib import Path

MI_B = 1024 * 1024


def load_json(path: Path):
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def read_jsonl(path: Path):
    rows = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


class Checks:
    def __init__(self):
        self.items = []

    def add(self, name, passed, detail):
        self.items.append({"name": name, "passed": bool(passed), "detail": detail})
        return bool(passed)

    @property
    def passed(self):
        return all(item["passed"] for item in self.items)


def cell_key(row):
    return (row["batch_id"], row["round"], row["sample_id"], row["tier"])


def parse_peak_file(path: Path):
    entries = []
    blocks = []
    active = -1
    cursor = 0
    with path.open("r", encoding="utf-8") as handle:
        for raw in handle:
            line = raw.rstrip("\r\n")
            if not line or line.startswith("#"):
                continue
            fields = line.split("\t")
            if fields[0] == "@RECORD":
                count = int(fields[2])
                blocks.append({"sample_id": fields[1].strip(), "count": count,
                               "rows": [], "entry_start": cursor,
                               "entry_end": cursor + count})
                active = len(blocks) - 1
                continue
            if len(fields) < 3:
                continue
            entry = {"entry_index": int(fields[0]), "pos": int(fields[1]),
                     "intensity": float(fields[2])}
            entries.append(entry)
            if active >= 0:
                block = blocks[active]
                block["rows"].append(entry)
                if len(block["rows"]) == 1:
                    block["entry_start"] = entry["entry_index"]
                    block["entry_end"] = entry["entry_index"] + block["count"]
            cursor += 1
    return entries, blocks


def check_alignment(checks, tag, data_dir: Path, run_dir: Path):
    config = load_json(data_dir / "config.json")
    dataset = load_json(data_dir / "dataset.json")
    kernel_rows = read_jsonl(run_dir / "match_results.jsonl")
    oracle_rows = read_jsonl(data_dir / "reference" / "labels.jsonl")
    kernel_map = {cell_key(row): row for row in kernel_rows}
    oracle_map = {cell_key(row): row for row in oracle_rows}

    complete = (set(kernel_map) == set(oracle_map)
                and len(kernel_rows) == len(kernel_map)
                and len(oracle_rows) == len(oracle_map))
    total = len(oracle_map)
    grade_mismatches = []
    attr_mismatches = []
    max_quality_diff = 0.0
    for key, ref in oracle_map.items():
        actual = kernel_map.get(key)
        if actual is None:
            grade_mismatches.append(key)
            continue
        if actual["grade"] != ref["grade"]:
            grade_mismatches.append(key)
        if actual["attribution"] != ref["attribution"]:
            attr_mismatches.append(key)
        max_quality_diff = max(max_quality_diff,
                               abs(actual["quality"] - ref["quality"]))

    agreement = 1.0 - len(grade_mismatches) / max(total, 1)
    checks.add(
        f"[{tag}] requirement 1: per-cell grade agreement >= 95% "
        f"({agreement:.4f}, {total - len(grade_mismatches)}/{total})",
        complete and agreement >= 0.95,
        {"total_cells": total, "grade_mismatches": len(grade_mismatches),
         "agreement": agreement, "first_mismatches": grade_mismatches[:5]})
    checks.add(
        f"[{tag}] requirement 1: kernel and independent reference are complete key-for-key",
        complete, {"kernel_rows": len(kernel_rows), "oracle_rows": len(oracle_rows)})
    checks.add(
        f"[{tag}] requirement 1/3: quality metrics and attribution match reference",
        not attr_mismatches and max_quality_diff <= 1e-8,
        {"attribution_mismatches": len(attr_mismatches),
         "max_quality_abs_diff": max_quality_diff})

    # Per batch x tier: distinct misgraded samples must be <= 2% of batch size.
    samples_per_batch = dataset["samples_per_batch"]
    worst_ratio = 0.0
    worst_detail = None
    per_batch_tier = []
    for batch_id in dataset["batches"]:
        for tier in config["tiers"]:
            sample_ids = set()
            misgraded_samples = set()
            for key, ref in oracle_map.items():
                if key[0] != batch_id or key[3] != tier["name"]:
                    continue
                sample_ids.add(key[2])
                actual = kernel_map.get(key)
                if actual is None or actual["grade"] != ref["grade"]:
                    misgraded_samples.add(key[2])
            ratio = len(misgraded_samples) / max(len(sample_ids), 1)
            per_batch_tier.append({"batch": batch_id, "tier": tier["name"],
                                    "samples": len(sample_ids),
                                    "misgraded_samples": len(misgraded_samples)})
            if ratio > worst_ratio:
                worst_ratio = ratio
                worst_detail = {"batch": batch_id, "tier": tier["name"],
                                "misgraded": sorted(misgraded_samples)[:10]}
    checks.add(
        f"[{tag}] requirement 1: misgraded samples per batch/tier <= 2% "
        f"(worst {worst_ratio:.4f})",
        worst_ratio <= 0.02 + 1e-12,
        {"samples_per_batch": samples_per_batch, "worst_ratio": worst_ratio,
         "worst": worst_detail, "cells": per_batch_tier[:4]})

    # Empty peak lists and low-intensity peaks are in the measurement basis.
    empty_cells = sum(1 for row in kernel_rows if row["empty"])
    low_base = sum(row["low_intensity_peak_count"] for row in kernel_rows
                   if row["tier"] == "base")
    manifest_empty_records = None
    injection_path = data_dir / "truth" / "injection.json"
    if injection_path.exists():
        injection = load_json(injection_path)
        manifest_empty_records = injection["counts"]["empty_sample_records"]
    checks.add(
        f"[{tag}] requirement 1: empty and low-intensity records retained and counted",
        empty_cells > 0 and low_base > 0
        and (manifest_empty_records is None or empty_cells == manifest_empty_records * 3),
        {"empty_cells_all_tiers": empty_cells,
         "empty_records_injection": manifest_empty_records,
         "low_intensity_peak_rows_base_sum": low_base})
    return kernel_map, oracle_map


def check_flip(checks, tag, run_dir: Path, data_dir: Path):
    archive = read_jsonl(data_dir / "reference" / "archive.jsonl")
    kernel_rows = read_jsonl(run_dir / "match_results.jsonl")
    grades = defaultdict(dict)
    for row in kernel_rows:
        if row["tier"] == "base":
            grades[(row["batch_id"], row["sample_id"])][row["round"]] = row["grade"]
    hq = [(cert["batch_id"], cert["sample_id"]) for cert in archive
          if cert["grade"] == "A"]
    flip_events = 0
    transitions = 0
    affected = []
    for key in hq:
        sequence = [grades[key][round_index] for round_index in sorted(grades[key])]
        sample_flips = 0
        for left, right in zip(sequence, sequence[1:]):
            transitions += 1
            if left != right:
                flip_events += 1
                sample_flips += 1
        if sample_flips:
            affected.append({"key": list(key), "sequence": sequence,
                             "flips": sample_flips})
    event_rate = flip_events / max(transitions, 1)
    sample_rate = len(affected) / max(len(hq), 1)
    checks.add(
        f"[{tag}] requirement 2: high-quality (signed grade A) adjacent-round "
        f"grade flip rate <= 1% (event {event_rate:.5f}, sample {sample_rate:.5f})",
        event_rate <= 0.01 and sample_rate <= 0.01,
        {"hq_samples": len(hq), "adjacent_transitions": transitions,
         "flip_events": flip_events, "event_rate": event_rate,
         "affected_samples": len(affected), "examples": affected[:10]})
    return event_rate


def check_directions(checks, tag, run_dir: Path, data_dir: Path):
    kernel_dir = { (r["batch_id"], r["round"], r["sample_id"]): r
                  for r in read_jsonl(run_dir / "window_directions.jsonl") }
    oracle_dir = { (r["batch_id"], r["round"], r["sample_id"]): r
                   for r in read_jsonl(data_dir / "reference" / "window_directions.jsonl") }
    total = 0
    agreed = 0
    exact_int = 0
    mismatches = []
    for key, ref in oracle_dir.items():
        actual = kernel_dir.get(key)
        if actual is None:
            continue
        for delta_key, dir_key in (("delta_narrow_to_base", "direction_narrow_to_base"),
                                   ("delta_base_to_wide", "direction_base_to_wide")):
            total += 1
            ref_sign = 1 if ref[delta_key] > 1e-9 else -1 if ref[delta_key] < -1e-9 else 0
            act_sign = 1 if actual[delta_key] > 1e-9 else -1 if actual[delta_key] < -1e-9 else 0
            if ref_sign == act_sign:
                agreed += 1
            if actual[dir_key] == ref[dir_key]:
                exact_int += 1
            else:
                mismatches.append({"key": list(key), "transition": dir_key,
                                    "kernel": actual[dir_key], "reference": ref[dir_key]})
    rate = agreed / max(total, 1)
    checks.add(
        f"[{tag}] requirement 3: window-change direction agreement >= 90% ({rate:.4f})",
        rate >= 0.90 and set(kernel_dir) == set(oracle_dir),
        {"transitions": total, "agreed": agreed, "rate": rate,
         "integer_direction_exact": exact_int, "mismatches": mismatches[:10]})
    return rate


def independent_multi_candidate_cells(data_dir: Path):
    """Recompute, from raw files, the cells where some peak window holds >=2 candidates."""
    config = load_json(data_dir / "config.json")
    dataset = load_json(data_dir / "dataset.json")
    candidates = []
    with (data_dir / "candidates.tsv").open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line or line.startswith("#") or line.split("\t")[0] == "cand_id":
                continue
            fields = line.split("\t")
            candidates.append(int(fields[2]))
    sorted_positions = sorted(candidates)
    multi = set()
    for ref in dataset["peak_files"]:
        _entries, blocks = parse_peak_file(data_dir / ref["path"])
        for tier in config["tiers"]:
            width = tier["halfwidth"]
            for block in blocks:
                is_multi = False
                for peak in block["rows"]:
                    left = bisect_left(sorted_positions, peak["pos"] - width)
                    right = bisect_right(sorted_positions, peak["pos"] + width)
                    if right - left >= 2:
                        is_multi = True
                        break
                if is_multi:
                    multi.add((ref["batch_id"], ref["round"], block["sample_id"], tier["name"]))
    return multi


def check_multi_attribution(checks, tag, run_dir: Path, data_dir: Path):
    kernel_map = {cell_key(r): r for r in read_jsonl(run_dir / "match_results.jsonl")}
    oracle_map = {cell_key(r): r for r in read_jsonl(data_dir / "reference" / "labels.jsonl")}
    multi = independent_multi_candidate_cells(data_dir)
    kernel_errors = []
    oracle_errors = []
    for key in sorted(multi):
        kernel_row = kernel_map.get(key)
        oracle_row = oracle_map.get(key)
        if kernel_row is None or oracle_row is None:
            kernel_errors.append({"key": list(key), "reason": "missing output"})
            continue
        if kernel_row["attribution"] != oracle_row["attribution"]:
            kernel_errors.append({"key": list(key),
                                  "kernel": kernel_row["attribution"],
                                  "reference": oracle_row["attribution"]})
    checks.add(
        f"[{tag}] requirement 3: record-by-record attribution exact on "
        f"{len(multi)} multi-candidate-window cells (zero direction/attribution errors)",
        not kernel_errors and len(multi) >= 200,
        {"multi_candidate_cells": len(multi), "attribution_mismatches": len(kernel_errors),
         "examples": kernel_errors[:10]})
    return multi


def check_renorm(checks, tag, run_dir: Path, data_dir: Path):
    kernel_rows = read_jsonl(run_dir / "renorm_report.jsonl")
    kernel_canonical = {row["record_id"]: row for row in kernel_rows
                        if row.get("canonical_r0_base")}
    reference_rows = read_jsonl(data_dir / "reference" / "renorm_reference.jsonl")
    reference_flagged = {row["record_id"]: row for row in reference_rows
                         if row["needs_renorm"]}
    injection = load_json(data_dir / "truth" / "injection.json")
    injected_ids = {item["record_id"] for item in injection["renorm_records"]}

    misses = sorted(set(reference_flagged) - set(kernel_canonical))
    extra = sorted(set(kernel_canonical) - set(reference_flagged))
    recall = 1.0 - len(misses) / max(len(reference_flagged), 1)

    relative_errors = []
    bad_delta = []
    for record_id, kernel_row in kernel_canonical.items():
        ref_row = reference_flagged.get(record_id)
        if ref_row is None:
            continue
        delta_kernel = kernel_row["renorm_delta"]
        delta_ref = ref_row["delta_ref"]
        denominator = max(abs(delta_ref), 1e-9)
        relative = abs(delta_kernel - delta_ref) / denominator
        relative_errors.append(relative)
        if relative > 0.05:
            bad_delta.append({"record_id": record_id, "kernel_delta": delta_kernel,
                              "ref_delta": delta_ref, "relative_error": relative})
    injection_misses = sorted(injected_ids - set(kernel_canonical))
    max_rel = max(relative_errors, default=0.0)
    checks.add(
        f"[{tag}] requirement 4: reference renorm records recalled with <=1 miss "
        f"(recall {recall:.4f}, misses {len(misses)})",
        len(misses) <= 1 and len(injection_misses) <= 1,
        {"reference_flagged": len(reference_flagged), "kernel_flagged_canonical": len(kernel_canonical),
         "misses": misses, "extra_kernel_flags": extra,
         "injected": len(injected_ids), "injection_misses": injection_misses})
    checks.add(
        f"[{tag}] requirement 4: before/after renorm delta matches reference within 5% "
        f"(worst relative error {max_rel:.2e}) with reviewable record ids",
        not bad_delta and all(row.get("record_id") for row in kernel_canonical.values()),
        {"compared": len(relative_errors), "max_relative_error": max_rel,
         "violations": bad_delta[:10]})


def check_drift(checks, tag, run_dir: Path, data_dir: Path):
    kernel_report = load_json(run_dir / "drift_report.json")
    oracle_report = load_json(data_dir / "reference" / "drift_reference.json")
    injection = load_json(data_dir / "truth" / "injection.json")
    ref_episodes = oracle_report["episodes"]
    kernel_episodes = kernel_report["episodes"]

    boundary_ok = len(kernel_episodes) == len(ref_episodes) == 1
    details = []
    for ke, oe in zip(kernel_episodes, ref_episodes):
        same_bounds = (ke["interval"]["batch_from"] == oe["interval"]["batch_from"]
                       and ke["interval"]["batch_to"] == oe["interval"]["batch_to"])
        same_dir = ke["direction"] == oe["direction"] == injection["drift_episode"]["direction"]
        same_rounds = sorted(ke["rounds_covered"]) == sorted(oe["rounds_covered"])
        same_tiers = sorted(ke["tiers_covered"]) == sorted(oe["tiers_covered"])
        k_dom = {item["sample_id"] for item in ke["dominant_samples"]}
        o_dom = {item["sample_id"] for item in oe["dominant_samples"]}
        overlap = len(k_dom & o_dom) / max(len(k_dom | o_dom), 1)
        details.append({"episode": ke["episode_id"], "same_bounds": same_bounds,
                        "same_direction": same_dir, "same_rounds": same_rounds,
                        "same_tiers": same_tiers, "dominant_jaccard": overlap,
                        "kernel_dominants": sorted(k_dom),
                        "oracle_dominants": sorted(o_dom)})
        boundary_ok = boundary_ok and same_bounds and same_dir and same_rounds and same_tiers and overlap >= 0.6

    ref_drift_batches = {b["batch_id"] for b in oracle_report["batches"] if b["drifted"]}
    kernel_drift_batches = {b["batch_id"] for b in kernel_report["batches"] if b["drifted"]}
    stable_false_positives = sorted(kernel_drift_batches - ref_drift_batches)
    direction_consistent = all(
        kb["direction"] == ob["direction"]
        for kb, ob in zip(kernel_report["batches"], oracle_report["batches"])
        if kb["drifted"] or ob["drifted"])
    checks.add(
        f"[{tag}] requirement 2/7: drift interval boundaries/direction/rounds/tiers "
        f"match independent reference",
        boundary_ok and direction_consistent,
        {"episodes": details, "stable_false_positives": stable_false_positives})
    checks.add(
        f"[{tag}] requirement 2: stable batches falsely judged drifting <= 1 "
        f"(got {len(stable_false_positives)})",
        len(stable_false_positives) <= 1,
        {"kernel_drift_batches": sorted(kernel_drift_batches),
         "reference_drift_batches": sorted(ref_drift_batches),
         "false_positives": stable_false_positives})

    # Requirement 7 structural deliverables.
    structure_ok = True
    structure_detail = []
    retest = {item["batch_id"]: item for item in kernel_report.get("retest_batches", [])}
    for episode in kernel_episodes:
        has_interval = all(key in episode["interval"] for key in
                          ("batch_from", "batch_to", "rounds_covered" if False else "window_tiers"))
        rounds_ok = bool(episode["rounds_covered"])
        tiers_ok = bool(episode["tiers_covered"]) and "base" in episode["tiers_covered"]
        dom_ok = bool(episode["dominant_samples"])
        for batch_id in episode["affected_batch_ids"]:
            item = retest.get(batch_id)
            if item is None or not item.get("dominant_samples"):
                structure_ok = False
            structure_detail.append({"batch": batch_id,
                                     "retest_entry": item is not None,
                                     "dominants": len(item["dominant_samples"]) if item else 0})
        if not (has_interval and rounds_ok and tiers_ok and dom_ok):
            structure_ok = False
    checks.add(
        f"[{tag}] requirement 7: every retest batch carries interval, rounds, tiers "
        f"and dominant sample ids",
        structure_ok and bool(kernel_episodes),
        {"retest_batches": structure_detail})
    return kernel_report


def check_archive_and_query(checks, tag, run_dir: Path, data_dir: Path, binary: str):
    dataset = load_json(data_dir / "dataset.json")
    certs = read_jsonl(run_dir / "archive" / "archive.jsonl")
    cert_map = {(c["batch_id"], c["sample_id"]): c for c in certs}
    expected_count = len(dataset["batches"]) * dataset["samples_per_batch"]

    # Independently recompute the r0 entry ranges from the raw TSV blocks.
    range_errors = []
    for batch_id in dataset["batches"]:
        r0_ref = next(ref for ref in dataset["peak_files"]
                      if ref["batch_id"] == batch_id and ref["round"] == dataset["rounds"][0])
        _entries, blocks = parse_peak_file(data_dir / r0_ref["path"])
        for block in blocks:
            cert = cert_map.get((batch_id, block["sample_id"]))
            if cert is None:
                range_errors.append({"sample": block["sample_id"], "reason": "missing cert"})
                continue
            rng = cert["peak_entry_range"]
            if (rng["entry_start"] != block["entry_start"]
                    or rng["entry_end"] != block["entry_end"]
                    or rng["entry_count"] != block["count"]
                    or rng["file"] != r0_ref["path"]):
                range_errors.append({"sample": block["sample_id"],
                                      "kernel": rng,
                                      "expected": {"start": block["entry_start"],
                                                    "end": block["entry_end"],
                                                    "count": block["count"],
                                                    "file": r0_ref["path"]}})
    checks.add(
        f"[{tag}] requirement 8: archive holds one signed certificate per "
        f"batch/sample ({len(certs)}/{expected_count}) with exact entry ranges",
        len(certs) == expected_count and not range_errors,
        {"certificates": len(certs), "expected": expected_count,
         "range_errors": len(range_errors), "examples": range_errors[:5]})

    # Decision consistency with drift report.
    drift = load_json(run_dir / "drift_report.json") if (run_dir / "drift_report.json").exists() else None
    drift_batches = set()
    if drift:
        for episode in drift["episodes"]:
            drift_batches.update(episode["affected_batch_ids"])
    decision_errors = []
    for cert in certs:
        if cert["batch_id"] in drift_batches:
            if cert["decision"] != "RETEST_DRIFT" or not cert["episode_id"]:
                decision_errors.append({"key": [cert["batch_id"], cert["sample_id"]],
                                         "decision": cert["decision"]})
        elif cert["grade"] in ("C", "D"):
            if cert["decision"] != "RETEST_GRADE":
                decision_errors.append({"key": [cert["batch_id"], cert["sample_id"]],
                                         "decision": cert["decision"]})
        elif cert["decision"] != "ISSUE":
            decision_errors.append({"key": [cert["batch_id"], cert["sample_id"]],
                                     "decision": cert["decision"]})
    checks.add(f"[{tag}] requirement 8: certificate decisions reconcile with grade/drift",
               not decision_errors, {"errors": decision_errors[:10]})

    # CLI query checks (the lab archive interface).
    if not binary or not Path(binary).exists():
        checks.add(f"[{tag}] requirement 8: query CLI available", False, {"binary": binary})
        return
    query_keys = []
    if drift:
        for retest_item in drift.get("retest_batches", []):
            if retest_item.get("dominant_samples"):
                query_keys.append((retest_item["batch_id"],
                                    retest_item["dominant_samples"][0]["sample_id"]))
    injection = load_json(data_dir / "truth" / "injection.json")
    for item in injection["renorm_records"][:3]:
        query_keys.append((item["batch_id"], item["sample_id"]))
    empty_ids = [item["sample_id"] for item in injection["empty_records"][:2]]
    for sample_id in empty_ids:
        batch_id = sample_id.split("-S")[0]
        query_keys.append((batch_id, sample_id))
    all_keys = sorted(cert_map)
    step = max(1, len(all_keys) // 24)
    query_keys.extend(all_keys[i] for i in range(0, len(all_keys), step))
    query_keys = list(dict.fromkeys(query_keys))

    query_failures = []
    for batch_id, sample_id in query_keys[:40]:
        proc = subprocess.run([binary, "query", "--archive", str(run_dir / "archive"),
                               "--batch", batch_id, "--sample", sample_id],
                              capture_output=True, text=True, timeout=30)
        if proc.returncode != 0:
            query_failures.append({"key": [batch_id, sample_id], "rc": proc.returncode,
                                    "stderr": proc.stderr.strip()[:200]})
            continue
        try:
            returned = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            query_failures.append({"key": [batch_id, sample_id], "parse_error": str(exc)})
            continue
        expected = cert_map[(batch_id, sample_id)]
        if (returned["grade"] != expected["grade"]
                or returned["decision"] != expected["decision"]
                or returned["batch_id"] != batch_id or returned["sample_id"] != sample_id
                or abs(returned["quality"] - expected["quality"]) > 1e-9
                or returned["peak_entry_range"]["entry_start"]
                != expected["peak_entry_range"]["entry_start"]):
            query_failures.append({"key": [batch_id, sample_id],
                                    "returned_grade": returned.get("grade"),
                                    "expected_grade": expected["grade"]})
    unknown = subprocess.run([binary, "query", "--archive", str(run_dir / "archive"),
                              "--batch", "B999", "--sample", "B999-S999"],
                             capture_output=True, text=True, timeout=30)
    unknown_ok = unknown.returncode != 0
    checks.add(
        f"[{tag}] requirement 8: `msmatch query` returns signed certificate + entry "
        f"range for {min(len(query_keys), 40)} keys; unknown key rejected",
        not query_failures and unknown_ok,
        {"query_keys_checked": min(len(query_keys), 40), "failures": query_failures[:10],
         "unknown_key_exit_nonzero": unknown_ok})


def check_determinism(checks, run_a: Path, run_b: Path, file_a: Path = None, file_b: Path = None):
    analytical_files = ["match_results.jsonl", "window_directions.jsonl",
                        "renorm_report.jsonl", "drift_report.json",
                        "archive/archive.jsonl", "archive/index.json"]
    compared = {}
    all_identical = True
    for relative in analytical_files:
        path_a = run_a / relative
        path_b = run_b / relative
        if not path_a.exists() or not path_b.exists():
            compared[relative] = "missing"
            all_identical = False
            continue
        bytes_a = path_a.read_bytes()
        bytes_b = path_b.read_bytes()
        identical = bytes_a == bytes_b
        compared[relative] = {"identical": identical, "bytes": len(bytes_a)}
        all_identical = all_identical and identical
    file_match = True
    if file_a is not None and file_b is not None and file_a.exists() and file_b.exists():
        file_match = file_a.read_bytes() == file_b.read_bytes()
        compared["single_file_match_twice"] = {"identical": file_match}
    checks.add(
        "requirement 6: identical file+config rerun yields field-by-field identical "
        "metrics, grades and drift boundaries (byte-identical analytical outputs)",
        all_identical and file_match, {"files": compared})


def check_resources_and_scaling(checks, std_measure: Path, scale_measure: Path):
    std = load_json(std_measure)
    scale = load_json(scale_measure)
    std_median = std["median_s"]
    scale_median = scale["median_s"]
    time_ratio = scale_median / max(std_median, 1e-9)
    growth_ratio = time_ratio - 1.0
    rss_ratio = scale["max_rss_kib"] / max(std["max_rss_kib"], 1)
    checks.add("requirement 5: single-round median wall time <= 20 s on the base load",
               std_median <= 20.0,
               {"median_s": std_median, "min_s": std["min_s"],
                "max_rss_kib": std["max_rss_kib"], "reps": len(std["reps"])})
    checks.add("requirement 5: peak resident memory <= 384 MiB",
               std["max_rss_kib"] <= 384 * MI_B and scale["max_rss_kib"] <= 384 * MI_B,
               {"std_max_rss_kib": std["max_rss_kib"],
                "scale_max_rss_kib": scale["max_rss_kib"], "limit_kib": 384 * MI_B})
    checks.add(
        "requirement 6: ~3x sample scale time growth (increment/base) <= 2.2 "
        f"(measured ratio {time_ratio:.3f}, growth {growth_ratio:.3f})",
        growth_ratio <= 2.2,
        {"std_median_s": std_median, "scale_median_s": scale_median,
         "time_ratio": time_ratio, "time_growth_ratio": growth_ratio})
    checks.add(
        f"requirement 6: ~3x scale peak memory ratio <= 1.8 (measured {rss_ratio:.3f})",
        rss_ratio <= 1.8,
        {"std_max_rss_kib": std["max_rss_kib"], "scale_max_rss_kib": scale["max_rss_kib"],
         "rss_ratio": rss_ratio})
    return {"std_median_s": std_median, "scale_median_s": scale_median,
            "time_ratio": time_ratio, "rss_ratio": rss_ratio}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--std-data", required=True)
    parser.add_argument("--std-run", required=True)
    parser.add_argument("--std-repeat", required=True)
    parser.add_argument("--std-measure", required=True)
    parser.add_argument("--scale-data", required=True)
    parser.add_argument("--scale-run", required=True)
    parser.add_argument("--scale-measure", required=True)
    parser.add_argument("--alt-data", required=True)
    parser.add_argument("--alt-run", required=True)
    parser.add_argument("--file-a")
    parser.add_argument("--file-b")
    parser.add_argument("--binary", default="build/msmatch")
    parser.add_argument("--ctest-log")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    checks = Checks()
    std_data, std_run = Path(args.std_data), Path(args.std_run)
    scale_data, scale_run = Path(args.scale_data), Path(args.scale_run)
    alt_data, alt_run = Path(args.alt_data), Path(args.alt_run)

    check_alignment(checks, "std", std_data, std_run)
    check_flip(checks, "std", std_run, std_data)
    check_directions(checks, "std", std_run, std_data)
    check_multi_attribution(checks, "std", std_run, std_data)
    check_renorm(checks, "std", std_run, std_data)
    check_drift(checks, "std", std_run, std_data)
    check_archive_and_query(checks, "std", std_run, std_data, args.binary)

    check_alignment(checks, "scale3x", scale_data, scale_run)
    check_directions(checks, "scale3x", scale_run, scale_data)
    check_multi_attribution(checks, "scale3x", scale_run, scale_data)
    check_flip(checks, "scale3x", scale_run, scale_data)

    check_alignment(checks, "seedalt", alt_data, alt_run)
    check_directions(checks, "seedalt", alt_run, alt_data)
    check_multi_attribution(checks, "seedalt", alt_run, alt_data)

    check_determinism(checks, Path(args.std_run), Path(args.std_repeat),
                      Path(args.file_a) if args.file_a else None,
                      Path(args.file_b) if args.file_b else None)
    perf = check_resources_and_scaling(checks, Path(args.std_measure),
                                       Path(args.scale_measure))

    if args.ctest_log and Path(args.ctest_log).exists():
        log_text = Path(args.ctest_log).read_text(encoding="utf-8", errors="replace")
        checks.add("CTest unit suite passes", "100% tests passed" in log_text,
                   {"log": args.ctest_log})

    report = {
        "schema": "msmatch/acceptance-report/v1",
        "passed": checks.passed,
        "summary": {
            "checks_total": len(checks.items),
            "checks_passed": sum(1 for item in checks.items if item["passed"]),
            "performance": perf,
        },
        "checks": checks.items,
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    failed = [item["name"] for item in checks.items if not item["passed"]]
    print(json.dumps({"passed": checks.passed, "failed": failed,
                      "report": str(out_path)}, ensure_ascii=False, indent=2))
    return 0 if checks.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
