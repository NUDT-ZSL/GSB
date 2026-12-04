"""Deterministic round-by-round roast simulation engine."""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any

from .config import STATE_KEYS, Card, Condition, RoastConfig, Stage

COMPARISON_OPERATORS = {
    ">=": lambda left, right: left >= right,
    "<=": lambda left, right: left <= right,
    ">": lambda left, right: left > right,
    "<": lambda left, right: left < right,
    "==": lambda left, right: left == right,
    "!=": lambda left, right: left != right,
}


@dataclass
class ResponseToken:
    token_id: str
    source: str
    origin_card_id: str
    origin_round: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "token_id": self.token_id,
            "source": self.source,
            "origin_card_id": self.origin_card_id,
            "origin_round": self.origin_round,
        }


@dataclass
class DeferredRecord:
    card_id: str
    origin_round: int
    reason_code: str
    cause_card_id: str | None
    failed_conditions: list[dict[str, Any]]
    trigger_context: dict[str, Any]
    reserved_token: ResponseToken | None = None

    def to_dict(self, current_round: int | None = None) -> dict[str, Any]:
        payload = {
            "card_id": self.card_id,
            "origin_round": self.origin_round,
            "reason_code": self.reason_code,
            "reason": _DEFERRAL_REASON_TEXT.get(
                self.reason_code, "前置条件在轮内失效"
            ),
            "cause_card_id": self.cause_card_id,
            "trigger_context": self.trigger_context,
            "failed_conditions": self.failed_conditions,
        }
        if self.reserved_token is not None:
            payload["reserved_response_trigger"] = self.reserved_token.to_dict()
        if current_round is not None:
            payload["carried_through_round"] = current_round
            payload["retry_round"] = current_round + 1
        return payload


@dataclass
class Candidate:
    card: Card
    trigger_context: dict[str, Any]
    deferred_record: DeferredRecord | None = None

    @property
    def card_id(self) -> str:
        return self.card.id


_DEFERRAL_REASON_TEXT = {
    "PREREQUISITE_INVALIDATED_DURING_ROUND": "同轮更高顺位卡牌生效后前置条件失效",
    "TRIGGER_RESERVED_FOR_DEFERRED_CARD": "响应触发已为顺延卡牌保留",
}


def condition_to_dict(condition: Condition) -> dict[str, Any]:
    payload: dict[str, Any] = {"type": condition.kind}
    if condition.kind == "state":
        payload.update(
            {
                "key": condition.target,
                "operator": condition.operator,
                "value": condition.value,
            }
        )
    elif condition.kind == "card_applied":
        payload["card_id"] = condition.card_id
    elif condition.kind == "mark":
        payload["mark"] = condition.mark
        payload["min_count"] = condition.min_count
    elif condition.kind == "round":
        payload.update({"operator": condition.operator, "value": condition.value})
    return payload


def _mark_count(marks_ledger: dict[str, list[dict[str, Any]]], mark: str) -> int:
    return len(marks_ledger.get(mark, []))


def _condition_actual_value(
    condition: Condition,
    state: dict[str, int | float],
    marks_ledger: dict[str, list[dict[str, Any]]],
    applied_history: list[dict[str, Any]],
    round_no: int,
) -> Any:
    if condition.kind == "state":
        return state.get(condition.target) if condition.target is not None else None
    if condition.kind == "mark":
        return _mark_count(marks_ledger, condition.mark or "")
    if condition.kind == "card_applied":
        return sum(
            1 for item in applied_history if item["card_id"] == condition.card_id
        )
    if condition.kind == "round":
        return round_no
    return None


def _condition_matches(
    condition: Condition,
    state: dict[str, int | float],
    marks_ledger: dict[str, list[dict[str, Any]]],
    applied_history: list[dict[str, Any]],
    round_no: int,
) -> bool:
    if condition.kind == "state":
        actual = _condition_actual_value(
            condition, state, marks_ledger, applied_history, round_no
        )
        if actual is None or condition.operator is None:
            return False
        return COMPARISON_OPERATORS[condition.operator](actual, condition.value)
    if condition.kind == "mark":
        return _mark_count(marks_ledger, condition.mark or "") >= condition.min_count
    if condition.kind == "card_applied":
        return any(item["card_id"] == condition.card_id for item in applied_history)
    if condition.kind == "round":
        if condition.operator is None:
            return False
        return COMPARISON_OPERATORS[condition.operator](round_no, condition.value)
    return False


def _condition_observation(
    condition: Condition,
    state: dict[str, int | float],
    marks_ledger: dict[str, list[dict[str, Any]]],
    applied_history: list[dict[str, Any]],
    round_no: int,
    round_card_ids: list[str],
) -> dict[str, Any]:
    actual = _condition_actual_value(
        condition, state, marks_ledger, applied_history, round_no
    )
    if condition.kind == "state":
        return {
            "state_key": condition.target,
            "operator": condition.operator,
            "expected": condition.value,
            "actual": actual,
            "round_card_ids": round_card_ids,
        }
    if condition.kind == "mark":
        return {
            "mark": condition.mark,
            "required_count": condition.min_count,
            "actual_count": actual,
            "events": copy.deepcopy(marks_ledger.get(condition.mark or "", [])),
        }
    if condition.kind == "card_applied":
        return {
            "card_id": condition.card_id,
            "actual_application_count": actual,
            "events": [
                copy.deepcopy(item)
                for item in applied_history
                if item["card_id"] == condition.card_id
            ],
        }
    if condition.kind == "round":
        return {
            "operator": condition.operator,
            "expected": condition.value,
            "actual_round": round_no,
        }
    return {"actual": actual}


