"""Deterministic layer/renewal/expiry simulation engine."""

from __future__ import annotations

import copy
import hashlib
import json
from collections import defaultdict
from typing import Any, Iterable

from .validation import (
    RENEWAL_LABELS,
    normalize_renewal_rule,
    validate_project,
)


def _deepcopy(value: Any) -> Any:
    return copy.deepcopy(value)


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def timeline_digest(result: dict) -> str:
    """Return a stable digest of the parts that define replay behaviour."""

    payload = {
        "turns": result.get("turns"),
        "snapshots": result.get("snapshots"),
        "renewal_comparisons": result.get("renewal_comparisons"),
        "expiry_events": result.get("expiry_events"),
        "rule_modifications": result.get("rule_modifications"),
        "effect_timeline": result.get("effect_timeline"),
        "attribute_timeline": result.get("attribute_timeline"),
    }
    encoded = _canonical_json(payload).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


class Simulator:
    """Run one project or a branch from a captured turn-start state."""

    def __init__(
        self,
        project: dict,
        *,
        units_filter: Iterable[str] | None = None,
        collect_checkpoints: bool = False,
    ):
        self.project = project
        self.turns = sorted(project["turns"])
        self.unit_ids = [unit["unit_id"] for unit in project["units"]]
        self.units = {unit["unit_id"]: _deepcopy(unit) for unit in project["units"]}
        self.selected_units = (
            [unit_id for unit_id in self.unit_ids if unit_id in set(units_filter)]
            if units_filter is not None
            else list(self.unit_ids)
        )
        self.effective_effects: dict[str, dict] = {}
        self.effect_index: dict[str, int] = {}
        for index, effect in enumerate(project["effects"]):
            item = _deepcopy(effect)
            item["_renewal_rule"] = normalize_renewal_rule(item["renewal_rule"])
            self.effective_effects[item["effect_id"]] = item
            self.effect_index[item["effect_id"]] = index

        self.events_by_turn: dict[int, list[dict]] = defaultdict(list)
        for order, event in enumerate(project.get("events", [])):
            item = _deepcopy(event)
            item.setdefault("kind", "cast")
            item.setdefault("event_id", f"E-{order:04d}")
            item.setdefault("origin", "scenario")
            item.setdefault("arrival_order", order)
            self.events_by_turn[item["turn"]].append(item)
        for events in self.events_by_turn.values():
            events.sort(
                key=lambda item: (
                    item.get("arrival_order", 0),
                    item["event_id"],
                )
            )
        self.normalized_events = []
        for turn in self.turns:
            for event in self.events_by_turn.get(turn, []):
                effect = self.effective_effects[event["effect_id"]]
                self.normalized_events.append(
                    {
                        "turn": turn,
                        "phase": "after_natural_advance",
                        "arrival_order": event.get("arrival_order", 0),
                        "event_id": event["event_id"],
                        "kind": event.get("kind", "cast"),
                        "origin": event.get("origin", "scenario"),
                        "effect_id": event["effect_id"],
                        "target_unit": effect["target_unit"],
                        "attribute": effect["attribute"],
                        "set": _deepcopy(event.get("set")),
                    }
                )

        self.layers: list[dict] = []
        self.layer_seq = 0
        self.previous_values = self._base_values_for(self.selected_units)
        self.collect_checkpoints = collect_checkpoints
        self.checkpoints: dict[int, dict] = {}

        self.snapshots: list[dict] = []
        self.renewal_comparisons: list[dict] = []
        self.expiry_events: list[dict] = []
        self.rule_modifications: list[dict] = []
        self.overlimit_diagnostics: list[dict] = []
        self.effect_timeline: list[dict] = []
        self.attribute_timeline: list[dict] = []
        self._turn_cast_info: list[dict] = []
        self._turn_modifications: list[dict] = []
        self._expired_this_turn: dict[tuple[str, str], list[str]] = defaultdict(list)
        self._expired_effect_this_turn: dict[tuple[str, str], dict[str, str]] = (
            defaultdict(dict)
        )

    @classmethod
    def from_checkpoint(
        cls,
        project: dict,
        checkpoint: dict,
        *,
        units_filter: Iterable[str] | None = None,
    ) -> "Simulator":
        """Create a simulator branch at the beginning of a logical turn."""

        simulator = cls(project, units_filter=units_filter)
        selected = set(simulator.selected_units)
        simulator.layers = [
            _deepcopy(layer)
            for layer in checkpoint["layers"]
            if layer["unit_id"] in selected
        ]
        simulator.layer_seq = checkpoint["layer_seq"]
        simulator.effective_effects = _deepcopy(checkpoint["effective_effects"])
        simulator.previous_values = _deepcopy(checkpoint["previous_values"])
        return simulator

    def _base_values_for(self, unit_ids: Iterable[str]) -> dict[tuple[str, str], Any]:
        values: dict[tuple[str, str], Any] = {}
        for unit_id in unit_ids:
            for attribute, value in self.units[unit_id]["base_attributes"].items():
                values[(unit_id, attribute)] = value
        return values

    def _current_value(self, unit_id: str, attribute: str) -> Any:
        base = self.units[unit_id]["base_attributes"][attribute]
        total = base
        for layer in self.layers:
            if layer["unit_id"] == unit_id and layer["attribute"] == attribute:
                total += layer["increment"]
        return total

    def _layers_for(
        self,
        unit_id: str,
        attribute: str,
        *,
        effect_id: str | None = None,
        source_id: str | None = None,
    ) -> list[dict]:
        result = []
        for layer in self.layers:
            if layer["unit_id"] != unit_id or layer["attribute"] != attribute:
                continue
            if effect_id is not None and layer["effect_id"] != effect_id:
                continue
            if source_id is not None and layer["source_id"] != source_id:
                continue
            result.append(layer)
        return sorted(result, key=lambda item: item["layer_sequence"])

    def _layer_evidence(self, layer: dict) -> dict:
        return {
            "layer_id": layer["layer_id"],
            "effect_id": layer["effect_id"],
            "source_id": layer["source_id"],
            "increment": layer["increment"],
            "remaining": layer["remaining"],
            "created_turn": layer["created_turn"],
            "last_action": layer["last_action"],
            "last_updated_turn": layer["last_updated_turn"],
            "renewal_count": layer["renewal_count"],
            "stack_limit_at_apply": layer["stack_limit_at_apply"],
            "renewal_rule": layer["renewal_rule"],
        }

    def _new_layer(self, effect: dict, turn: int, *, action: str, detail: str) -> dict:
        self.layer_seq += 1
        layer = {
            "layer_id": f"L-{self.layer_seq:04d}",
            "layer_sequence": self.layer_seq,
            "unit_id": effect["target_unit"],
            "attribute": effect["attribute"],
            "effect_id": effect["effect_id"],
            "effect_type": effect["effect_type"],
            "source_id": effect["source_id"],
            "renewal_rule": effect["_renewal_rule"],
            "renewal_rule_label": RENEWAL_LABELS[effect["_renewal_rule"]],
            "increment": effect["increment"],
            "remaining": effect["duration"],
            "duration_at_apply": effect["duration"],
            "stack_limit_at_apply": effect["stack_limit"],
            "created_turn": turn,
            "last_updated_turn": turn,
            "last_action": action,
            "renewal_count": 0,
            "history": [
                {
                    "turn": turn,
                    "action": action,
                    "remaining_before": None,
                    "remaining_after": effect["duration"],
                    "detail": detail,
                    "duration_at_action": effect["duration"],
                    "stack_limit_at_action": effect["stack_limit"],
                }
            ],
        }
        self.layers.append(layer)
        return layer

    def _record_layer_action(
        self,
        layer: dict,
        turn: int,
        *,
        action: str,
        remaining_before: int,
        detail: str,
        effect: dict,
    ) -> None:
        layer["last_action"] = action
        layer["last_updated_turn"] = turn
        layer["renewal_count"] += 1
        layer["history"].append(
            {
                "turn": turn,
                "action": action,
                "remaining_before": remaining_before,
                "remaining_after": layer["remaining"],
                "detail": detail,
                "duration_at_action": effect["duration"],
                "stack_limit_at_action": effect["stack_limit"],
            }
        )

    def _snapshot_layers(self, layers: list[dict]) -> list[dict]:
        result = []
        for layer in sorted(layers, key=lambda item: item["layer_sequence"]):
            item = self._layer_evidence(layer)
            item["effect_type"] = layer["effect_type"]
            item["renewal_rule_label"] = layer["renewal_rule_label"]
            item["duration_at_apply"] = layer["duration_at_apply"]
            item["renewal_basis"] = {
                "rule": layer["renewal_rule"],
                "rule_label": layer["renewal_rule_label"],
                "last_action": layer["last_action"],
                "last_updated_turn": layer["last_updated_turn"],
                "renewal_count": layer["renewal_count"],
                "history": _deepcopy(layer["history"]),
            }
            result.append(item)
        return result

    def _apply_cast(
        self,
        event: dict,
        turn: int,
        *,
        values_after_expiry: dict[tuple[str, str], Any],
    ) -> dict:
        effect = self.effective_effects[event["effect_id"]]
        unit_id = effect["target_unit"]
        attribute = effect["attribute"]
        source_id = effect["source_id"]
        rule = effect["_renewal_rule"]
        limit = effect["stack_limit"]
        duration = effect["duration"]

        existing = self._layers_for(unit_id, attribute, effect_id=effect["effect_id"])
        before = [_deepcopy(self._layer_evidence(layer)) for layer in existing]
        before_ids = [layer["layer_id"] for layer in existing]
        had_existing = bool(existing)
        action = "initial_application"
        renewal_applied = False

        if rule == "refresh":
            if existing:
                for layer in existing:
                    remaining_before = layer["remaining"]
                    layer["remaining"] = duration
                    self._record_layer_action(
                        layer,
                        turn,
                        action="refresh_replaced_duration",
                        remaining_before=remaining_before,
                        detail=f"刷新将剩余段数从 {remaining_before} 替换为 {duration}",
                        effect=effect,
                    )
                action = "refresh_replaced_duration"
                renewal_applied = True
            else:
                self._new_layer(
                    effect,
                    turn,
                    action="initial_application",
                    detail=f"首次落层，剩余 {duration} 段",
                )
        elif rule == "independent":
            if len(existing) < limit:
                self._new_layer(
                    effect,
                    turn,
                    action="independent_stack_appended" if existing else "initial_application",
                    detail=(
                        f"独立追加第 {len(existing) + 1}/{limit} 层，剩余 {duration} 段"
                        if existing
                        else f"首次落层，剩余 {duration} 段"
                    ),
                )
                action = (
                    "independent_stack_appended" if existing else "initial_application"
                )
                renewal_applied = had_existing
            else:
                action = "independent_stack_limit_reached"
        elif rule == "extend":
            if existing:
                for layer in existing:
                    remaining_before = layer["remaining"]
                    layer["remaining"] = remaining_before + duration
                    self._record_layer_action(
                        layer,
                        turn,
                        action="extend_added_duration",
                        remaining_before=remaining_before,
                        detail=(
                            f"延长在 {remaining_before} 段上叠加 {duration} 段，"
                            f"变为 {layer['remaining']} 段"
                        ),
                        effect=effect,
                    )
                action = "extend_added_duration"
                renewal_applied = True
            else:
                self._new_layer(
                    effect,
                    turn,
                    action="initial_application",
                    detail=f"首次落层，剩余 {duration} 段",
                )

        after_layers = self._layers_for(
            unit_id, attribute, effect_id=effect["effect_id"]
        )
        after = [_deepcopy(self._layer_evidence(layer)) for layer in after_layers]
        layer_count_after = len(after_layers)
        comparison = {
            "turn": turn,
            "event_id": event["event_id"],
            "event_origin": event.get("origin", "scenario"),
            "unit_id": unit_id,
            "attribute": attribute,
            "effect_id": effect["effect_id"],
            "effect_type": effect["effect_type"],
            "source_id": source_id,
            "renewal_rule": rule,
            "renewal_rule_label": RENEWAL_LABELS[rule],
            "duration": duration,
            "stack_limit": limit,
            "had_existing": had_existing,
            "renewal_applied": renewal_applied,
            "action": action,
            "layer_count_before": len(existing),
            "layer_count_after": layer_count_after,
            "over_limit_after": layer_count_after > limit,
            "over_limit_count_after": max(0, layer_count_after - limit),
            "before": before,
            "after": after,
            "value_after_expiry_before_cast": values_after_expiry[(unit_id, attribute)],
        }
        self.renewal_comparisons.append(comparison)
        self._turn_cast_info.append(comparison)
        return comparison

    def _apply_modification(self, event: dict, turn: int) -> dict:
        effect = self.effective_effects[event["effect_id"]]
        changes = []
        for field, new_value in event["set"].items():
            old_value = effect[field]
            effect[field] = new_value
            changes.append(
                {
                    "field": field,
                    "path": (
                        f"effects[{self.effect_index[event['effect_id']]}].{field}"
                    ),
                    "before": old_value,
                    "after": new_value,
                }
            )
        record = {
            "turn": turn,
            "event_id": event["event_id"],
            "event_origin": event.get("origin", "teacher_insert"),
            "effect_id": event["effect_id"],
            "target_unit": effect["target_unit"],
            "attribute": effect["attribute"],
            "changes": changes,
        }
        self.rule_modifications.append(record)
        self._turn_modifications.append(record)
        return record

    def _process_turn(self, turn: int) -> None:
        if self.collect_checkpoints:
            self.checkpoints[turn] = {
                "layers": _deepcopy(self.layers),
                "layer_seq": self.layer_seq,
                "effective_effects": _deepcopy(self.effective_effects),
                "previous_values": _deepcopy(self.previous_values),
            }

        self._turn_cast_info = []
        self._turn_modifications = []
        self._expired_this_turn = defaultdict(list)
        self._expired_effect_this_turn = defaultdict(dict)

        values_before_turn = {
            key: value
            for key, value in self.previous_values.items()
            if key[0] in set(self.selected_units)
        }
        current_values = dict(values_before_turn)
        expiry_batch: list[dict] = []

        for layer in sorted(self.layers, key=lambda item: item["layer_sequence"]):
            if layer["unit_id"] not in set(self.selected_units):
                continue
            key = (layer["unit_id"], layer["attribute"])
            remaining_before = layer["remaining"]
            layer["remaining"] -= 1
            if layer["remaining"] > 0:
                continue

            value_before_removal = current_values[key]
            current_values[key] = value_before_removal - layer["increment"]
            self._expired_this_turn[key].append(layer["layer_id"])
            self._expired_effect_this_turn[key][layer["layer_id"]] = layer["effect_id"]
            expiry_event = {
                "turn": turn,
                "unit_id": layer["unit_id"],
                "attribute": layer["attribute"],
                "effect_id": layer["effect_id"],
                "effect_type": layer["effect_type"],
                "source_id": layer["source_id"],
                "renewal_rule": layer["renewal_rule"],
                "renewal_rule_label": layer["renewal_rule_label"],
                "layer_id": layer["layer_id"],
                "remaining_before": remaining_before,
                "remaining_after": 0,
                "value_before_turn": values_before_turn[key],
                "value_before_removal": value_before_removal,
                "removed_contribution": layer["increment"],
                "value_after_removal": current_values[key],
                "value_after_turn_events": None,
                "delta_from_previous_turn": None,
                "delta_from_removal": -layer["increment"],
                "delta_from_same_turn_additions": None,
                "same_turn_cast_events": [],
                "change_kind": "expiry_removal",
            }
            expiry_batch.append(expiry_event)

        self.layers = [
            layer
            for layer in self.layers
            if not (layer["remaining"] == 0 and layer["unit_id"] in set(self.selected_units))
        ]

        values_after_expiry = dict(current_values)
        for event in self.events_by_turn.get(turn, []):
            kind = event.get("kind", "cast")
            if kind == "cast":
                target_unit = self.effective_effects[event["effect_id"]]["target_unit"]
                if target_unit not in set(self.selected_units):
                    continue
                self._apply_cast(event, turn, values_after_expiry=values_after_expiry)
            elif kind == "modify_effect":
                self._apply_modification(event, turn)

        snapshots = self._build_snapshots(turn)
        final_values = {(item["unit_id"], item["attribute"]): item["value"] for item in snapshots}

        for expiry_event in expiry_batch:
            key = (expiry_event["unit_id"], expiry_event["attribute"])
            final_value = final_values[key]
            same_turn_casts = [
                item["event_id"]
                for item in self._turn_cast_info
                if item["unit_id"] == key[0] and item["attribute"] == key[1]
            ]
            expiry_event["value_after_turn_events"] = final_value
            expiry_event["delta_from_previous_turn"] = (
                final_value - expiry_event["value_before_turn"]
            )
            expiry_event["delta_from_same_turn_additions"] = (
                final_value - expiry_event["value_after_removal"]
            )
            expiry_event["same_turn_cast_events"] = same_turn_casts
            self.expiry_events.append(expiry_event)

        self._build_timeline_rows(turn)
        self.previous_values = final_values

    def _build_snapshots(self, turn: int) -> list[dict]:
        snapshots: list[dict] = []
        selected_set = set(self.selected_units)
        for unit_id in self.selected_units:
            for attribute, base_value in self.units[unit_id]["base_attributes"].items():
                layers = [
                    layer
                    for layer in self.layers
                    if layer["unit_id"] == unit_id
                    and layer["attribute"] == attribute
                    and layer["unit_id"] in selected_set
                ]
                layers = sorted(layers, key=lambda item: item["layer_sequence"])
                effect_total = sum(layer["increment"] for layer in layers)
                value = base_value + effect_total
                cast_rows = [
                    row
                    for row in self._turn_cast_info
                    if row["unit_id"] == unit_id and row["attribute"] == attribute
                ]
                mod_rows = [
                    row
                    for row in self._turn_modifications
                    if row["target_unit"] == unit_id and row["attribute"] == attribute
                ]
                expired_ids = self._expired_this_turn.get((unit_id, attribute), [])
                source_groups: dict[str, list[dict]] = defaultdict(list)
                for layer in layers:
                    source_groups[layer["source_id"]].append(layer)
                stack_diagnostics = []
                for source_id, source_layers in sorted(source_groups.items()):
                    limits = [
                        self.effective_effects[layer["effect_id"]]["stack_limit"]
                        for layer in source_layers
                    ]
                    limit = min(limits)
                    count = len(source_layers)
                    stack_diagnostics.append(
                        {
                            "source_id": source_id,
                            "effect_ids": sorted(
                                {layer["effect_id"] for layer in source_layers}
                            ),
                            "limit": limit,
                            "layer_count": count,
                            "over_limit": count > limit,
                            "over_limit_count": max(0, count - limit),
                            "layer_ids": [
                                layer["layer_id"] for layer in source_layers
                            ],
                        }
                    )

                over_limit_count = sum(
                    item["over_limit_count"] for item in stack_diagnostics
                )
                change_kinds = []
                if expired_ids:
                    change_kinds.append("expiry_removal")
                for row in cast_rows:
                    if row["action"] == "independent_stack_appended":
                        change_kinds.append("stack_append")
                    elif row["had_existing"] and row["renewal_applied"]:
                        change_kinds.append("renewal")
                    elif not row["had_existing"]:
                        change_kinds.append("new_application")
                    elif row["action"] == "independent_stack_limit_reached":
                        change_kinds.append("stack_limit_blocked")
                if mod_rows:
                    change_kinds.append("rule_modification")
                if not change_kinds:
                    change_kinds.append("natural_advance")

                flags = {
                    "renewal_attempted_this_turn": any(
                        row["had_existing"] for row in cast_rows
                    ),
                    "renewal_applied_this_turn": any(
                        row["had_existing"] and row["renewal_applied"]
                        for row in cast_rows
                    ),
                    "stack_limit_blocked_this_turn": any(
                        row["action"] == "independent_stack_limit_reached"
                        for row in cast_rows
                    ),
                    "rule_modified_this_turn": bool(mod_rows),
                    "expiry_this_turn": bool(expired_ids),
                    "inserted_events_this_turn": [
                        row["event_id"]
                        for row in cast_rows
                        if row.get("event_origin") != "scenario"
                    ]
                    + [
                        row["event_id"]
                        for row in mod_rows
                        if row.get("event_origin") != "scenario"
                    ],
                    "over_limit_this_turn": over_limit_count > 0,
                    "change_kinds": change_kinds,
                }

                snapshot = {
                    "turn": turn,
                    "unit_id": unit_id,
                    "attribute": attribute,
                    "base_value": base_value,
                    "effect_total": effect_total,
                    "value": value,
                    "layer_count": len(layers),
                    "layers": self._snapshot_layers(layers),
                    "stack_diagnostics": stack_diagnostics,
                    "over_limit": over_limit_count > 0,
                    "over_limit_count": over_limit_count,
                    "expired_layer_ids": list(expired_ids),
                    "cast_events_this_turn": [
                        row["event_id"] for row in cast_rows
                    ],
                    "rule_modifications_this_turn": [
                        row["event_id"] for row in mod_rows
                    ],
                    "flags": flags,
                    "consistency": {
                        "layer_sum": effect_total,
                        "base_plus_layer_sum": base_value + effect_total,
                        "equals_value": base_value + effect_total == value,
                    },
                }
                snapshots.append(snapshot)
                self.snapshots.append(snapshot)

                for stack_row in stack_diagnostics:
                    if not stack_row["over_limit"]:
                        continue
                    reason = "active_layers_exceed_source_limit"
                    if any(
                        self.effective_effects[layer["effect_id"]]["stack_limit"]
                        < layer["stack_limit_at_apply"]
                        for layer in source_groups[stack_row["source_id"]]
                    ):
                        reason = "stack_limit_lowered_below_active_layers"
                    self.overlimit_diagnostics.append(
                        {
                            "turn": turn,
                            "unit_id": unit_id,
                            "attribute": attribute,
                            "source_id": stack_row["source_id"],
                            "effect_ids": stack_row["effect_ids"],
                            "limit": stack_row["limit"],
                            "layer_count": stack_row["layer_count"],
                            "over_limit_count": stack_row["over_limit_count"],
                            "layer_ids": stack_row["layer_ids"],
                            "reason": reason,
                        }
                    )
        return snapshots

    def _build_timeline_rows(self, turn: int) -> None:
        snapshot_by_key = {
            (item["unit_id"], item["attribute"]): item
            for item in self.snapshots
            if item["turn"] == turn
        }
        for unit_id in self.selected_units:
            for attribute in self.units[unit_id]["base_attributes"]:
                snapshot = snapshot_by_key[(unit_id, attribute)]
                self.attribute_timeline.append(
                    {
                        "turn": turn,
                        "unit_id": unit_id,
                        "attribute": attribute,
                        "base_value": snapshot["base_value"],
                        "effect_total": snapshot["effect_total"],
                        "value": snapshot["value"],
                        "layer_count": snapshot["layer_count"],
                        "over_limit": snapshot["over_limit"],
                        "flags": _deepcopy(snapshot["flags"]),
                    }
                )

            for effect in self.effective_effects.values():
                if effect["target_unit"] != unit_id:
                    continue
                layers = self._layers_for(
                    unit_id,
                    effect["attribute"],
                    effect_id=effect["effect_id"],
                )
                cast_rows = [
                    row
                    for row in self._turn_cast_info
                    if row["unit_id"] == unit_id
                    and row["attribute"] == effect["attribute"]
                    and row["effect_id"] == effect["effect_id"]
                ]
                mod_rows = [
                    row
                    for row in self._turn_modifications
                    if row["target_unit"] == unit_id
                    and row["attribute"] == effect["attribute"]
                    and row["effect_id"] == effect["effect_id"]
                ]
                self.effect_timeline.append(
                    {
                        "turn": turn,
                        "unit_id": unit_id,
                        "effect_id": effect["effect_id"],
                        "effect_type": effect["effect_type"],
                        "attribute": effect["attribute"],
                        "source_id": effect["source_id"],
                        "renewal_rule": effect["_renewal_rule"],
                        "renewal_rule_label": RENEWAL_LABELS[effect["_renewal_rule"]],
                        "current_duration": effect["duration"],
                        "current_stack_limit": effect["stack_limit"],
                        "active": bool(layers),
                        "layer_count": len(layers),
                        "remaining_total": sum(layer["remaining"] for layer in layers),
                        "layers": [
                            {
                                "layer_id": layer["layer_id"],
                                "remaining": layer["remaining"],
                                "source_id": layer["source_id"],
                                "renewal_rule": layer["renewal_rule"],
                                "last_action": layer["last_action"],
                                "last_updated_turn": layer["last_updated_turn"],
                                "renewal_basis": _deepcopy(layer["history"]),
                            }
                            for layer in layers
                        ],
                        "renewal_events_this_turn": [
                            row["event_id"]
                            for row in cast_rows
                            if row["had_existing"]
                        ],
                        "rule_modifications_this_turn": [
                            row["event_id"] for row in mod_rows
                        ],
                        "expired_layer_ids": [
                            layer_id
                            for layer_id, expired_effect_id in
                            self._expired_effect_this_turn.get(
                                (unit_id, effect["attribute"]), {}
                            ).items()
                            if expired_effect_id == effect["effect_id"]
                        ],
                    }
                )

    def result(self) -> dict:
        all_consistent = all(
            snapshot["consistency"]["equals_value"] for snapshot in self.snapshots
        )
        return {
            "schema_version": "course-sim-result-v1",
            "seed": self.project.get("seed"),
            "turns": list(self.turns),
            "selected_units": list(self.selected_units),
            "units": [_deepcopy(self.units[unit_id]) for unit_id in self.selected_units],
            "effects": [
                {
                    "effect_id": effect["effect_id"],
                    "effect_type": effect["effect_type"],
                    "target_unit": effect["target_unit"],
                    "attribute": effect["attribute"],
                    "increment": effect["increment"],
                    "stack_limit": effect["stack_limit"],
                    "duration": effect["duration"],
                    "renewal_rule": effect["_renewal_rule"],
                    "renewal_rule_label": RENEWAL_LABELS[effect["_renewal_rule"]],
                    "source_id": effect["source_id"],
                }
                for effect in self.effective_effects.values()
                if effect["target_unit"] in set(self.selected_units)
            ],
            "snapshots": self.snapshots,
            "normalized_events": self.normalized_events,
            "renewal_comparisons": self.renewal_comparisons,
            "expiry_events": self.expiry_events,
            "rule_modifications": self.rule_modifications,
            "overlimit_diagnostics": self.overlimit_diagnostics,
            "effect_timeline": self.effect_timeline,
            "attribute_timeline": self.attribute_timeline,
            "consistency": {
                "all_snapshots_match_layer_sum": all_consistent,
                "snapshot_count": len(self.snapshots),
                "expiry_event_count": len(self.expiry_events),
                "renewal_comparison_count": len(self.renewal_comparisons),
            },
        }

    def run(self, *, start_turn: int | None = None) -> dict:
        start = self.turns[0] if start_turn is None else start_turn
        for turn in self.turns:
            if turn >= start:
                self._process_turn(turn)
        return self.result()


