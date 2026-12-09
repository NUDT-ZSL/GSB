#!/usr/bin/env python3
"""Compare a kernel run against the independent reference and itself."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from reference import geometry_fingerprint, load_geometry


DECISION_FIELDS = [
    "container_id",
    "shift_id",
    "x",
    "y",
    "net_weight_g",
    "assigned",
    "region_id",
    "area_id",
    "evidence_category",
    "boundary_flag",
    "boundary_kind",
    "boundary_rule",
    "boundary_candidates",
    "hole_id",
    "geometry_fingerprint",
]

EVIDENCE_FIELDS = [
    "decision_id",
    "region_id",
    "area_id",
    "evidence_category",
    "boundary_flag",
    "boundary_kind",
    "boundary_rule",
    "boundary_candidates",
    "hole_id",
    "detail",
    "geometry_fingerprint",
]


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    with path.open("r", encoding="utf-8") as handle:
        for number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except Exception as error:  # pragma: no cover - defensive branch
                raise RuntimeError(f"{path}:{number}: {error}") from error
    return rows


def _keyed(rows: list[dict[str, Any]], path: Path) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for row in rows:
        event_id = row.get("event_id")
        if not isinstance(event_id, str) or not event_id:
            raise ValueError(f"{path}: row has no event_id")
        if event_id in result:
            raise ValueError(f"{path}: duplicate event_id {event_id}")
        result[event_id] = row
    return result


def _add_diff(
    diffs: list[dict[str, Any]],
    kind: str,
    event_id: str | None,
    field: str,
    kernel_value: Any,
    reference_value: Any,
) -> None:
    diffs.append(
        {
            "kind": kind,
            "event_id": event_id,
            "field": field,
            "kernel_value": kernel_value,
            "reference_value": reference_value,
        }
    )


def compare_decision_rows(
    kernel_rows: list[dict[str, Any]],
    reference_rows: list[dict[str, Any]],
    kernel_path: Path,
    reference_path: Path,
    diffs: list[dict[str, Any]],
) -> None:
    kernel = _keyed(kernel_rows, kernel_path)
    reference = _keyed(reference_rows, reference_path)
    for event_id in sorted(set(kernel) | set(reference)):
        if event_id not in kernel:
            _add_diff(diffs, "event", event_id, "presence", None, "reference_only")
            continue
        if event_id not in reference:
            _add_diff(diffs, "event", event_id, "presence", "kernel_only", None)
            continue
        for field in DECISION_FIELDS:
            if kernel[event_id].get(field) != reference[event_id].get(field):
                _add_diff(
                    diffs,
                    "decision",
                    event_id,
                    field,
                    kernel[event_id].get(field),
                    reference[event_id].get(field),
                )


def compare_evidence_rows(
    kernel_events: dict[str, dict[str, Any]],
    kernel_evidence: dict[str, dict[str, Any]],
    reference_evidence: dict[str, dict[str, Any]],
    diffs: list[dict[str, Any]],
) -> tuple[int, int]:
    missing_decision = 0
    orphan = 0
    for event_id in sorted(set(kernel_events) | set(kernel_evidence)):
        if event_id not in kernel_events:
            orphan += 1
            _add_diff(diffs, "evidence", event_id, "orphan", "evidence_only", None)
            continue
        if event_id not in kernel_evidence:
            missing_decision += 1
            _add_diff(diffs, "evidence", event_id, "missing", None, "decision_has_no_evidence")
            continue
        decision = kernel_events[event_id]
        evidence = kernel_evidence[event_id]
        for field in ("region_id", "area_id", "evidence_category", "boundary_flag",
                      "boundary_kind", "boundary_rule", "boundary_candidates", "hole_id",
                      "geometry_fingerprint"):
            if decision.get(field) != evidence.get(field):
                _add_diff(
                    diffs,
                    "evidence",
                    event_id,
                    field,
                    evidence.get(field),
                    decision.get(field),
                )
    for event_id in sorted(set(kernel_evidence) | set(reference_evidence)):
        if event_id not in kernel_evidence:
            _add_diff(diffs, "evidence", event_id, "presence", None, "reference_only")
        elif event_id not in reference_evidence:
            _add_diff(diffs, "evidence", event_id, "presence", "kernel_only", None)
        else:
            for field in EVIDENCE_FIELDS:
                if kernel_evidence[event_id].get(field) != reference_evidence[event_id].get(field):
                    _add_diff(
                        diffs,
                        "evidence",
                        event_id,
                        field,
                        kernel_evidence[event_id].get(field),
                        reference_evidence[event_id].get(field),
                    )
    return missing_decision, orphan


def reconstruct_summaries(
    manifest: dict[str, Any], geometry: dict[str, Any], decisions: list[dict[str, Any]]
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    fingerprint = geometry_fingerprint(geometry)
    regions = sorted(geometry.get("regions", []), key=lambda item: item["region_id"])
    areas = sorted(geometry.get("areas", []), key=lambda item: item["area_id"])
    area_region = {area["area_id"]: area["region_id"] for area in areas}
    area_stats = {area["area_id"]: [0, 0] for area in areas}
    region_stats = {region["region_id"]: [0, 0] for region in regions}
    reasons: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    total = [0, 0, 0, 0, 0, 0]
    for decision in decisions:
        weight = int(decision["net_weight_g"])
        total[0] += 1
        total[1] += weight
        if decision["assigned"]:
            total[2] += 1
            total[3] += weight
            area_id = decision["area_id"]
            region_id = decision["region_id"]
            area_stats[area_id][0] += 1
            area_stats[area_id][1] += weight
            region_stats[region_id][0] += 1
            region_stats[region_id][1] += weight
        else:
            total[4] += 1
            total[5] += weight
            reasons[decision["evidence_category"]][0] += 1
            reasons[decision["evidence_category"]][1] += weight
    totals = {
        "event_count": total[0],
        "net_weight_g": total[1],
        "assigned_event_count": total[2],
        "assigned_net_weight_g": total[3],
        "unassigned_event_count": total[4],
        "unassigned_net_weight_g": total[5],
    }
    region_rows = []
    for region in regions:
        rid = region["region_id"]
        region_rows.append(
            {
                "region_id": rid,
                "name": region.get("name", rid),
                "service_count": region_stats[rid][0],
                "net_weight_g": region_stats[rid][1],
                "areas": [
                    {
                        "area_id": area["area_id"],
                        "service_count": area_stats[area["area_id"]][0],
                        "net_weight_g": area_stats[area["area_id"]][1],
                    }
                    for area in areas
                    if area_region[area["area_id"]] == rid
                ],
            }
        )
    region_summary = {
        "schema": "waste-region-summary-v1",
        "geometry_fingerprint": fingerprint,
        "regions": region_rows,
        "totals": totals,
    }
    area_summary = {
        "schema": "waste-area-summary-v1",
        "geometry_fingerprint": fingerprint,
        "areas": [
            {
                "area_id": area["area_id"],
                "region_id": area_region[area["area_id"]],
                "service_count": area_stats[area["area_id"]][0],
                "net_weight_g": area_stats[area["area_id"]][1],
            }
            for area in areas
        ],
        "totals": totals,
    }
    unassigned_summary = {
        "schema": "waste-unassigned-summary-v1",
        "geometry_fingerprint": fingerprint,
        "reasons": [
            {"reason": reason, "event_count": value[0], "net_weight_g": value[1]}
            for reason, value in sorted(reasons.items())
        ],
        "total_unassigned_count": total[4],
        "total_unassigned_net_weight_g": total[5],
    }
    return region_summary, area_summary, unassigned_summary


def validate_run(manifest_path: Path, kernel_dir: Path, reference_dir: Path) -> dict[str, Any]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    geometry = json.loads((manifest_path.parent / manifest["geometry"]).read_text(encoding="utf-8"))
    kernel_decisions = read_jsonl(kernel_dir / "decisions.jsonl")
    reference_decisions = read_jsonl(reference_dir / "decisions.jsonl")
    kernel_evidence_rows = read_jsonl(kernel_dir / "evidence.jsonl")
    reference_evidence_rows = read_jsonl(reference_dir / "evidence.jsonl")
    kernel_events = _keyed(kernel_decisions, kernel_dir / "decisions.jsonl")
    reference_events = _keyed(reference_decisions, reference_dir / "decisions.jsonl")
    kernel_evidence = _keyed(kernel_evidence_rows, kernel_dir / "evidence.jsonl")
    reference_evidence = _keyed(reference_evidence_rows, reference_dir / "evidence.jsonl")
    diffs: list[dict[str, Any]] = []
    compare_decision_rows(
        kernel_decisions,
        reference_decisions,
        kernel_dir / "decisions.jsonl",
        reference_dir / "decisions.jsonl",
        diffs,
    )
    missing_evidence, orphan_evidence = compare_evidence_rows(
        kernel_events, kernel_evidence, reference_evidence, diffs
    )

    expected_count = int(manifest.get("event_count", 0))
    count_mismatch = len(kernel_decisions) != expected_count
    if count_mismatch:
        _add_diff(
            diffs,
            "count",
            None,
            "event_count",
            len(kernel_decisions),
            expected_count,
        )
    if len(kernel_evidence_rows) != expected_count:
        _add_diff(
            diffs,
            "count",
            None,
            "evidence_count",
            len(kernel_evidence_rows),
            expected_count,
        )

    boundary_bad = 0
    boundary_count = 0
    ambiguous = 0
    for row in kernel_decisions:
        if row["boundary_flag"]:
            boundary_count += 1
            if not row["assigned"]:
                boundary_bad += 1
            candidates = row.get("boundary_candidates") or []
            if not candidates or row.get("area_id") not in candidates:
                ambiguous += 1
        if row["assigned"] and not row["area_id"]:
            ambiguous += 1

    expected_region, expected_area, expected_unassigned = reconstruct_summaries(
        manifest, geometry, kernel_decisions
    )
    summary_diffs = 0
    for name, expected in (
        ("region_summary.json", expected_region),
        ("area_summary.json", expected_area),
        ("unassigned_summary.json", expected_unassigned),
    ):
        actual = json.loads((kernel_dir / name).read_text(encoding="utf-8"))
        reference = json.loads((reference_dir / name).read_text(encoding="utf-8"))
        if actual != expected:
            summary_diffs += 1
            _add_diff(diffs, "summary", None, name + ":kernel_vs_detail", actual, expected)
        if reference != expected:
            summary_diffs += 1
            _add_diff(diffs, "summary", None, name + ":reference_vs_detail", reference, expected)
        if actual != reference:
            summary_diffs += 1
            _add_diff(diffs, "summary", None, name + ":kernel_vs_reference", actual, reference)

    assigned_count = sum(1 for row in kernel_decisions if row["assigned"])
    unassigned_count = len(kernel_decisions) - assigned_count
    for field, actual, expected in (
        ("decision_difference_count", len([d for d in diffs if d["kind"] in {"decision", "event"}]), 0),
        ("evidence_difference_count", len([d for d in diffs if d["kind"] == "evidence"]), 0),
        ("summary_difference_count", summary_diffs, 0),
        ("missing_evidence_count", missing_evidence, 0),
        ("orphan_evidence_count", orphan_evidence, 0),
        ("boundary_without_ownership_count", boundary_bad, 0),
        ("boundary_ambiguous_count", ambiguous, 0),
        ("event_count_mismatch", int(count_mismatch), 0),
    ):
        if actual != expected:
            _add_diff(diffs, "gate", None, field, actual, expected)

    return {
        "schema": "waste-validation-v1",
        "manifest": str(manifest_path),
        "expected_event_count": expected_count,
        "kernel_event_count": len(kernel_decisions),
        "reference_event_count": len(reference_decisions),
        "kernel_evidence_count": len(kernel_evidence_rows),
        "unique_kernel_event_ids": len(kernel_events),
        "unique_reference_event_ids": len(reference_events),
        "assigned_event_count": assigned_count,
        "unassigned_event_count": unassigned_count,
        "boundary_event_count": boundary_count,
        "boundary_ratio": (boundary_count / len(kernel_decisions)) if kernel_decisions else 0.0,
        "decision_difference_count": len([d for d in diffs if d["kind"] in {"decision", "event"}]),
        "evidence_difference_count": len([d for d in diffs if d["kind"] == "evidence"]),
        "summary_difference_count": summary_diffs,
        "missing_evidence_count": missing_evidence,
        "orphan_evidence_count": orphan_evidence,
        "boundary_without_ownership_count": boundary_bad,
        "boundary_ambiguous_count": ambiguous,
        "difference_count": len(diffs),
        "differences": diffs,
    }


def compare_decisions_files(kernel_path: Path, reference_path: Path) -> tuple[list[dict[str, Any]], int]:
    diffs: list[dict[str, Any]] = []
    compare_decision_rows(
        read_jsonl(kernel_path),
        read_jsonl(reference_path),
        kernel_path,
        reference_path,
        diffs,
    )
    return diffs, len(diffs)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--kernel", required=True)
    parser.add_argument("--reference", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--mutation-selftest", action="store_true")
    args = parser.parse_args()
    report = validate_run(Path(args.manifest), Path(args.kernel), Path(args.reference))
    output = {
        "schema": "waste-diff-list-v1",
        "difference_count": report["difference_count"],
        "report": report,
        "differences": report["differences"],
    }
    if args.mutation_selftest:
        reference_rows = read_jsonl(Path(args.reference) / "decisions.jsonl")
        if reference_rows:
            mutated = dict(reference_rows[0])
            mutated["area_id"] = mutated["area_id"] + "__MUTATED"
            mutation_path = Path(args.out).with_name("mutated-reference.jsonl")
            mutation_path.write_text(
                json.dumps(mutated, ensure_ascii=False, separators=(",", ":"))
                + "\n"
                + "\n".join(
                    json.dumps(row, ensure_ascii=False, separators=(",", ":"))
                    for row in reference_rows[1:]
                )
                + "\n",
                encoding="utf-8",
            )
            mutation_diffs, mutation_count = compare_decisions_files(
                Path(args.kernel) / "decisions.jsonl", mutation_path
            )
            output["mutation_selftest"] = {
                "detected_difference_count": mutation_count,
                "sample": mutation_diffs[:3],
                "passed": mutation_count >= 1,
            }
    Path(args.out).write_text(
        json.dumps(output, ensure_ascii=False, indent=2, sort_keys=False) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "difference_count": report["difference_count"],
                "event_count": report["kernel_event_count"],
                "kernel_event_count": report["kernel_event_count"],
                "reference_event_count": report["reference_event_count"],
                "boundary_event_count": report["boundary_event_count"],
                "boundary_ratio": report["boundary_ratio"],
                "mutation_selftest": output.get("mutation_selftest", {}).get("passed"),
            },
            ensure_ascii=False,
        )
    )
    return 0 if report["difference_count"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