def _evaluate_condition(
    condition: Condition,
    field_path: str,
    state: dict[str, int | float],
    marks_ledger: dict[str, list[dict[str, Any]]],
    applied_history: list[dict[str, Any]],
    round_no: int,
    round_card_ids: list[str],
) -> dict[str, Any]:
    satisfied = _condition_matches(
        condition, state, marks_ledger, applied_history, round_no
    )
    return {
        "field_path": field_path,
        "condition": condition_to_dict(condition),
        "satisfied": satisfied,
        "observation": _condition_observation(
            condition,
            state,
            marks_ledger,
            applied_history,
            round_no,
            round_card_ids,
        ),
    }


def _evaluate_prerequisites(
    card: Card,
    state: dict[str, int | float],
    marks_ledger: dict[str, list[dict[str, Any]]],
    applied_history: list[dict[str, Any]],
    round_no: int,
    round_card_ids: list[str],
) -> tuple[bool, list[dict[str, Any]]]:
    results = []
    for index, condition in enumerate(card.prerequisites):
        results.append(
            _evaluate_condition(
                condition,
                f"cards[{card.import_order - 1}].prerequisites[{index}]",
                state,
                marks_ledger,
                applied_history,
                round_no,
                round_card_ids,
            )
        )
    return all(item["satisfied"] for item in results), results