def simulate_project(project: dict, *, validate: bool = True) -> dict:
    """Validate and fully simulate a course project."""

    if validate:
        validate_project(project)
    simulator = Simulator(project)
    result = simulator.run()
    result["digest"] = timeline_digest(result)
    return result


def compare_embedded_truth(project: dict, result: dict) -> dict:
    """Compare snapshots with the per-turn truth embedded in the project."""

    embedded = project.get("embedded_truth")
    if not isinstance(embedded, dict):
        return {
            "ok": False,
            "checked": 0,
            "mismatches": [
                {
                    "path": "embedded_truth",
                    "message": "工程包缺少内嵌真值对象",
                }
            ],
            "sections": {},
        }
    truth = embedded.get("attribute_values")
    if truth is None:
        return {
            "ok": False,
            "checked": 0,
            "mismatches": [
                {
                    "path": "embedded_truth.attribute_values",
                    "message": "工程包缺少内嵌逐回合属性真值",
                }
            ],
            "sections": {},
        }
    actual_by_key = {
        (item["turn"], item["unit_id"], item["attribute"]): item
        for item in result["snapshots"]
    }
    checked = 0
    mismatches = []
    section_counts: dict[str, int] = {}
    for expected in truth:
        key = (expected["turn"], expected["unit_id"], expected["attribute"])
        actual = actual_by_key.get(key)
        checked += 1
        if actual is None:
            mismatches.append(
                {
                    "path": (
                        f"snapshots[turn={key[0]},unit={key[1]},"
                        f"attribute={key[2]}]"
                    ),
                    "message": "缺少对应属性快照",
                }
            )
            continue
        for field in ("base_value", "effect_total", "value"):
            if actual.get(field) != expected.get(field):
                mismatches.append(
                    {
                        "path": (
                            f"snapshots[turn={key[0]},unit={key[1]},"
                            f"attribute={key[2]}].{field}"
                        ),
                        "expected": expected.get(field),
                        "actual": actual.get(field),
                    }
                )
    section_counts["attribute_values"] = checked

    expiry_truth = embedded.get("expiry_event_keys")
    if expiry_truth is not None:
        actual_expiry = {
            (
                item["turn"],
                item["unit_id"],
                item["attribute"],
                item["effect_id"],
                item["layer_id"],
            ): item
            for item in result["expiry_events"]
        }
        for expected in expiry_truth:
            key = (
                expected["turn"],
                expected["unit_id"],
                expected["attribute"],
                expected["effect_id"],
                expected["layer_id"],
            )
            actual = actual_expiry.get(key)
            section_counts["expiry_event_keys"] = (
                section_counts.get("expiry_event_keys", 0) + 1
            )
            if actual is None:
                mismatches.append(
                    {
                        "path": (
                            f"expiry_events[turn={key[0]},unit={key[1]},"
                            f"attribute={key[2]},layer={key[4]}]"
                        ),
                        "message": "缺少对应到期事件",
                    }
                )
                continue
            for field in ("removed_contribution", "value_after_turn_events"):
                if actual.get(field) != expected.get(field):
                    mismatches.append(
                        {
                            "path": (
                                f"expiry_events[turn={key[0]},unit={key[1]},"
                                f"attribute={key[2]},layer={key[4]}].{field}"
                            ),
                            "expected": expected.get(field),
                            "actual": actual.get(field),
                        }
                    )

    renewal_truth = embedded.get("renewal_outcomes")
    if renewal_truth is not None:
        actual_renewal = {
            (item["turn"], item["event_id"]): item
            for item in result["renewal_comparisons"]
        }
        for expected in renewal_truth:
            key = (expected["turn"], expected["event_id"])
            actual = actual_renewal.get(key)
            section_counts["renewal_outcomes"] = (
                section_counts.get("renewal_outcomes", 0) + 1
            )
            if actual is None:
                mismatches.append(
                    {
                        "path": (
                            f"renewal_comparisons[turn={key[0]},"
                            f"event={key[1]}]"
                        ),
                        "message": "缺少对应续期对照",
                    }
                )
                continue
            for field in (
                "effect_id",
                "renewal_rule",
                "action",
                "layer_count_before",
                "layer_count_after",
            ):
                if actual.get(field) != expected.get(field):
                    mismatches.append(
                        {
                            "path": (
                                f"renewal_comparisons[turn={key[0]},"
                                f"event={key[1]}].{field}"
                            ),
                            "expected": expected.get(field),
                            "actual": actual.get(field),
                        }
                    )

    overlimit_truth = embedded.get("overlimit_observations")
    if overlimit_truth is not None:
        section_counts["overlimit_observations"] = len(overlimit_truth)
        if _canonical_json(overlimit_truth) != _canonical_json(
            result["overlimit_diagnostics"]
        ):
            mismatches.append(
                {
                    "path": "overlimit_diagnostics",
                    "message": "超限观测与内嵌真值不一致",
                }
            )

    expected_digest = embedded.get("timeline_digest")
    if expected_digest is not None:
        section_counts["timeline_digest"] = 1
        actual_digest = timeline_digest(result)
        if actual_digest != expected_digest:
            mismatches.append(
                {
                    "path": "embedded_truth.timeline_digest",
                    "expected": expected_digest,
                    "actual": actual_digest,
                }
            )

    return {
        "ok": not mismatches,
        "checked": sum(section_counts.values()),
        "sections": section_counts,
        "mismatches": mismatches,
    }


