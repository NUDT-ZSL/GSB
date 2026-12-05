from __future__ import annotations

import math
from typing import Any, Iterable

from .simulator import WAIT_CLASSES


def us(value: float | int) -> str:
    return f"{float(value):.3f}"


def pct(value: float) -> str:
    return f"{float(value) * 100:.3f}%"


def table(headers: list[str], rows: list[list[Any]], align: list[str] | None = None) -> str:
    values = [[str(value) for value in row] for row in rows]
    widths = [len(header) for header in headers]
    for row in values:
        for index, value in enumerate(row):
            widths[index] = max(widths[index], len(value))
    align = align or ["left"] * len(headers)

    def format_row(row: list[str]) -> str:
        cells = []
        for index, value in enumerate(row):
            if align[index] == "right":
                cells.append(value.rjust(widths[index]))
            else:
                cells.append(value.ljust(widths[index]))
        return "  ".join(cells).rstrip()

    header_line = format_row(headers)
    separator = "  ".join("-" * width for width in widths)
    return "\n".join([header_line, separator, *(format_row(row) for row in values)])


def render_validation(result: Any) -> str:
    lines = []
    if result.ok:
        lines.append(
            f"VALID scheme={result.prepared.scheme_id} "
            f"buckets={len(result.prepared.buckets)} "
            f"steps={len(result.prepared.steps)} "
            f"parameters={result.prepared.total_parameters}"
        )
    else:
        first = result.issues[0]
        lines.append(
            f"INVALID code={first.code} business_code={first.business_code}"
        )
        for issue in result.issues:
            affected = ""
            if issue.affected_buckets:
                affected += f" buckets={issue.affected_buckets}"
            if issue.affected_steps:
                affected += f" steps={issue.affected_steps}"
            lines.append(
                f"- [{issue.business_code}] {issue.code}: {issue.message}{affected}"
            )

    lines.append("BUCKET PARTITION")
    if result.partition:
        rows = []
        for bucket in result.partition:
            rows.append(
                [
                    bucket["bucket_id"],
                    bucket["grad_elements"],
                    bucket["declared_capacity_elements"]
                    if bucket["declared_capacity_elements"] is not None
                    else "-",
                    ",".join(bucket["layers"]),
                ]
            )
        lines.append(
            table(
                ["bucket", "elements", "declared", "layers"],
                rows,
                ["right", "right", "right", "left"],
            )
        )
    else:
        lines.append("(no parseable buckets)")

    lines.append("BUCKET READY TIMES (us)")
    if result.readiness:
        for step_number, buckets in sorted(
            result.readiness.items(), key=lambda item: int(item[0])
        ):
            ready = ", ".join(
                f"B{bucket_id}@{us(value)}"
                for bucket_id, value in sorted(
                    buckets.items(), key=lambda item: int(item[0])
                )
            )
            lines.append(f"step {step_number}: {ready}")
    else:
        lines.append("(no complete readiness data)")
    return "\n".join(lines)


def _step_line(step: dict[str, Any]) -> str:
    return (
        f"step {int(step['step']):02d}: compute={us(step['compute_us'])} us "
        f"comm=[{us(step['comm_start_us'])}, {us(step['comm_end_us'])}] "
        f"overlap={us(step['overlap_us'])} us ({pct(step['overlap_ratio'])}) "
        f"wait={us(step['communication_wait_us'])} us "
        f"step={us(step['step_us'])} us "
        f"batches={len(step['communication_batches'])}"
    )


