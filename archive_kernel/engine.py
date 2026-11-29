"""Version-aware archive state machine, completeness evaluator, and search."""

from __future__ import annotations

import hashlib
import json
import sys
from collections import defaultdict
from typing import Any, Iterable

from .models import (
    ACTIVE_STATUSES,
    E_VERSION_CHAIN,
    REQUIRED_MATERIALS,
    SECURITY_RANK,
    STATUS_ACTIVE,
    STATUS_EFFECTIVE,
    STATUS_PENDING_MANUAL,
    STATUS_REPLACED,
    STATUS_SUPERSEDED,
    STATUS_WITHDRAWN,
    TYPE_BLOCKED,
    TYPE_COMPLETE,
    TYPE_CONFLICT,
    TYPE_MISSING,
    TYPE_NOT_REQUIRED,
    CanonicalizationError,
    ChainInfo,
    MaterialState,
    NormalizedMaterial,
    TypeConclusion,
    canonical_event_type,
    canonical_formed_at,
    canonical_material_type,
    canonical_security_level,
    canonical_stage,
    event_hash,
    formed_at_datetime,
    logical_sort_key,
    normalize_party,
    pick,
    stable_json,
)


def _version_time(material: NormalizedMaterial):
    return formed_at_datetime(material.formed_at)


def version_relation(
    left: NormalizedMaterial, right: NormalizedMaterial
) -> str:
    """Return before/after/indeterminate for the joint version partial order."""
    version_cmp = (left.version_no > right.version_no) - (
        left.version_no < right.version_no
    )
    time_cmp = (_version_time(left) > _version_time(right)) - (
        _version_time(left) < _version_time(right)
    )
    if version_cmp == 0 and time_cmp == 0:
        return "equal"
    if version_cmp == 0 or time_cmp == 0:
        return "indeterminate"
    if version_cmp > 0 and time_cmp > 0:
        return "after"
    if version_cmp < 0 and time_cmp < 0:
        return "before"
    return "indeterminate"


