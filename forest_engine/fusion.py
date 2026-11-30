"""Conservative filter/project fusion planning and node provenance."""

from __future__ import annotations

from typing import Dict, Iterable, List, Optional

from .model import ExprNode, FusionStage, Operator, Plan


def walk_nodes(node: ExprNode) -> Iterable[ExprNode]:
    for arg in node.args:
        yield from walk_nodes(arg)
    yield node


def _operator_nodes(operator: Operator) -> List[ExprNode]:
    if operator.kind == "filter":
        return [operator.predicate] if operator.predicate is not None else []
    if operator.kind == "project":
        return [item.expr for item in operator.outputs]
    if operator.kind == "aggregate":
        return [aggregate.input_expr for aggregate in operator.aggregates]
    return []


def build_fusion_stages(plan: Plan) -> List[FusionStage]:
    """Fuse only a direct filter -> project pair.

    Deliberately avoiding wider fusion ranges keeps an expected-vs-actual
    mismatch attributable to the two participating operators.
    """

    stages: List[FusionStage] = []
    operators = plan.operators
    index = 0
    while index < len(operators):
        operator = operators[index]
        if (
            operator.kind == "filter"
            and index + 1 < len(operators)
            and operators[index + 1].kind == "project"
            and operators[index + 1].input == operator.operator_id
        ):
            project = operators[index + 1]
            nodes: List[str] = []
            for root in _operator_nodes(operator) + _operator_nodes(project):
                for node in walk_nodes(root):
                    if node.node_id not in nodes:
                        nodes.append(node.node_id)
            stage = FusionStage(
                stage_id=f"fused:{operator.operator_id}+{project.operator_id}",
                kind="fused_filter_project",
                operator_ids=(operator.operator_id, project.operator_id),
                covered_node_ids=tuple(nodes),
                filter_operator=operator.operator_id,
                project_operator=project.operator_id,
            )
            stages.append(stage)
            index += 2
            continue
        nodes = []
        for root in _operator_nodes(operator):
            for node in walk_nodes(root):
                if node.node_id not in nodes:
                    nodes.append(node.node_id)
        if operator.kind == "aggregate":
            nodes.extend(aggregate.agg_id for aggregate in operator.aggregates)
        stages.append(
            FusionStage(
                stage_id=operator.operator_id,
                kind=operator.kind,
                operator_ids=(operator.operator_id,),
                covered_node_ids=tuple(nodes),
            )
        )
        index += 1
    return stages


def collect_node_ids(plan: Plan) -> List[str]:
    result: List[str] = []
    for operator in plan.operators:
        for root in _operator_nodes(operator):
            for node in walk_nodes(root):
                if node.node_id not in result:
                    result.append(node.node_id)
        if operator.kind == "aggregate":
            for aggregate in operator.aggregates:
                if aggregate.agg_id not in result:
                    result.append(aggregate.agg_id)
    return result


def stage_for_node(plan: Plan, stages: List[FusionStage], node_id: str) -> Dict[str, str]:
    for stage in stages:
        if node_id in stage.covered_node_ids:
            operator_id = stage.operator_ids[0]
            role = stage.kind
            if stage.kind == "fused_filter_project":
                for operator in plan.operators:
                    if operator.operator_id == stage.filter_operator:
                        filter_ids = {
                            node.node_id
                            for root in _operator_nodes(operator)
                            for node in walk_nodes(root)
                        }
                        if node_id in filter_ids:
                            role = "fused_filter"
                            operator_id = stage.filter_operator
                            break
                    if operator.operator_id == stage.project_operator:
                        project_ids = {
                            node.node_id
                            for root in _operator_nodes(operator)
                            for node in walk_nodes(root)
                        }
                        if node_id in project_ids:
                            role = "fused_project"
                            operator_id = stage.project_operator
                            break
            return {
                "stage": stage.stage_id,
                "stage_kind": "fused_filter_project"
                if stage.kind == "fused_filter_project"
                else stage.kind,
                "operator_id": operator_id,
                "role": role,
            }
    return {
        "stage": "unassigned",
        "stage_kind": "unassigned",
        "operator_id": "",
        "role": "unassigned",
    }


def build_fusion_mapping(
    plan: Plan,
    stages: List[FusionStage],
    node_evaluations: Dict[str, int],
    batch_counts: Optional[List[Dict[str, int]]] = None,
) -> Dict:
    node_order = collect_node_ids(plan)
    stage_rows = []
    for stage in stages:
        stage_rows.append(
            {
                "stage_id": stage.stage_id,
                "kind": stage.kind,
                "operator_ids": list(stage.operator_ids),
                "covered_node_ids": list(stage.covered_node_ids),
                "filter_operator": stage.filter_operator,
                "project_operator": stage.project_operator,
            }
        )

    node_ledger = []
    for node_id in node_order:
        location = stage_for_node(plan, stages, node_id)
        row = {
            "node_id": node_id,
            "evaluation_count": int(node_evaluations.get(node_id, 0)),
            "stage": location["stage"],
            "stage_kind": location["stage_kind"],
            "operator_id": location["operator_id"],
            "role": location["role"],
        }
        if batch_counts is not None:
            row["batch_evaluations"] = [
                {
                    "batch_index": index + 1,
                    "evaluation_count": int(counts.get(node_id, 0)),
                }
                for index, counts in enumerate(batch_counts)
            ]
        node_ledger.append(row)

    fused_products = []
    for stage in stages:
        if stage.kind != "fused_filter_project":
            continue
        fused_products.append(
            {
                "fusion_id": stage.stage_id,
                "source_operators": list(stage.operator_ids),
                "covered_node_ids": list(stage.covered_node_ids),
                "nodes": [
                    row
                    for row in node_ledger
                    if row["node_id"] in stage.covered_node_ids
                ],
            }
        )

    return {
        "plan_id": plan.plan_id,
        "fusion_policy": "only_direct_filter_then_project_pairs",
        "stages": stage_rows,
        "fused_products": fused_products,
        "node_ledger": node_ledger,
        "covered_node_count": len(node_order),
    }