def render_simulation(simulation: dict[str, Any], *, wait_details: bool = True) -> str:
    summary = simulation["summary"]
    lines = [
        (
            f"SIMULATION scheme={simulation['scheme_id']} "
            f"scenario={simulation['scenario']} "
            f"buckets={simulation['bucket_count']} steps={summary['step_count']}"
        ),
        (
            f"overlap_ratio={pct(summary['overlap_ratio'])} "
            f"avg_step={us(summary['avg_step_us'])} us "
            f"step_total={us(summary['step_total_us'])} us "
            f"comm_busy={us(summary['communication_busy_us'])} us"
        ),
        (
            f"gpu_tail_wait={us(summary['gpu_tail_wait_us'])} us "
            f"comm_idle_wait={us(summary['comm_idle_wait_us'])} us "
            f"communication_wait={us(summary['communication_wait_us'])} us "
            f"batches={summary['communication_batches']} "
            f"launches={summary['communication_launches']}"
        ),
        (
            "wait_classes: "
            + ", ".join(
                f"{name}={us(value)}us"
                for name, value in summary["wait_by_class_us"].items()
            )
        ),
        "",
    ]
    for step in simulation["steps"]:
        lines.append(_step_line(step))
        for job in step["jobs"]:
            lines.append(
                (
                    f"  B{int(job['bucket_id']):02d} elems={job['grad_elements']} "
                    f"ready@{us(job['ready_at_us'])} "
                    f"comm=[{us(job['comm_start_us'])}, {us(job['comm_end_us'])}] "
                    f"dur={us(job['duration_us'])} "
                    f"startup_share={pct(job['startup_share'])} "
                    f"overlap={us(job['overlap_us'])} "
                    f"wait_class={job['dominant_wait_class']}"
                )
            )
        if wait_details:
            for record in step["wait_records"]:
                lines.append(
                    (
                        f"  WAIT step={record['step']} B{record['bucket_id']} "
                        f"{record['phase']} [{us(record['start_us'])}, "
                        f"{us(record['end_us'])}] {us(record['duration_us'])} us "
                        f"class={record['class']}"
                    )
                )
    return "\n".join(lines)


def render_comparison(comparison: dict[str, Any]) -> str:
    lines = [
        f"SCHEME COMPARISON scenario={comparison['scenario']} "
        f"criterion=overlap_ratio_then_avg_step",
        "",
    ]
    rows = []
    for row in comparison["comparison"]:
        rows.append(
            [
                row["scheme_id"],
                row["bucket_count"],
                row["min_bucket_elements"],
                row["max_bucket_elements"],
                pct(row["overlap_ratio"]),
                us(row["avg_step_us"]),
                us(row["communication_wait_us"]),
                row["communication_batches"],
                row["communication_launches"],
                row["dominant_wait_class"],
            ]
        )
    lines.append(
        table(
            [
                "scheme",
                "buckets",
                "min_elems",
                "max_elems",
                "overlap",
                "avg_step_us",
                "wait_us",
                "batches",
                "launches",
                "dominant",
            ],
            rows,
            [
                "left",
                "right",
                "right",
                "right",
                "right",
                "right",
                "right",
                "right",
                "right",
                "left",
            ],
        )
    )
    recommendation = comparison["recommendation"]
    lines.extend(
        [
            "",
            f"RECOMMENDED {recommendation['scheme_id']}",
            f"- {recommendation['reason']}",
        ]
    )
    for note in recommendation["tradeoffs"]:
        lines.append(f"- {note}")
    return "\n".join(lines)


def render_injection(result: dict[str, Any]) -> str:
    lines = [
        f"INJECTION scheme={result['scheme_id']} "
        f"steps={result['affected_steps']} "
        f"added_wait={us(result['added_communication_wait_us'])} us",
        "",
        "AFFECTED STEPS",
    ]
    rows = []
    for step in result["step_records"]:
        rows.append(
            [
                step["step"],
                us(step["before_step_us"]),
                us(step["after_step_us"]),
                us(step["added_step_us"]),
                us(step["added_gpu_tail_wait_us"]),
                us(step["added_comm_idle_wait_us"]),
                us(step["added_communication_wait_us"]),
                step["before_hardware"]["bandwidth_gbps"],
                step["after_hardware"]["bandwidth_gbps"],
                step["before_hardware"]["allreduce_startup_us"],
                step["after_hardware"]["allreduce_startup_us"],
            ]
        )
    lines.append(
        table(
            [
                "step",
                "base_step",
                "inj_step",
                "d_step",
                "d_gpu_wait",
                "d_idle_wait",
                "d_comm_wait",
                "base_bw",
                "inj_bw",
                "base_start",
                "inj_start",
            ],
            rows,
            ["right"] * 11,
        )
    )
    lines.extend(["", "CHANGED ATTRIBUTIONS"])
    changed = result["changed_attributions"]
    if changed:
        for record in changed:
            lines.append(
                (
                    f"- step={record['step']} B{record['bucket_id']} "
                    f"{record['before_dominant_class']} -> "
                    f"{record['after_dominant_class']} "
                    f"changed={record['dominant_class_changed']} "
                    f"delta={record['wait_by_class_delta_us']}"
                )
            )
    else:
        lines.append("- no bucket changed its dominant wait class")

    lines.extend(["", "BOTTLENECKS"])
    for item in result["bottlenecks"]:
        lines.append(
            f"- {item['class']}: +{us(item['added_wait_us'])} us; "
            f"{item['explanation']}"
        )
    lines.extend(
        [
            "",
            f"PRIMARY {result['primary_bottleneck']}",
            f"VERDICT {result['verdict']}",
        ]
    )
    return "\n".join(lines)