def _find_first_mismatch(
    incremental_snapshots: list[dict],
    full_snapshots: list[dict],
    *,
    unit_id: str,
    start_turn: int,
) -> dict | None:
    full_by_key = {
        (item["turn"], item["unit_id"], item["attribute"]): item
        for item in full_snapshots
        if item["unit_id"] == unit_id and item["turn"] >= start_turn
    }
    for item in incremental_snapshots:
        if item["unit_id"] != unit_id or item["turn"] < start_turn:
            continue
        key = (item["turn"], item["unit_id"], item["attribute"])
        full = full_by_key.get(key)
        path_base = (
            f"snapshots[turn={item['turn']},unit={item['unit_id']},"
            f"attribute={item['attribute']}]"
        )
        if full is None:
            return {"path": path_base, "message": "全量重算缺少对应快照"}
        for field in ("base_value", "effect_total", "value", "layer_count", "over_limit"):
            if item.get(field) != full.get(field):
                return {
                    "path": f"{path_base}.{field}",
                    "incremental": item.get(field),
                    "full_recompute": full.get(field),
                }
        if _canonical_json(item.get("layers")) != _canonical_json(full.get("layers")):
            return {
                "path": f"{path_base}.layers",
                "message": "生效层清单不一致",
            }
        if _canonical_json(item.get("stack_diagnostics")) != _canonical_json(
            full.get("stack_diagnostics")
        ):
            return {
                "path": f"{path_base}.stack_diagnostics",
                "message": "叠加上限诊断不一致",
            }
    return None