class ArchiveKernel:
    """Incremental archive kernel over declarations and logical-time events."""

    def __init__(
        self,
        materials: Iterable[NormalizedMaterial] | Any,
        *,
        storage: Any | None = None,
        clearance: str = "internal",
        load_existing: bool = True,
        emit_stderr: bool = True,
        full_recompute: bool = False,
        normalization_rejections: Iterable[dict[str, Any]] | None = None,
    ):
        if hasattr(materials, "materials"):
            normalization_result = materials
            material_values = list(normalization_result.materials)
            if normalization_rejections is None:
                normalization_rejections = normalization_result.rejections
        else:
            material_values = list(materials)
        self.clearance = canonical_security_level(clearance)
        self.clearance_rank = SECURITY_RANK[self.clearance]
        self.storage = storage
        self.emit_stderr = emit_stderr
        self.full_recompute = full_recompute

        self.materials: dict[str, NormalizedMaterial] = {
            material.material_id: material for material in material_values
        }
        self.states: dict[str, MaterialState] = {
            material_id: MaterialState(
                material_id,
                predecessor_id=material.declared_predecessor_id,
            )
            for material_id, material in self.materials.items()
        }
        self.type_results: dict[tuple[str, str, str], TypeConclusion] = {}
        self.case_results: dict[tuple[str, str], dict[str, Any]] = {}
        self.scopes: set[tuple[str, str]] = set()
        self.scope_types: dict[tuple[str, str], set[str]] = defaultdict(set)
        self.processed_events: dict[str, dict[str, Any]] = {}
        self.recompute_log: list[dict[str, Any]] = []
        self.event_results: list[dict[str, Any]] = []
        self.diagnostics: list[dict[str, Any]] = []
        self.normalization_rejections = list(normalization_rejections or [])
        self.last_cursor: tuple[Any, int, str] | None = None
        self._reported_chain_errors: set[tuple[str, str, str]] = set()

        loaded_snapshot = False
        stored_clearance: str | None = None
        if storage is not None:
            storage.initialize()
            if load_existing:
                stored_clearance = storage.load_meta_value("clearance")
                loaded_materials, loaded_states = storage.load_material_snapshot()
                if loaded_materials:
                    loaded_snapshot = True
                    self.materials.update(loaded_materials)
                    self.states.update(loaded_states)
                    self.type_results = storage.load_type_conclusions()
                    self.case_results = storage.load_case_results()
                    self.processed_events = storage.load_processed_events()
                    self.recompute_log = storage.load_recompute_log()
                    persisted_rejections = storage.load_normalization_rejections()
                    if persisted_rejections:
                        known = {
                            stable_json(item)
                            for item in self.normalization_rejections
                        }
                        for item in persisted_rejections:
                            if stable_json(item) not in known:
                                self.normalization_rejections.append(item)
                    self.last_cursor = self._load_last_cursor(storage)
            if stored_clearance is None:
                storage.set_meta_value("clearance", self.clearance)

        for material in self.materials.values():
            if material.material_id not in self.states:
                self.states[material.material_id] = MaterialState(
                    material.material_id,
                    predecessor_id=material.declared_predecessor_id,
                )
            self._register_scope(material.case_no, material.trial_stage)
            self.scope_types[(material.case_no, material.trial_stage)].add(
                material.material_type
            )

        all_keys = set(self._all_type_keys())
        clearance_changed = (
            stored_clearance is not None
            and canonical_security_level(stored_clearance) != self.clearance
        )
        if clearance_changed:
            self.recompute_all(event_id="clearance-change")
            if storage is not None:
                storage.set_meta_value("clearance", self.clearance)
        elif not loaded_snapshot or not self.type_results:
            self.recompute_all(event_id="bootstrap")
        else:
            missing_keys = all_keys - set(self.type_results)
            if missing_keys:
                self._recompute_keys(missing_keys, event_id="restore-scope")
            for scope in self.scopes:
                if scope not in self.case_results:
                    self._aggregate_case(
                        scope[0], scope[1], "restore-scope"
                    )

        if storage is not None and (not loaded_snapshot or clearance_changed):
            self._persist()

    # ------------------------------------------------------------------
    # Diagnostics, scopes, and event normalization
    # ------------------------------------------------------------------

    def _emit(
        self,
        code: str,
        message: str,
        context: dict[str, Any] | None = None,
    ) -> None:
        diagnostic = {
            "code": code,
            "message": message,
            "context": context or {},
        }
        self.diagnostics.append(diagnostic)
        if self.emit_stderr:
            print(
                f"{code} {stable_json({'message': message, 'context': context or {}})}",
                file=sys.stderr,
            )

    def _report_chain_error(self, info: ChainInfo) -> None:
        key = (
            info.material_id,
            info.error_code or E_VERSION_CHAIN,
            info.message or "",
        )
        if key in self._reported_chain_errors:
            return
        self._reported_chain_errors.add(key)
        self._emit(
            E_VERSION_CHAIN,
            info.message or "invalid version chain",
            {
                "material_id": info.material_id,
                "trace_chain": list(info.trace_chain),
            },
        )

    def _register_scope(self, case_no: str, trial_stage: str) -> None:
        scope = (case_no, trial_stage)
        self.scopes.add(scope)
        self.scope_types[scope].update(REQUIRED_MATERIALS.get(trial_stage, ()))

    def _all_type_keys(self) -> list[tuple[str, str, str]]:
        keys: list[tuple[str, str, str]] = []
        for case_no, trial_stage in sorted(self.scopes):
            for material_type in sorted(
                self.scope_types[(case_no, trial_stage)]
            ):
                keys.append((case_no, trial_stage, material_type))
        return keys

    def _canonical_event(self, event: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(event, dict):
            raise CanonicalizationError("event must be an object")
        event_type_value = pick(event, ("event_type", "type", "kind"))
        if event_type_value is None:
            raise CanonicalizationError("event type is required")
        event_type = canonical_event_type(event_type_value)
        logical_time_value = pick(
            event, ("logical_time", "logicalTime", "at", "timestamp")
        )
        if logical_time_value is None:
            raise CanonicalizationError("event logical_time is required")
        logical_time = canonical_formed_at(logical_time_value)
        sequence_value = pick(event, ("sequence", "seq", "logical_sequence"))
        sequence = 0 if sequence_value is None else int(sequence_value)

        case_no = pick(event, ("case_no", "caseNumber", "case_id"))
        if case_no is not None:
            if not isinstance(case_no, str) or not case_no.strip():
                raise CanonicalizationError("event case_no must be a string")
            case_no = case_no.strip()
        trial_stage = pick(event, ("trial_stage", "stage", "phase"))
        if trial_stage is not None:
            trial_stage = canonical_stage(trial_stage)
        material_type = pick(event, ("material_type", "materialType"))
        if material_type is not None:
            material_type = canonical_material_type(material_type)

        ids: list[str] = []
        raw_ids = pick(event, ("material_ids", "materialIds"))
        if isinstance(raw_ids, list):
            ids.extend(str(item).strip() for item in raw_ids if str(item).strip())
        single_id = pick(event, ("material_id", "materialId", "target_material_id"))
        if single_id is not None:
            if not isinstance(single_id, str) or not single_id.strip():
                raise CanonicalizationError(
                    "event material_id must be a non-empty string"
                )
            ids.append(single_id.strip())
        old_id = pick(event, ("old_material_id", "oldMaterialId", "from_material_id"))
        new_id = pick(event, ("new_material_id", "newMaterialId", "to_material_id"))
        for label, value in (("old_material_id", old_id), ("new_material_id", new_id)):
            if value is not None and (
                not isinstance(value, str) or not value.strip()
            ):
                raise CanonicalizationError(f"event {label} must be a string")
        if old_id is not None:
            old_id = old_id.strip()
        if new_id is not None:
            new_id = new_id.strip()

        canonical: dict[str, Any] = {
            "event_id": None,
            "event_type": event_type,
            "logical_time": logical_time,
            "sequence": sequence,
            "case_no": case_no,
            "trial_stage": trial_stage,
            "material_type": material_type,
            "material_ids": sorted(set(ids)),
            "old_material_id": old_id,
            "new_material_id": new_id,
        }
        event_id_value = pick(event, ("event_id", "eventId", "id"))
        if event_id_value is not None:
            if not isinstance(event_id_value, str) or not event_id_value.strip():
                raise CanonicalizationError("event id must be a non-empty string")
            canonical["event_id"] = event_id_value.strip()
        else:
            digest = hashlib.sha256(
                stable_json(canonical).encode("utf-8")
            ).hexdigest()
            canonical["event_id"] = f"evt-{digest[:16]}"
        canonical["_hash"] = event_hash(canonical)
        canonical["_sort_key"] = logical_sort_key(
            canonical["logical_time"],
            canonical["sequence"],
            canonical["event_id"],
        )
        return canonical

    def _material_ids_for_event(self, event: dict[str, Any]) -> list[str]:
        if event["event_type"] in {"archive", "retrial_append"}:
            return list(event["material_ids"])
        if event["event_type"] == "replace":
            return [
                item
                for item in (event["old_material_id"], event["new_material_id"])
                if item
            ]
        if event["event_type"] == "withdraw":
            return list(event["material_ids"])
        return []

    # ------------------------------------------------------------------
    # Chains and version ordering
    # ------------------------------------------------------------------

    def chain_info(
        self,
        material_id: str,
        *,
        projections: dict[str, str | None] | None = None,
        ignore_unarchived_roots: Iterable[str] = (),
        report: bool = False,
    ) -> ChainInfo:
        ignore_roots = set(ignore_unarchived_roots)
        trace: list[str] = []
        seen: set[str] = set()
        current: str | None = material_id
        root_material = self.materials.get(material_id)
        while current is not None:
            if current not in self.materials or current not in self.states:
                info = ChainInfo(
                    material_id=material_id,
                    valid=False,
                    trace_chain=tuple(trace),
                    error_code=E_VERSION_CHAIN,
                    message=f"version chain points to undeclared material {current!r}",
                )
                if report:
                    self._report_chain_error(info)
                return info
            current_material = self.materials[current]
            if root_material is not None and current != material_id and (
                current_material.case_no != root_material.case_no
                or current_material.trial_stage != root_material.trial_stage
                or current_material.material_type
                != root_material.material_type
            ):
                info = ChainInfo(
                    material_id=material_id,
                    valid=False,
                    trace_chain=tuple(trace + [current]),
                    error_code=E_VERSION_CHAIN,
                    message=(
                        "version chain crosses case/stage/material-type "
                        f"partition at {current!r}"
                    ),
                )
                if report:
                    self._report_chain_error(info)
                return info
            if current in seen:
                info = ChainInfo(
                    material_id=material_id,
                    valid=False,
                    trace_chain=tuple(trace + [current]),
                    error_code=E_VERSION_CHAIN,
                    message=f"version chain cycle detected at {current!r}",
                )
                if report:
                    self._report_chain_error(info)
                return info
            seen.add(current)
            trace.append(current)
            state = self.states[current]
            if (
                state.archived_at is None
                and current not in ignore_roots
            ):
                info = ChainInfo(
                    material_id=material_id,
                    valid=False,
                    trace_chain=tuple(trace),
                    error_code=E_VERSION_CHAIN,
                    message=(
                        "version chain contains material "
                        f"{current!r} before it was archived"
                    ),
                )
                if report:
                    self._report_chain_error(info)
                return info
            if projections is not None and current in projections:
                current = projections[current]
            else:
                current = state.predecessor_id
        return ChainInfo(
            material_id=material_id,
            valid=True,
            trace_chain=tuple(trace),
            origin_id=trace[-1] if trace else material_id,
        )

    def _would_create_cycle(self, leaf_id: str, predecessor_id: str) -> bool:
        seen: set[str] = set()
        current: str | None = predecessor_id
        while current is not None:
            if current == leaf_id:
                return True
            if current in seen:
                return True
            seen.add(current)
            state = self.states.get(current)
            if state is None:
                return False
            current = state.predecessor_id
        return False

    def _precheck_projected_chains(
        self,
        roots: Iterable[str],
        projections: dict[str, str | None],
    ) -> ChainInfo | None:
        roots_set = set(roots)
        for root in roots:
            info = self.chain_info(
                root,
                projections=projections,
                ignore_unarchived_roots=roots_set,
                report=True,
            )
            if not info.valid:
                return info
        return None

    @staticmethod
    def _conflict_reason(
        candidates: list[NormalizedMaterial],
    ) -> str:
        details = ", ".join(
            f"{item.material_id}=v{item.version_no}@{item.formed_at}"
            for item in sorted(candidates, key=lambda value: value.material_id)
        )
        return f"VERSION_ORDER_CONFLICT: {details}"

    def _resolve_type(
        self,
        key: tuple[str, str, str],
        event_id: str,
    ) -> tuple[str | None, list[str]]:
        case_no, trial_stage, material_type = key
        candidate_ids = [
            material_id
            for material_id, state in self.states.items()
            if state.status in ACTIVE_STATUSES
            and self.materials[material_id].case_no == case_no
            and self.materials[material_id].trial_stage == trial_stage
            and self.materials[material_id].material_type == material_type
        ]
        candidates = [self.materials[item] for item in candidate_ids]

        if not candidates:
            return None, []
        if len(candidates) == 1:
            material = candidates[0]
            info = self.chain_info(material.material_id, report=True)
            state = self.states[material.material_id]
            state.updated_by_event_id = event_id
            if info.valid:
                state.status = STATUS_EFFECTIVE
                state.conflict_reason = None
                return material.material_id, [material.material_id]
            state.status = STATUS_PENDING_MANUAL
            state.conflict_reason = f"{E_VERSION_CHAIN}: {info.message}"
            return None, [material.material_id]

        indeterminate = False
        for index, left in enumerate(candidates):
            for right in candidates[index + 1 :]:
                relation = version_relation(left, right)
                if relation in {"equal", "indeterminate"}:
                    indeterminate = True
                    break
            if indeterminate:
                break

        chain_errors: list[str] = []
        for material in candidates:
            info = self.chain_info(material.material_id, report=True)
            if not info.valid:
                chain_errors.append(
                    f"{material.material_id}: {info.message}"
                )

        if indeterminate or chain_errors:
            reasons = []
            if indeterminate:
                reasons.append(self._conflict_reason(candidates))
            reasons.extend(f"{E_VERSION_CHAIN}: {item}" for item in chain_errors)
            reason = "; ".join(reasons)
            for material in candidates:
                state = self.states[material.material_id]
                state.status = STATUS_PENDING_MANUAL
                state.conflict_reason = reason
                state.updated_by_event_id = event_id
            return None, sorted(candidate_ids)

        winner: NormalizedMaterial | None = None
        for material in candidates:
            if all(
                version_relation(material, other) == "after"
                for other in candidates
                if other.material_id != material.material_id
            ):
                winner = material
                break
        if winner is None:
            reason = self._conflict_reason(candidates)
            for material in candidates:
                state = self.states[material.material_id]
                state.status = STATUS_PENDING_MANUAL
                state.conflict_reason = reason
                state.updated_by_event_id = event_id
            return None, sorted(candidate_ids)

        for material in candidates:
            state = self.states[material.material_id]
            state.updated_by_event_id = event_id
            if material.material_id == winner.material_id:
                state.status = STATUS_EFFECTIVE
                state.conflict_reason = None
            else:
                state.status = STATUS_SUPERSEDED
                state.conflict_reason = None
        return winner.material_id, sorted(candidate_ids)

    # ------------------------------------------------------------------
    # Completeness and incremental recomputation
    # ------------------------------------------------------------------

    def _compute_type_conclusion(
        self,
        key: tuple[str, str, str],
        event_id: str,
    ) -> TypeConclusion:
        case_no, trial_stage, material_type = key
        required_types = REQUIRED_MATERIALS.get(trial_stage, ())
        required = material_type in required_types
        active_ids = sorted(
            material_id
            for material_id, state in self.states.items()
            if state.status in ACTIVE_STATUSES
            and self.materials[material_id].case_no == case_no
            and self.materials[material_id].trial_stage == trial_stage
            and self.materials[material_id].material_type == material_type
        )
        effective_ids = sorted(
            material_id
            for material_id in active_ids
            if self.states[material_id].status == STATUS_EFFECTIVE
        )

        reasons: list[str] = []
        effective_evidence: dict[str, Any] | None = None
        state_value = TYPE_MISSING if required else TYPE_NOT_REQUIRED
        complete = False
        missing = False
        blocked = False

        if len(effective_ids) == 1 and len(active_ids) == 1:
            material = self.materials[effective_ids[0]]
            info = self.chain_info(material.material_id, report=True)
            if not info.valid:
                state_value = TYPE_BLOCKED
                blocked = True
                reasons.append(
                    f"{E_VERSION_CHAIN}: {info.message or 'invalid chain'}"
                )
            else:
                effective_evidence = {
                    "material_id": material.material_id,
                    "content_digest": material.content_digest,
                    "version_no": material.version_no,
                    "formed_at": material.formed_at,
                    "security_level": material.security_level,
                    "security_rank": material.security_rank,
                    "source_schema_version": material.source_schema_version,
                    "schema_version": material.source_schema_version,
                    "source_ref": material.source_ref.to_dict(),
                    "trace_chain": list(info.trace_chain),
                    "origin_id": info.origin_id,
                }
                if material.security_rank <= self.clearance_rank:
                    state_value = TYPE_COMPLETE
                    complete = True
                else:
                    state_value = TYPE_BLOCKED
                    blocked = True
                    reasons.append("security_level_exceeds_clearance")
        elif active_ids:
            state_value = TYPE_CONFLICT
            blocked = True
            active_reasons = sorted(
                {
                    self.states[item].conflict_reason
                    for item in active_ids
                    if self.states[item].conflict_reason
                }
            )
            if active_reasons:
                reasons.extend(active_reasons)
            else:
                reasons.append(
                    self._conflict_reason(
                        [self.materials[item] for item in active_ids]
                    )
                )
        elif required:
            state_value = TYPE_MISSING
            missing = True
            reasons.append("required_material_not_archived")
        else:
            state_value = TYPE_NOT_REQUIRED

        old = self.type_results.get(key)
        return TypeConclusion(
            case_no=case_no,
            trial_stage=trial_stage,
            material_type=material_type,
            required=required,
            state=state_value,
            complete=complete,
            missing=missing,
            blocked=blocked,
            reasons=reasons,
            effective=effective_evidence,
            active_candidate_ids=active_ids,
            revision=(old.revision + 1 if old else 1),
            updated_by_event_id=event_id,
        )

    def _recompute_keys(
        self,
        keys: Iterable[tuple[str, str, str]],
        event_id: str,
    ) -> list[tuple[str, str, str]]:
        recomputed: list[tuple[str, str, str]] = []
        touched_scopes: set[tuple[str, str]] = set()
        for key in sorted(set(keys)):
            if key[2] not in self.scope_types[(key[0], key[1])]:
                continue
            conclusion = self._compute_type_conclusion(key, event_id)
            self.type_results[key] = conclusion
            recomputed.append(key)
            touched_scopes.add((key[0], key[1]))
            self.recompute_log.append(
                {
                    "event_id": event_id,
                    "case_no": key[0],
                    "trial_stage": key[1],
                    "material_type": key[2],
                    "revision_after": conclusion.revision,
                }
            )
        for case_no, trial_stage in sorted(touched_scopes):
            self._aggregate_case(case_no, trial_stage, event_id)
        return recomputed

    def _aggregate_case(
        self, case_no: str, trial_stage: str, event_id: str
    ) -> None:
        scope = (case_no, trial_stage)
        required_types = list(REQUIRED_MATERIALS.get(trial_stage, ()))
        missing_types: list[str] = []
        blocked_type_names: list[str] = []
        blocked_type_details: list[dict[str, Any]] = []
        evidence_by_type: dict[str, dict[str, Any] | None] = {}
        all_complete = True
        for material_type in required_types:
            key = (case_no, trial_stage, material_type)
            conclusion = self.type_results.get(key)
            if conclusion is None:
                conclusion = self._compute_type_conclusion(key, event_id)
                self.type_results[key] = conclusion
            evidence_by_type[material_type] = conclusion.effective
            if conclusion.state == TYPE_MISSING:
                missing_types.append(material_type)
                all_complete = False
            elif conclusion.state in {TYPE_BLOCKED, TYPE_CONFLICT}:
                blocked_type_names.append(material_type)
                blocked_type_details.append(
                    {
                        "material_type": material_type,
                        "state": conclusion.state,
                        "reasons": list(conclusion.reasons),
                        "effective_material_id": (
                            conclusion.effective or {}
                        ).get("material_id"),
                        "security_level": (
                            conclusion.effective or {}
                        ).get("security_level"),
                        "required_clearance": (
                            conclusion.effective or {}
                        ).get("security_level"),
                    }
                )
                all_complete = False
            elif not conclusion.complete:
                all_complete = False

        previous = self.case_results.get(scope)
        revision = int(previous.get("revision", 0)) + 1 if previous else 1
        self.case_results[scope] = {
            "case_no": case_no,
            "trial_stage": trial_stage,
            "viewer_clearance": self.clearance,
            "complete": all_complete,
            "required_material_types": required_types,
            "missing_material_types": missing_types,
            "blocked_material_types": blocked_type_names,
            "blocked_material_details": blocked_type_details,
            "evidence_by_material_type": evidence_by_type,
            "revision": revision,
            "updated_by_event_id": event_id,
        }

    def recompute_all(self, event_id: str = "full-recompute") -> None:
        keys = self._all_type_keys()
        self.recompute_log = [
            item
            for item in self.recompute_log
            if item.get("event_id") != event_id
        ]
        self._recompute_keys(keys, event_id)

    # ------------------------------------------------------------------
    # Event application
    # ------------------------------------------------------------------

    def _event_scope(
        self, event: dict[str, Any]
    ) -> tuple[str, str, list[str]] | None:
        ids = self._material_ids_for_event(event)
        if not ids:
            return None
        resolved: list[NormalizedMaterial] = []
        for material_id in ids:
            material = self.materials.get(material_id)
            if material is None:
                self._emit(
                    E_VERSION_CHAIN,
                    f"event references undeclared material {material_id!r}",
                    {"event_id": event["event_id"], "material_id": material_id},
                )
                return None
            resolved.append(material)
        cases = {item.case_no for item in resolved}
        stages = {item.trial_stage for item in resolved}
        if len(cases) != 1 or len(stages) != 1:
            self._emit(
                "E_EVENT_PARTITION",
                "an event cannot span multiple cases or trial stages",
                {
                    "event_id": event["event_id"],
                    "material_ids": ids,
                },
            )
            return None
        case_no = next(iter(cases))
        trial_stage = next(iter(stages))
        if event["case_no"] is not None and event["case_no"] != case_no:
            self._emit(
                "E_EVENT_PARTITION",
                "event case_no does not match its materials",
                {"event_id": event["event_id"], "case_no": event["case_no"]},
            )
            return None
        if (
            event["trial_stage"] is not None
            and event["trial_stage"] != trial_stage
        ):
            self._emit(
                "E_EVENT_PARTITION",
                "event trial_stage does not match its materials",
                {
                    "event_id": event["event_id"],
                    "trial_stage": event["trial_stage"],
                },
            )
            return None
        if (
            event["material_type"] is not None
            and any(
                item.material_type != event["material_type"]
                for item in resolved
            )
        ):
            self._emit(
                "E_EVENT_PARTITION",
                "event material_type does not match its materials",
                {
                    "event_id": event["event_id"],
                    "material_type": event["material_type"],
                },
            )
            return None
        return case_no, trial_stage, sorted(
            {item.material_type for item in resolved}
        )

    def _apply_archive_like(
        self,
        event: dict[str, Any],
        case_no: str,
        trial_stage: str,
    ) -> tuple[str, list[tuple[str, str, str]], list[str]]:
        ids = list(event["material_ids"])
        errors: list[str] = []
        for material_id in ids:
            state = self.states[material_id]
            if state.archived_at is not None:
                errors.append(
                    f"material {material_id!r} is already archived"
                )
        if errors:
            return "rejected", [], errors

        projections: dict[str, str | None] = {}
        for material_id in ids:
            material = self.materials[material_id]
            state = self.states[material_id]
            predecessor = state.predecessor_id
            if predecessor is None:
                predecessor = material.declared_predecessor_id
            projections[material_id] = predecessor
        chain_error = self._precheck_projected_chains(ids, projections)
        if chain_error is not None:
            return "rejected", [], [
                f"{E_VERSION_CHAIN}: {chain_error.message}"
            ]

        for material_id in ids:
            state = self.states[material_id]
            material = self.materials[material_id]
            if state.predecessor_id is None:
                state.predecessor_id = material.declared_predecessor_id
            state.archived_at = event["logical_time"]
            state.status = STATUS_ACTIVE
            state.conflict_reason = None
            state.updated_by_event_id = event["event_id"]

        keys = {
            (
                case_no,
                trial_stage,
                self.materials[material_id].material_type,
            )
            for material_id in ids
        }
        return "applied", sorted(keys), []

    def _apply_replace(
        self,
        event: dict[str, Any],
        case_no: str,
        trial_stage: str,
    ) -> tuple[str, list[tuple[str, str, str]], list[str], bool]:
        old_id = event["old_material_id"]
        new_id = event["new_material_id"]
        if not old_id or not new_id:
            return (
                "rejected",
                [],
                ["replace event requires old_material_id and new_material_id"],
                False,
            )
        if old_id == new_id:
            info = ChainInfo(
                material_id=new_id,
                valid=False,
                trace_chain=(new_id,),
                error_code=E_VERSION_CHAIN,
                message="replace event cannot point a version to itself",
            )
            self._report_chain_error(info)
            return "rejected", [], [f"{E_VERSION_CHAIN}: {info.message}"], False
        old = self.materials[old_id]
        new = self.materials[new_id]
        old_state = self.states[old_id]
        new_state = self.states[new_id]
        errors: list[str] = []
        if old_state.archived_at is None:
            errors.append(f"old material {old_id!r} is not archived")
        if new_state.archived_at is not None:
            errors.append(f"new material {new_id!r} is already archived")
        if old_state.status == STATUS_WITHDRAWN:
            errors.append(f"old material {old_id!r} was withdrawn")
        if old_state.status in {STATUS_REPLACED, STATUS_SUPERSEDED}:
            errors.append(
                f"old material {old_id!r} is no longer the replaceable version"
            )
        if old.material_type != new.material_type:
            self._emit(
                "E_EVENT_PARTITION",
                "replacement must keep the same material type",
                {"event_id": event["event_id"]},
            )
            errors.append("replacement material types differ")
        if errors:
            return "rejected", [], errors, False

        if new.declared_predecessor_id not in {None, old_id}:
            info = ChainInfo(
                material_id=new_id,
                valid=False,
                trace_chain=(new_id, new.declared_predecessor_id),
                error_code=E_VERSION_CHAIN,
                message=(
                    "new version declares a different predecessor than "
                    "the replace event"
                ),
            )
            self._report_chain_error(info)
            return "rejected", [], [f"{E_VERSION_CHAIN}: {info.message}"], False

        if self._would_create_cycle(new_id, old_id):
            info = ChainInfo(
                material_id=new_id,
                valid=False,
                trace_chain=(new_id, old_id),
                error_code=E_VERSION_CHAIN,
                message="replacement would create a version-chain cycle",
            )
            self._report_chain_error(info)
            return "rejected", [], [f"{E_VERSION_CHAIN}: {info.message}"], False

        chain_error = self._precheck_projected_chains(
            [new_id], {new_id: old_id}
        )
        if chain_error is not None:
            return "rejected", [], [
                f"{E_VERSION_CHAIN}: {chain_error.message}"
            ], False

        relation = version_relation(new, old)
        conflict = relation in {"equal", "indeterminate"}
        new_state.predecessor_id = old_id
        new_state.archived_at = event["logical_time"]
        new_state.updated_by_event_id = event["event_id"]
        old_state.replaced_by = new_id
        old_state.updated_by_event_id = event["event_id"]

        if conflict:
            reason = (
                "REPLACE_VERSION_ORDER_CONFLICT: "
                f"old={old_id}=v{old.version_no}@{old.formed_at}, "
                f"new={new_id}=v{new.version_no}@{new.formed_at}"
            )
            old_state.status = STATUS_PENDING_MANUAL
            old_state.conflict_reason = reason
            new_state.status = STATUS_PENDING_MANUAL
            new_state.conflict_reason = reason
        else:
            old_state.status = STATUS_REPLACED
            old_state.conflict_reason = None
            new_state.status = STATUS_ACTIVE
            new_state.conflict_reason = None

        key = (case_no, trial_stage, new.material_type)
        return (
            "applied_with_conflict" if conflict else "applied",
            [key],
            [],
            conflict,
        )

    def _apply_withdraw(
        self,
        event: dict[str, Any],
        case_no: str,
        trial_stage: str,
    ) -> tuple[str, list[tuple[str, str, str]], list[str]]:
        if len(event["material_ids"]) != 1:
            return (
                "rejected",
                [],
                ["withdraw event requires exactly one material_id"],
            )
        material_id = event["material_ids"][0]
        state = self.states[material_id]
        material = self.materials[material_id]
        if state.archived_at is None:
            return (
                "rejected",
                [],
                [f"material {material_id!r} is not archived"],
            )
        if state.status == STATUS_WITHDRAWN:
            return "rejected", [], [f"material {material_id!r} is withdrawn"]
        state.status = STATUS_WITHDRAWN
        state.withdrawn_at = event["logical_time"]
        state.updated_by_event_id = event["event_id"]
        key = (case_no, trial_stage, material.material_type)
        return "applied", [key], []

    def _apply_event(
        self, event: dict[str, Any]
    ) -> tuple[str, list[tuple[str, str, str]], list[str]]:
        scope = self._event_scope(event)
        if scope is None:
            return "rejected", [], ["event scope could not be resolved"]
        case_no, trial_stage, material_types = scope
        event_type = event["event_type"]
        if event_type in {"archive", "retrial_append"}:
            status, keys, errors = self._apply_archive_like(
                event, case_no, trial_stage
            )
        elif event_type == "replace":
            status, keys, errors, _conflict = self._apply_replace(
                event, case_no, trial_stage
            )
        elif event_type == "withdraw":
            status, keys, errors = self._apply_withdraw(
                event, case_no, trial_stage
            )
        else:
            return "rejected", [], [f"unsupported event type {event_type!r}"]

        if status.startswith("applied"):
            self.scope_types[(case_no, trial_stage)].update(material_types)
            for key in keys:
                self._resolve_type(key, event["event_id"])
            self._recompute_keys(keys, event["event_id"])
        return status, keys, errors

    def process_events(
        self, events: Iterable[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        if isinstance(events, dict):
            events = events.get("events", [])
        canonical_events: list[dict[str, Any]] = []
        for index, event in enumerate(events):
            try:
                canonical_events.append(self._canonical_event(event))
            except (CanonicalizationError, TypeError, ValueError) as exc:
                self._emit(
                    "E_EVENT_INVALID",
                    str(exc),
                    {"input_index": index},
                )
        canonical_events.sort(key=lambda item: item["_sort_key"])
        results = [self._process_one_event(event) for event in canonical_events]
        return results

    def _process_one_event(self, event: dict[str, Any]) -> dict[str, Any]:
        event_id = event["event_id"]
        existing = self.processed_events.get(event_id)
        if existing is not None:
            if existing.get("event_hash") == event["_hash"]:
                result = {
                    "event_id": event_id,
                    "event_type": event["event_type"],
                    "logical_time": event["logical_time"],
                    "sequence": event["sequence"],
                    "status": "duplicate_ignored",
                    "recomputed_keys": [],
                    "errors": [],
                }
                self.event_results.append(result)
                return result
            self._emit(
                "E_EVENT_HASH_MISMATCH",
                "processed event id was presented with different content",
                {"event_id": event_id},
            )
            result = {
                "event_id": event_id,
                "event_type": event["event_type"],
                "logical_time": event["logical_time"],
                "sequence": event["sequence"],
                "status": "rejected_hash_mismatch",
                "recomputed_keys": [],
                "errors": ["E_EVENT_HASH_MISMATCH"],
            }
            self.event_results.append(result)
            return result

        if (
            self.last_cursor is not None
            and event["_sort_key"] < self.last_cursor
        ):
            self._emit(
                "E_EVENT_OUT_OF_ORDER",
                "new event precedes the persisted logical-time cursor",
                {
                    "event_id": event_id,
                    "event_sort_key": list(event["_sort_key"][:2])
                    + [event["_sort_key"][2]],
                },
            )
            result = {
                "event_id": event_id,
                "event_type": event["event_type"],
                "logical_time": event["logical_time"],
                "sequence": event["sequence"],
                "status": "rejected_out_of_order",
                "recomputed_keys": [],
                "errors": ["E_EVENT_OUT_OF_ORDER"],
            }
            self.processed_events[event_id] = {
                "event_id": event_id,
                "event_hash": event["_hash"],
                "logical_time": event["logical_time"],
                "sequence": event["sequence"],
                "sort_key": [
                    event["logical_time"],
                    event["sequence"],
                    event_id,
                ],
                "status": result["status"],
                "errors": result["errors"],
                "result": result,
            }
            self._persist()
            self.event_results.append(result)
            return result

        status, keys, errors = self._apply_event(event)
        if status.startswith("applied") and self.full_recompute:
            self.recompute_all(event_id=event["event_id"])
        result = {
            "event_id": event_id,
            "event_type": event["event_type"],
            "logical_time": event["logical_time"],
            "sequence": event["sequence"],
            "status": status,
            "recomputed_keys": [
                {
                    "case_no": key[0],
                    "trial_stage": key[1],
                    "material_type": key[2],
                }
                for key in keys
            ],
            "errors": errors,
        }
        self.processed_events[event_id] = {
            "event_id": event_id,
            "event_hash": event["_hash"],
            "logical_time": event["logical_time"],
            "sequence": event["sequence"],
            "sort_key": [
                event["logical_time"],
                event["sequence"],
                event_id,
            ],
            "status": status,
            "errors": errors,
            "result": result,
        }
        self.last_cursor = event["_sort_key"]
        self.event_results.append(result)
        self._persist()
        return result

    # ------------------------------------------------------------------
    # Search and snapshots
    # ------------------------------------------------------------------

    def search(
        self,
        *,
        case_no: str | None = None,
        party: str | None = None,
        material_type: str | None = None,
        trial_stage: str | None = None,
        clearance: str | None = None,
    ) -> dict[str, Any]:
        query: dict[str, Any] = {
            "case_no": case_no,
            "party": party,
            "material_type": material_type,
            "trial_stage": trial_stage,
        }
        if case_no is not None:
            case_no = case_no.strip()
        if party is not None:
            party = normalize_party(party)
        if material_type is not None:
            material_type = canonical_material_type(material_type)
        if trial_stage is not None:
            trial_stage = canonical_stage(trial_stage)
        if clearance is None:
            clearance = self.clearance
        clearance = canonical_security_level(clearance)
        clearance_rank = SECURITY_RANK[clearance]

        hits: list[dict[str, Any]] = []
        for material_id in sorted(self.states):
            state = self.states[material_id]
            if state.status != STATUS_EFFECTIVE:
                continue
            material = self.materials[material_id]
            if case_no is not None and material.case_no != case_no:
                continue
            if trial_stage is not None and material.trial_stage != trial_stage:
                continue
            if (
                material_type is not None
                and material.material_type != material_type
            ):
                continue
            if party is not None and party not in material.parties:
                continue
            if material.security_rank > clearance_rank:
                continue
            info = self.chain_info(material_id, report=True)
            if not info.valid:
                continue
            hits.append(
                {
                    "material_id": material.material_id,
                    "case_no": material.case_no,
                    "trial_stage": material.trial_stage,
                    "material_type": material.material_type,
                    "version_no": material.version_no,
                    "formed_at": material.formed_at,
                    "security_level": material.security_level,
                    "content_digest": material.content_digest,
                    "parties": list(material.parties),
                    "source_schema_version": material.source_schema_version,
                    "schema_version": material.source_schema_version,
                    "source_ref": material.source_ref.to_dict(),
                    "trace_chain": list(info.trace_chain),
                    "origin_id": info.origin_id,
                }
            )
        hits.sort(
            key=lambda item: (
                item["case_no"],
                item["trial_stage"],
                item["material_type"],
                item["version_no"],
                item["material_id"],
            )
        )
        return {
            "query": query,
            "clearance": clearance,
            "hit_count": len(hits),
            "hits": hits,
        }

    def effective_versions(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for material_id in sorted(self.states):
            state = self.states[material_id]
            if state.status != STATUS_EFFECTIVE:
                continue
            material = self.materials[material_id]
            info = self.chain_info(material_id)
            result.append(
                {
                    "case_no": material.case_no,
                    "trial_stage": material.trial_stage,
                    "material_type": material.material_type,
                    "material_id": material.material_id,
                    "version_no": material.version_no,
                    "formed_at": material.formed_at,
                    "content_digest": material.content_digest,
                    "security_level": material.security_level,
                    "source_schema_version": material.source_schema_version,
                    "schema_version": material.source_schema_version,
                    "trace_chain": list(info.trace_chain),
                    "origin_id": info.origin_id,
                }
            )
        result.sort(
            key=lambda item: (
                item["case_no"],
                item["trial_stage"],
                item["material_type"],
                item["material_id"],
            )
        )
        return result

    def archive_conclusions(self) -> list[dict[str, Any]]:
        return [
            self.case_results[key]
            for key in sorted(self.case_results)
        ]

    def type_conclusions(self) -> list[dict[str, Any]]:
        return [
            self.type_results[key].to_dict()
            for key in sorted(self.type_results)
        ]

    def chain_snapshot(self) -> list[dict[str, Any]]:
        return [
            self.chain_info(material_id).to_dict()
            for material_id in sorted(self.materials)
        ]

    def material_snapshot(self) -> list[dict[str, Any]]:
        return [
            self.materials[material_id].to_dict()
            for material_id in sorted(self.materials)
        ]

    def processed_event_snapshot(self) -> list[dict[str, Any]]:
        return sorted(
            self.processed_events.values(),
            key=lambda item: tuple(item.get("sort_key", ())),
        )

    def snapshot(self, include_event_log: bool = True) -> dict[str, Any]:
        value = {
            "clearance": self.clearance,
            "materials": self.material_snapshot(),
            "effective_versions": self.effective_versions(),
            "archive_conclusions": self.archive_conclusions(),
            "type_conclusions": self.type_conclusions(),
            "chains": self.chain_snapshot(),
            "recompute_log": list(self.recompute_log),
            "normalization_rejections": list(self.normalization_rejections),
        }
        if include_event_log:
            value["processed_events"] = self.processed_event_snapshot()
            value["event_results"] = list(self.event_results)
        return value

    def _persist(self) -> None:
        if self.storage is None:
            return
        self.storage.persist_kernel(self)

    def _load_last_cursor(self, storage: Any):
        raw = storage.load_meta_value("last_cursor")
        if not raw:
            return None
        try:
            value = json.loads(raw)
            return (
                formed_at_datetime(value[0]),
                int(value[1]),
                str(value[2]),
            )
        except (TypeError, ValueError, json.JSONDecodeError):
            return None

