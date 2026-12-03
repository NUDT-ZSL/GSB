"""Stable-order JSON, Markdown and CSV report writers."""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Any, Sequence

from .util import roubnd, write_json, write_text
from .verification import format_interval, format_number

REPORT_SCHEMA_VERSION = "organ-term-report-1.0"


def build_report(
    task_id: str,
    input_version: str,
    species: dict[str, Any],
    structure: dict[str, Any],
    alignment: dict[str, Any],
    lineart: dict[str, Any],
    evaluation: dict[str, Any],
    threshold: float,
    size_reference: dict[str, Any],
) -> dict[str, Any]:
    review_ids = [organ["organ_id"] for organ in evaluation["review_organs"]]
    report = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "report_version": "1",
        "number_format": "fixed_3_decimal",
        "task_id": task_id,
        "input_version": input_version,
        "species_id": species["species_id"],
        "species_name": species["species_name"],
        "score_threshold": roubnd(threshold),
        "size_reference_version": str(
            size_reference.get("reference_version", "unknown")
        ),
        "size_reference_schema_version": str(
            size_reference.get("schema_version", "unknown")
        ),
        "structure_summary": {
            "threshold": structure["threshold"],
            "main_pixels": structure["diagnostics"]["main_pixels"],
            "accepted_branches": len(structure["accepted_branches"]),
            "rejected_pseudo_branches": len(structure["rejected_branches"]),
            "main_length_px": structure["main_vein"]["length_px"],
        },
        "summary": {
            "organ_count": len(evaluation["organs"]),
            "pass_count": evaluation["pass_count"],
            "review_count": evaluation["review_count"],
            "review_organ_ids": review_ids,
            "status": "review_required" if review_ids else "pass",
        },
        "organs": evaluation["organs"],
        "review_organs": evaluation["review_organs"],
        "missing_terms": alignment["missing_terms"],
        "conflicts": alignment["conflicts"],
        "lineart_generation_digest": lineart["pointwise_digest"],
    }
    return report


def build_review_list(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": "manual-review-list-1.0",
        "task_id": report["task_id"],
        "input_version": report["input_version"],
        "species_id": report["species_id"],
        "species_name": report["species_name"],
        "review_count": report["summary"]["review_count"],
        "organs": report["review_organs"],
    }


