from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .geometry import generate_geometry, geometry_to_dict
from .io_utils import dump_json, sha256_bytes, write_csv
from .parser import parse_plan
from .relation import build_relation_rows, write_relation_table
from .storage import PapercraftDatabase
from .textures import generate_textures
from .validation import validate_plan_data
from .verification import build_verification_report, render_report_markdown, render_validation_markdown


@dataclass
class RunOutcome:
    ok: bool
    status: str
    plan_id: str
    content_hash: str
    version: int | None = None
    run_id: str | None = None
    output_dir: Path | None = None
    report: dict[str, Any] | None = None
    validation_issues: list[Any] = field(default_factory=list)
    paths: dict[str, Path] = field(default_factory=dict)
    db_path: Path | None = None


def _write_text(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _relative_artifact_path(path: str | Path, run_dir: Path) -> str:
    try:
        return str(Path(path).relative_to(run_dir))
    except ValueError:
        return Path(path).name


def _connection_verification_rows(report: dict[str, Any], geometry_dict: dict[str, Any], texture_dict: dict[str, Any]) -> list[dict[str, Any]]:
    geometry_by_id = {item["connection_id"]: item for item in geometry_dict["connections"]}
    texture_by_id = {item["connection_id"]: item for item in texture_dict["seams"]}
    rows: list[dict[str, Any]] = []
    for measurement in report["angle_measurements"]:
        cid = measurement["connection_id"]
        geometry = geometry_by_id[cid]
        texture = texture_by_id.get(cid, {})
        rows.append(
            {
                "connection_id": cid,
                "crease_id": measurement.get("crease_id") or "",
                "face_a_id": measurement["face_a_id"],
                "face_b_id": measurement["face_b_id"],
                "actual_angle_deg": measurement["actual_angle_deg"],
                "angle_min_deg": measurement["angle_range_deg"][0],
                "angle_max_deg": measurement["angle_range_deg"][1],
                "angle_deviation_deg": measurement["deviation_deg"],
                "angle_status": measurement["status"],
                "raw_max_closure_error_mm": geometry["raw_max_error_mm"],
                "ls_adjusted_max_closure_error_mm": geometry["ls_adjusted_max_error_mm"],
                "rigid_translation_max_closure_error_mm": geometry.get(
                    "rigid_translation_max_error_mm"
                ),
                "raw_closed": geometry["raw_closed"],
                "ls_adjusted_closed": geometry["ls_adjusted_closed"],
                "rigid_translation_closed": geometry.get("rigid_translation_closed"),
                "texture_break": texture.get("raw_texture_break", False),
                "texture_combined_score": texture.get("raw_scores", {}).get("combined_score"),
                "texture_corrected": texture.get("continuity_corrected"),
            }
        )
    return rows


def run_plan_file(
    plan_path: str | Path,
    *,
    db_path: str | Path = "papercraft.sqlite",
    output_root: str | Path = "output/runs",
    closure_tolerance_mm: float = 1e-4,
    texture_threshold: float = 0.42,
    persist_db: bool = True,
) -> RunOutcome:
    source_path = Path(plan_path)
    raw_text = source_path.read_text(encoding="utf-8")
    data = json.loads(raw_text)
    plan_id = str(data.get("plan_id") or source_path.stem)
    content_hash = sha256_bytes(raw_text.encode("utf-8"))
    output_root_path = Path(output_root)

    db = PapercraftDatabase(db_path) if persist_db else None
    try:
        version, _is_new_version = (
            db.register_plan_version(plan_id, content_hash, raw_text, source_path) if db else (1, False)
        )
        run_dir = output_root_path / plan_id / f"v{version}"
        run_dir.mkdir(parents=True, exist_ok=True)
        input_copy = _write_text(run_dir / "input.plan.json", raw_text)

        issues = validate_plan_data(data)
        error_issues = [issue for issue in issues if issue.severity == "error"]
        if error_issues:
            numbered_issues = []
            for index, issue in enumerate(issues, start=1):
                issue_payload = issue.to_dict()
                issue_payload["error_no"] = f"E-{index:03d}"
                numbered_issues.append(issue_payload)
            validation_payload = {
                "plan_id": plan_id,
                "content_hash": content_hash,
                "error_count": len(error_issues),
                "warning_count": sum(issue.severity != "error" for issue in issues),
                "issues": numbered_issues,
            }
            validation_json = dump_json(run_dir / "validation_errors.json", validation_payload)
            validation_md = _write_text(
                run_dir / "validation_report.md", render_validation_markdown(issues, plan_id)
            )
            run_id = None
            if db:
                run_id = db.create_run(
                    plan_id=plan_id,
                    plan_version=version,
                    content_hash=content_hash,
                    status="rejected",
                    verification_passed=False,
                    output_dir=run_dir,
                    closure_tolerance_mm=closure_tolerance_mm,
                    texture_threshold=texture_threshold,
                    summary={"error_count": len(error_issues)},
                    validation=[issue.to_dict() for issue in issues],
                )
                for index, issue in enumerate(issues, start=1):
                    issue_record = issue.to_dict()
                    issue_record["error_no"] = f"E-{index:03d}"
                    db.insert_issue(run_id, issue_record)
                db.insert_artifact(run_id, "input_plan", input_copy)
                db.insert_artifact(run_id, "validation_errors", validation_json)
                db.insert_artifact(run_id, "validation_report_markdown", validation_md)
                db.commit()
            return RunOutcome(
                ok=False,
                status="rejected",
                plan_id=plan_id,
                content_hash=content_hash,
                version=version,
                run_id=run_id,
                output_dir=run_dir,
                validation_issues=issues,
                paths={"input": input_copy, "validation_json": validation_json, "validation_markdown": validation_md},
                db_path=Path(db_path) if persist_db else None,
            )

        plan = parse_plan(data, source_path=source_path)
        relation_paths = write_relation_table(plan, run_dir)

        geometry = generate_geometry(plan, closure_tolerance_mm=closure_tolerance_mm)
        geometry_dict = geometry_to_dict(plan, geometry)
        geometry_path = dump_json(run_dir / "geometry.json", geometry_dict)

        texture = generate_textures(
            plan,
            run_dir / "textures",
            break_threshold=texture_threshold,
        )
        texture_dict = texture.to_dict()
        for image_info in texture_dict["images"].values():
            image_info["path"] = _relative_artifact_path(image_info["path"], run_dir)
            image_info["raw_path"] = _relative_artifact_path(image_info["raw_path"], run_dir)
        if texture_dict.get("contact_sheet"):
            texture_dict["contact_sheet"] = _relative_artifact_path(texture_dict["contact_sheet"], run_dir)
        texture_mapping_path = dump_json(run_dir / "texture_mapping.json", texture_dict)

        report = build_verification_report(
            plan,
            geometry,
            texture,
            texture_threshold=texture_threshold,
        )
        report_path = dump_json(run_dir / "verification_report.json", report)
        report_markdown_path = _write_text(
            run_dir / "verification_report.md", render_report_markdown(report, geometry, texture)
        )

        verification_rows = _connection_verification_rows(report, geometry_dict, texture_dict)
        verification_csv_path = write_csv(
            run_dir / "connection_verification.csv",
            verification_rows,
            list(verification_rows[0].keys()) if verification_rows else [],
        )

        artifact_relative_paths = {
            "relation_csv": _relative_artifact_path(relation_paths["csv"], run_dir),
            "relation_json": _relative_artifact_path(relation_paths["json"], run_dir),
            "geometry_json": _relative_artifact_path(geometry_path, run_dir),
            "texture_mapping_json": _relative_artifact_path(texture_mapping_path, run_dir),
            "verification_report_json": _relative_artifact_path(report_path, run_dir),
            "verification_report_markdown": _relative_artifact_path(report_markdown_path, run_dir),
            "connection_verification_csv": _relative_artifact_path(verification_csv_path, run_dir),
            "texture_contact_sheet": _relative_artifact_path(texture.contact_sheet_path, run_dir),
        }
        summary = {
            "plan_id": plan_id,
            "plan_version": version,
            "content_hash": content_hash,
            "status": "completed",
            "verification_passed": report["summary"]["verification_passed"],
            "summary_counts": report["summary"],
            "artifact_paths": artifact_relative_paths,
        }
        summary_path = dump_json(run_dir / "run_summary.json", summary)

        run_id = None
        if db:
            run_id = db.create_run(
                plan_id=plan_id,
                plan_version=version,
                content_hash=content_hash,
                status="completed",
                verification_passed=bool(report["summary"]["verification_passed"]),
                output_dir=run_dir,
                closure_tolerance_mm=closure_tolerance_mm,
                texture_threshold=texture_threshold,
                summary=summary,
                report=report,
            )

            geometry_by_id = {item["connection_id"]: item for item in geometry_dict["connections"]}
            angle_by_id = {item["connection_id"]: item for item in report["angle_measurements"]}
            texture_by_id = {item["connection_id"]: item for item in texture_dict["seams"]}
            for relation_row in build_relation_rows(plan):
                cid = relation_row["connection_id"]
                geometry_record = geometry_by_id[cid]
                angle_record = angle_by_id[cid]
                texture_record = texture_by_id.get(cid, {})
                relation_row.update(
                    {
                        "actual_angle_deg": angle_record["actual_angle_deg"],
                        "angle_deviation_deg": angle_record["deviation_deg"],
                        "angle_over_limit": angle_record["status"] != "within_range",
                        "raw_closure_error_mm": geometry_record["raw_max_error_mm"],
                        "ls_adjusted_closure_error_mm": geometry_record["ls_adjusted_max_error_mm"],
                        "raw_closed": geometry_record["raw_closed"],
                        "ls_adjusted_closed": geometry_record["ls_adjusted_closed"],
                        "texture_break": texture_record.get("raw_texture_break", False),
                        "texture_score": texture_record.get("raw_scores", {}).get("combined_score"),
                        "payload": {
                            "angle": angle_record,
                            "closure": {
                                key: value
                                for key, value in geometry_record.items()
                                if key not in {"raw_pair_errors", "ls_adjusted_pair_errors"}
                            },
                            "texture_seam": texture_record,
                        },
                    }
                )
                db.insert_relation_row(run_id, relation_row)

            for issue_list in (report["closure_failures"], report["angle_violations"], report["texture_breaks"]):
                for issue in issue_list:
                    db.insert_issue(run_id, issue)

            for face_id, image_path in texture.image_paths.items():
                db.insert_texture_asset(run_id, face_id, image_path, texture.width, texture.height)

            artifact_files = [
                ("input_plan", input_copy),
                ("relation_table_csv", relation_paths["csv"]),
                ("relation_table_json", relation_paths["json"]),
                ("geometry_json", geometry_path),
                ("texture_mapping_json", texture_mapping_path),
                ("verification_report_json", report_path),
                ("verification_report_markdown", report_markdown_path),
                ("connection_verification_csv", verification_csv_path),
                ("run_summary_json", summary_path),
                ("texture_contact_sheet", texture.contact_sheet_path),
            ]
            for kind, artifact_path in artifact_files:
                if artifact_path is not None and Path(artifact_path).exists():
                    db.insert_artifact(run_id, kind, artifact_path)
            for face_id, image_path in texture.image_paths.items():
                db.insert_artifact(run_id, "texture_image", image_path, store_text=False)
            for face_id, image_path in texture.raw_image_paths.items():
                db.insert_artifact(run_id, "texture_raw_image", image_path, store_text=False)
            db.commit()

        return RunOutcome(
            ok=True,
            status="completed",
            plan_id=plan_id,
            content_hash=content_hash,
            version=version,
            run_id=run_id,
            output_dir=run_dir,
            report=report,
            validation_issues=issues,
            paths={
                "input": input_copy,
                "relation_csv": relation_paths["csv"],
                "relation_json": relation_paths["json"],
                "geometry": geometry_path,
                "texture_mapping": texture_mapping_path,
                "report_json": report_path,
                "report_markdown": report_markdown_path,
                "verification_csv": verification_csv_path,
                "summary": summary_path,
                "contact_sheet": texture.contact_sheet_path,
            },
            db_path=Path(db_path) if persist_db else None,
        )
    finally:
        if db is not None:
            db.close()


def run_sample_directory(
    sample_dir: str | Path,
    *,
    db_path: str | Path = "papercraft.sqlite",
    output_root: str | Path = "output/runs",
    closure_tolerance_mm: float = 1e-4,
    texture_threshold: float = 0.42,
) -> list[RunOutcome]:
    directory = Path(sample_dir)
    paths = sorted(directory.glob("*.plan.json"))
    outcomes: list[RunOutcome] = []
    for path in paths:
        outcomes.append(
            run_plan_file(
                path,
                db_path=db_path,
                output_root=output_root,
                closure_tolerance_mm=closure_tolerance_mm,
                texture_threshold=texture_threshold,
            )
        )
    return outcomes