def incremental_recheck(
    project: dict,
    *,
    modification_event_id: str | None = None,
    validate: bool = True,
) -> dict:
    """Recompute one affected unit from a modification turn and compare full.

    The full run supplies a turn-start checkpoint.  The branch starts at that
    checkpoint, advances natural time and consumes the same event stream from
    the modification turn onward.  Only the modified effect's target unit is
    emitted by the branch.
    """

    if validate:
        validate_project(project)
    full_simulator = Simulator(project, collect_checkpoints=True)
    full_result = full_simulator.run()
    modification_events = [
        event
        for event in project.get("events", [])
        if event.get("kind") == "modify_effect"
        and (
            modification_event_id is None
            or event.get("event_id") == modification_event_id
        )
    ]
    if modification_events:
        modification_events.sort(
            key=lambda event: (
                event["turn"],
                event.get("arrival_order", 0),
                event.get("event_id", ""),
            )
        )
    if not modification_events:
        return {
            "status": "no_modification",
            "consistent": True,
            "first_mismatch": None,
            "affected_unit": None,
            "affected_turns": [],
            "checked_snapshots": 0,
        }

    event = modification_events[0]
    modification_turn = event["turn"]
    effect = next(
        item for item in project["effects"] if item["effect_id"] == event["effect_id"]
    )
    affected_unit = effect["target_unit"]
    checkpoint = full_simulator.checkpoints[modification_turn]
    branch = Simulator.from_checkpoint(
        project,
        checkpoint,
        units_filter={affected_unit},
    )
    incremental_result = branch.run(start_turn=modification_turn)
    mismatch = _find_first_mismatch(
        incremental_result["snapshots"],
        full_result["snapshots"],
        unit_id=affected_unit,
        start_turn=modification_turn,
    )
    checked = len(incremental_result["snapshots"])
    end_turn = max(project["turns"])
    return {
        "status": "consistent" if mismatch is None else "mismatch",
        "consistent": mismatch is None,
        "modification_event_id": event.get("event_id"),
        "effect_id": event["effect_id"],
        "modified_fields": list(event.get("set", {}).keys()),
        "modification_turn": modification_turn,
        "affected_unit": affected_unit,
        "affected_turns": [modification_turn, end_turn],
        "recomputed_turns": [modification_turn, end_turn],
        "full_recompute_scope": "all_units_all_turns",
        "incremental_scope": {
            "unit_ids": [affected_unit],
            "turn_start": modification_turn,
            "turn_end": end_turn,
        },
        "checked_snapshots": checked,
        "first_mismatch": mismatch,
        "mismatches": [] if mismatch is None else [mismatch],
        "summary": (
            "修改后增量重算与全量重算逐回合一致"
            if mismatch is None
            else "发现增量重算与全量重算不一致"
        ),
        "incremental_digest": timeline_digest(incremental_result),
    }