def _failed_conditions(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [item for item in results if not item["satisfied"]]


class _Simulator:
    def __init__(
        self,
        config: RoastConfig,
        snapshot: dict[str, Any] | None = None,
    ):
        self.config = config
        self.card_by_id = config.card_by_id
        if snapshot is None:
            self.start_round = 1
            self.start_state = copy.deepcopy(config.initial_state)
            self.state = copy.deepcopy(config.initial_state)
            self.marks_ledger: dict[str, list[dict[str, Any]]] = {}
            self.applied_history: list[dict[str, Any]] = []
            self.pending_deferred: dict[str, DeferredRecord] = {}
            self.pending_response_tokens: list[ResponseToken] = []
            self.token_counter = 0
            self.rounds: list[dict[str, Any]] = []
        else:
            self.start_round = snapshot["round"]
            self.start_state = copy.deepcopy(snapshot["state"])
            self.state = copy.deepcopy(snapshot["state"])
            self.marks_ledger = copy.deepcopy(snapshot["marks_ledger"])
            self.applied_history = copy.deepcopy(snapshot["applied_history"])
            self.pending_deferred = copy.deepcopy(snapshot["pending_deferred"])
            self.pending_response_tokens = copy.deepcopy(
                snapshot["pending_response_tokens"]
            )
            self.token_counter = snapshot["token_counter"]
            self.rounds = copy.deepcopy(snapshot["prior_rounds"])
        self.snapshots: dict[int, dict[str, Any]] = {}

    def run(self) -> "SimulationOutcome":
        for round_no in range(self.start_round, self.config.recipe.max_rounds + 1):
            self.snapshots[round_no] = self._snapshot(round_no)
            round_record = self._run_round(round_no)
            self.rounds.append(round_record)
        stage_assessment = _evaluate_stages(
            self.config,
            self.rounds,
            self.state,
        )
        return SimulationOutcome(
            config=self.config,
            start_round=self.start_round,
            start_state=self.start_state,
            rounds=self.rounds,
            stages=stage_assessment,
            final_state=copy.deepcopy(self.state),
            pending_deferred=copy.deepcopy(self.pending_deferred),
            pending_response_tokens=copy.deepcopy(self.pending_response_tokens),
            token_counter=self.token_counter,
            snapshots=self.snapshots,
        )

    def _snapshot(self, round_no: int) -> dict[str, Any]:
        return {
            "round": round_no,
            "state": copy.deepcopy(self.state),
            "marks_ledger": copy.deepcopy(self.marks_ledger),
            "applied_history": copy.deepcopy(self.applied_history),
            "pending_deferred": copy.deepcopy(self.pending_deferred),
            "pending_response_tokens": copy.deepcopy(self.pending_response_tokens),
            "token_counter": self.token_counter,
            "prior_rounds": copy.deepcopy(self.rounds),
        }

    def _run_round(self, round_no: int) -> dict[str, Any]:
        state_before = copy.deepcopy(self.state)
        recipe_triggers = list(self.config.recipe.rounds.get(round_no, ()))
        active_sources = set(recipe_triggers)
        active_owned_sources: dict[str, list[str]] = {}
        for source in active_sources:
            active_cards = [
                card.id
                for card in self.config.cards
                if card.activation == "active" and source in card.triggers
            ]
            if active_cards:
                active_owned_sources[source] = active_cards

        mutex_records: dict[str, dict[str, Any]] = {}
        blocked_token_ids: set[str] = set()
        for token in self.pending_response_tokens:
            if token.source in active_owned_sources:
                blocked_token_ids.add(token.token_id)
                self._register_mutex(
                    mutex_records,
                    token.source,
                    active_owned_sources[token.source],
                    token,
                )

        incoming_deferred = dict(self.pending_deferred)
        initial_revalidations: dict[str, dict[str, Any]] = {}
        for card_id in incoming_deferred:
            card = self.card_by_id.get(card_id)
            if card is None:
                continue
            passed, results = _evaluate_prerequisites(
                card,
                self.state,
                self.marks_ledger,
                self.applied_history,
                round_no,
                [],
            )
            initial_revalidations[card_id] = {
                "card_id": card_id,
                "origin_round": incoming_deferred[card_id].origin_round,
                "round": round_no,
                "phase": "round_start",
                "result": "pass" if passed else "fail",
                "failed_conditions": _failed_conditions(results),
                "checks": results,
            }

        effective_cards: list[dict[str, Any]] = []
        newly_deferred: list[dict[str, Any]] = []
        revalidation_records: list[dict[str, Any]] = list(
            initial_revalidations.values()
        )
        emitted_tokens: list[ResponseToken] = []
        consumed_tokens: list[dict[str, Any]] = []
        active_effect_summary: list[dict[str, Any]] = []
        response_effect_summary: list[dict[str, Any]] = []
        fresh_candidates_seen: set[str] = set()
        applied_this_round: set[str] = set()
        last_applied_card_id: str | None = None

        while True:
            candidates = self._collect_candidates(
                round_no,
                active_sources,
                active_owned_sources,
                blocked_token_ids,
                incoming_deferred,
                applied_this_round,
            )
            for candidate in candidates:
                if candidate.deferred_record is None:
                    fresh_candidates_seen.add(candidate.card_id)
            if not candidates:
                break

            round_card_ids = [entry["card_id"] for entry in effective_cards]
            evaluations: dict[str, tuple[bool, list[dict[str, Any]]]] = {}
            valid_candidates: list[Candidate] = []
            for candidate in candidates:
                passed, results = _evaluate_prerequisites(
                    candidate.card,
                    self.state,
                    self.marks_ledger,
                    self.applied_history,
                    round_no,
                    round_card_ids,
                )
                evaluations[candidate.card_id] = (passed, results)
                if passed:
                    valid_candidates.append(candidate)

            if not valid_candidates:
                break
            valid_candidates.sort(
                key=lambda candidate: (
                    -candidate.card.priority,
                    candidate.card.import_order,
                    candidate.card.id,
                )
            )
            selected = valid_candidates[0]
            valid_before = {
                candidate.card_id
                for candidate in valid_candidates
                if candidate.card_id != selected.card_id
            }
            selected_passed, selected_checks = evaluations[selected.card_id]
            if not selected_passed:
                break

            deferred_record = selected.deferred_record
            previous_applied_card_id = last_applied_card_id
            consumed_token: ResponseToken | None = None
            if selected.card.activation == "response":
                consumed_token = self._consume_candidate_token(selected)
                if consumed_token is not None:
                    consumed_tokens.append(
                        {
                            **consumed_token.to_dict(),
                            "consumed_by_card_id": selected.card_id,
                            "consumed_round": round_no,
                            "reserved_from_deferral": deferred_record is not None,
                        }
                    )

            if deferred_record is not None:
                incoming_deferred.pop(selected.card_id, None)
                revalidation_records.append(
                    {
                        "card_id": selected.card_id,
                        "origin_round": deferred_record.origin_round,
                        "round": round_no,
                        "phase": "before_activation",
                        "result": "pass",
                        "resolved": True,
                        "resolved_after_card_id": previous_applied_card_id,
                        "failed_conditions": [],
                        "checks": selected_checks,
                    }
                )

            transitions = self._apply_effects(selected.card)
            sequence = len(effective_cards) + 1
            state_after_card = copy.deepcopy(self.state)
            marks_added = self._record_marks(selected.card, round_no)
            emitted_for_card = self._emit_response_tokens(selected.card, round_no)
            for token in emitted_for_card:
                if token.source in active_owned_sources:
                    blocked_token_ids.add(token.token_id)
                    self._register_mutex(
                        mutex_records,
                        token.source,
                        active_owned_sources[token.source],
                        token,
                    )
            emitted_tokens.extend(emitted_for_card)
            self.applied_history.append(
                {
                    "round": round_no,
                    "card_id": selected.card.id,
                    "priority": selected.card.priority,
                    "import_order": selected.card.import_order,
                    "activation": selected.card.activation,
                    "sequence": sequence,
                }
            )
            applied_this_round.add(selected.card.id)
            last_applied_card_id = selected.card.id

            effect_record = {
                "sequence": sequence,
                "card_id": selected.card.id,
                "name": selected.card.name,
                "priority": selected.card.priority,
                "import_order": selected.card.import_order,
                "activation": selected.card.activation,
                "effect_channel": selected.card.activation,
                "trigger": copy.deepcopy(selected.trigger_context),
                "selection_basis": self._selection_basis(selected),
                "was_deferred": deferred_record is not None,
                "deferral_resolution": (
                    {
                        "origin_round": deferred_record.origin_round,
                        "reason_code": deferred_record.reason_code,
                        "initial_revalidation": initial_revalidations.get(
                            selected.card_id
                        ),
                        "resolved_round": round_no,
                        "resolved_after_card_id": previous_applied_card_id,
                        "result": "pass",
                    }
                    if deferred_record is not None
                    else None
                ),
                "prerequisites": selected_checks,
                "effects": transitions,
                "response_trigger_consumed": (
                    {
                        **consumed_token.to_dict(),
                        "consumed_by_card_id": selected.card_id,
                    }
                    if consumed_token is not None
                    else None
                ),
                "response_triggers_emitted": [
                    token.to_dict() for token in emitted_for_card
                ],
                "stage_marks_added": marks_added,
                "state_after_card": state_after_card,
            }
            effective_cards.append(effect_record)
            if selected.card.activation == "active":
                active_effect_summary.append(
                    {
                        "card_id": selected.card.id,
                        "sequence": sequence,
                        "targets": [effect.target for effect in selected.card.effects],
                    }
                )
            else:
                response_effect_summary.append(
                    {
                        "card_id": selected.card.id,
                        "sequence": sequence,
                        "targets": [effect.target for effect in selected.card.effects],
                        "consumed_response_trigger": (
                            consumed_token.to_dict()
                            if consumed_token is not None
                            else None
                        ),
                    }
                )

            post_candidates = self._collect_candidates(
                round_no,
                active_sources,
                active_owned_sources,
                blocked_token_ids,
                incoming_deferred,
                applied_this_round,
            )
            round_card_ids = [
                entry["card_id"] for entry in effective_cards
            ]
            for candidate in post_candidates:
                if candidate.card_id not in valid_before:
                    continue
                passed, results = _evaluate_prerequisites(
                    candidate.card,
                    self.state,
                    self.marks_ledger,
                    self.applied_history,
                    round_no,
                    round_card_ids,
                )
                if passed:
                    continue
                if (
                    candidate.deferred_record is not None
                    or candidate.card_id in incoming_deferred
                ):
                    revalidation_records.append(
                        {
                            "card_id": candidate.card_id,
                            "origin_round": incoming_deferred[
                                candidate.card_id
                            ].origin_round,
                            "round": round_no,
                            "phase": "after_card",
                            "after_card_id": selected.card.id,
                            "result": "fail",
                            "resolved": False,
                            "failed_conditions": _failed_conditions(results),
                            "checks": results,
                        }
                    )
                    continue
                record = DeferredRecord(
                    card_id=candidate.card_id,
                    origin_round=round_no,
                    reason_code="PREREQUISITE_INVALIDATED_DURING_ROUND",
                    cause_card_id=selected.card.id,
                    failed_conditions=_failed_conditions(results),
                    trigger_context=copy.deepcopy(candidate.trigger_context),
                )
                if candidate.card.activation == "response":
                    record.reserved_token = self._reserve_candidate_token(candidate)
                    if record.reserved_token is None:
                        continue
                incoming_deferred[candidate.card_id] = record
                newly_deferred.append(record.to_dict(current_round=round_no))

        final_round_card_ids = [entry["card_id"] for entry in effective_cards]
        unresolved_final_checks: list[dict[str, Any]] = []
        for card_id, record in incoming_deferred.items():
            card = self.card_by_id.get(card_id)
            if card is None:
                continue
            passed, results = _evaluate_prerequisites(
                card,
                self.state,
                self.marks_ledger,
                self.applied_history,
                round_no,
                final_round_card_ids,
            )
            unresolved_final_checks.append(
                {
                    "card_id": card_id,
                    "origin_round": record.origin_round,
                    "round": round_no,
                    "phase": "round_end",
                    "result": "pass" if passed else "fail",
                    "resolved": False,
                    "continued_deferral": not passed,
                    "failed_conditions": _failed_conditions(results),
                    "checks": results,
                }
            )
        revalidation_records.extend(unresolved_final_checks)

        not_eligible: list[dict[str, Any]] = []
        for card_id in sorted(fresh_candidates_seen):
            if card_id in applied_this_round or card_id in incoming_deferred:
                continue
            card = self.card_by_id[card_id]
            passed, results = _evaluate_prerequisites(
                card,
                self.state,
                self.marks_ledger,
                self.applied_history,
                round_no,
                final_round_card_ids,
            )
            if not passed:
                not_eligible.append(
                    {
                        "card_id": card_id,
                        "reason_code": "PREREQUISITE_NOT_MET_AT_ACTIVATION",
                        "reason": "触发已到达但轮末仍未满足前置条件",
                        "failed_conditions": _failed_conditions(results),
                        "checks": results,
                    }
                )

        self.pending_deferred = dict(incoming_deferred)
        self.pending_response_tokens = [
            token
            for token in self.pending_response_tokens
            if token.token_id not in {item.token_id for item in consumed_tokens}
        ]

        write_conflicts = self._build_write_conflicts(effective_cards, state_before)
        state_changes = []
        for key in STATE_KEYS:
            before = state_before[key]
            after = self.state[key]
            transitions = [
                transition
                for entry in effective_cards
                for transition in entry["effects"]
                if transition["target"] == key
            ]
            state_changes.append(
                {
                    "target": key,
                    "before": before,
                    "after": after,
                    "delta": after - before,
                    "transition_count": len(transitions),
                }
            )

        mutex_payload = list(mutex_records.values())
        pending_after = [
            token.to_dict() for token in self.pending_response_tokens
        ]
        return {
            "round": round_no,
            "recipe_triggers": recipe_triggers,
            "active_trigger_sources": sorted(active_sources),
            "active_owned_sources": active_owned_sources,
            "state_before": state_before,
            "effective_card_sequence": [
                entry["card_id"] for entry in effective_cards
            ],
            "effective_cards": effective_cards,
            "deferred_cards": newly_deferred,
            "deferred_revalidations": revalidation_records,
            "not_eligible_cards": not_eligible,
            "response_mutex": mutex_payload,
            "write_conflicts": write_conflicts,
            "state_changes": state_changes,
            "state_after": copy.deepcopy(self.state),
            "response": {
                "emitted": [token.to_dict() for token in emitted_tokens],
                "consumed": consumed_tokens,
                "pending_after_round": pending_after,
                "unconsumed_after_round": copy.deepcopy(pending_after),
                "active_effects": active_effect_summary,
                "response_effects": response_effect_summary,
                "mutex_blocked": mutex_payload,
            },
            "stage_marks_after_round": {
                mark: len(events) for mark, events in self.marks_ledger.items()
            },
        }

    def _collect_candidates(
        self,
        round_no: int,
        active_sources: set[str],
        active_owned_sources: dict[str, list[str]],
        blocked_token_ids: set[str],
        incoming_deferred: dict[str, DeferredRecord],
        applied_this_round: set[str],
    ) -> list[Candidate]:
        candidates: list[Candidate] = []
        pending_tokens = list(self.pending_response_tokens)
        for card in self.config.cards:
            if card.id in applied_this_round:
                continue
            deferred_record = incoming_deferred.get(card.id)
            if deferred_record is not None:
                if card.activation == "response" and deferred_record.reserved_token:
                    source = deferred_record.reserved_token.source
                    if source in active_owned_sources:
                        continue
                candidates.append(
                    Candidate(
                        card=card,
                        trigger_context=copy.deepcopy(
                            deferred_record.trigger_context
                        ),
                        deferred_record=deferred_record,
                    )
                )
                continue
            if card.activation == "active":
                matching_sources = [
                    source for source in card.triggers if source in active_sources
                ]
                if matching_sources:
                    candidates.append(
                        Candidate(
                            card=card,
                            trigger_context={
                                "type": "active",
                                "source": matching_sources[0],
                                "matching_sources": matching_sources,
                                "source_kind": "recipe_broadcast",
                            },
                        )
                    )
                continue
            matching_tokens = [
                token
                for token in pending_tokens
                if token.token_id not in blocked_token_ids
                and token.source in card.triggers
            ]
            if matching_tokens:
                candidates.append(
                    Candidate(
                        card=card,
                        trigger_context={
                            "type": "response",
                            "sources": sorted(
                                {token.source for token in matching_tokens}
                            ),
                            "token_ids": [
                                token.token_id for token in matching_tokens
                            ],
                            "source_kind": "response_queue",
                        },
                    )
                )
        return candidates

    def _consume_candidate_token(
        self, candidate: Candidate
    ) -> ResponseToken | None:
        if candidate.deferred_record is not None:
            token = candidate.deferred_record.reserved_token
            if token is not None:
                candidate.deferred_record.reserved_token = None
            return token
        token_ids = candidate.trigger_context.get("token_ids", [])
        for token_id in token_ids:
            for index, token in enumerate(self.pending_response_tokens):
                if token.token_id == token_id:
                    return self.pending_response_tokens.pop(index)
        return None

    def _reserve_candidate_token(
        self, candidate: Candidate
    ) -> ResponseToken | None:
        token_ids = candidate.trigger_context.get("token_ids", [])
        for token_id in token_ids:
            for index, token in enumerate(self.pending_response_tokens):
                if token.token_id == token_id:
                    return self.pending_response_tokens.pop(index)
        return None

    def _apply_effects(self, card: Card) -> list[dict[str, Any]]:
        transitions: list[dict[str, Any]] = []
        for effect_index, effect in enumerate(card.effects):
            before = self.state[effect.target]
            if effect.operation == "add":
                raw_value = before + effect.value
            elif effect.operation == "set":
                raw_value = effect.value
            else:
                raise ValueError(f"unsupported effect operation: {effect.operation}")
            after, clipped, clip_side = self.config.bounds[effect.target].clip(
                raw_value
            )
            self.state[effect.target] = after
            transitions.append(
                {
                    "target": effect.target,
                    "operation": effect.operation,
                    "effect_value": effect.value,
                    "effect_index": effect_index,
                    "before": before,
                    "raw_after": raw_value,
                    "after": after,
                    "clipped": clipped,
                    "clip_side": clip_side,
                }
            )
        return transitions

    def _record_marks(
        self, card: Card, round_no: int
    ) -> list[dict[str, Any]]:
        added = []
        for mark in card.stage_marks:
            event = {
                "round": round_no,
                "card_id": card.id,
                "mark": mark,
            }
            self.marks_ledger.setdefault(mark, []).append(event)
            added.append(event)
        return added

    def _emit_response_tokens(
        self, card: Card, round_no: int
    ) -> list[ResponseToken]:
        tokens = []
        for source in card.emits:
            self.token_counter += 1
            token = ResponseToken(
                token_id=f"R{self.token_counter:04d}",
                source=source,
                origin_card_id=card.id,
                origin_round=round_no,
            )
            self.pending_response_tokens.append(token)
            tokens.append(token)
        return tokens

    @staticmethod
    def _register_mutex(
        records: dict[str, dict[str, Any]],
        source: str,
        active_cards: list[str],
        token: ResponseToken,
    ) -> None:
        record = records.setdefault(
            source,
            {
                "source": source,
                "policy": "active_precedes_response",
                "result": "response_blocked",
                "active_cards": copy.deepcopy(active_cards),
                "blocked_tokens": [],
            },
        )
        record["blocked_tokens"].append(token.to_dict())

    def _selection_basis(self, candidate: Candidate) -> dict[str, Any]:
        card = candidate.card
        return {
            "ordered_by": ["priority DESC", "import_order ASC"],
            "priority_field": f"cards[{card.import_order - 1}].priority",
            "priority_value": card.priority,
            "import_order_field": f"cards[{card.import_order - 1}].import_order",
            "import_order_value": card.import_order,
            "trigger_type": candidate.trigger_context.get("type"),
            "trigger": copy.deepcopy(candidate.trigger_context),
            "deferred_retry": candidate.deferred_record is not None,
        }

    @staticmethod
    def _build_write_conflicts(
        effective_cards: list[dict[str, Any]],
        state_before: dict[str, int | float],
    ) -> list[dict[str, Any]]:
        transitions_by_target: dict[str, list[dict[str, Any]]] = {}
        for entry in effective_cards:
            for transition in entry["effects"]:
                transition["card_id"] = entry["card_id"]
                transition["sequence"] = entry["sequence"]
                transitions_by_target.setdefault(
                    transition["target"], []
                ).append(transition)

        conflicts = []
        for target, transitions in transitions_by_target.items():
            if len(transitions) <= 1:
                continue
            for index, transition in enumerate(transitions):
                transition["overwritten_by_next_card_id"] = (
                    transitions[index + 1]["card_id"]
                    if index + 1 < len(transitions)
                    else None
                )
            writer_card_ids = [transition["card_id"] for transition in transitions]
            conflicts.append(
                {
                    "target": target,
                    "initial_value": (
                        transitions[0]["before"]
                        if transitions
                        else state_before[target]
                    ),
                    "final_value": transitions[-1]["after"],
                    "writer_card_ids": writer_card_ids,
                    "multiple_cards": len(set(writer_card_ids)) > 1,
                    "intermediate_values": [
                        {
                            "sequence": transition["sequence"],
                            "card_id": transition["card_id"],
                            "effect_index": transition["effect_index"],
                            "value_before": transition["before"],
                            "intermediate_after": transition["after"],
                            "raw_after": transition["raw_after"],
                            "overwritten_by_next_card_id": transition[
                                "overwritten_by_next_card_id"
                            ],
                        }
                        for transition in transitions
                    ],
                }
            )
        return conflicts


def _build_stage_checkpoints(
    config: RoastConfig,
    rounds: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    marks_ledger: dict[str, list[dict[str, Any]]] = {}
    applied_history: list[dict[str, Any]] = []
    checkpoints = [
        {
            "round": 0,
            "after_card_id": None,
            "round_card_ids": [],
            "state": copy.deepcopy(config.initial_state),
            "marks_ledger": copy.deepcopy(marks_ledger),
            "applied_history": copy.deepcopy(applied_history),
        }
    ]
    for round_record in rounds:
        round_no = round_record["round"]
        effective_cards = round_record.get("effective_cards", [])
        round_card_ids: list[str] = []
        for card_entry in effective_cards:
            round_card_ids.append(card_entry["card_id"])
            marks_added = card_entry.get("stage_marks_added", [])
            for event in marks_added:
                marks_ledger.setdefault(event["mark"], []).append(copy.deepcopy(event))
            applied_history.append(
                {
                    "round": round_no,
                    "card_id": card_entry["card_id"],
                    "sequence": card_entry["sequence"],
                }
            )
            checkpoints.append(
                {
                    "round": round_no,
                    "after_card_id": card_entry["card_id"],
                    "round_card_ids": list(round_card_ids),
                    "state": copy.deepcopy(card_entry["state_after_card"]),
                    "marks_ledger": copy.deepcopy(marks_ledger),
                    "applied_history": copy.deepcopy(applied_history),
                }
            )
        if not effective_cards:
            checkpoints.append(
                {
                    "round": round_no,
                    "after_card_id": None,
                    "round_card_ids": [],
                    "state": copy.deepcopy(round_record["state_after"]),
                    "marks_ledger": copy.deepcopy(marks_ledger),
                    "applied_history": copy.deepcopy(applied_history),
                }
            )
    return checkpoints


def _stage_condition_evidence(
    stage: Stage,
    stage_index: int,
    checkpoints: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any] | None, dict[str, Any]]:
    evidence = []
    first_achieved_checkpoint: dict[str, Any] | None = None
    first_achieved_results: list[dict[str, Any]] = []
    for condition_index, condition in enumerate(stage.conditions):
        path = f"stages[{stage_index}].conditions[{condition_index}]"
        first_checkpoint: dict[str, Any] | None = None
        first_result: dict[str, Any] | None = None
        final_result: dict[str, Any] | None = None
        for checkpoint in checkpoints:
            result = _evaluate_condition(
                condition,
                path,
                checkpoint["state"],
                checkpoint["marks_ledger"],
                checkpoint["applied_history"],
                checkpoint["round"],
                checkpoint["round_card_ids"],
            )
            final_result = result
            if result["satisfied"] and first_result is None:
                first_checkpoint = checkpoint
                first_result = result
        evidence.append(
            {
                "condition_index": condition_index,
                "field_path": path,
                "condition": condition_to_dict(condition),
                "first_satisfied_round": (
                    first_checkpoint["round"] if first_checkpoint else None
                ),
                "first_satisfied_after_card_id": (
                    first_checkpoint["after_card_id"] if first_checkpoint else None
                ),
                "first_satisfied_evidence": first_result,
                "satisfied_at_final": bool(
                    final_result and final_result["satisfied"]
                ),
                "final_evidence": final_result,
            }
        )

    for checkpoint in checkpoints:
        results = []
        all_satisfied = True
        for condition_index, condition in enumerate(stage.conditions):
            result = _evaluate_condition(
                condition,
                f"stages[{stage_index}].conditions[{condition_index}]",
                checkpoint["state"],
                checkpoint["marks_ledger"],
                checkpoint["applied_history"],
                checkpoint["round"],
                checkpoint["round_card_ids"],
            )
            results.append(result)
            if not result["satisfied"]:
                all_satisfied = False
        if all_satisfied:
            first_achieved_checkpoint = checkpoint
            first_achieved_results = results
            break
    return evidence, first_achieved_checkpoint, {
        "results": first_achieved_results,
        "evidence": evidence,
    }


def _stage_proof_chain(
    stage: Stage,
    stage_index: int,
    checkpoint: dict[str, Any],
    results: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    for condition_index, result in enumerate(results):
        observation = result["observation"]
        cards = []
        if result["condition"]["type"] == "state":
            cards = observation.get("round_card_ids", [])
        elif result["condition"]["type"] == "mark":
            cards = [event["card_id"] for event in observation.get("events", [])]
        elif result["condition"]["type"] == "card_applied":
            cards = [
                event["card_id"] for event in observation.get("events", [])
            ]
        steps.append(
            {
                "step": len(steps) + 1,
                "kind": "condition",
                "stage_id": stage.id,
                "condition_index": condition_index,
                "field_path": result["field_path"],
                "result": True,
                "round": checkpoint["round"],
                "after_card_id": checkpoint["after_card_id"],
                "cards": cards,
                "observation": observation,
            }
        )
    steps.append(
        {
            "step": len(steps) + 1,
            "kind": "stage_conjunction",
            "stage_id": stage.id,
            "result": True,
            "round": checkpoint["round"],
            "after_card_id": checkpoint["after_card_id"],
            "message": "全部阶段条件在同一检查点成立",
        }
    )
    return steps


def _evaluate_stages(
    config: RoastConfig,
    rounds: list[dict[str, Any]],
    final_state: dict[str, int | float],
) -> dict[str, Any]:
    checkpoints = _build_stage_checkpoints(config, rounds)
    if checkpoints[-1]["state"] != final_state:
        checkpoints.append(
            {
                "round": rounds[-1]["round"] if rounds else 0,
                "after_card_id": None,
                "round_card_ids": [],
                "state": copy.deepcopy(final_state),
                "marks_ledger": copy.deepcopy(checkpoints[-1]["marks_ledger"]),
                "applied_history": copy.deepcopy(
                    checkpoints[-1]["applied_history"]
                ),
            }
        )

    assessments = []
    final_stage: str | None = None
    highest_achieved_stage: str | None = None
    for stage_index, stage in enumerate(config.stages):
        evidence, checkpoint, result_bundle = _stage_condition_evidence(
            stage, stage_index, checkpoints
        )
        achieved = checkpoint is not None
        final_results = result_bundle["results"]
        satisfied_at_final = all(
            item["satisfied_at_final"] for item in evidence
        )
        unmet_conditions = [
            item["field_path"]
            for item in evidence
            if not item["satisfied_at_final"]
        ]
        if achieved:
            proof_chain = _stage_proof_chain(
                stage,
                stage_index,
                checkpoint,
                final_results,
            )
            conclusion = (
                "achieved_and_still_true_at_final"
                if satisfied_at_final
                else "achieved_earlier_but_not_true_at_final"
            )
            highest_achieved_stage = stage.id
        else:
            proof_chain = [
                {
                    "step": index + 1,
                    "kind": "condition",
                    "stage_id": stage.id,
                    "condition_index": item["condition_index"],
                    "field_path": item["field_path"],
                    "result": item["satisfied_at_final"],
                    "round": checkpoints[-1]["round"],
                    "after_card_id": checkpoints[-1]["after_card_id"],
                    "observation": item["final_evidence"]["observation"]
                    if item["final_evidence"]
                    else {},
                }
                for index, item in enumerate(evidence)
            ]
            proof_chain.append(
                {
                    "step": len(proof_chain) + 1,
                    "kind": "stage_conjunction",
                    "stage_id": stage.id,
                    "result": False,
                    "round": checkpoints[-1]["round"],
                    "message": "至少一项阶段条件未在检查点同时成立",
                }
            )
            conclusion = "not_achieved"
        if satisfied_at_final:
            final_stage = stage.id
        assessments.append(
            {
                "stage_id": stage.id,
                "name": stage.name,
                "achieved": achieved,
                "first_achieved_round": (
                    checkpoint["round"] if checkpoint else None
                ),
                "first_achieved_after_card_id": (
                    checkpoint["after_card_id"] if checkpoint else None
                ),
                "satisfied_at_final": satisfied_at_final,
                "unmet_conditions": unmet_conditions,
                "conclusion": conclusion,
                "conditions": evidence,
                "proof_chain": proof_chain,
            }
        )
    return {
        "final_stage": final_stage,
        "highest_achieved_stage": highest_achieved_stage,
        "stages": assessments,
        "final_checkpoint": {
            "round": checkpoints[-1]["round"],
            "after_card_id": checkpoints[-1]["after_card_id"],
            "state": copy.deepcopy(checkpoints[-1]["state"]),
        },
    }


def _serialize_deferred(
    pending_deferred: dict[str, DeferredRecord],
    current_round: int,
) -> list[dict[str, Any]]:
    return [
        record.to_dict(current_round=current_round)
        for record in sorted(
            pending_deferred.values(),
            key=lambda record: (record.card_id, record.origin_round),
        )
    ]


def _serialize_unconsumed(
    pending_tokens: list[ResponseToken],
    pending_deferred: dict[str, DeferredRecord],
) -> list[dict[str, Any]]:
    payload = [
        {
            **token.to_dict(),
            "status": "pending",
        }
        for token in pending_tokens
    ]
    reserved = []
    for record in pending_deferred.values():
        if record.reserved_token is not None:
            reserved.append(
                {
                    **record.reserved_token.to_dict(),
                    "status": "reserved_for_deferred_card",
                    "reserved_for_card_id": record.card_id,
                    "deferred_origin_round": record.origin_round,
                }
            )
    payload.extend(reserved)
    return payload


@dataclass
class SimulationOutcome:
    config: RoastConfig
    start_round: int
    start_state: dict[str, int | float]
    rounds: list[dict[str, Any]]
    stages: dict[str, Any]
    final_state: dict[str, int | float]
    pending_deferred: dict[str, DeferredRecord]
    pending_response_tokens: list[ResponseToken]
    token_counter: int
    snapshots: dict[int, dict[str, Any]]

    def snapshot_before(self, round_no: int) -> dict[str, Any]:
        if round_no not in self.snapshots:
            raise KeyError(f"no snapshot before round {round_no}")
        return copy.deepcopy(self.snapshots[round_no])

    def to_dict(self) -> dict[str, Any]:
        final_round = (
            self.rounds[-1]["round"] if self.rounds else self.start_round - 1
        )
        unresolved = _serialize_deferred(self.pending_deferred, final_round)
        unconsumed = _serialize_unconsumed(
            self.pending_response_tokens,
            self.pending_deferred,
        )
        effective_count = sum(
            len(round_record["effective_cards"]) for round_record in self.rounds
        )
        deferred_count = sum(
            len(round_record["deferred_cards"]) for round_record in self.rounds
        )
        return {
            "ok": True,
            "simulated_from_round": self.start_round,
            "start_state": copy.deepcopy(self.start_state),
            "final_state": copy.deepcopy(self.final_state),
            "max_rounds": self.config.recipe.max_rounds,
            "rounds": copy.deepcopy(self.rounds),
            "stage_assessment": copy.deepcopy(self.stages),
            "unconsumed_response_triggers": unconsumed,
            "unresolved_deferred_cards": unresolved,
            "diagnostics": {
                "round_count": len(self.rounds),
                "effective_card_count": effective_count,
                "new_deferral_count": deferred_count,
                "unresolved_deferral_count": len(unresolved),
                "unconsumed_response_trigger_count": len(unconsumed),
            },
        }


def simulate(config: RoastConfig) -> SimulationOutcome:
    return _Simulator(config).run()


def simulate_from_snapshot(
    config: RoastConfig,
    snapshot: dict[str, Any],
) -> SimulationOutcome:
    return _Simulator(config, snapshot).run()
