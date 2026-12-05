"""Turn-by-turn assembly engine, incremental loads, ledger and diagnostics."""

from __future__ import annotations

from typing import Any

from .collapse import analyze_collapse, edge_view
from .errors import PlannerError
from .models import Edge, Scenario
from .physics import (
    LOAD_COMPARE_ABS_TOL,
    LOAD_COMPARE_REL_TOL,
    compute_loads,
    has_base_path,
    loads_match,
    transitive_dependents,
    undirected_component_closure,
)


class AssemblyState:
    """Mutable active assembly state carried across turns."""

    def __init__(self, scenario: Scenario):
        self.active_component_ids: set[str] = set(scenario.initial_active_ids)
        self.edges: dict[str, Edge] = {edge.id: edge for edge in scenario.edges}
        self.edge_records: dict[str, dict[str, Any]] = {
            edge.id: {"edge": edge, "status": "active", "updated_turn": 0, "reason": "initial_assembly"}
            for edge in scenario.edges
        }
        self.last_loads: dict[str, float] = compute_loads(scenario, self.active_component_ids, self.edges)
        self.collapsed_component_ids: set[str] = set()
        self.removed_component_ids: set[str] = set()


class PlannerEngine:
    def __init__(self, scenario: Scenario):
        self.scenario = scenario
        self.state = AssemblyState(scenario)
        self.turn_events: list[dict[str, Any]] = []

    def run(self) -> dict[str, Any]:
        initial_overload, initial_unsupported, initial_collapse, initial_updates = analyze_collapse(
            self.scenario,
            self.state.active_component_ids,
            self.state.edges,
            self.state.last_loads,
            [],
            dict(self.state.edges),
        )
        initial_collapsed = self._settle_collapse(initial_collapse, initial_updates, 0)
        initial_rows = self.build_load_rows(self.state.last_loads, initial_overload, initial_unsupported)
        initial_diagnostic = self.build_diagnostic(
            0,
            "initial",
            initial_rows,
            initial_overload,
            initial_unsupported,
            initial_collapse,
            [],
            initial_collapsed,
        )

        ledger: list[dict[str, Any]] = []
        diagnostics: list[dict[str, Any]] = [initial_diagnostic]
        instruction_count = 0
        accepted_count = 0
        rejected_count = 0
        overload_turns: list[int] = []
        collapse_turns: list[int] = []

        for turn_index, turn in enumerate(self.scenario.turns, start=1):
            entry, diagnostic = self.run_turn(turn, turn_index)
            ledger.append(entry)
            diagnostics.append(diagnostic)
            instruction_count += entry["instruction_count"]
            accepted_count += entry["accepted_count"]
            rejected_count += entry["rejected_count"]
            if entry["overload_list"]:
                overload_turns.append(turn_index)
            if entry["collapse"]["occurred"]:
                collapse_turns.append(turn_index)

        summary = {
            "turn_count": len(ledger),
            "instruction_count": instruction_count,
            "accepted_instruction_count": accepted_count,
            "rejected_instruction_count": rejected_count,
            "overload_turn_indexes": overload_turns,
            "collapse_turn_indexes": collapse_turns,
            "final_active_component_ids": sorted(self.state.active_component_ids),
            "cumulative_collapsed_component_ids": sorted(self.state.collapsed_component_ids),
            "removed_component_ids": sorted(self.state.removed_component_ids),
        }
        return {
            "report_type": "exhibit_stand_planner_run",
            "schema_version": "1.0",
            "program": "stand_planner",
            "seed": self.scenario.seed,
            "load_tolerance": {
                "relative": LOAD_COMPARE_REL_TOL,
                "absolute": LOAD_COMPARE_ABS_TOL,
                "rule": "math.isclose(force_a, force_b, rel_tol=1e-9, abs_tol=1e-12)",
            },
            "summary": summary,
            "initial_view": initial_diagnostic,
            "ledger": ledger,
            "diagnostics": diagnostics,
        }

    def run_turn(self, turn: dict[str, Any], turn_index: int) -> tuple[dict[str, Any], dict[str, Any]]:
        self.turn_events = []
        turn_label = turn.get("turn", turn_index)
        baseline_loads = dict(self.state.last_loads)
        start_edges = dict(self.state.edges)

        instruction_results: list[dict[str, Any]] = []
        affected_union: set[str] = set()
        affected_edge_union: set[str] = set()

        for instruction in turn["instructions"]:
            closure, before_edge_ids = self.mutation_trace(instruction)
            result = self.apply_instruction(instruction, turn_index)
            result["seq"] = instruction["seq"]
            result["op"] = instruction["op"]
            result["instruction"] = instruction["raw"]
            if result["accepted"]:
                affected_nodes = sorted(closure)
                affected_edges = sorted(
                    before_edge_ids
                    | set(result.get("created_edge_ids", []))
                    | set(result.get("removed_edge_ids", []))
                )
                affected_union.update(closure)
                affected_edge_union.update(affected_edges)
            else:
                affected_nodes = []
                affected_edges = []
            result["affected_component_ids"] = affected_nodes
            result["affected_edge_ids"] = affected_edges
            instruction_results.append(result)

        active_before_collapse = set(self.state.active_component_ids)
        incremental_loads: dict[str, float] = {
            cid: baseline_loads[cid] for cid in active_before_collapse if cid in baseline_loads
        }
        recomputed_loads = compute_loads(
            self.scenario,
            active_before_collapse,
            self.state.edges,
            target_component_ids=affected_union,
        )
        incremental_loads.update(recomputed_loads)
        full_loads = compute_loads(self.scenario, active_before_collapse, self.state.edges)
        for cid in active_before_collapse:
            incremental_loads.setdefault(cid, full_loads[cid])

        check = loads_match(incremental_loads, full_loads, active_before_collapse)
        if not check["matched"]:
            raise PlannerError(
                f"回合 {turn_index} 增量重算与全量重算不一致: max_abs_diff={check['max_abs_diff']}"
            )
        loads = {cid: incremental_loads[cid] for cid in sorted(active_before_collapse)}

        cut_events = [event for event in self.turn_events if event["type"] == "cut_edge"]
        overload_list, unsupported_list, collapse, edge_status_updates = analyze_collapse(
            self.scenario,
            active_before_collapse,
            self.state.edges,
            loads,
            cut_events,
            start_edges,
        )

        for edge_id, status, reason in edge_status_updates:
            record = self.state.edge_records.get(edge_id)
            if record is not None:
                record["status"] = status
                record["updated_turn"] = turn_index
                record["reason"] = reason

        collapsed_ids = self._settle_collapse(collapse, edge_status_updates, turn_index)
        load_rows = self.build_load_rows(loads, overload_list, unsupported_list)

        diagnostic = self.build_diagnostic(
            turn_index,
            turn_label,
            load_rows,
            overload_list,
            unsupported_list,
            collapse,
            instruction_results,
            collapsed_ids,
        )

        recomputed_ids = sorted(cid for cid in affected_union if cid in loads)
        reused_ids = sorted(cid for cid in loads if cid not in affected_union)
        ledger_entry = {
            "turn": turn_label,
            "turn_index": turn_index,
            "instruction_count": len(instruction_results),
            "accepted_count": sum(1 for item in instruction_results if item["accepted"]),
            "rejected_count": sum(1 for item in instruction_results if not item["accepted"]),
            "instructions": [item["instruction"] for item in instruction_results],
            "instruction_results": instruction_results,
            "component_loads": load_rows,
            "overload_list": overload_list,
            "unsupported_list": unsupported_list,
            "collapse": collapse,
            "incremental": {
                "method": "undirected_support_connected_component",
                "tolerance": check["relative_tolerance"],
                "absolute_tolerance": check["absolute_tolerance"],
                "affected_component_ids": sorted(affected_union),
                "recomputed_component_ids": recomputed_ids,
                "reused_component_ids": reused_ids,
                "affected_edge_ids": sorted(affected_edge_union),
                "reuse_basis": (
                    "未与本次加建/拆除通过构件间支撑边形成无向连通闭包；指令未修改其任何载荷边，"
                    "且支撑图不存在跨闭包载荷路径，因此复用该构件上回合末受力与判定。"
                ),
                "check": check,
            },
            "state_after_turn": {
                "active_component_ids": sorted(self.state.active_component_ids),
                "active_edge_ids": sorted(self.state.edges),
                "collapsed_component_ids_this_turn": sorted(collapsed_ids),
                "cumulative_collapsed_component_ids": sorted(self.state.collapsed_component_ids),
                "removed_component_ids": sorted(self.state.removed_component_ids),
            },
        }
        return ledger_entry, diagnostic

    def mutation_trace(self, instruction: dict[str, Any]) -> tuple[set[str], set[str]]:
        op = instruction["op"]
        if op == "add":
            nodes = {str(instruction["component_id"])}
            for attachment in instruction.get("attachments", []):
                if attachment.get("attachment_type") == "connection" and attachment.get("lower_component_id"):
                    nodes.add(str(attachment["lower_component_id"]))
            closure = undirected_component_closure(nodes, self.state.edges) | nodes
        elif op == "remove":
            target = str(instruction["component_id"])
            closure = undirected_component_closure({target}, self.state.edges) | {target}
        else:
            edge = self.state.edges.get(str(instruction.get("edge_id")))
            starts: set[str] = set()
            if edge is not None:
                starts.add(edge.source_component_id)
                if edge.kind == "component_connection" and edge.target_component_id:
                    starts.add(edge.target_component_id)
            closure = undirected_component_closure(starts, self.state.edges) | starts
        edge_ids = {
            edge.id
            for edge in self.state.edges.values()
            if edge.source_component_id in closure
            or (edge.kind == "component_connection" and edge.target_component_id in closure)
        }
        return closure, edge_ids

    def apply_instruction(self, instruction: dict[str, Any], turn_index: int) -> dict[str, Any]:
        if instruction["op"] == "add":
            return self.apply_add(instruction, turn_index)
        if instruction["op"] == "remove":
            return self.apply_remove(instruction, turn_index)
        return self.apply_cut_edge(instruction, turn_index)

    def apply_add(self, instruction: dict[str, Any], turn_index: int) -> dict[str, Any]:
        cid = str(instruction["component_id"])
        spec = self.scenario.components[cid]
        if cid in self.state.active_component_ids:
            return self._reject(
                "E_ALREADY_ACTIVE",
                f"构件 {cid} 已在当前装配状态中，不能重复加建",
                component_id=cid,
                field_path="instructions[].component_id",
            )

        planned_edges: list[Edge] = []
        created_edge_ids: list[str] = []
        for attachment_index, attachment in enumerate(instruction.get("attachments", [])):
            own_port = spec.interface(attachment.get("component_interface_id"))
            if own_port is None:
                return self._reject(
                    "E_INTERFACE",
                    f"加建构件 {cid} 缺少指定接口 {attachment.get('component_interface_id')}",
                    component_id=cid,
                    interface_id=attachment.get("component_interface_id"),
                    field_path=f"attachments[{attachment_index}].component_interface_id",
                )
            edge_id = attachment.get("edge_id") or f"AUTO-T{turn_index}-S{instruction['seq']}-A{attachment_index + 1}"
            if edge_id in self.state.edges or edge_id in self.state.edge_records:
                return self._reject(
                    "E_DUPLICATE_EDGE",
                    f"连接边标识 {edge_id} 已存在",
                    component_id=cid,
                    interface_id=own_port.id,
                    field_path=f"attachments[{attachment_index}].edge_id",
                )
            requested_type = attachment.get("interface_type")
            if attachment.get("attachment_type") == "connection":
                anchor_id = str(attachment["lower_component_id"])
                anchor_spec = self.scenario.components.get(anchor_id)
                if anchor_spec is None:
                    return self._reject("E_SCHEMA", f"锚定构件 {anchor_id} 不存在", component_id=cid)
                if anchor_id not in self.state.active_component_ids:
                    return self._reject(
                        "E_UNSUPPORTED",
                        f"锚定构件 {anchor_id} 当前不在装配状态，无法提供支撑位置",
                        component_id=cid,
                        interface_id=attachment.get("lower_interface_id"),
                        field_path=f"attachments[{attachment_index}].lower_component_id",
                    )
                anchor_port = anchor_spec.interface(attachment.get("lower_interface_id"))
                if anchor_port is None:
                    return self._reject(
                        "E_INTERFACE",
                        f"锚定构件 {anchor_id} 缺少接口 {attachment.get('lower_interface_id')}",
                        component_id=anchor_id,
                        interface_id=attachment.get("lower_interface_id"),
                    )
                if spec.level <= anchor_spec.level:
                    return self._reject(
                        "E_INTERFACE",
                        f"加建层级 {spec.level} 必须高于锚定构件 {anchor_id} 的层级 {anchor_spec.level}",
                        component_id=cid,
                        interface_id=own_port.id,
                        field_path=f"attachments[{attachment_index}]",
                    )
                if not self._types_match(own_port.interface_type, anchor_port.interface_type, requested_type):
                    return self._reject(
                        "E_INTERFACE",
                        (
                            f"接口类型不兼容: {cid}.{own_port.id}={own_port.interface_type!r} "
                            f"与 {anchor_id}.{anchor_port.id}={anchor_port.interface_type!r}"
                        ),
                        component_id=cid,
                        interface_id=own_port.id,
                        field_path=f"attachments[{attachment_index}].interface_type",
                    )
                if self._interface_occupied("component", anchor_id, anchor_port.id):
                    return self._reject(
                        "E_INTERFACE",
                        f"锚定接口 {anchor_id}.{anchor_port.id} 已被活动连接占用",
                        component_id=cid,
                        interface_id=anchor_port.id,
                        field_path=f"attachments[{attachment_index}].lower_interface_id",
                    )
                if not has_base_path(anchor_id, self.state.edges.values()):
                    return self._reject(
                        "E_UNSUPPORTED",
                        f"锚定构件 {anchor_id} 的底座支撑路径不可用",
                        component_id=cid,
                        interface_id=anchor_port.id,
                        field_path=f"attachments[{attachment_index}].lower_component_id",
                    )
                planned_edges.append(
                    Edge(
                        id=edge_id,
                        kind="component_connection",
                        interface_type=requested_type or own_port.interface_type,
                        source_component_id=cid,
                        source_interface_id=own_port.id,
                        target_component_id=anchor_id,
                        target_interface_id=anchor_port.id,
                        allocation_weight=attachment.get("allocation_weight"),
                    )
                )
            else:
                support_id = str(attachment["support_id"])
                support = self.scenario.supports.get(support_id)
                if support is None:
                    return self._reject("E_SCHEMA", f"底座支撑点 {support_id} 不存在", component_id=cid)
                base_interface_id = attachment.get("base_interface_id") or support.interface_id
                if not self._types_match(own_port.interface_type, support.interface_type, requested_type):
                    return self._reject(
                        "E_INTERFACE",
                        (
                            f"接口类型不兼容: {cid}.{own_port.id}={own_port.interface_type!r} "
                            f"与底座 {support_id}.{base_interface_id}={support.interface_type!r}"
                        ),
                        component_id=cid,
                        interface_id=own_port.id,
                        field_path=f"attachments[{attachment_index}].component_interface_id",
                    )
                if self._interface_occupied("support", support_id, str(base_interface_id)):
                    return self._reject(
                        "E_INTERFACE",
                        f"底座接口 {support_id}.{base_interface_id} 已被活动接触占用",
                        component_id=cid,
                        interface_id=str(base_interface_id),
                        field_path=f"attachments[{attachment_index}].support_id",
                    )
                planned_edges.append(
                    Edge(
                        id=edge_id,
                        kind="support_contact",
                        interface_type=requested_type or own_port.interface_type,
                        source_component_id=cid,
                        source_interface_id=own_port.id,
                        target_support_id=support_id,
                        target_interface_id=str(base_interface_id),
                        allocation_weight=attachment.get("allocation_weight"),
                    )
                )
            created_edge_ids.append(edge_id)

        self.state.active_component_ids.add(cid)
        for edge in planned_edges:
            self.state.edges[edge.id] = edge
            self.state.edge_records[edge.id] = {
                "edge": edge,
                "status": "active",
                "updated_turn": turn_index,
                "reason": f"added_by_seq_{instruction['seq']}",
            }
        return self._accept(
            f"已加建构件 {cid}，并建立 {len(planned_edges)} 条相容支撑连接",
            component_id=cid,
            created_edge_ids=created_edge_ids,
        )

    def apply_remove(self, instruction: dict[str, Any], turn_index: int) -> dict[str, Any]:
        cid = str(instruction["component_id"])
        if cid not in self.state.active_component_ids:
            return self._reject(
                "E_NOT_ACTIVE",
                f"构件 {cid} 当前未装配或已在倒塌/拆除后移除",
                component_id=cid,
                field_path="component_id",
            )
        dependents = transitive_dependents(cid, self.state.active_component_ids, self.state.edges.values())
        if dependents:
            return self._reject(
                "E_HAS_DEPENDENT",
                f"构件 {cid} 仍有上层依赖构件: {', '.join(sorted(dependents))}",
                component_id=cid,
                dependent_component_ids=sorted(dependents),
                field_path="component_id",
            )

        removed_edge_ids: list[str] = []
        for edge in list(self.state.edges.values()):
            if edge.source_component_id == cid or edge.target_component_id == cid:
                self.state.edges.pop(edge.id, None)
                record = self.state.edge_records.get(edge.id)
                if record is not None:
                    record["status"] = "removed_with_component"
                    record["updated_turn"] = turn_index
                    record["reason"] = f"remove_component:{cid}:seq:{instruction['seq']}"
                removed_edge_ids.append(edge.id)
        self.state.active_component_ids.discard(cid)
        self.state.removed_component_ids.add(cid)
        return self._accept(
            f"已拆除构件 {cid}，解绑 {len(removed_edge_ids)} 条边",
            component_id=cid,
            removed_edge_ids=sorted(removed_edge_ids),
        )

    def apply_cut_edge(self, instruction: dict[str, Any], turn_index: int) -> dict[str, Any]:
        edge_id = str(instruction["edge_id"])
        edge = self.state.edges.get(edge_id)
        if edge is None:
            return self._reject(
                "E_EDGE_NOT_FOUND",
                f"活动装配图中不存在可切断的边 {edge_id}",
                edge_id=edge_id,
                field_path="edge_id",
            )
        self.state.edges.pop(edge_id)
        record = self.state.edge_records.get(edge_id)
        if record is not None:
            record["status"] = "cut_by_command"
            record["updated_turn"] = turn_index
            record["reason"] = f"cut_by_seq_{instruction['seq']}"
        self.turn_events.append({"type": "cut_edge", "edge": edge, "seq": instruction["seq"]})
        return self._accept(
            f"已切断支撑/接口边 {edge_id}（{edge.kind}）",
            edge_id=edge_id,
            removed_edge_ids=[edge_id],
        )

    def build_load_rows(
        self,
        loads: dict[str, float],
        overload_list: list[dict[str, Any]],
        unsupported_list: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        overload_by_id = {item["component_id"]: item for item in overload_list}
        unsupported_ids = {item["component_id"] for item in unsupported_list}
        rows: list[dict[str, Any]] = []
        for cid in sorted(loads):
            spec = self.scenario.components[cid]
            force = float(loads[cid])
            ratio = force / spec.load_capacity
            overloaded = cid in overload_by_id
            unsupported = cid in unsupported_ids
            if overloaded:
                load_state = "overloaded"
            elif unsupported:
                load_state = "unsupported"
            else:
                load_state = "stable"
            rows.append(
                {
                    "component_id": cid,
                    "name": spec.name,
                    "level": spec.level,
                    "self_weight": spec.self_weight,
                    "load_capacity": spec.load_capacity,
                    "allocation_weight": spec.allocation_weight,
                    "interface_type": spec.interface_type,
                    "actual_force": force,
                    "load_ratio": ratio,
                    "utilization_percent": ratio * 100.0,
                    "overloaded": overloaded,
                    "unsupported": unsupported,
                    "load_state": load_state,
                    "critical_interface_id": overload_by_id.get(cid, {}).get("critical_interface_id"),
                }
            )
        return rows

    def build_diagnostic(
        self,
        turn_index: int,
        turn_label: Any,
        load_rows: list[dict[str, Any]],
        overload_list: list[dict[str, Any]],
        unsupported_list: list[dict[str, Any]],
        collapse: dict[str, Any],
        instruction_results: list[dict[str, Any]],
        current_collapsed_ids: set[str],
    ) -> dict[str, Any]:
        row_by_id = {row["component_id"]: row for row in load_rows}
        order_by_id = {item["component_id"]: item["order"] for item in collapse["sequence"]}
        nodes: list[dict[str, Any]] = []
        for cid, spec in sorted(self.scenario.components.items(), key=lambda item: (item[1].level, item[0])):
            row = row_by_id.get(cid)
            collapse_order = order_by_id.get(cid)
            if row is not None:
                assembly_status = "collapsed_this_turn" if collapse_order is not None else "assembled"
                node = {
                    "component_id": cid,
                    "name": spec.name,
                    "level": spec.level,
                    "interface_type": spec.interface_type,
                    "allocation_weight": spec.allocation_weight,
                    "assembly_status": assembly_status,
                    "actual_force": row["actual_force"],
                    "load_capacity": row["load_capacity"],
                    "load_ratio": row["load_ratio"],
                    "utilization_percent": row["utilization_percent"],
                    "overloaded": row["overloaded"],
                    "unsupported": row["unsupported"],
                    "load_state": row["load_state"],
                    "collapse_order": collapse_order,
                    "critical_interface_id": row.get("critical_interface_id"),
                }
            else:
                if cid in current_collapsed_ids or cid in self.state.collapsed_component_ids:
                    assembly_status = "collapsed"
                elif cid in self.state.removed_component_ids:
                    assembly_status = "removed"
                elif cid in self.state.active_component_ids:
                    assembly_status = "assembled"
                else:
                    assembly_status = "not_assembled"
                node = {
                    "component_id": cid,
                    "name": spec.name,
                    "level": spec.level,
                    "interface_type": spec.interface_type,
                    "allocation_weight": spec.allocation_weight,
                    "assembly_status": assembly_status,
                    "actual_force": None,
                    "load_capacity": spec.load_capacity,
                    "load_ratio": None,
                    "utilization_percent": None,
                    "overloaded": False,
                    "unsupported": False,
                    "load_state": assembly_status,
                    "collapse_order": order_by_id.get(cid),
                    "critical_interface_id": spec.weak_interface_id,
                }
            nodes.append(node)

        edges_view: list[dict[str, Any]] = []
        for edge_id in sorted(self.state.edge_records):
            record = self.state.edge_records[edge_id]
            edge = record["edge"]
            view = edge_view(self.scenario, edge)
            view.update(
                {
                    "status": record["status"],
                    "active": edge_id in self.state.edges and record["status"] == "active",
                    "updated_turn": record["updated_turn"],
                    "status_reason": record["reason"],
                }
            )
            edges_view.append(view)

        supports_view = [
            {
                "support_id": support.id,
                "interface_id": support.interface_id,
                "interface_type": support.interface_type,
                "label": support.label,
                "allocation_weight": support.allocation_weight,
            }
            for support in sorted(self.scenario.supports.values(), key=lambda item: item.id)
        ]
        return {
            "view_type": "assembly_diagnostic",
            "turn_index": turn_index,
            "turn": turn_label,
            "nodes": nodes,
            "edges": edges_view,
            "base_supports": supports_view,
            "overload_list": overload_list,
            "unsupported_list": unsupported_list,
            "collapse_order": collapse["sequence"],
            "collapse": collapse,
            "cause_chain_summary": collapse["cause_summary"],
            "instruction_judgments": [
                {
                    "seq": item["seq"],
                    "op": item["op"],
                    "component_id": item.get("component_id"),
                    "edge_id": item.get("edge_id"),
                    "accepted": item["accepted"],
                    "reason_code": item["reason_code"],
                    "message": item["message"],
                }
                for item in instruction_results
            ],
            "force_consistency": "diagnostic node forces are copied from the same ledger component_loads rows",
        }

    def _settle_collapse(
        self,
        collapse: dict[str, Any],
        edge_status_updates: list[tuple[str, str, str]],
        turn_index: int,
    ) -> set[str]:
        collapsed_ids = set(collapse.get("collapsed_component_ids", []))
        for edge_id, status, reason in edge_status_updates:
            record = self.state.edge_records.get(edge_id)
            if record is not None:
                record["status"] = status
                record["updated_turn"] = turn_index
                record["reason"] = reason
        for cid in collapsed_ids:
            self.state.active_component_ids.discard(cid)
            self.state.collapsed_component_ids.add(cid)
        for edge_id, edge in list(self.state.edges.items()):
            if edge.source_component_id in collapsed_ids or (
                edge.kind == "component_connection" and edge.target_component_id in collapsed_ids
            ):
                self.state.edges.pop(edge_id, None)
                record = self.state.edge_records.get(edge_id)
                if record is not None and record["status"] == "active":
                    record["status"] = "broken_by_collapse"
                    record["updated_turn"] = turn_index
                    record["reason"] = "incident_to_collapsed_component"
        self.state.last_loads = compute_loads(
            self.scenario,
            self.state.active_component_ids,
            self.state.edges,
        )
        return collapsed_ids

    @staticmethod
    def _types_match(left: str, right: str, requested: Any = None) -> bool:
        if not left or not right or left != right:
            return False
        if requested is not None and str(requested) != left:
            return False
        return True

    def _interface_occupied(self, owner_kind: str, owner_id: str, interface_id: str) -> bool:
        for edge in self.state.edges.values():
            if owner_kind == "component":
                if edge.source_component_id == owner_id and edge.source_interface_id == interface_id:
                    return True
                if edge.kind == "component_connection" and edge.target_component_id == owner_id and edge.target_interface_id == interface_id:
                    return True
            else:
                if edge.kind == "support_contact" and edge.target_support_id == owner_id and edge.target_interface_id == interface_id:
                    return True
        return False

    @staticmethod
    def _accept(message: str, **extra: Any) -> dict[str, Any]:
        return {"accepted": True, "reason_code": None, "message": message, **extra}

    @staticmethod
    def _reject(code: str, message: str, **extra: Any) -> dict[str, Any]:
        return {"accepted": False, "reason_code": code, "message": message, **extra}


def run_scenario(scenario: Scenario) -> dict[str, Any]:
    """Run one validated scenario through all turns."""
    return PlannerEngine(scenario).run()
