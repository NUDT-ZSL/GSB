from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Sequence

from dental_morph.common import json_dumps, sha256_json


def _compact_json(payload: Any) -> str:
    return json_dumps(payload, indent=None).rstrip("\n")


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS batches (
    batch_id TEXT PRIMARY KEY,
    schema_version TEXT NOT NULL,
    seed INTEGER NOT NULL,
    manifest_sha256 TEXT NOT NULL,
    input_fingerprint TEXT NOT NULL,
    batch_dir TEXT NOT NULL,
    status TEXT NOT NULL,
    view_count INTEGER NOT NULL,
    valid_view_count INTEGER NOT NULL,
    error_codes_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS input_files (
    batch_id TEXT NOT NULL,
    relative_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    role TEXT NOT NULL,
    PRIMARY KEY (batch_id, relative_path)
);

CREATE TABLE IF NOT EXISTS views (
    batch_id TEXT NOT NULL,
    view_id TEXT NOT NULL,
    image_path TEXT NOT NULL,
    image_sha256 TEXT NOT NULL,
    calibration_sha256 TEXT NOT NULL,
    image_width INTEGER NOT NULL,
    image_height INTEGER NOT NULL,
    error_code TEXT,
    error_message TEXT,
    feature_count INTEGER NOT NULL,
    coverage_pixel_count INTEGER NOT NULL,
    pose_json TEXT NOT NULL,
    PRIMARY KEY (batch_id, view_id)
);

CREATE TABLE IF NOT EXISTS view_tooth_components (
    batch_id TEXT NOT NULL,
    view_id TEXT NOT NULL,
    tooth_id TEXT NOT NULL,
    area INTEGER NOT NULL,
    bbox_json TEXT NOT NULL,
    canonical_centroid_json TEXT NOT NULL,
    confidence REAL NOT NULL,
    PRIMARY KEY (batch_id, view_id, tooth_id)
);

CREATE TABLE IF NOT EXISTS view_features (
    batch_id TEXT NOT NULL,
    view_id TEXT NOT NULL,
    feature_id TEXT NOT NULL,
    feature_type TEXT NOT NULL,
    tooth_id TEXT NOT NULL,
    side TEXT,
    sequence_index INTEGER NOT NULL,
    image_x REAL NOT NULL,
    image_y REAL NOT NULL,
    arch_x REAL NOT NULL,
    arch_y REAL NOT NULL,
    curvature REAL NOT NULL,
    texture_mean REAL NOT NULL,
    texture_std REAL NOT NULL,
    texture_gradient REAL NOT NULL,
    confidence REAL NOT NULL,
    PRIMARY KEY (batch_id, feature_id)
);

CREATE TABLE IF NOT EXISTS coverage_runs (
    batch_id TEXT NOT NULL,
    scope TEXT NOT NULL,
    view_id TEXT NOT NULL,
    row_index INTEGER NOT NULL,
    column_start INTEGER NOT NULL,
    column_end INTEGER NOT NULL,
    pixel_count INTEGER NOT NULL,
    PRIMARY KEY (batch_id, scope, view_id, row_index, column_start)
);

CREATE TABLE IF NOT EXISTS match_pairs (
    batch_id TEXT NOT NULL,
    pair_id TEXT NOT NULL,
    view_a TEXT NOT NULL,
    view_b TEXT NOT NULL,
    status TEXT NOT NULL,
    coverage_overlap_pixels INTEGER NOT NULL,
    match_count INTEGER NOT NULL,
    sequence_match_count INTEGER NOT NULL,
    local_match_count INTEGER NOT NULL,
    contact_match_count INTEGER NOT NULL,
    mean_residual REAL NOT NULL,
    max_residual REAL NOT NULL,
    high_residual_count INTEGER NOT NULL,
    conflict_count INTEGER NOT NULL,
    residual_threshold REAL NOT NULL,
    PRIMARY KEY (batch_id, pair_id)
);

CREATE TABLE IF NOT EXISTS match_pair_overlap_runs (
    batch_id TEXT NOT NULL,
    pair_id TEXT NOT NULL,
    row_index INTEGER NOT NULL,
    column_start INTEGER NOT NULL,
    column_end INTEGER NOT NULL,
    pixel_count INTEGER NOT NULL,
    PRIMARY KEY (batch_id, pair_id, row_index, column_start)
);

CREATE TABLE IF NOT EXISTS cross_view_matches (
    batch_id TEXT NOT NULL,
    pair_id TEXT NOT NULL,
    match_id TEXT NOT NULL,
    view_a TEXT NOT NULL,
    view_b TEXT NOT NULL,
    tooth_id TEXT NOT NULL,
    side TEXT NOT NULL,
    method TEXT NOT NULL,
    source_index INTEGER NOT NULL,
    target_index INTEGER NOT NULL,
    source_image_x REAL NOT NULL,
    source_image_y REAL NOT NULL,
    target_image_x REAL NOT NULL,
    target_image_y REAL NOT NULL,
    source_arch_x REAL NOT NULL,
    source_arch_y REAL NOT NULL,
    target_arch_x REAL NOT NULL,
    target_arch_y REAL NOT NULL,
    descriptor_distance REAL NOT NULL,
    geometric_distance REAL NOT NULL,
    residual REAL NOT NULL,
    high_residual INTEGER NOT NULL,
    conflict INTEGER NOT NULL,
    status TEXT NOT NULL,
    PRIMARY KEY (batch_id, match_id)
);

CREATE TABLE IF NOT EXISTS design_regions (
    batch_id TEXT NOT NULL,
    site_id TEXT NOT NULL,
    tooth_id TEXT NOT NULL,
    tooth_type TEXT NOT NULL,
    slot_index INTEGER NOT NULL,
    adjacent_tooth_ids_json TEXT NOT NULL,
    arch_bbox_json TEXT NOT NULL,
    arch_polygon_json TEXT NOT NULL,
    total_pixels INTEGER NOT NULL,
    covered_pixels INTEGER NOT NULL,
    uncovered_pixels INTEGER NOT NULL,
    coverage_gap_ratio REAL NOT NULL,
    adjacent_view_ids_json TEXT NOT NULL,
    coverage_views_json TEXT NOT NULL,
    left_boundary_trend_json TEXT NOT NULL,
    right_boundary_trend_json TEXT NOT NULL,
    neighbor_boundary_x_json TEXT NOT NULL,
    match_support_json TEXT NOT NULL,
    PRIMARY KEY (batch_id, site_id)
);

CREATE TABLE IF NOT EXISTS design_region_uncovered_runs (
    batch_id TEXT NOT NULL,
    site_id TEXT NOT NULL,
    row_index INTEGER NOT NULL,
    column_start INTEGER NOT NULL,
    column_end INTEGER NOT NULL,
    pixel_count INTEGER NOT NULL,
    PRIMARY KEY (batch_id, site_id, row_index, column_start)
);

CREATE TABLE IF NOT EXISTS predictions (
    batch_id TEXT NOT NULL,
    site_id TEXT NOT NULL,
    tooth_id TEXT NOT NULL,
    tooth_type TEXT NOT NULL,
    confidence REAL NOT NULL,
    low_confidence INTEGER NOT NULL,
    prediction_residual REAL NOT NULL,
    mean_match_residual REAL NOT NULL,
    curvature_prior REAL NOT NULL,
    source_sample_count INTEGER NOT NULL,
    source_view_count INTEGER NOT NULL,
    source_view_ids_json TEXT NOT NULL,
    source_tooth_ids_json TEXT NOT NULL,
    source_view_weights_json TEXT NOT NULL,
    predicted_boundaries_json TEXT NOT NULL,
    predicted_contacts_json TEXT NOT NULL,
    target_frame_json TEXT NOT NULL,
    sources_json TEXT NOT NULL,
    PRIMARY KEY (batch_id, site_id)
);

CREATE TABLE IF NOT EXISTS prediction_sources (
    batch_id TEXT NOT NULL,
    site_id TEXT NOT NULL,
    source_view_id TEXT NOT NULL,
    source_tooth_id TEXT NOT NULL,
    side TEXT NOT NULL,
    match_weight REAL NOT NULL,
    curvature_prior_weight REAL NOT NULL,
    extraction_confidence REAL NOT NULL,
    weight REAL NOT NULL,
    normalized_weight REAL NOT NULL,
    match_residual REAL NOT NULL,
    local_curvature REAL NOT NULL,
    PRIMARY KEY (batch_id, site_id, source_view_id, source_tooth_id, side)
);

CREATE TABLE IF NOT EXISTS design_recommendations (
    batch_id TEXT NOT NULL,
    site_id TEXT NOT NULL,
    tooth_id TEXT NOT NULL,
    category TEXT NOT NULL,
    category_label TEXT NOT NULL,
    confidence REAL NOT NULL,
    coverage_gap_ratio REAL NOT NULL,
    prediction_residual REAL NOT NULL,
    source_view_count INTEGER NOT NULL,
    source_sample_count INTEGER NOT NULL,
    supporting_view_ids_json TEXT NOT NULL,
    source_view_weights_json TEXT NOT NULL,
    supporting_match_residuals_json TEXT NOT NULL,
    rationale TEXT NOT NULL,
    thresholds_json TEXT NOT NULL,
    PRIMARY KEY (batch_id, site_id)
);

CREATE TABLE IF NOT EXISTS recommendation_evidence (
    batch_id TEXT NOT NULL,
    site_id TEXT NOT NULL,
    category TEXT NOT NULL,
    source_view_id TEXT NOT NULL,
    source_weight REAL NOT NULL,
    mean_match_residual REAL NOT NULL,
    coverage_gap_ratio REAL NOT NULL,
    prediction_residual REAL NOT NULL,
    confidence REAL NOT NULL,
    PRIMARY KEY (batch_id, site_id, source_view_id)
);
"""


TABLE_NAMES = (
    "input_files",
    "views",
    "view_tooth_components",
    "view_features",
    "coverage_runs",
    "match_pairs",
    "match_pair_overlap_runs",
    "cross_view_matches",
    "design_regions",
    "design_region_uncovered_runs",
    "predictions",
    "prediction_sources",
    "design_recommendations",
    "recommendation_evidence",
)


def initialize_database(database_path: str | Path) -> None:
    database_path = Path(database_path)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with _connection(database_path) as connection:
        connection.executescript(SCHEMA_SQL)


@contextmanager
def _connection(database_path: str | Path):
    connection = sqlite3.connect(database_path)
    try:
        yield connection
    finally:
        connection.close()


def _delete_batch(connection: sqlite3.Connection, batch_id: str) -> None:
    for table_name in TABLE_NAMES:
        connection.execute(f"DELETE FROM {table_name} WHERE batch_id = ?", (batch_id,))
    connection.execute("DELETE FROM batches WHERE batch_id = ?", (batch_id,))


def _insert_many(connection: sqlite3.Connection, table_name: str, rows: Sequence[Sequence[Any]]) -> None:
    if rows:
        connection.executemany(f"INSERT INTO {table_name} VALUES ({','.join(['?'] * len(rows[0]))})", rows)


def replace_batch(database_path: str | Path, analysis: dict[str, Any]) -> None:
    database_path = Path(database_path)
    initialize_database(database_path)
    batch_id = analysis["batch_id"]
    manifest = analysis["manifest"]
    with _connection(database_path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("BEGIN IMMEDIATE")
        _delete_batch(connection, batch_id)
        error_codes = sorted({error["code"] for error in analysis["view_errors"]})
        connection.execute(
            "INSERT INTO batches VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                batch_id,
                manifest["schema_version"],
                int(manifest["seed"]),
                analysis["manifest_sha256"],
                analysis["input_fingerprint"],
                str(analysis["batch_dir"]),
                analysis["status"],
                len(analysis["views"]),
                sum(1 for view in analysis["views"] if not view["error_code"]),
                _compact_json(error_codes),
            ),
        )
        input_rows = []
        for path, digest, role in analysis["input_files"]:
            input_rows.append((batch_id, path, digest, role))
        _insert_many(connection, "input_files", input_rows)

        view_rows = []
        component_rows = []
        feature_rows = []
        coverage_rows = []
        for view in analysis["views"]:
            view_rows.append(
                (
                    batch_id,
                    view["view_id"],
                    view["image_path"],
                    view["image_sha256"],
                    view["calibration_sha256"],
                    int(view["image_width"]),
                    int(view["image_height"]),
                    view["error_code"],
                    view["error_message"],
                    int(view["feature_count"]),
                    int(view["coverage_pixel_count"]),
                    _compact_json(view["pose"]),
                )
            )
            for component in view["teeth"]:
                component_rows.append(
                    (
                        batch_id,
                        view["view_id"],
                        component["tooth_id"],
                        int(component["area"]),
                        _compact_json(component["bbox"]),
                        _compact_json(component["canonical_centroid"]),
                        float(component["confidence"]),
                    )
                )
            for feature in view["features"]:
                feature_id = (
                    f"{view['view_id']}:{feature['feature_type']}:{feature['tooth_id']}:"
                    f"{feature['side'] or 'NA'}:{feature['sequence_index']:03d}"
                )
                feature_rows.append(
                    (
                        batch_id,
                        view["view_id"],
                        feature_id,
                        feature["feature_type"],
                        feature["tooth_id"],
                        feature["side"],
                        int(feature["sequence_index"]),
                        float(feature["image_x"]),
                        float(feature["image_y"]),
                        float(feature["arch_x"]),
                        float(feature["arch_y"]),
                        float(feature["curvature"]),
                        float(feature["texture_mean"]),
                        float(feature["texture_std"]),
                        float(feature["texture_gradient"]),
                        float(feature["confidence"]),
                    )
                )
            for row_index, start, end in view["coverage_runs"]:
                coverage_rows.append(
                    (
                        batch_id,
                        "view",
                        view["view_id"],
                        int(row_index),
                        int(start),
                        int(end),
                        int(end - start + 1),
                    )
                )
        union_view_id = "UNION"
        for row_index, start, end in analysis["coverage"]["union_coverage_runs"]:
            coverage_rows.append(
                (
                    batch_id,
                    "union",
                    union_view_id,
                    int(row_index),
                    int(start),
                    int(end),
                    int(end - start + 1),
                )
            )
        _insert_many(connection, "views", view_rows)
        _insert_many(connection, "view_tooth_components", component_rows)
        _insert_many(connection, "view_features", feature_rows)
        _insert_many(connection, "coverage_runs", coverage_rows)

        pair_rows = []
        overlap_rows = []
        match_rows = []
        for pair in analysis["match_pairs"]:
            pair_rows.append(
                (
                    batch_id,
                    pair["pair_id"],
                    pair["view_a"],
                    pair["view_b"],
                    pair["status"],
                    int(pair["coverage_overlap_pixels"]),
                    int(pair["match_count"]),
                    int(pair["sequence_match_count"]),
                    int(pair["local_match_count"]),
                    int(pair["contact_match_count"]),
                    float(pair["mean_residual"]),
                    float(pair["max_residual"]),
                    int(pair["high_residual_count"]),
                    int(pair["conflict_count"]),
                    float(pair["residual_threshold"]),
                )
            )
            for row_index, start, end in pair["coverage_overlap_runs"]:
                overlap_rows.append(
                    (
                        batch_id,
                        pair["pair_id"],
                        int(row_index),
                        int(start),
                        int(end),
                        int(end - start + 1),
                    )
                )
        for match_index, match in enumerate(analysis["matches"]):
            match_id = (
                f"{match['pair_id']}:{match['tooth_id']}:{match['side']}:"
                f"{match['method']}:{match['source_index']:03d}:{match['target_index']:03d}:{match_index:05d}"
            )
            match_rows.append(
                (
                    batch_id,
                    match["pair_id"],
                    match_id,
                    match["view_a"],
                    match["view_b"],
                    match["tooth_id"],
                    match["side"],
                    match["method"],
                    int(match["source_index"]),
                    int(match["target_index"]),
                    float(match["source_image_x"]),
                    float(match["source_image_y"]),
                    float(match["target_image_x"]),
                    float(match["target_image_y"]),
                    float(match["source_arch_x"]),
                    float(match["source_arch_y"]),
                    float(match["target_arch_x"]),
                    float(match["target_arch_y"]),
                    float(match["descriptor_distance"]),
                    float(match["geometric_distance"]),
                    float(match["residual"]),
                    int(match["high_residual"]),
                    int(match["conflict"]),
                    match["status"],
                )
            )
        _insert_many(connection, "match_pairs", pair_rows)
        _insert_many(connection, "match_pair_overlap_runs", overlap_rows)
        _insert_many(connection, "cross_view_matches", match_rows)

        region_rows = []
        uncovered_rows = []
        for site in analysis["sites"]:
            region_rows.append(
                (
                    batch_id,
                    site["site_id"],
                    site["tooth_id"],
                    site["tooth_type"],
                    int(site["slot_index"]),
                    _compact_json(site["adjacent_tooth_ids"]),
                    _compact_json(site["arch_bbox"]),
                    _compact_json(site["arch_polygon"]),
                    int(site["total_pixels"]),
                    int(site["covered_pixels"]),
                    int(site["uncovered_pixels"]),
                    float(site["coverage_gap_ratio"]),
                    _compact_json(site["adjacent_view_ids"]),
                    _compact_json(site["coverage_views"]),
                    _compact_json(site["left_boundary_trend"]),
                    _compact_json(site["right_boundary_trend"]),
                    _compact_json(site["neighbor_boundary_x"]),
                    _compact_json(site["match_support"]),
                )
            )
            for row_index, start, end in site["uncovered_runs"]:
                uncovered_rows.append(
                    (
                        batch_id,
                        site["site_id"],
                        int(row_index),
                        int(start),
                        int(end),
                        int(end - start + 1),
                    )
                )
        _insert_many(connection, "design_regions", region_rows)
        _insert_many(connection, "design_region_uncovered_runs", uncovered_rows)

        prediction_rows = []
        source_rows = []
        recommendation_rows = []
        evidence_rows = []
        for prediction in analysis["predictions"]:
            prediction_rows.append(
                (
                    batch_id,
                    prediction["site_id"],
                    prediction["tooth_id"],
                    prediction["tooth_type"],
                    float(prediction["confidence"]),
                    int(prediction["low_confidence"]),
                    float(prediction["prediction_residual"]),
                    float(prediction["mean_match_residual"]),
                    float(prediction["curvature_prior"]),
                    int(prediction["source_sample_count"]),
                    int(prediction["source_view_count"]),
                    _compact_json(prediction["source_view_ids"]),
                    _compact_json(prediction["source_tooth_ids"]),
                    _compact_json(prediction["source_view_weights"]),
                    _compact_json(prediction["predicted_boundaries"]),
                    _compact_json(prediction["predicted_contacts"]),
                    _compact_json(prediction["target_frame"]),
                    _compact_json(prediction["sources"]),
                )
            )
            for source in prediction["sources"]:
                source_rows.append(
                    (
                        batch_id,
                        prediction["site_id"],
                        source["source_view_id"],
                        source["source_tooth_id"],
                        source["side"],
                        float(source["match_weight"]),
                        float(source["curvature_prior_weight"]),
                        float(source["extraction_confidence"]),
                        float(source["weight"]),
                        float(source["normalized_weight"]),
                        float(source["match_residual"]),
                        float(source["local_curvature"]),
                    )
                )
        for recommendation in analysis["recommendations"]:
            recommendation_rows.append(
                (
                    batch_id,
                    recommendation["site_id"],
                    recommendation["tooth_id"],
                    recommendation["category"],
                    recommendation["category_label"],
                    float(recommendation["confidence"]),
                    float(recommendation["coverage_gap_ratio"]),
                    float(recommendation["prediction_residual"]),
                    int(recommendation["source_view_count"]),
                    int(recommendation["source_sample_count"]),
                    _compact_json(recommendation["supporting_view_ids"]),
                    _compact_json(recommendation["source_view_weights"]),
                    _compact_json(recommendation["supporting_match_residuals"]),
                    recommendation["rationale"],
                    _compact_json(recommendation["thresholds"]),
                )
            )
            for view_id in recommendation["supporting_view_ids"]:
                evidence_rows.append(
                    (
                        batch_id,
                        recommendation["site_id"],
                        recommendation["category"],
                        view_id,
                        float(recommendation["source_view_weights"].get(view_id, 0.0)),
                        float(recommendation["supporting_match_residuals"].get(view_id, 0.0)),
                        float(recommendation["coverage_gap_ratio"]),
                        float(recommendation["prediction_residual"]),
                        float(recommendation["confidence"]),
                    )
                )
        _insert_many(connection, "predictions", prediction_rows)
        _insert_many(connection, "prediction_sources", source_rows)
        _insert_many(connection, "design_recommendations", recommendation_rows)
        _insert_many(connection, "recommendation_evidence", evidence_rows)
        connection.commit()
        connection.execute("VACUUM")


def _fetch_rows(connection: sqlite3.Connection, query: str, batch_id: str) -> list[dict[str, Any]]:
    cursor = connection.execute(query, (batch_id,))
    columns = [description[0] for description in cursor.description]
    return [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]


def readback_snapshot(database_path: str | Path, batch_id: str) -> dict[str, Any]:
    database_path = Path(database_path)
    with _connection(database_path) as connection:
        batch_rows = _fetch_rows(connection, "SELECT * FROM batches WHERE batch_id = ?", batch_id)
        view_rows = _fetch_rows(
            connection,
            "SELECT * FROM views WHERE batch_id = ? ORDER BY view_id",
            batch_id,
        )
        feature_summary = _fetch_rows(
            connection,
            (
                "SELECT view_id, feature_type, tooth_id, side, COUNT(*) AS point_count, "
                "ROUND(AVG(curvature), 6) AS mean_curvature, "
                "ROUND(AVG(confidence), 6) AS mean_confidence "
                "FROM view_features WHERE batch_id = ? "
                "GROUP BY view_id, feature_type, tooth_id, side ORDER BY view_id, feature_type, tooth_id, side"
            ),
            batch_id,
        )
        coverage_summary = _fetch_rows(
            connection,
            (
                "SELECT scope, view_id, COUNT(*) AS run_count, SUM(pixel_count) AS pixel_count "
                "FROM coverage_runs WHERE batch_id = ? GROUP BY scope, view_id ORDER BY scope, view_id"
            ),
            batch_id,
        )
        coverage_runs = _fetch_rows(
            connection,
            (
                "SELECT scope, view_id, row_index, column_start, column_end, pixel_count "
                "FROM coverage_runs WHERE batch_id = ? "
                "ORDER BY scope, view_id, row_index, column_start"
            ),
            batch_id,
        )
        match_pair_overlap_runs = _fetch_rows(
            connection,
            (
                "SELECT pair_id, row_index, column_start, column_end, pixel_count "
                "FROM match_pair_overlap_runs WHERE batch_id = ? "
                "ORDER BY pair_id, row_index, column_start"
            ),
            batch_id,
        )
        match_pairs = _fetch_rows(
            connection,
            "SELECT * FROM match_pairs WHERE batch_id = ? ORDER BY pair_id",
            batch_id,
        )
        matches = _fetch_rows(
            connection,
            (
                "SELECT pair_id, view_a, view_b, tooth_id, side, method, source_index, target_index, "
                "descriptor_distance, geometric_distance, residual, high_residual, conflict, status "
                "FROM cross_view_matches WHERE batch_id = ? ORDER BY pair_id, tooth_id, side, source_index, target_index, method"
            ),
            batch_id,
        )
        design_regions = _fetch_rows(
            connection,
            (
                "SELECT site_id, tooth_id, tooth_type, slot_index, total_pixels, covered_pixels, uncovered_pixels, "
                "coverage_gap_ratio, adjacent_tooth_ids_json, adjacent_view_ids_json, arch_bbox_json, "
                "left_boundary_trend_json, right_boundary_trend_json, match_support_json "
                "FROM design_regions WHERE batch_id = ? ORDER BY site_id"
            ),
            batch_id,
        )
        design_region_uncovered_runs = _fetch_rows(
            connection,
            (
                "SELECT site_id, row_index, column_start, column_end, pixel_count "
                "FROM design_region_uncovered_runs WHERE batch_id = ? "
                "ORDER BY site_id, row_index, column_start"
            ),
            batch_id,
        )
        predictions = _fetch_rows(
            connection,
            (
                "SELECT site_id, tooth_id, confidence, low_confidence, prediction_residual, mean_match_residual, "
                "source_sample_count, source_view_count, source_view_ids_json, source_view_weights_json, "
                "predicted_boundaries_json, predicted_contacts_json "
                "FROM predictions WHERE batch_id = ? ORDER BY site_id"
            ),
            batch_id,
        )
        prediction_sources = _fetch_rows(
            connection,
            (
                "SELECT site_id, source_view_id, source_tooth_id, side, match_weight, curvature_prior_weight, "
                "normalized_weight, match_residual FROM prediction_sources "
                "WHERE batch_id = ? ORDER BY site_id, side, source_view_id, source_tooth_id"
            ),
            batch_id,
        )
        recommendations = _fetch_rows(
            connection,
            (
                "SELECT site_id, tooth_id, category, category_label, confidence, coverage_gap_ratio, "
                "prediction_residual, source_view_count, supporting_view_ids_json, source_view_weights_json, "
                "supporting_match_residuals_json, rationale, thresholds_json "
                "FROM design_recommendations WHERE batch_id = ? ORDER BY site_id"
            ),
            batch_id,
        )
        evidence = _fetch_rows(
            connection,
            (
                "SELECT site_id, category, source_view_id, source_weight, mean_match_residual, "
                "coverage_gap_ratio, prediction_residual, confidence "
                "FROM recommendation_evidence WHERE batch_id = ? ORDER BY site_id, source_view_id"
            ),
            batch_id,
        )
    snapshot = {
        "batch": batch_rows[0] if batch_rows else {},
        "views": view_rows,
        "feature_summary": feature_summary,
        "coverage_summary": coverage_summary,
        "coverage_runs": coverage_runs,
        "match_pairs": match_pairs,
        "match_pair_overlap_runs": match_pair_overlap_runs,
        "matches": matches,
        "design_regions": design_regions,
        "design_region_uncovered_runs": design_region_uncovered_runs,
        "predictions": predictions,
        "prediction_sources": prediction_sources,
        "recommendations": recommendations,
        "recommendation_evidence": evidence,
    }
    snapshot["readback_sha256"] = sha256_json(snapshot)
    return snapshot


def query_site_evidence(database_path: str | Path, site_id: str) -> dict[str, Any]:
    database_path = Path(database_path)
    with _connection(database_path) as connection:
        recommendation = _fetch_rows_by_site(
            connection,
            "SELECT * FROM design_recommendations WHERE site_id = ? ORDER BY batch_id DESC",
            site_id,
        )
        evidence = _fetch_rows_by_site(
            connection,
            "SELECT * FROM recommendation_evidence WHERE site_id = ? ORDER BY batch_id, source_view_id",
            site_id,
        )
        prediction = _fetch_rows_by_site(
            connection,
            "SELECT * FROM predictions WHERE site_id = ? ORDER BY batch_id DESC",
            site_id,
        )
    return {"site_id": site_id, "recommendations": recommendation, "evidence": evidence, "predictions": prediction}


def _fetch_rows_by_site(
    connection: sqlite3.Connection,
    query: str,
    site_id: str,
) -> list[dict[str, Any]]:
    cursor = connection.execute(query, (site_id,))
    columns = [description[0] for description in cursor.description]
    return [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]
