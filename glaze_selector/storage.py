from __future__ import annotations

import json
import math
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from .models import DemandResult, RankingCandidate, RunResult


SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
CREATE TABLE run_meta (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL
);
CREATE TABLE recipes (
    recipe_id TEXT PRIMARY KEY,
    unit_cost REAL,
    firing_temperature REAL,
    transparency REAL,
    contains_lead INTEGER,
    defect_rate REAL,
    stock_coverage REAL,
    piece_mass_kg REAL,
    central_l REAL,
    central_a REAL,
    central_b REAL,
    evidence_count INTEGER,
    evidence_json TEXT
);
CREATE TABLE demands (
    demand_id TEXT PRIMARY KEY,
    preference TEXT,
    target_l REAL,
    target_a REAL,
    target_b REAL,
    allowed_delta_e REAL,
    cost_cap REAL,
    temp_min REAL,
    temp_max REAL,
    transparency_requirement REAL,
    allow_lead INTEGER,
    max_defect_rate REAL,
    feasible_count INTEGER,
    envelope_count INTEGER,
    empty_conclusion INTEGER
);
CREATE TABLE rankings (
    demand_id TEXT NOT NULL,
    preference TEXT NOT NULL,
    position INTEGER NOT NULL,
    recipe_id TEXT NOT NULL,
    delta_e REAL NOT NULL,
    unit_cost REAL NOT NULL,
    firing_temperature REAL NOT NULL,
    transparency REAL NOT NULL,
    contains_lead INTEGER NOT NULL,
    defect_rate REAL NOT NULL,
    stock_ok INTEGER NOT NULL,
    status TEXT NOT NULL,
    limiting_reason TEXT,
    evidence_sample_ids_json TEXT NOT NULL,
    evidence_batch_ids_json TEXT NOT NULL,
    PRIMARY KEY (demand_id, preference, position)
);
CREATE TABLE rejections (
    demand_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    recipe_id TEXT NOT NULL,
    limiting_reason TEXT NOT NULL,
    delta_e REAL NOT NULL,
    unit_cost REAL NOT NULL,
    firing_temperature REAL NOT NULL,
    transparency REAL NOT NULL,
    contains_lead INTEGER NOT NULL,
    defect_rate REAL NOT NULL,
    stock_ok INTEGER NOT NULL,
    violated_value_json TEXT NOT NULL,
    limit_value_json TEXT NOT NULL,
    PRIMARY KEY (demand_id, position)
);
CREATE TABLE relaxations (
    demand_id TEXT NOT NULL,
    constraint_name TEXT NOT NULL,
    status TEXT NOT NULL,
    current_value_json TEXT,
    relaxed_value_json TEXT,
    candidate_count INTEGER NOT NULL,
    note TEXT NOT NULL,
    PRIMARY KEY (demand_id, constraint_name)
);
CREATE TABLE overlap (
    demand_id TEXT NOT NULL,
    recipe_id TEXT NOT NULL,
    hue_position INTEGER NOT NULL,
    cost_position INTEGER NOT NULL,
    delta_e REAL NOT NULL,
    unit_cost REAL NOT NULL,
    firing_temperature REAL NOT NULL,
    transparency REAL NOT NULL,
    evidence_sample_ids_json TEXT NOT NULL,
    evidence_batch_ids_json TEXT NOT NULL,
    PRIMARY KEY (demand_id, recipe_id)
);
CREATE TABLE recipe_evidence (
    recipe_id TEXT NOT NULL,
    sample_id TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    selection_rank INTEGER NOT NULL,
    PRIMARY KEY (recipe_id, sample_id)
);
CREATE INDEX idx_rankings_recipe ON rankings(recipe_id);
CREATE INDEX idx_recipe_evidence_sample ON recipe_evidence(sample_id);
"""


def _json(value: Any) -> str:
    return json.dumps(_safe(value), ensure_ascii=False, separators=(",", ":"))


def _safe(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {str(key): _safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe(item) for item in value]
    return value


def _candidate_json(candidate: RankingCandidate) -> dict[str, Any]:
    return {
        "recipe_id": candidate.recipe_id,
        "delta_e": candidate.delta_e,
        "unit_cost": candidate.unit_cost,
        "firing_temperature": candidate.firing_temp,
        "transparency": candidate.transparency,
        "contains_lead": candidate.contains_lead,
        "defect_rate": candidate.defect_rate,
        "stock_ok": candidate.stock_ok,
        "status": "producible",
        "evidence_sample_ids": list(candidate.evidence_sample_ids),
        "evidence_batch_ids": list(candidate.evidence_batch_ids),
    }


def _demand_rankings(
    result: DemandResult,
) -> dict[str, list[dict[str, Any]]]:
    output: dict[str, list[dict[str, Any]]] = {}
    for preference in ("hue", "cost"):
        rows = []
        for position, candidate in enumerate(result.rankings.get(preference, []), 1):
            row = _candidate_json(candidate)
            row["position"] = position
            row["preference"] = preference
            rows.append(row)
        output[preference] = rows
    return output


def _rejection_json(result: DemandResult) -> list[dict[str, Any]]:
    rows = []
    for position, item in enumerate(result.rejections, 1):
        rows.append(
            {
                "position": position,
                "recipe_id": item.recipe_id,
                "delta_e": item.delta_e,
                "unit_cost": item.unit_cost,
                "firing_temperature": item.firing_temp,
                "transparency": item.transparency,
                "contains_lead": item.contains_lead,
                "defect_rate": item.defect_rate,
                "stock_ok": item.stock_ok,
                "status": "not_producible",
                "limiting_reason": item.reason,
                "violated_value": item.violated_value,
                "limit_value": item.limit_value,
            }
        )
    return rows


def _relaxation_json(result: DemandResult) -> list[dict[str, Any]]:
    return [
        {
            "constraint": item.constraint,
            "status": item.status,
            "current_value": item.current_value,
            "relaxed_value": item.relaxed_value,
            "candidate_count": item.candidate_count,
            "note": item.note,
        }
        for item in result.relaxations
    ]


def result_document(result: RunResult) -> dict[str, Any]:
    demands = []
    for item in result.demand_results:
        demand = item.demand
        demands.append(
            {
                "demand_id": demand.demand_id,
                "preference": demand.preference,
                "target": {
                    "l": demand.target_l,
                    "a": demand.target_a,
                    "b": demand.target_b,
                },
                "constraints": {
                    "allowed_delta_e": demand.allowed_delta_e,
                    "cost_cap": demand.cost_cap,
                    "temp_min": demand.temp_min,
                    "temp_max": demand.temp_max,
                    "transparency_requirement": demand.transparency_requirement,
                    "allow_lead": demand.allow_lead,
                    "max_defect_rate": demand.max_defect_rate,
                    "quantity_kg": demand.quantity_kg,
                },
                "feasible_count": item.feasible_count,
                "envelope_count": item.envelope_count,
                "empty_conclusion": item.empty,
                "rankings": _demand_rankings(item),
                "overlap": item.overlap,
                "rejections": _rejection_json(item),
                "relaxations": _relaxation_json(item),
            }
        )
    return {
        "schema_version": 1,
        "run": {
            "elapsed_seconds": result.elapsed_seconds,
            "peak_rss_mib": result.peak_rss_mib,
            "material_count": result.material_count,
            "recipe_count": result.recipe_count,
            "sample_count": result.sample_count,
            "component_rows": result.component_rows,
            "demand_count": len(result.demand_results),
            "source_files": result.source_files,
        },
        "demands": demands,
    }


def _chunks(rows: Iterable[tuple[Any, ...]], size: int = 2000):
    chunk: list[tuple[Any, ...]] = []
    for row in rows:
        chunk.append(row)
        if len(chunk) >= size:
            yield chunk
            chunk = []
    if chunk:
        yield chunk


def write_result_with_batch(
    result: RunResult,
    batch: Any,
    db_path: str | Path,
    json_path: str | Path | None = None,
) -> dict[str, Any]:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    document = result_document(result)
    if json_path is not None:
        json_path = Path(json_path)
        json_path.parent.mkdir(parents=True, exist_ok=True)
        with json_path.open("w", encoding="utf-8") as handle:
            json.dump(_safe(document), handle, ensure_ascii=False, separators=(",", ":"))
            handle.write("\n")
    for candidate in (db_path, Path(f"{db_path}-wal"), Path(f"{db_path}-shm")):
        if candidate.exists():
            candidate.unlink()
    connection = sqlite3.connect(db_path)
    try:
        connection.executescript(SCHEMA)
        connection.executemany(
            "INSERT INTO run_meta(key, value_json) VALUES (?, ?)",
            [
                ("schema_version", _json(1)),
                ("elapsed_seconds", _json(result.elapsed_seconds)),
                ("peak_rss_mib", _json(result.peak_rss_mib)),
                ("source_files", _json(result.source_files)),
            ],
        )

        def recipe_rows():
            colors = batch.colors
            metrics = batch.metrics
            recipes = batch.recipes
            for idx, recipe_id in enumerate(recipes.recipe_ids):
                count = int(colors.evidence_count[idx])
                sample_ids = [
                    colors.sample_ids[int(sample_idx)]
                    for sample_idx in colors.evidence_sample_idx[idx, :count]
                ]
                batch_ids = [
                    colors.batch_ids[int(colors.sample_batch_idx[int(sample_idx)])]
                    for sample_idx in colors.evidence_sample_idx[idx, :count]
                ]
                yield (
                    recipe_id,
                    float(metrics.unit_cost[idx]),
                    float(recipes.firing_temps[idx]),
                    float(colors.transparency[idx]),
                    int(recipes.contains_lead[idx]),
                    float(colors.defect_rate[idx]),
                    float(metrics.stock_coverage[idx]),
                    float(recipes.piece_mass_kg[idx]),
                    float(colors.lightness[idx]),
                    float(colors.a[idx]),
                    float(colors.b[idx]),
                    count,
                    _json({"sample_ids": sample_ids, "batch_ids": batch_ids}),
                )

        for chunk in _chunks(recipe_rows()):
            connection.executemany(
                """
                INSERT INTO recipes(
                    recipe_id, unit_cost, firing_temperature, transparency,
                    contains_lead, defect_rate, stock_coverage, piece_mass_kg,
                    central_l, central_a, central_b, evidence_count, evidence_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                chunk,
            )

        demand_rows = []
        ranking_rows = []
        rejection_rows = []
        relaxation_rows = []
        overlap_rows = []
        evidence_rows = []
        summary = {
            "demand_count": len(result.demand_results),
            "empty_conclusion_count": 0,
            "producible_ranking_rows": 0,
            "rejection_rows": 0,
            "hue_demand_count": 0,
            "cost_demand_count": 0,
            "reason_counts": {},
            "relaxation_status_counts": {},
        }
        for item in result.demand_results:
            demand = item.demand
            summary["empty_conclusion_count"] += int(item.empty)
            summary["hue_demand_count"] += int(demand.preference == "hue")
            summary["cost_demand_count"] += int(demand.preference == "cost")
            demand_rows.append(
                (
                    demand.demand_id,
                    demand.preference,
                    demand.target_l,
                    demand.target_a,
                    demand.target_b,
                    demand.allowed_delta_e,
                    demand.cost_cap,
                    demand.temp_min,
                    demand.temp_max,
                    demand.transparency_requirement,
                    int(demand.allow_lead),
                    demand.max_defect_rate,
                    item.feasible_count,
                    item.envelope_count,
                    int(item.empty),
                )
            )
            for preference in ("hue", "cost"):
                for position, candidate in enumerate(
                    item.rankings.get(preference, []), 1
                ):
                    ranking_rows.append(
                        (
                            demand.demand_id,
                            preference,
                            position,
                            candidate.recipe_id,
                            candidate.delta_e,
                            candidate.unit_cost,
                            candidate.firing_temp,
                            candidate.transparency,
                            int(candidate.contains_lead),
                            candidate.defect_rate,
                            int(candidate.stock_ok),
                            "producible",
                            None,
                            _json(list(candidate.evidence_sample_ids)),
                            _json(list(candidate.evidence_batch_ids)),
                        )
                    )
                    summary["producible_ranking_rows"] += 1
            for position, rejection in enumerate(item.rejections, 1):
                rejection_rows.append(
                    (
                        demand.demand_id,
                        position,
                        rejection.recipe_id,
                        rejection.reason,
                        rejection.delta_e,
                        rejection.unit_cost,
                        rejection.firing_temp,
                        rejection.transparency,
                        int(rejection.contains_lead),
                        rejection.defect_rate,
                        int(rejection.stock_ok),
                        _json(rejection.violated_value),
                        _json(rejection.limit_value),
                    )
                )
                summary["rejection_rows"] += 1
                summary["reason_counts"][rejection.reason] = (
                    summary["reason_counts"].get(rejection.reason, 0) + 1
                )
            for relaxation in item.relaxations:
                relaxation_rows.append(
                    (
                        demand.demand_id,
                        relaxation.constraint,
                        relaxation.status,
                        _json(relaxation.current_value),
                        _json(relaxation.relaxed_value),
                        relaxation.candidate_count,
                        relaxation.note,
                    )
                )
                summary["relaxation_status_counts"][relaxation.status] = (
                    summary["relaxation_status_counts"].get(relaxation.status, 0) + 1
                )
            for overlap in item.overlap:
                overlap_rows.append(
                    (
                        demand.demand_id,
                        overlap["recipe_id"],
                        overlap["hue_position"],
                        overlap["cost_position"],
                        overlap["delta_e"],
                        overlap["unit_cost"],
                        overlap["firing_temp"],
                        overlap["transparency"],
                        _json(overlap["evidence_sample_ids"]),
                        _json(overlap["evidence_batch_ids"]),
                    )
                )
        for idx, recipe_id in enumerate(batch.recipes.recipe_ids):
            count = int(batch.colors.evidence_count[idx])
            if not count:
                continue
            for rank, sample_idx in enumerate(
                batch.colors.evidence_sample_idx[idx, :count], 1
            ):
                sample_id = batch.colors.sample_ids[int(sample_idx)]
                batch_id = batch.colors.batch_ids[
                    int(batch.colors.sample_batch_idx[int(sample_idx)])
                ]
                evidence_rows.append((recipe_id, sample_id, batch_id, rank))

        connection.executemany(
            """
            INSERT INTO demands(
                demand_id, preference, target_l, target_a, target_b,
                allowed_delta_e, cost_cap, temp_min, temp_max,
                transparency_requirement, allow_lead, max_defect_rate,
                feasible_count, envelope_count, empty_conclusion
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            demand_rows,
        )
        for chunk in _chunks(ranking_rows):
            connection.executemany(
                """
                INSERT INTO rankings(
                    demand_id, preference, position, recipe_id, delta_e,
                    unit_cost, firing_temperature, transparency, contains_lead,
                    defect_rate, stock_ok, status, limiting_reason,
                    evidence_sample_ids_json, evidence_batch_ids_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                chunk,
            )
        if rejection_rows:
            for chunk in _chunks(rejection_rows):
                connection.executemany(
                    """
                    INSERT INTO rejections(
                        demand_id, position, recipe_id, limiting_reason, delta_e,
                        unit_cost, firing_temperature, transparency, contains_lead,
                        defect_rate, stock_ok, violated_value_json, limit_value_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    chunk,
                )
        if relaxation_rows:
            connection.executemany(
                """
                INSERT INTO relaxations(
                    demand_id, constraint_name, status, current_value_json,
                    relaxed_value_json, candidate_count, note
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                relaxation_rows,
            )
        if overlap_rows:
            for chunk in _chunks(overlap_rows):
                connection.executemany(
                    """
                    INSERT INTO overlap(
                        demand_id, recipe_id, hue_position, cost_position,
                        delta_e, unit_cost, firing_temperature, transparency,
                        evidence_sample_ids_json, evidence_batch_ids_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    chunk,
                )
        if evidence_rows:
            for chunk in _chunks(evidence_rows):
                connection.executemany(
                    """
                    INSERT INTO recipe_evidence(
                        recipe_id, sample_id, batch_id, selection_rank
                    ) VALUES (?, ?, ?, ?)
                    """,
                    chunk,
                )
        connection.commit()
    finally:
        connection.close()
    return summary
