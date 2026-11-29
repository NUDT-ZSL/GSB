from __future__ import annotations

import itertools
from collections import Counter
from typing import Any, Iterable

from .io_utils import parse_timestamp

TABLE_ORDER = ("C", "D", "W", "R")
TABLE_LABELS = {
    "C": "centers",
    "D": "dispatch_records",
    "W": "waybill_paths",
    "R": "routes",
}
EDGES: dict[frozenset[str], tuple[str, str, str]] = {
    frozenset(("D", "W")): ("join_key", "join_key", "D.waybill_no+node_seq+center_code = W.waybill_no+node_seq+center_code"),
    frozenset(("W", "R")): ("route_id", "route_id", "W.route_id = R.route_id"),
    frozenset(("D", "C")): ("center_code", "center_code", "D.center_code = C.center_code"),
}


def _number(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _looks_numeric(field: str) -> bool:
    return field in {"actual_mileage", "planned_mileage", "node_seq"}


def _looks_timestamp(field: str) -> bool:
    return field in {"dispatch_time", "arrival_time", "departure_time"}


def column_summary(rows: list[dict[str, Any]], field: str) -> dict[str, Any]:
    values = [row.get(field, "") for row in rows]
    non_null = [value for value in values if value is not None and value != ""]
    distinct = len({str(value) for value in non_null})
    summary: dict[str, Any] = {
        "null_count": len(values) - len(non_null),
        "distinct_count": distinct,
        "top_values": [
            {"value": value, "count": count}
            for value, count in Counter(str(value) for value in non_null).most_common(5)
        ],
    }
    if _looks_numeric(field):
        numbers = [_number(value) for value in non_null]
        numeric = [value for value in numbers if value is not None]
        if numeric:
            summary.update(
                {
                    "min": min(numeric),
                    "max": max(numeric),
                    "mean": sum(numeric) / len(numeric),
                }
            )
    elif _looks_timestamp(field):
        timestamps = [parse_timestamp(str(value)) for value in non_null]
        if timestamps:
            summary.update(
                {
                    "min": min(timestamps).isoformat(),
                    "max": max(timestamps).isoformat(),
                }
            )
    return summary


def table_statistics(
    raw_tables: dict[str, list[dict[str, str]]],
    filtered_counts: dict[str, int],
    selection_basis: dict[str, str],
    join_keys: dict[str, dict[str, int]],
) -> dict[str, Any]:
    output: dict[str, Any] = {"tables": {}}
    for table in TABLE_ORDER:
        rows = raw_tables[table]
        fields = sorted({field for row in rows for field in row})
        filtered_count = filtered_counts[table]
        output["tables"][TABLE_LABELS[table]] = {
            "row_count": len(rows),
            "filtered_row_count": filtered_count,
            "single_table_selection_rate": (
                filtered_count / len(rows) if rows else 0.0
            ),
            "selection_basis": selection_basis[table],
            "join_key_ndv": join_keys.get(table, {}),
            "columns": {field: column_summary(rows, field) for field in fields},
        }
    return output


def _ndv(rows: list[dict[str, Any]], field: str) -> int:
    return len({row.get(field, "") for row in rows})


def _base_ndvs(tables: dict[str, list[dict[str, Any]]]) -> dict[str, dict[str, int]]:
    return {
        "C": {"center_code": _ndv(tables["C"], "center_code")},
        "D": {
            "join_key": _ndv(tables["D"], "join_key"),
            "center_code": _ndv(tables["D"], "center_code"),
            "dispatch_route_id": _ndv(tables["D"], "dispatch_route_id"),
        },
        "W": {
            "join_key": _ndv(tables["W"], "join_key"),
            "route_id": _ndv(tables["W"], "route_id"),
        },
        "R": {"route_id": _ndv(tables["R"], "route_id")},
    }


def _find_edge(table: str, joined: set[str]) -> tuple[str, str, str, str] | None:
    for existing in joined:
        edge = EDGES.get(frozenset((existing, table)))
        if edge:
            left_field, right_field, predicate = edge
            return existing, left_field, right_field, predicate
    return None


def _tree_label(order: tuple[str, ...]) -> str:
    label = order[0]
    for table in order[1:]:
        label = f"({label} join {table})"
    return label


def _nested_tree(order: tuple[str, ...]) -> dict[str, Any]:
    tree: dict[str, Any] = {"table": TABLE_LABELS[order[0]]}
    for table in order[1:]:
        tree = {
            "left": tree,
            "right": {"table": TABLE_LABELS[table]},
            "join": TABLE_LABELS[table],
        }
    return tree


def estimate_candidates(
    tables: dict[str, list[dict[str, Any]]],
    max_intermediate_rows: int,
) -> dict[str, Any]:
    base_rows = {table: len(rows) for table, rows in tables.items()}
    base_ndvs = _base_ndvs(tables)
    candidates: list[dict[str, Any]] = []

    for order in itertools.permutations(TABLE_ORDER):
        nodes: list[dict[str, Any]] = []
        joined: set[str] = set()
        current_rows = 0
        current_ndvs: dict[str, int] = {}
        total_cost = 0.0
        valid = True
        invalid_reason = ""
        for index, table in enumerate(order):
            if index == 0:
                current_rows = base_rows[table]
                current_ndvs = dict(base_ndvs[table])
                joined.add(table)
                node_cost = current_rows * 0.01
                total_cost += node_cost
                nodes.append(
                    {
                        "step": index + 1,
                        "added_table": TABLE_LABELS[table],
                        "joined_tables": [TABLE_LABELS[item] for item in order[: index + 1]],
                        "predicate": "base filter only",
                        "estimated_rows": current_rows,
                        "estimated_selectivity": 1.0,
                        "basis": (
                            f"scan filtered {TABLE_LABELS[table]} rows = "
                            f"{base_rows[table]}; selection rate applied at scan"
                        ),
                        "cost": {"scan": round(node_cost, 6)},
                    }
                )
                continue

            edge = _find_edge(table, joined)
            if edge is None:
                valid = False
                invalid_reason = f"{TABLE_LABELS[table]} has no join predicate to the current tree"
                break
            _, left_field, right_field, predicate = edge
            next_rows = base_rows[table]
            left_ndv = max(current_ndvs.get(left_field, 1), 1)
            right_ndv = max(base_ndvs[table].get(right_field, 1), 1)
            join_denominator = max(left_ndv, right_ndv)
            selectivity = next_rows / join_denominator
            estimated_rows = max(0, int(round(current_rows * selectivity)))
            scan_cost = next_rows * 0.01
            build_cost = next_rows * 0.02
            probe_cost = current_rows * 0.03
            emit_cost = estimated_rows * 0.04
            spill_rows = max(0, estimated_rows - max_intermediate_rows)
            spill_cost = spill_rows * 0.10
            node_cost = scan_cost + build_cost + probe_cost + emit_cost + spill_cost
            total_cost += node_cost
            nodes.append(
                {
                    "step": index + 1,
                    "added_table": TABLE_LABELS[table],
                    "joined_tables": [TABLE_LABELS[item] for item in order[: index + 1]],
                    "predicate": predicate,
                    "estimated_rows": estimated_rows,
                    "estimated_selectivity": round(selectivity, 6),
                    "basis": (
                        f"{TABLE_LABELS[table]}.filtered={next_rows}; "
                        f"estimate={current_rows}*{next_rows}/max({left_ndv},{right_ndv})="
                        f"{estimated_rows}; NDV derived from {left_field}/{right_field}"
                    ),
                    "cost": {
                        "scan": round(scan_cost, 6),
                        "hash_build": round(build_cost, 6),
                        "probe": round(probe_cost, 6),
                        "emit": round(emit_cost, 6),
                        "spill": round(spill_cost, 6),
                        "subtotal": round(node_cost, 6),
                    },
                }
            )
            current_rows = estimated_rows
            for field, value in base_ndvs[table].items():
                current_ndvs[field] = max(current_ndvs.get(field, 0), value)
            joined.add(table)

        candidate = {
            "order": list(order),
            "order_label": " -> ".join(TABLE_LABELS[table] for table in order),
            "tree_label": _tree_label(order),
            "tree": _nested_tree(order),
            "nodes": nodes,
            "estimated_final_rows": current_rows if valid else None,
            "total_cost": round(total_cost, 6) if valid else None,
            "valid": valid,
            "status": "candidate" if valid else "eliminated",
            "eliminated_reason": invalid_reason,
        }
        candidates.append(candidate)

    valid_candidates = [candidate for candidate in candidates if candidate["valid"]]
    selected = min(
        valid_candidates,
        key=lambda candidate: (
            candidate["total_cost"],
            candidate["estimated_final_rows"],
            candidate["order"],
        ),
    )
    selected["status"] = "selected"
    selected["selection_reason"] = (
        "minimum decomposed cost; ties broken by estimated final rows then table order"
    )
    for candidate in candidates:
        if candidate is selected or not candidate["valid"]:
            continue
        cost_gap = candidate["total_cost"] - selected["total_cost"]
        candidate["eliminated_reason"] = (
            f"总代价 {candidate['total_cost']:.3f} 高于选定方案 "
            f"{selected['total_cost']:.3f}，差额 {cost_gap:.3f}"
        )
    selected_order = tuple(selected["order"])

    return {
        "cost_model": {
            "scan": "0.01 per filtered row",
            "hash_build": "0.02 per newly scanned row",
            "probe": "0.03 per current intermediate row",
            "emit": "0.04 per estimated output row",
            "spill": "0.10 per estimated row above max_intermediate_rows",
        },
        "max_intermediate_rows": max_intermediate_rows,
        "base_filtered_rows": base_rows,
        "base_join_key_ndv": base_ndvs,
        "candidate_count": len(candidates),
        "valid_candidate_count": len(valid_candidates),
        "selected_order": list(selected_order),
        "selected_order_label": selected["order_label"],
        "selected_tree": selected["tree"],
        "selected_cost": selected["total_cost"],
        "selected_estimated_rows": selected["estimated_final_rows"],
        "selected_reason": selected["selection_reason"],
        "candidates": candidates,
    }


def execute_join_order(
    tables: dict[str, list[dict[str, Any]]],
    order: Iterable[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    order = tuple(order)
    if not order:
        return [], []
    current = [dict(row) for row in tables[order[0]]]
    joined = {order[0]}
    stage_counts = [
        {
            "step": 1,
            "added_table": TABLE_LABELS[order[0]],
            "joined_tables": [TABLE_LABELS[order[0]]],
            "actual_rows": len(current),
            "predicate": "base filter only",
        }
    ]
    for index, table in enumerate(order[1:], start=2):
        edge = _find_edge(table, joined)
        if edge is None:
            raise ValueError(f"invalid join order at {table}: no predicate")
        _, left_field, right_field, predicate = edge
        next_rows = tables[table]
        hash_table: dict[Any, list[dict[str, Any]]] = {}
        for row in next_rows:
            hash_table.setdefault(row.get(right_field, ""), []).append(row)
        merged: list[dict[str, Any]] = []
        for left in current:
            for right in hash_table.get(left.get(left_field, ""), []):
                combined = dict(left)
                for field, value in right.items():
                    if field not in combined:
                        combined[field] = value
                    elif combined[field] != value and field not in {
                        left_field,
                        right_field,
                        "join_key",
                        "center_code",
                        "route_id",
                    }:
                        combined.setdefault("_join_conflicts", []).append(field)
                merged.append(combined)
        current = merged
        joined.add(table)
        stage_counts.append(
            {
                "step": index,
                "added_table": TABLE_LABELS[table],
                "joined_tables": [TABLE_LABELS[item] for item in order[:index]],
                "actual_rows": len(current),
                "predicate": predicate,
            }
        )
    return current, stage_counts


def reconcile_estimates(
    join_decision: dict[str, Any],
    actual_stages: list[dict[str, Any]],
    relative_tolerance: float,
) -> list[dict[str, Any]]:
    selected = next(
        candidate
        for candidate in join_decision["candidates"]
        if candidate["status"] == "selected"
    )
    reconciliation: list[dict[str, Any]] = []
    for estimated, actual in zip(selected["nodes"], actual_stages):
        estimate = int(estimated["estimated_rows"])
        observed = int(actual["actual_rows"])
        difference = observed - estimate
        relative = abs(difference) / observed if observed else 0.0
        reconciliation.append(
            {
                "step": actual["step"],
                "added_table": actual["added_table"],
                "predicate": actual["predicate"],
                "estimated_rows": estimate,
                "actual_rows": observed,
                "difference": difference,
                "absolute_difference": abs(difference),
                "relative_error": relative,
                "tolerance": relative_tolerance,
                "within_tolerance": relative <= relative_tolerance,
                "basis": estimated["basis"],
            }
        )
    return reconciliation