def _bar(start: float, end: float, total: float, width: int, marker: str) -> str:
    cells = [" "] * width
    if total <= 0:
        return "".join(cells)
    left = min(width - 1, max(0, int(math.floor(start / total * width))))
    right = min(width, max(left + 1, int(math.ceil(end / total * width))))
    for index in range(left, right):
        cells[index] = marker
    return "".join(cells)


def _union_bars(
    intervals: Iterable[tuple[float, float]], total: float, width: int, marker: str
) -> str:
    cells = [" "] * width
    for start, end in intervals:
        if total <= 0:
            continue
        left = min(width - 1, max(0, int(math.floor(start / total * width))))
        right = min(width, max(left + 1, int(math.ceil(end / total * width))))
        for index in range(left, right):
            cells[index] = marker
    return "".join(cells)


def render_diagnosis(
    simulation: dict[str, Any],
    step_number: int,
    *,
    bucket_id: int | None = None,
) -> str:
    target = next(
        (step for step in simulation["steps"] if int(step["step"]) == step_number),
        None,
    )
    if target is None:
        return f"step {step_number} not found"
    width = 72
    total = float(target["step_us"])
    lines = [
        (
            f"STEP {step_number} scheme={simulation['scheme_id']} "
            f"scenario={simulation['scenario']}"
        ),
        (
            f"compute={us(target['compute_us'])} us "
            f"comm=[{us(target['comm_start_us'])}, {us(target['comm_end_us'])}] "
            f"step={us(target['step_us'])} us "
            f"overlap={pct(target['overlap_ratio'])}"
        ),
        f"scale 0 .. {us(total)} us, 1 char = {total / width:.3f} us",
        f"       |{''.join(str((i // 10) % 10) if i % 10 == 0 else ' ' for i in range(width))}|",
        f"       |{''.join(str(i % 10) for i in range(width))}|",
    ]
    compute_intervals = [
        (float(layer["start_us"]), float(layer["end_us"]))
        for layer in target["compute_intervals"]
    ]
    comm_intervals = [
        (float(job["comm_start_us"]), float(job["comm_end_us"]))
        for job in target["jobs"]
    ]
    lines.append(
        f"compute|{_union_bars(compute_intervals, total, width, 'C')}| "
        "C=backward"
    )
    lines.append(
        f"comm   |{_union_bars(comm_intervals, total, width, 'R')}| R=all-reduce"
    )
    all_waits = [
        (float(record["start_us"]), float(record["end_us"]))
        for record in target["wait_records"]
    ]
    lines.append(
        f"wait   |{_union_bars(all_waits, total, width, 'W')}| W=attributed wait"
    )
    lines.append("")

    for job in target["jobs"]:
        current_bucket = int(job["bucket_id"])
        if bucket_id is not None and current_bucket != bucket_id:
            continue
        intervals_by_id = {
            layer["layer_id"]: (float(layer["start_us"]), float(layer["end_us"]))
            for layer in target["compute_intervals"]
        }
        member_intervals = [
            intervals_by_id[layer_id] for layer_id in job["layers"]
        ]
        compute_start = min(item[0] for item in member_intervals)
        compute_end = max(item[1] for item in member_intervals)
        comm_bar = _bar(
            float(job["comm_start_us"]),
            float(job["comm_end_us"]),
            total,
            width,
            "R",
        )
        comp_bar = _bar(compute_start, compute_end, total, width, "C")
        bucket_waits = [
            record
            for record in target["wait_records"]
            if int(record["bucket_id"]) == current_bucket
        ]
        wait_bar = _union_bars(
            [(float(r["start_us"]), float(r["end_us"])) for r in bucket_waits],
            total,
            width,
            "W",
        )
        lines.append(
            f"B{current_bucket:02d} members={','.join(job['layers'])} "
            f"elems={job['grad_elements']}"
        )
        lines.append(
            f"  compute|{comp_bar}| [{us(compute_start)}, {us(compute_end)}]"
        )
        lines.append(
            f"  comm   |{comm_bar}| [{us(job['comm_start_us'])}, "
            f"{us(job['comm_end_us'])}] ready@{us(job['ready_at_us'])}"
        )
        lines.append(
            f"  wait   |{wait_bar}| {us(sum(float(r['duration_us']) for r in bucket_waits))} us"
        )
        for record in bucket_waits:
            lines.append(
                f"    -> {record['class']}: [{us(record['start_us'])}, "
                f"{us(record['end_us'])}] {record['reason']}"
            )
        if not bucket_waits:
            lines.append("    -> no wait interval attributed to this bucket")
    if bucket_id is not None:
        bucket_waits_all = [
            record for record in target["wait_records"]
            if int(record["bucket_id"]) == bucket_id
        ]
        lines.extend(["", f"ANSWER step={step_number} bucket={bucket_id}"])
        if not bucket_waits_all:
            lines.append(
                "no attributable idle wait for this step/bucket in this scheme"
            )
        for record in bucket_waits_all:
            lines.append(
                f"- {record['phase']} -> {record['class']} "
                f"({us(record['duration_us'])} us)"
            )
    return "\n".join(lines)


