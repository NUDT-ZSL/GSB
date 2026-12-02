"""确定性裁决内核。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from .errors import BaselineFormatError
from .parser import (
    BaselineRecord,
    BaselineSnapshot,
    DedupResult,
    LogEntry,
    deduplicate_entries,
)
from .schema import (
    CORE_FIELDS,
    field_label,
    json_scalar_sort_key,
    object_key,
    stable_hash,
)
from .vectors import (
    RELATION_CONCURRENT,
    RELATION_EQUAL,
    RELATION_PREDECESSOR,
    RELATION_SUCCESSOR,
    compare_vectors,
    canonical_vector,
    merge_vectors,
    strictly_dominates,
)


@dataclass
class FieldObservation:
    field_name: str
    value: Any
    site_id: str
    entry_id: str | None
    logical_time: str | int | None
    version_vector: dict[str, int]
    source_index: int
    replay_relation: str
    compared_vector: dict[str, int]
    sequence: int
    source_kind: str = "log_entry"
    delivery_count: int = 1
    entry_id_generated: bool = False


@dataclass
class ObjectState:
    plot_id: str
    species_id: str
    baseline: BaselineRecord | None = None
    merged_vector: dict[str, int] = field(default_factory=dict)
    observations: dict[str, list[FieldObservation]] = field(default_factory=dict)
    entry_ids: list[str] = field(default_factory=list)

    @property
    def key(self) -> str:
        return object_key(self.plot_id, self.species_id)


def ordered_field_names(field_names: set[str] | list[str]) -> list[str]:
    names = list(field_names)
    core_order = {name: index for index, name in enumerate(CORE_FIELDS)}
    return sorted(names, key=lambda name: (0, core_order[name]) if name in core_order else (1, name))


def _candidate_sort_key(candidate: dict[str, Any]) -> tuple[Any, ...]:
    return (
        str(candidate.get("site_id") or ""),
        str(candidate.get("entry_id") or ""),
        str(candidate.get("logical_time") if candidate.get("logical_time") is not None else ""),
        json_scalar_sort_key(candidate.get("value")),
    )


class ReconciliationEngine:
    """从基线快照开始重放日志，并按字段生成可审计裁决结果。"""

    def __init__(self, baseline: BaselineSnapshot | list[BaselineRecord] | None = None) -> None:
        if baseline is None:
            records: list[BaselineRecord] = []
        elif isinstance(baseline, BaselineSnapshot):
            records = list(baseline.records)
        else:
            records = list(baseline)

        self.baseline_by_key: dict[str, BaselineRecord] = {}
        for record in records:
            if record.object_key in self.baseline_by_key:
                raise BaselineFormatError(
                    f"基线快照中对象 {record.object_key} 重复",
                    details={"object_key": record.object_key},
                )
            self.baseline_by_key[record.object_key] = record

        self.states: dict[str, ObjectState] = {}
        self.decisions: list[dict[str, Any]] = []
        self.duplicate_reports: list[dict[str, Any]] = []
        self.dedup: DedupResult | None = None

    def _get_state(self, plot_id: str, species_id: str) -> ObjectState:
        key = object_key(plot_id, species_id)
        state = self.states.get(key)
        if state is None:
            baseline = self.baseline_by_key.get(key)
            state = ObjectState(
                plot_id=plot_id,
                species_id=species_id,
                baseline=baseline,
                merged_vector=canonical_vector(baseline.version_vector if baseline else {}),
            )
            self.states[key] = state
        return state

    def replay(self, entries: list[LogEntry]) -> dict[str, Any]:
        dedup_result = deduplicate_entries(entries)
        self.dedup = dedup_result
        self.duplicate_reports = [report.to_dict() for report in dedup_result.duplicates]

        for sequence, entry in enumerate(dedup_result.entries, start=1):
            state = self._get_state(entry.plot_id, entry.species_id)
            before_vector = canonical_vector(state.merged_vector)
            relation = compare_vectors(entry.version_vector, before_vector)
            after_vector = merge_vectors(before_vector, entry.version_vector)
            state.merged_vector = after_vector
            state.entry_ids.append(entry.entry_id)

            field_updates: list[dict[str, Any]] = []
            for field_name in ordered_field_names(list(entry.changes.keys())):
                value = entry.changes[field_name]
                observation = FieldObservation(
                    field_name=field_name,
                    value=value,
                    site_id=entry.site_id,
                    entry_id=entry.entry_id,
                    logical_time=entry.logical_time,
                    version_vector=canonical_vector(entry.version_vector),
                    source_index=entry.source_index,
                    replay_relation=relation,
                    compared_vector=before_vector,
                    sequence=sequence,
                    delivery_count=entry.delivery_count,
                    entry_id_generated=entry.entry_id_generated,
                )
                state.observations.setdefault(field_name, []).append(observation)
                field_updates.append(
                    {
                        "field_name": field_name,
                        "field_label": field_label(field_name),
                        "value": value,
                        "source_site_id": entry.site_id,
                        "entry_id": entry.entry_id,
                        "logical_time": entry.logical_time,
                    }
                )

            decision = {
                "decision_sequence": sequence,
                "decision_id": f"DEC-{stable_hash(entry.object_key, entry.entry_id, length=12)}",
                "plot_id": entry.plot_id,
                "species_id": entry.species_id,
                "object_key": entry.object_key,
                "entry_id": entry.entry_id,
                "site_id": entry.site_id,
                "logical_time": entry.logical_time,
                "version_vector_source": entry.version_vector_source,
                "candidate_version_vector": canonical_vector(entry.version_vector),
                "current_version_vector_before": before_vector,
                "merged_version_vector_after": after_vector,
                "relation": relation,
                "relation_label": {
                    RELATION_SUCCESSOR: "因果后继，直接进入字段历史裁决",
                    RELATION_PREDECESSOR: "因果前驱，不覆盖较新对象向量，字段仍参与逐字段裁决",
                    RELATION_CONCURRENT: "并发更新，按字段合并或生成冲突",
                    RELATION_EQUAL: "版本向量相等，按重复/同向量规则处理",
                }[relation],
                "field_updates": field_updates,
                "delivery_count": entry.delivery_count,
            }
            self.decisions.append(decision)

        return self.finalize()

    def _baseline_observation(self, record: BaselineRecord, field_name: str) -> FieldObservation:
        return FieldObservation(
            field_name=field_name,
            value=record.values[field_name],
            site_id="BASELINE",
            entry_id=None,
            logical_time=None,
            version_vector=canonical_vector(record.version_vector),
            source_index=record.source_index,
            replay_relation="baseline_origin",
            compared_vector=canonical_vector(record.version_vector),
            sequence=0,
            source_kind="baseline_snapshot",
            delivery_count=1,
        )

    def _candidate_from_observation(self, observation: FieldObservation, index: int) -> dict[str, Any]:
        return {
            "candidate_index": index,
            "value": observation.value,
            "site_id": observation.site_id,
            "entry_id": observation.entry_id,
            "logical_time": observation.logical_time,
            "version_vector": canonical_vector(observation.version_vector),
            "replay_relation": observation.replay_relation,
            "compared_state_version_vector": canonical_vector(observation.compared_vector),
            "source_kind": observation.source_kind,
            "delivery_count": observation.delivery_count,
            "entry_id_generated": observation.entry_id_generated,
        }

    def _resolve_field(
        self,
        plot_id: str,
        species_id: str,
        field_name: str,
        state: ObjectState,
    ) -> tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any] | None]:
        key = state.key
        observations: list[FieldObservation] = []
        if state.baseline is not None and field_name in state.baseline.values:
            observations.append(self._baseline_observation(state.baseline, field_name))
        observations.extend(state.observations.get(field_name, []))

        maximal: list[FieldObservation] = []
        for observation in observations:
            dominated = any(
                other is not observation
                and strictly_dominates(other.version_vector, observation.version_vector)
                for other in observations
            )
            if not dominated:
                maximal.append(observation)

        candidate_dicts = [self._candidate_from_observation(obs, index) for index, obs in enumerate(maximal)]
        candidate_dicts.sort(key=_candidate_sort_key)
        for new_index, candidate in enumerate(candidate_dicts):
            candidate["candidate_index"] = new_index

        field_base = {
            "plot_id": plot_id,
            "species_id": species_id,
            "object_key": key,
            "field_name": field_name,
            "field_label": field_label(field_name),
            "history_count": len(observations),
            "maximal_candidate_count": len(candidate_dicts),
        }

        if len(candidate_dicts) == 1:
            selected_obs = maximal[0]
            candidate = candidate_dicts[0]
            is_baseline = selected_obs.source_kind == "baseline_snapshot"
            trace_status = "traced"
            review_reason: str | None = None
            resolution_basis = "baseline_snapshot_value" if is_baseline else "unique_maximal_version_vector"

            source = {
                "source_id": f"VS-{stable_hash(key, field_name, candidate['entry_id'] or 'BASELINE', length=14)}",
                **field_base,
                "adopted_value": selected_obs.value,
                "resolution_status": "adopted",
                "source_kind": selected_obs.source_kind,
                "site_id": None if is_baseline else selected_obs.site_id,
                "source_site_id": selected_obs.site_id,
                "entry_id": selected_obs.entry_id,
                "logical_time": selected_obs.logical_time,
                "version_vector": canonical_vector(selected_obs.version_vector),
                "version_vector_relation": selected_obs.replay_relation,
                "compared_state_version_vector": canonical_vector(selected_obs.compared_vector),
                "resolution_basis": resolution_basis,
                "trace_status": trace_status,
                "review_reason": review_reason,
                "delivery_count": selected_obs.delivery_count,
                "entry_id_generated": selected_obs.entry_id_generated,
            }
            resolution = {
                **field_base,
                "status": "adopted",
                "value": selected_obs.value,
                "source": source,
                "candidates": candidate_dicts,
                "reason": "存在唯一未被任何版本向量严格支配的观测值",
            }
            return resolution, None, source

        unique_values = {
            json.dumps(candidate["value"], ensure_ascii=False, sort_keys=True, default=str)
            for candidate in candidate_dicts
        }
        if len(unique_values) == 1:
            value = candidate_dicts[0]["value"]
            source = {
                "source_id": f"VS-{stable_hash(key, field_name, 'equal-concurrent', length=14)}",
                **field_base,
                "adopted_value": value,
                "resolution_status": "adopted_pending_source_review",
                "source_kind": "multiple_concurrent_log_entries",
                "site_id": None,
                "source_site_id": None,
                "entry_id": None,
                "logical_time": None,
                "version_vector": merge_vectors(*(c["version_vector"] for c in candidate_dicts)),
                "version_vector_relation": RELATION_CONCURRENT,
                "compared_state_version_vector": {},
                "resolution_basis": "equal_value_concurrent_observations",
                "trace_status": "pending_verification",
                "review_reason": "多个不可偏序日志条目对同一字段给出相同取值，无法唯一追溯到单一日志条目",
                "candidate_entry_ids": [c["entry_id"] for c in candidate_dicts],
                "delivery_count": sum(int(c.get("delivery_count") or 1) for c in candidate_dicts),
                "entry_id_generated": False,
            }
            resolution = {
                **field_base,
                "status": "adopted_pending_source_review",
                "value": value,
                "source": source,
                "candidates": candidate_dicts,
                "reason": "并发观测取值相同，可保留值但来源需人工核验",
            }
            return resolution, None, source

        relation_between = compare_vectors(
            candidate_dicts[0]["version_vector"], candidate_dicts[1]["version_vector"]
        )
        conflict_id = f"CF_{plot_id}_{species_id}_{field_name}"
        conflict = {
            "conflict_id": conflict_id,
            "plot_id": plot_id,
            "species_id": species_id,
            "object_key": key,
            "field_name": field_name,
            "field_label": field_label(field_name),
            "conflict_type": "same_field_concurrent",
            "conflict_relation": relation_between,
            "status": "pending_manual",
            "candidate_count": len(candidate_dicts),
            "candidates": candidate_dicts,
            "participating_version_vectors": [c["version_vector"] for c in candidate_dicts],
            "reason": "同一字段存在多个不可偏序且取值不同的并发更新，内核不选择任一方",
        }
        manual = {
            "confirmation_id": f"MC_{plot_id}_{species_id}_{field_name}",
            "conflict_id": conflict_id,
            "plot_id": plot_id,
            "species_id": species_id,
            "object_key": key,
            "field_name": field_name,
            "field_label": field_label(field_name),
            "status": "pending_manual",
            "decision_required": "从候选观测中选择保留值，或录入新的人工复查值",
            "parties": [
                {
                    "side": f"SIDE_{index + 1}",
                    "value": candidate["value"],
                    "site_id": candidate["site_id"],
                    "entry_id": candidate["entry_id"],
                    "logical_time": candidate["logical_time"],
                    "version_vector": candidate["version_vector"],
                }
                for index, candidate in enumerate(candidate_dicts)
            ],
            "candidates": candidate_dicts,
            "original_values_preserved": [candidate["value"] for candidate in candidate_dicts],
            "instruction": "人工确认前，合并记录中该字段保持 null；双方原值完整保留在本清单与冲突表中。",
        }
        resolution = {
            **field_base,
            "status": "conflict",
            "value": None,
            "source": None,
            "candidates": candidate_dicts,
            "conflict_id": conflict_id,
            "reason": conflict["reason"],
        }
        return resolution, conflict, manual

    def finalize(self) -> dict[str, Any]:
        all_keys = set(self.baseline_by_key) | set(self.states)
        sorted_keys = sorted(all_keys, key=lambda key: key.split("::", 1))

        merged_records: list[dict[str, Any]] = []
        conflicts: list[dict[str, Any]] = []
        manual_items: list[dict[str, Any]] = []
        sources: list[dict[str, Any]] = []
        audits: list[dict[str, Any]] = []

        for key in sorted_keys:
            plot_id, species_id = key.split("::", 1)
            state = self.states.get(key) or ObjectState(
                plot_id=plot_id,
                species_id=species_id,
                baseline=self.baseline_by_key.get(key),
                merged_vector=canonical_vector(self.baseline_by_key[key].version_vector)
                if key in self.baseline_by_key
                else {},
            )
            self.states[key] = state

            field_names = set(state.observations.keys())
            if state.baseline is not None:
                field_names.update(state.baseline.values.keys())

            values: dict[str, Any] = {}
            field_resolutions: list[dict[str, Any]] = []
            conflict_fields: list[str] = []
            adopted_fields: list[str] = []
            pending_source_fields: list[str] = []

            for field_name in ordered_field_names(field_names):
                resolution, conflict, source = self._resolve_field(plot_id, species_id, field_name, state)
                field_resolutions.append(resolution)
                values[field_name] = resolution["value"]
                if conflict is not None:
                    conflicts.append(conflict)
                    manual_items.append(self._manual_from_conflict(conflict))
                    conflict_fields.append(field_name)
                elif source is not None:
                    sources.append(source)
                    adopted_fields.append(field_name)
                    if source["trace_status"] == "pending_verification":
                        pending_source_fields.append(field_name)

            duplicate_extra = sum(
                max(0, entry.delivery_count - 1)
                for entry in self.dedup.entries
                if entry.object_key == key
            ) if self.dedup else 0

            record = {
                "plot_id": plot_id,
                "species_id": species_id,
                "object_key": key,
                "status": "requires_manual_confirmation" if conflict_fields else "auto_merged",
                "values": values,
                "field_status": {
                    resolution["field_name"]: resolution["status"] for resolution in field_resolutions
                },
                "field_resolutions": field_resolutions,
                "adopted_fields": adopted_fields,
                "conflict_fields": conflict_fields,
                "pending_source_fields": pending_source_fields,
                "version_vector": canonical_vector(state.merged_vector),
                "baseline_version_vector": canonical_vector(
                    state.baseline.version_vector if state.baseline else {}
                ),
                "entry_ids": list(state.entry_ids),
                "unique_entry_count": len(state.entry_ids),
                "duplicate_extra_deliveries": duplicate_extra,
            }
            merged_records.append(record)
            audits.append(
                {
                    "object_key": key,
                    "plot_id": plot_id,
                    "species_id": species_id,
                    "merged_version_vector": record["version_vector"],
                    "field_history": {
                        field_name: [
                            {
                                "entry_id": obs.entry_id,
                                "site_id": obs.site_id,
                                "logical_time": obs.logical_time,
                                "value": obs.value,
                                "version_vector": obs.version_vector,
                                "replay_relation": obs.replay_relation,
                            }
                            for obs in observations
                        ]
                        for field_name, observations in state.observations.items()
                    },
                }
            )

        conflicts.sort(key=lambda item: (item["plot_id"], item["species_id"], item["field_name"]))
        manual_items.sort(key=lambda item: (item["plot_id"], item["species_id"], item["field_name"]))
        sources.sort(key=lambda item: (item["plot_id"], item["species_id"], item["field_name"], item["source_id"]))
        decisions = list(self.decisions)

        relation_counts = {
            RELATION_SUCCESSOR: 0,
            RELATION_CONCURRENT: 0,
            RELATION_PREDECESSOR: 0,
            RELATION_EQUAL: 0,
        }
        for decision in decisions:
            relation_counts[decision["relation"]] = relation_counts.get(decision["relation"], 0) + 1

        counts = {
            "baseline_objects": len(self.baseline_by_key),
            "merged_objects": len(merged_records),
            "unique_log_entries": len(self.dedup.entries) if self.dedup else 0,
            "raw_log_deliveries": self.dedup.raw_count if self.dedup else 0,
            "duplicate_delivery_groups": len(self.duplicate_reports),
            "duplicate_extra_deliveries": sum(report["raw_delivery_count"] - 1 for report in self.duplicate_reports),
            "replay_decisions": len(decisions),
            "relation_counts": relation_counts,
            "field_conflicts": len(conflicts),
            "manual_confirmations": len(manual_items),
            "adopted_value_sources": len(sources),
            "pending_verification_sources": sum(1 for source in sources if source["trace_status"] == "pending_verification"),
        }

        return {
            "schema_version": "1.0",
            "engine": "canopy_kernel",
            "merged_records": merged_records,
            "field_conflicts": conflicts,
            "manual_confirmations": manual_items,
            "value_sources": sources,
            "replay_decisions": decisions,
            "duplicate_deliveries": self.duplicate_reports,
            "object_audits": audits,
            "counts": counts,
        }

    @staticmethod
    def _manual_from_conflict(conflict: dict[str, Any]) -> dict[str, Any]:
        return {
            "confirmation_id": conflict["conflict_id"].replace("CF_", "MC_", 1),
            "conflict_id": conflict["conflict_id"],
            "plot_id": conflict["plot_id"],
            "species_id": conflict["species_id"],
            "object_key": conflict["object_key"],
            "field_name": conflict["field_name"],
            "field_label": conflict["field_label"],
            "status": "pending_manual",
            "decision_required": "从候选观测中选择保留值，或录入新的人工复查值",
            "parties": [
                {
                    "side": f"SIDE_{index + 1}",
                    "value": candidate["value"],
                    "site_id": candidate["site_id"],
                    "entry_id": candidate["entry_id"],
                    "logical_time": candidate["logical_time"],
                    "version_vector": candidate["version_vector"],
                }
                for index, candidate in enumerate(conflict["candidates"])
            ],
            "candidates": conflict["candidates"],
            "original_values_preserved": [candidate["value"] for candidate in conflict["candidates"]],
            "instruction": "人工确认前，合并记录中该字段保持 null；双方原值完整保留在本清单与冲突表中。",
        }


def reconcile_dataset(
    baseline: BaselineSnapshot | list[BaselineRecord] | None,
    entries: list[LogEntry],
) -> dict[str, Any]:
    """便捷入口：对已解析基线和日志执行完整裁决。"""
    engine = ReconciliationEngine(baseline)
    return engine.replay(entries)