def replay_verification(project: dict) -> dict:
    """Run the project twice and prove the replay digest is stable."""

    first = simulate_project(project)
    second = simulate_project(project)
    first_digest = timeline_digest(first)
    second_digest = timeline_digest(second)
    return {
        "ok": first_digest == second_digest,
        "first_digest": first_digest,
        "second_digest": second_digest,
        "summary": (
            "同一事件序列重放得到相同时间线"
            if first_digest == second_digest
            else "重放时间线不一致"
        ),
    }


def query_diagnostic(result: dict, unit_id: str, attribute: str, turn: int) -> dict:
    """Return the source and renewal evidence for one unit/attribute/turn."""

    snapshot = next(
        (
            item
            for item in result["snapshots"]
            if item["turn"] == turn
            and item["unit_id"] == unit_id
            and item["attribute"] == attribute
        ),
        None,
    )
    if snapshot is None:
        raise ValueError(
            f"未找到查询快照: unit={unit_id}, attribute={attribute}, turn={turn}"
        )
    renewal_evidence = [
        item
        for item in result["renewal_comparisons"]
        if item["turn"] == turn
        and item["unit_id"] == unit_id
        and item["attribute"] == attribute
    ]
    expiry_evidence = [
        item
        for item in result["expiry_events"]
        if item["turn"] == turn
        and item["unit_id"] == unit_id
        and item["attribute"] == attribute
    ]
    modification_evidence = [
        item
        for item in result["rule_modifications"]
        if item["turn"] == turn
        and item["target_unit"] == unit_id
        and item["attribute"] == attribute
    ]
    effect_rows = [
        item
        for item in result["effect_timeline"]
        if item["turn"] == turn and item["unit_id"] == unit_id
        and item["attribute"] == attribute
    ]
    source_index = {}
    for layer in snapshot["layers"]:
        source_index.setdefault(
            layer["source_id"],
            {
                "source_id": layer["source_id"],
                "effect_ids": [],
                "renewal_rules": [],
                "layer_ids": [],
            },
        )
        source = source_index[layer["source_id"]]
        if layer["effect_id"] not in source["effect_ids"]:
            source["effect_ids"].append(layer["effect_id"])
        if layer["renewal_rule"] not in source["renewal_rules"]:
            source["renewal_rules"].append(layer["renewal_rule"])
        source["layer_ids"].append(layer["layer_id"])

    return {
        "query": {
            "unit_id": unit_id,
            "attribute": attribute,
            "turn": turn,
        },
        "snapshot": snapshot,
        "active_layers": snapshot["layers"],
        "source_index": list(source_index.values()),
        "renewal_evidence_this_turn": renewal_evidence,
        "expiry_evidence_this_turn": expiry_evidence,
        "rule_modification_evidence_this_turn": modification_evidence,
        "effect_timeline_this_turn": effect_rows,
        "flags": snapshot["flags"],
    }
