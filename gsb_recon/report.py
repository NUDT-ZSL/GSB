"""把内核结果导出为 CSV / JSON 产物。"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from . import config as C


def write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, lineterminator="\n",
                                extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path


def write_json(path: Path, payload: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
                    encoding="utf-8")
    return path


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def export_core_artifacts(results_dir: str | Path, full: dict[str, Any],
                          ds: Any) -> dict[str, Path]:
    results_dir = Path(results_dir)
    results_dir.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}

    paths["load_errors"] = write_csv(
        results_dir / "load_errors.csv",
        ["source_file", "terminal_id", "level", "field", "code", "message"],
        [e.to_dict() for e in ds.load_errors])

    paths["normalized_events"] = write_csv(
        results_dir / "normalized_events.csv",
        ["event_id", "terminal_id", "level", "task_id", "event_ts", "event_min",
         "arrival_ts", "arrival_min", "window_seq"], full["norm_events"])

    est_rows = []
    for tid, r in sorted(full["recon"].items()):
        t = full["totals"][tid]
        est_rows.append({
            "task_id": tid, "terminal_id": r["terminal_id"], "level": r["level"],
            "observed_total": r["observed_total"], "estimate": r["estimate"], "se": r["se"],
            "ci_low": r["ci_low"], "ci_high": r["ci_high"],
            "ci_rel_halfwidth": r["ci_rel_halfwidth"], "ci_z": r["ci_z"],
            "exact_full_sampling": int(r["exact_full_sampling"]),
            "sample_size_weighted_rate": r["sample_size_weighted_rate"],
            "rate_floor_config": r["rate_floor_config"],
            "rate_floor_effective": r["rate_floor_effective"],
            "window_seqs": ";".join(map(str, r["window_seqs"])),
            "active_window_seqs": ";".join(map(str, r["active_window_seqs"])),
            "total_estimate": t["total_estimate"],
            "total_ci_low": t["total_ci_low"], "total_ci_high": t["total_ci_high"],
            "gap_correction_point": t["gap_correction_point"],
        })
    paths["estimates"] = write_csv(
        results_dir / "estimates.csv",
        ["task_id", "terminal_id", "level", "observed_total", "estimate", "se", "ci_low",
         "ci_high", "ci_rel_halfwidth", "ci_z", "exact_full_sampling",
         "sample_size_weighted_rate", "rate_floor_config", "rate_floor_effective",
         "window_seqs", "active_window_seqs", "total_estimate", "total_ci_low",
         "total_ci_high", "gap_correction_point"], est_rows)

    win_rows = []
    for tid, r in sorted(full["recon"].items()):
        for w in r["window_synthesis"]:
            win_rows.append({"task_id": tid, "window_seq": w["window_seq"],
                             "start_ts": w["start_ts"], "end_ts": w["end_ts"],
                             "rate_config": w["rate_config"], "report_duty": w["report_duty"],
                             "rate_effective": round(w["rate_effective"], 6),
                             "observed": w["observed"], "expansion": round(w["expansion"], 3),
                             "variance": round(w["variance"], 3),
                             "sample_weight": round(w["sample_weight"], 5)})
    paths["window_synthesis"] = write_csv(
        results_dir / "window_synthesis.csv",
        ["task_id", "window_seq", "start_ts", "end_ts", "rate_config", "report_duty",
         "rate_effective", "observed", "expansion", "variance", "sample_weight"], win_rows)

    paths["state_switches"] = write_csv(
        results_dir / "state_switches.csv",
        ["terminal_id", "t_min", "ts", "from_state", "from_state_cn", "to_state",
         "to_state_cn"], full["link"]["switches"])

    seg_rows = []
    for runs in full["link"]["segments"].values():
        for s in runs:
            seg_rows.append({k: s.get(k) for k in [
                "terminal_id", "segment_index", "state", "state_cn", "start_min",
                "end_min", "start_ts", "end_ts", "duration_min", "sample_count",
                "arrival_count", "arrival_conclusion", "observable_state",
                "observable_state_cn", "conflict_count"]})
    paths["link_segments"] = write_csv(
        results_dir / "link_segments.csv",
        ["terminal_id", "segment_index", "state", "state_cn", "start_min", "end_min",
         "start_ts", "end_ts", "duration_min", "sample_count", "arrival_count",
         "arrival_conclusion", "observable_state", "observable_state_cn", "conflict_count"],
        seg_rows)

    conf_rows = [{**c, "arrival_event_ids": ";".join(c["arrival_event_ids"])}
                 for c in full["link"]["conflicts"]]
    paths["conflicts"] = write_csv(
        results_dir / "conflicts.csv",
        ["terminal_id", "t_min", "sample_ts", "link_state", "link_state_cn",
         "arrival_count", "arrival_event_ids", "arrival_conclusion", "resolution",
         "resolution_note"], conf_rows)

    gap_rows = []
    for g in full["gaps"]["gap_records"]:
        gap_rows.append({k: ( _json_dumps(g[k]) if k in ("adjacent_segments",
                         "backfill_windows") else g[k])
                         for k in [
            "gap_id", "terminal_id", "level", "task_id", "gap_start_min", "gap_end_min",
            "gap_start_ts", "gap_end_ts", "gap_duration_min", "adjacent_segments",
            "adjacent_window_seqs", "adjacent_event_count", "adjacent_duration_min",
            "arrival_rate_per_min", "lambda_true_per_min", "estimated_sampled_gap",
            "r_gap_effective",
            "rate_floor_effective", "rate_floor_config", "gap_count_point",
            "gap_count_low", "gap_count_high", "ci_z", "backfill_capacity",
            "backfill_windows", "primary_backfill_window_seq", "backfilled_estimate",
            "unrecoverable_point", "unrecoverable_low", "unrecoverable_high",
            "unrecoverable_flag", "capacity_exceeded_conservative"]})
    paths["gap_diagnostics"] = write_csv(
        results_dir / "gap_diagnostics.csv",
        ["gap_id", "terminal_id", "level", "task_id", "gap_start_min", "gap_end_min",
         "gap_start_ts", "gap_end_ts", "gap_duration_min", "adjacent_segments",
         "adjacent_window_seqs", "adjacent_event_count", "adjacent_duration_min",
         "arrival_rate_per_min", "lambda_true_per_min", "estimated_sampled_gap",
         "r_gap_effective",
         "rate_floor_effective", "rate_floor_config", "gap_count_point",
         "gap_count_low", "gap_count_high", "ci_z", "backfill_capacity",
         "backfill_windows", "primary_backfill_window_seq", "backfilled_estimate",
         "unrecoverable_point", "unrecoverable_low", "unrecoverable_high",
         "unrecoverable_flag", "capacity_exceeded_conservative"], gap_rows)

    paths["unrecoverable_intervals"] = write_csv(
        results_dir / "unrecoverable_intervals.csv",
        ["gap_id", "terminal_id", "gap_start_ts", "gap_end_ts", "gap_start_min",
         "gap_end_min", "affected_levels", "affected_tasks",
         "unrecoverable_sampled_point", "reason"],
        [{**g, "affected_levels": ";".join(g["affected_levels"]),
          "affected_tasks": ";".join(g["affected_tasks"])}
         for g in full["gaps"]["unrecoverable_intervals"]])

    dec_rows = []
    for tid, d in sorted(full["decisions"].items()):
        basis = d["basis"]
        dec_rows.append({
            "task_id": tid, "home_terminal": d["terminal_id"], "level": d["level"],
            "load_units": d["load_units"], "decision": d["decision"],
            "decision_cn": d["decision_cn"], "target_terminal": d["target_terminal"],
            "target_name": d["target_name"],
            "reason_codes": ";".join(d["reason_codes"]), "reason_text": d["reason_text"],
            "home_status": basis.get("home_observable_status"),
            "home_status_cn": basis.get("home_observable_status_cn"),
            "home_lost_minutes": basis.get("home_lost_minutes"),
            "home_intermittent_minutes": basis.get("home_intermittent_minutes"),
            "home_conflict_count": basis.get("home_conflict_count"),
            "ci_rel_halfwidth": basis.get("ci_rel_halfwidth"),
            "observed_samples": basis.get("observed_samples"),
            "unrecoverable_gap_count": len(basis.get("unrecoverable_gaps", [])),
            "target_capacity": _json_dumps(d["target_capacity"]),
            "candidate_evaluations": _json_dumps(d["candidate_evaluations"]),
            "reject_summary": _json_dumps(d.get("reject_summary", {})),
        })
    paths["task_decisions"] = write_csv(
        results_dir / "task_decisions.csv",
        ["task_id", "home_terminal", "level", "load_units", "decision", "decision_cn",
         "target_terminal", "target_name", "reason_codes", "reason_text", "home_status",
         "home_status_cn", "home_lost_minutes", "home_intermittent_minutes",
         "home_conflict_count", "ci_rel_halfwidth", "observed_samples",
         "unrecoverable_gap_count", "target_capacity", "candidate_evaluations",
         "reject_summary"], dec_rows)

    paths["capacity_margins"] = write_csv(
        results_dir / "capacity_margins.csv",
        [k for k in full["capacity_ledger"][0].keys()], full["capacity_ledger"])

    paths["run_result_json"] = write_json(
        results_dir / "run_result.json",
        {"decision_counts": full["decision_counts"],
         "task_count": len(full["decisions"]),
         "terminal_count": len(ds.terminals),
         "load_error_count": len(ds.load_errors),
         "conflict_count": len(full["link"]["conflicts"]),
         "switch_count": len(full["link"]["switches"]),
         "gap_record_count": len(full["gaps"]["gap_records"]),
         "unrecoverable_interval_count": len(full["gaps"]["unrecoverable_intervals"]),
         "digest": full["digest"]})
    return paths


def export_view_csvs(ledger: Any, results_dir: str | Path) -> dict[str, Path]:
    results_dir = Path(results_dir)
    out = {}
    for view, fname in [("v_terminal_observability", "view_terminal_observability.csv"),
                        ("v_gap_diagnosis", "view_gap_diagnosis.csv"),
                        ("v_task_board", "view_task_board.csv"),
                        ("v_unrecoverable_intervals", "view_unrecoverable_intervals.csv"),
                        ("v_stale_accounts", "view_stale_accounts.csv")]:
        try:
            rows = ledger.fetch_view(view)
        except Exception as exc:  # 视图在空库等情况下不应失败
            rows = [{"view_error": str(exc)}]
        if rows:
            fieldnames = list(rows[0].keys())
        else:
            fieldnames = []
        out[view] = write_csv(results_dir / fname, fieldnames, rows)
    return out