def _report_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = [
        "# 器官形态与术语核验报告",
        "",
        f"- 任务编号：`{report['task_id']}`",
        f"- 输入版本：`{report['input_version']}`",
        f"- 物种：`{report['species_id']}` / {report['species_name']}",
        f"- 复核阈值：{format_number(report['score_threshold'])}",
        f"- 结论：{report['summary']['status']}",
        "",
        "| 器官 | 术语 | 实测比例 | 允许区间 | 主脉相对长度 | 分支角(deg) | 得分 | 状态 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for organ in report["organs"]:
        lines.append(
            "| {label} | {terms} | {ratio} | {ratio_interval} | {main} | {angles} | {score} | {status} |".format(
                label=organ["organ_label"],
                terms=", ".join(organ["term_codes"]) if organ["term_codes"] else "UNRESOLVED",
                ratio=format_number(organ["actual_ratio"]),
                ratio_interval=format_interval(organ["allowed_ratio_interval"]),
                main=format_number(organ["actual_main_relative_length"]),
                angles=", ".join(
                    format_number(value) for value in organ["actual_branch_angles_deg"]
                )
                if organ["actual_branch_angles_deg"]
                else "NA",
                score=format_number(organ["match_score"]),
                status=organ["status"],
            )
        )
    lines.extend(["", "## 失配明细", ""])
    for organ in report["organs"]:
        if organ["mismatches"]:
            lines.append(f"### {organ['organ_label']} ({organ['organ_id']})")
            for mismatch in organ["mismatches"]:
                lines.append(
                    "- `{code}` `{field}`：实测 {actual}，允许 {allowed}；{reason}".format(
                        code=mismatch["term_code"],
                        field=mismatch["field"],
                        actual=mismatch["actual"],
                        allowed=mismatch["allowed"],
                        reason=mismatch["reason"],
                    )
                )
            if organ["vein_mismatch_regions"]:
                lines.append(
                    "- 脉序不符区域："
                    + "; ".join(
                        "[{},{},{},{}]".format(*region)
                        for region in organ["vein_mismatch_regions"]
                    )
                )
            lines.append("")
    lines.extend(["## 人工复核清单", ""])
    if not report["review_organs"]:
        lines.append("- 无")
    else:
        for organ in report["review_organs"]:
            lines.append(
                "- {label} ({organ_id})：得分 {score}；触发原因 {triggers}；失配术语 {terms}".format(
                    label=organ["organ_label"],
                    organ_id=organ["organ_id"],
                    score=format_number(organ["match_score"]),
                    triggers=", ".join(organ["review_triggers"]),
                    terms=", ".join(organ["mismatch_terms"]),
                )
            )
            for mismatch in organ["mismatch_reasons"]:
                lines.append(
                    "  - `{code}` `{field}`：实测 {actual}，允许 {allowed}；{reason}".format(
                        code=mismatch["term_code"],
                        field=mismatch["field"],
                        actual=mismatch["actual"],
                        allowed=mismatch["allowed"],
                        reason=mismatch["reason"],
                    )
                )
    return "\n".join(lines) + "\n"


def _csv_text(rows: Sequence[Sequence[str]], header: Sequence[str]) -> str:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow(row)
    return buffer.getvalue()


def write_report_bundle(output_dir: str | Path, report: dict[str, Any]) -> None:
    path = Path(output_dir)
    write_json(path / "report.json", report)
    write_text(path / "report.md", _report_markdown(report))
    rows: list[list[str]] = []
    for organ in report["organs"]:
        rows.append(
            [
                report["species_id"],
                organ["organ_id"],
                organ["organ_label"],
                "|".join(organ["term_codes"]),
                format_number(organ["actual_ratio"]),
                format_interval(organ["allowed_ratio_interval"]),
                format_interval(organ["size_reference_length_interval_mm"]),
                format_interval(organ["size_reference_width_interval_mm"]),
                format_interval(organ["size_reference_ratio_interval"]),
                "true" if organ["size_reference_ok"] else "false",
                format_number(organ["actual_main_relative_length"]),
                format_interval(organ["allowed_main_relative_length_interval"]),
                "|".join(
                    format_number(value) for value in organ["actual_branch_angles_deg"]
                ),
                format_interval(organ["allowed_branch_angle_interval_deg"]),
                format_number(organ["match_score"]),
                organ["status"],
                "|".join(mismatch["term_code"] for mismatch in organ["mismatches"]),
                "|".join(
                    "{},{},{},{}".format(*region)
                    for region in organ["vein_mismatch_regions"]
                ),
                "|".join(organ["review_triggers"]),
            ]
        )
    header = [
        "species_id",
        "organ_id",
        "organ_label",
        "term_codes",
        "actual_ratio",
        "allowed_ratio_interval",
        "size_reference_length_interval_mm",
        "size_reference_width_interval_mm",
        "size_reference_ratio_interval",
        "size_reference_ok",
        "actual_main_relative_length",
        "allowed_main_relative_length_interval",
        "actual_branch_angles_deg",
        "allowed_branch_angle_interval_deg",
        "match_score",
        "status",
        "mismatch_terms",
        "vein_mismatch_regions",
        "review_triggers",
    ]
    write_text(path / "report_rows.csv", _csv_text(rows, header))

    review = build_review_list(report)
    write_json(path / "review.json", review)
    review_lines = [
        "# 需人工复核的器官清单",
        "",
        f"- 任务编号：`{report['task_id']}`",
        f"- 输入版本：`{report['input_version']}`",
        f"- 物种：`{report['species_id']}` / {report['species_name']}",
        f"- 复核器官数：{review['review_count']}",
        "",
    ]
    if not review["organs"]:
        review_lines.append("- 无")
    else:
        for organ in review["organs"]:
            review_lines.append(
                "- {label} ({organ_id})：得分 {score}；触发原因 {triggers}；术语 {terms}；区域 {regions}".format(
                    label=organ["organ_label"],
                    organ_id=organ["organ_id"],
                    score=format_number(organ["match_score"]),
                    triggers=", ".join(organ["review_triggers"]),
                    terms=", ".join(organ["mismatch_terms"]),
                    regions="; ".join(
                        "[{},{},{},{}]".format(*region)
                        for region in organ["vein_mismatch_regions"]
                    )
                    or "无",
                )
            )
            for mismatch in organ["mismatch_reasons"]:
                review_lines.append(
                    "  - `{code}` `{field}`：实测 {actual}，允许 {allowed}；{reason}".format(
                        code=mismatch["term_code"],
                        field=mismatch["field"],
                        actual=mismatch["actual"],
                        allowed=mismatch["allowed"],
                        reason=mismatch["reason"],
                    )
                )
    write_text(path / "review.md", "\n".join(review_lines) + "\n")
    review_rows = [
        [
            report["species_id"],
            organ["organ_id"],
            organ["organ_label"],
            "|".join(organ["term_codes"]),
            format_number(organ["match_score"]),
            "|".join(organ["mismatch_terms"]),
            "|".join(organ["review_triggers"]),
            "; ".join(
                "{code}:{field}:{reason}".format(
                    code=mismatch["term_code"],
                    field=mismatch["field"],
                    reason=mismatch["reason"],
                )
                for mismatch in organ["mismatch_reasons"]
            ),
            "|".join(
                "{},{},{},{}".format(*region)
                for region in organ["vein_mismatch_regions"]
            ),
        ]
        for organ in review["organs"]
    ]
    write_text(
        path / "review.csv",
        _csv_text(
            review_rows,
            [
                "species_id",
                "organ_id",
                "organ_label",
                "term_codes",
                "match_score",
                "mismatch_terms",
                "review_triggers",
                "mismatch_reasons",
                "vein_mismatch_regions",
            ],
        ),
    )