def render_history(history: dict[str, Any]) -> str:
    lines = [
        f"HISTORY db={history['database']} scheme={history['scheme_id'] or '*'} "
        f"runs={history['run_count']}"
    ]
    if not history["runs"]:
        lines.append("(no evaluations stored)")
        return "\n".join(lines)
    rows = []
    for run in history["runs"]:
        metrics = run["metrics"]
        diff = run["metric_diff"]
        rows.append(
            [
                run["run_id"],
                run["scheme_id"],
                run["input_version"],
                run["input_digest_short"],
                run["scenario"],
                pct(metrics["overlap_ratio"]),
                (
                    f"{diff['overlap_ratio']['delta']:+.4f}"
                    if diff["overlap_ratio"]["delta"] is not None
                    else "-"
                ),
                us(metrics["avg_step_us"]),
                (
                    f"{diff['avg_step_us']['delta']:+.3f}"
                    if diff["avg_step_us"]["delta"] is not None
                    else "-"
                ),
                us(metrics["communication_wait_us"]),
                (
                    f"{diff['communication_wait_us']['delta']:+.3f}"
                    if diff["communication_wait_us"]["delta"] is not None
                    else "-"
                ),
                metrics["communication_batches"],
                "yes" if run["input_changed_from_previous"] else "no",
            ]
        )
    lines.append(
        table(
            [
                "run",
                "scheme",
                "ver",
                "digest",
                "scenario",
                "overlap",
                "d_overlap",
                "avg_step_us",
                "d_step",
                "wait_us",
                "d_wait",
                "batches",
                "input_changed",
            ],
            rows,
            [
                "right",
                "left",
                "right",
                "left",
                "left",
                "right",
                "right",
                "right",
                "right",
                "right",
                "right",
                "right",
                "left",
            ],
        )
    )
    latest_by_scheme: dict[str, dict[str, Any]] = {}
    for run in history["runs"]:
        latest_by_scheme[run["scheme_id"]] = run
    for scheme_id, run in latest_by_scheme.items():
        lines.extend(["", f"LATEST TIMELINE {scheme_id} run={run['run_id']}"])
        for step in run["timeline"]["steps"]:
            lines.append(
                (
                    f"  step {int(step['step']):02d} "
                    f"overlap={pct(step['overlap_ratio'])} "
                    f"wait={us(step['communication_wait_us'])} "
                    f"step_us={us(step['step_us'])} "
                    f"classes={step['wait_by_class_us']}"
                )
            )
    return "\n".join(lines)

