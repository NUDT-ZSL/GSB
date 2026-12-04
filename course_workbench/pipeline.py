"""Workbench pipeline: load, rank, evaluate, and persist all artifacts."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Optional

from .engine import DEFAULT_ROUTE_WEIGHTS, DEFAULT_SCORE_WEIGHTS, run_engine
from .errors import FatalInputError, aggregate_exit_code, error_payload
from .evaluation import evaluate_results
from .loader import load_samples
from .reporting import (
    coverage_report,
    file_sha256,
    output_hashes,
    query_report,
    recall_conflict_report,
    write_candidate_csv,
    write_coverage_csv,
    write_json,
    write_markdown_report,
)


def run_pipeline(
    samples_dir: Path,
    output_dir: Path,
    *,
    route_limit_factor: float = 2.0,
    min_route_limit: int = 5,
    max_route_limit: int = 40,
    top_k: int = 5,
    relevant_grade: int = 2,
) -> dict:
    samples_dir = Path(samples_dir)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    try:
        data = load_samples(samples_dir)
    except FatalInputError as fatal:
        payload = error_payload([], fatal)
        payload["exit_code"] = 30
        write_json(output_dir / "business_errors.json", payload)
        manifest = {
            "schema_version": "1.0",
            "status": "fatal_input_error",
            "samples_dir": str(samples_dir),
            "output_dir": str(output_dir),
            "fatal_error": fatal.to_dict() if hasattr(fatal, "to_dict") else {
                "code": fatal.code,
                "message": fatal.message,
                "details": fatal.details,
            },
            "exit_code": 30,
            "deterministic": True,
        }
        write_json(output_dir / "run_manifest.json", manifest)
        return {"status": "fatal", "exit_code": 30, "fatal": fatal}

    ranking = run_engine(
        data,
        route_limit_factor=route_limit_factor,
        min_route_limit=min_route_limit,
        max_route_limit=max_route_limit,
        route_weights=DEFAULT_ROUTE_WEIGHTS,
        score_weights=DEFAULT_SCORE_WEIGHTS,
    )
    evaluation = evaluate_results(
        ranking["requests"],
        data.labels,
        relevant_grade=relevant_grade,
        top_k=top_k,
    )
    queries = query_report(ranking)
    coverage = coverage_report(ranking)
    recall_conflict = recall_conflict_report(ranking)
    exit_code = aggregate_exit_code(data.errors)
    errors_payload = error_payload(data.errors)
    errors_payload["exit_code"] = exit_code

    write_json(output_dir / "candidate_rankings.json", ranking)
    write_json(output_dir / "queries.json", queries)
    write_json(output_dir / "coverage_gaps.json", coverage)
    write_json(output_dir / "evaluation.json", evaluation)
    write_json(output_dir / "recall_conflict_report.json", recall_conflict)
    write_json(output_dir / "business_errors.json", errors_payload)
    write_candidate_csv(output_dir / "candidate_rankings.csv", ranking)
    write_coverage_csv(output_dir / "coverage_gaps.csv", coverage)
    write_markdown_report(
        output_dir / "recall_conflict_report.md",
        ranking,
        evaluation,
        errors_payload,
    )

    output_files = [
        "candidate_rankings.json",
        "queries.json",
        "coverage_gaps.json",
        "evaluation.json",
        "recall_conflict_report.json",
        "business_errors.json",
        "candidate_rankings.csv",
        "coverage_gaps.csv",
        "recall_conflict_report.md",
    ]
    manifest = {
        "schema_version": "1.0",
        "status": "ok" if exit_code == 0 else "partial_business_errors",
        "seed_manifest": data.manifest.get("seed"),
        "generator_parameters": data.manifest.get("parameters", {}),
        "samples_dir": str(samples_dir),
        "output_dir": str(output_dir),
        "input_hashes": dict(sorted(data.input_hashes.items())),
        "counts": {
            "courses_active": len(data.courses),
            "courses_input_validation_errors": len(data.invalid_course_ids),
            "requests": len(data.requests),
            "requests_isolated": sum(
                1 for request in data.requests if request.get("status") == "isolated"
            ),
            "candidates": sum(len(request["candidates"]) for request in ranking["requests"]),
            "business_errors": len(data.errors),
        },
        "business_error_codes": [
            error.code for error in data.errors
        ],
        "exit_code": exit_code,
        "deterministic": True,
        "output_hashes": output_hashes(output_dir, excluded={"run_manifest.json"}),
    }
    write_json(output_dir / "run_manifest.json", manifest)
    return {
        "status": manifest["status"],
        "exit_code": exit_code,
        "ranking": ranking,
        "evaluation": evaluation,
        "coverage": coverage,
        "errors": data.errors,
        "manifest": manifest,
    }

