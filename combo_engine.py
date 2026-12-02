#!/usr/bin/env python3
"""Deterministic integer-frame combo adjudication, pre-input buffering and cancellation."""

from __future__ import annotations

import bisect
import copy
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


class EngineError(ValueError):
    """Raised when a move table or input sequence is structurally invalid."""


CAUSE_EARLY = "input_too_early"
CAUSE_LATE = "late_beyond_buffer"
CAUSE_UNCANCELABLE = "uncancelable_press"


def _as_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise EngineError(f"{field_name} must be an integer logical frame: {value!r}")
    return value


def _window_from_raw(raw: Any, field_name: str) -> "FrameWindow":
    if isinstance(raw, dict):
        start = raw.get("start", raw.get("from"))
        end = raw.get("end", raw.get("to"))
    elif isinstance(raw, (list, tuple)) and len(raw) == 2:
        start, end = raw
    else:
        raise EngineError(f"{field_name} must be an object or a two-item list")
    start = _as_int(start, f"{field_name}.start")
    end = _as_int(end, f"{field_name}.end")
    return FrameWindow(start, end)


@dataclass(frozen=True)
class FrameWindow:
    start: int
    end: int

    def __post_init__(self) -> None:
        if self.start < 1:
            raise EngineError(f"window start must be >= 1, got {self.start}")
        if self.end < self.start:
            raise EngineError(f"window end {self.end} precedes start {self.start}")

    def contains(self, frame: int) -> bool:
        return self.start <= frame <= self.end

    def to_dict(self) -> Dict[str, int]:
        return {"start": self.start, "end": self.end}


@dataclass(frozen=True)
class MoveSpec:
    move_id: str
    name: str
    startup_frames: int
    hit_window: FrameWindow
    cancel_window: FrameWindow
    recovery_frames: int
    transitions: Tuple[str, ...] = ()
    buffer_frames: Optional[int] = None

    def __post_init__(self) -> None:
        if not self.move_id:
            raise EngineError("move id must not be empty")
        if self.startup_frames < 0:
            raise EngineError(f"{self.move_id}: startup_frames must be >= 0")
        if self.recovery_frames < 0:
            raise EngineError(f"{self.move_id}: recovery_frames must be >= 0")
        if self.buffer_frames is not None and self.buffer_frames < 0:
            raise EngineError(f"{self.move_id}: buffer_frames must be >= 0")
        if self.hit_window.start < self.startup_frames + 1:
            raise EngineError(
                f"{self.move_id}: hit window must begin after startup frames "
                f"({self.hit_window.start} < {self.startup_frames + 1})"
            )
        if self.cancel_window.end > self.duration:
            raise EngineError(
                f"{self.move_id}: cancel window ends at {self.cancel_window.end}, "
                f"beyond natural duration {self.duration}"
            )

    @property
    def duration(self) -> int:
        return self.hit_window.end + self.recovery_frames

    def local_flags(self, local_frame: int, buffer_frames: int) -> Dict[str, Any]:
        in_startup = 1 <= local_frame <= self.startup_frames
        in_hit = self.hit_window.contains(local_frame)
        in_cancel = self.cancel_window.contains(local_frame)
        in_recovery = self.hit_window.end < local_frame <= self.duration
        phases: List[str] = []
        if in_startup:
            phases.append("startup")
        if in_hit:
            phases.append("active")
        if in_cancel:
            phases.append("cancel")
        if in_recovery:
            phases.append("recovery")
        if phases:
            state = "+".join(phases)
        elif local_frame <= self.duration:
            state = "gap"
        else:
            state = "ended"
        primary = "gap"
        for candidate in ("active", "cancel", "startup", "recovery"):
            if candidate in phases:
                primary = candidate
                break
        return {
            "state": state,
            "primary_phase": primary,
            "in_startup": in_startup,
            "in_hit_window": in_hit,
            "in_cancel_window": in_cancel,
            "in_recovery_window": in_recovery,
            "acceptable_buffer_interval": {
                "start": self.hit_window.start,
                "end": self.hit_window.end + buffer_frames,
            },
        }

    def to_dict(self, default_buffer_frames: int) -> Dict[str, Any]:
        return {
            "id": self.move_id,
            "name": self.name,
            "startup_frames": self.startup_frames,
            "hit_window": self.hit_window.to_dict(),
            "cancel_window": self.cancel_window.to_dict(),
            "recovery_frames": self.recovery_frames,
            "transitions": list(self.transitions),
            "buffer_frames": (
                default_buffer_frames
                if self.buffer_frames is None
                else self.buffer_frames
            ),
            "duration": self.duration,
        }


class RuleSet:
    def __init__(self, moves: Sequence[MoveSpec], default_buffer_frames: int = 4):
        if default_buffer_frames < 0:
            raise EngineError("default buffer_frames must be >= 0")
        self.default_buffer_frames = default_buffer_frames
        self.moves: Dict[str, MoveSpec] = {}
        for move in moves:
            if move.move_id in self.moves:
                raise EngineError(f"duplicate move id: {move.move_id}")
            self.moves[move.move_id] = move
        if not self.moves:
            raise EngineError("move table must contain at least one move")
        for move in self.moves.values():
            for target in move.transitions:
                if target not in self.moves:
                    raise EngineError(
                        f"{move.move_id}: transition target {target!r} is not in the move table"
                    )

    @property
    def ordered_move_ids(self) -> List[str]:
        return list(self.moves.keys())

    def buffer_for(self, move_id: str) -> int:
        move = self.moves[move_id]
        return (
            self.default_buffer_frames
            if move.buffer_frames is None
            else move.buffer_frames
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "buffer_frames": self.default_buffer_frames,
            "moves": [
                move.to_dict(self.default_buffer_frames)
                for move in self.moves.values()
            ],
        }


@dataclass(frozen=True)
class PlayerDrill:
    student_id: str
    start_frame: int
    move_order: Tuple[str, ...]


@dataclass(frozen=True)
class InputEvent:
    input_index: int
    student_id: str
    frame: int
    move_key: str
    expected: Optional[Dict[str, Any]] = None
    raw: Dict[str, Any] = field(default_factory=dict, compare=False)

    def to_dict(self) -> Dict[str, Any]:
        result = {
            "input_index": self.input_index,
            "student_id": self.student_id,
            "frame": self.frame,
            "move_key": self.move_key,
        }
        if self.expected is not None:
            result["expected"] = self.expected
        return result


class Scenario:
    def __init__(
        self,
        rules: RuleSet,
        drills: Sequence[PlayerDrill],
        inputs: Sequence[InputEvent],
        seed: Optional[int] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ):
        self.rules = rules
        self.drills: Dict[str, PlayerDrill] = {}
        for drill in drills:
            if drill.student_id in self.drills:
                raise EngineError(f"duplicate student id: {drill.student_id}")
            self.drills[drill.student_id] = drill
        self.inputs = list(inputs)
        self.seed = seed
        self.metadata = metadata or {}
        self._validate()

    def _validate(self) -> None:
        indices = set()
        for event in self.inputs:
            if event.input_index in indices:
                raise EngineError(f"duplicate input_index: {event.input_index}")
            indices.add(event.input_index)
            if event.frame < 0:
                raise EngineError(f"input {event.input_index}: frame must be >= 0")
            if event.student_id not in self.drills:
                raise EngineError(
                    f"input {event.input_index}: student {event.student_id!r} has no drill"
                )
            if event.move_key not in self.rules.moves:
                raise EngineError(
                    f"input {event.input_index}: move key {event.move_key!r} not in move table"
                )
        for drill in self.drills.values():
            if drill.start_frame < 1:
                raise EngineError(f"{drill.student_id}: start_frame must be >= 1")
            if not drill.move_order:
                raise EngineError(f"{drill.student_id}: move_order must not be empty")
            for move_id in drill.move_order:
                if move_id not in self.rules.moves:
                    raise EngineError(
                        f"{drill.student_id}: move_order contains unknown move {move_id!r}"
                    )

    def canonical_dict(self) -> Dict[str, Any]:
        return {
            "seed": self.seed,
            "rules": self.rules.to_dict(),
            "drills": [
                {
                    "student_id": drill.student_id,
                    "start_frame": drill.start_frame,
                    "move_order": list(drill.move_order),
                }
                for drill in self.drills.values()
            ],
            "inputs": [event.to_dict() for event in sorted(self.inputs, key=lambda e: e.input_index)],
        }

    def config_hash(self) -> str:
        canonical = json.dumps(
            self.canonical_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @classmethod
    def from_files(cls, moves_path: str | Path, inputs_path: str | Path) -> "Scenario":
        with open(moves_path, "r", encoding="utf-8") as handle:
            moves_raw = json.load(handle)
        with open(inputs_path, "r", encoding="utf-8") as handle:
            inputs_raw = json.load(handle)
        return cls.from_dict(moves_raw, inputs_raw)

    @classmethod
    def from_dict(
        cls, moves_raw: Dict[str, Any], inputs_raw: Dict[str, Any] | List[Any]
    ) -> "Scenario":
        if isinstance(moves_raw, list):
            moves_raw = {"moves": moves_raw}
        if not isinstance(moves_raw, dict):
            raise EngineError("move table must be a JSON object or list")
        raw_moves = moves_raw.get("moves", moves_raw.get("move_table"))
        if raw_moves is None:
            raise EngineError("move table is missing 'moves'")
        if isinstance(raw_moves, dict):
            entries = []
            for move_id, raw in raw_moves.items():
                item = dict(raw)
                item.setdefault("id", move_id)
                entries.append(item)
        else:
            entries = list(raw_moves)
        moves: List[MoveSpec] = []
        for raw in entries:
            move_id = raw.get("id", raw.get("move_id"))
            if not move_id:
                raise EngineError("each move needs an id")
            hit_raw = raw.get("hit_window", raw.get("judgment_window", raw.get("active_window")))
            cancel_raw = raw.get("cancel_window", raw.get("cancellation_window"))
            if hit_raw is None or cancel_raw is None:
                raise EngineError(f"{move_id}: hit_window and cancel_window are required")
            transitions_raw = raw.get("transitions", raw.get("next_moves", []))
            if isinstance(transitions_raw, str):
                transitions = (transitions_raw,)
            else:
                transitions = tuple(transitions_raw)
            move = MoveSpec(
                move_id=str(move_id),
                name=str(raw.get("name", move_id)),
                startup_frames=_as_int(raw.get("startup_frames", 0), f"{move_id}.startup_frames"),
                hit_window=_window_from_raw(hit_raw, f"{move_id}.hit_window"),
                cancel_window=_window_from_raw(cancel_raw, f"{move_id}.cancel_window"),
                recovery_frames=_as_int(raw.get("recovery_frames", 0), f"{move_id}.recovery_frames"),
                transitions=transitions,
                buffer_frames=(
                    None
                    if raw.get("buffer_frames") is None
                    else _as_int(raw.get("buffer_frames"), f"{move_id}.buffer_frames")
                ),
            )
            moves.append(move)
        default_buffer = _as_int(
            moves_raw.get(
                "buffer_frames",
                inputs_raw.get("buffer_frames", 4)
                if isinstance(inputs_raw, dict)
                else 4,
            ),
            "buffer_frames",
        )
        rules = RuleSet(moves, default_buffer_frames=default_buffer)

        if isinstance(inputs_raw, list):
            inputs_obj: Dict[str, Any] = {"inputs": inputs_raw}
        elif isinstance(inputs_raw, dict):
            inputs_obj = inputs_raw
        else:
            raise EngineError("input sequence must be a JSON object or list")
        raw_inputs = inputs_obj.get("inputs", [])
        if not isinstance(raw_inputs, list):
            raise EngineError("'inputs' must be a list")
        input_events: List[InputEvent] = []
        for position, raw in enumerate(raw_inputs):
            if not isinstance(raw, dict):
                raise EngineError(f"input at position {position} must be an object")
            index = _as_int(raw.get("input_index", position), f"inputs[{position}].input_index")
            student = raw.get("student_id", raw.get("player_id"))
            key = raw.get("move_key", raw.get("key"))
            if student is None or key is None:
                raise EngineError(f"input {index}: student_id and move_key are required")
            frame = _as_int(raw.get("frame", raw.get("press_frame")), f"input {index}.frame")
            expected = raw.get("expected")
            if expected is not None and not isinstance(expected, dict):
                expected = {"result": str(expected)}
            input_events.append(
                InputEvent(
                    input_index=index,
                    student_id=str(student),
                    frame=frame,
                    move_key=str(key),
                    expected=expected,
                    raw=dict(raw),
                )
            )

        student_ids = sorted({event.student_id for event in input_events})
        raw_players = inputs_obj.get("players", inputs_obj.get("drills", []))
        players_by_id: Dict[str, Dict[str, Any]] = {}
        for raw in raw_players:
            student = raw.get("student_id", raw.get("player_id"))
            if student is None:
                raise EngineError("player/drill entry is missing student_id")
            players_by_id[str(student)] = raw
        if raw_players:
            for student in student_ids:
                if student not in players_by_id:
                    raise EngineError(
                        f"student {student!r} appears in inputs but has no player/drill entry"
                    )
        drills: List[PlayerDrill] = []
        for student in students_in_order(raw_players, student_ids):
            raw = players_by_id.get(student, {})
            start_frame = _as_int(raw.get("start_frame", 1), f"{student}.start_frame")
            order_raw = raw.get("move_order", raw.get("sequence"))
            if order_raw is None:
                order = tuple(rules.ordered_move_ids)
            elif isinstance(order_raw, str):
                order = (order_raw,)
            else:
                order = tuple(str(item) for item in order_raw)
            drills.append(
                PlayerDrill(
                    student_id=student,
                    start_frame=start_frame,
                    move_order=order,
                )
            )
        metadata = {
            "generator": inputs_obj.get("generator", moves_raw.get("generator")),
            "schema_version": inputs_obj.get("schema_version", 1),
        }
        return cls(
            rules=rules,
            drills=drills,
            inputs=input_events,
            seed=inputs_obj.get("seed", moves_raw.get("seed")),
            metadata=metadata,
        )

    def with_patch(self, move_id: str, patch: Dict[str, Any]) -> "Scenario":
        if move_id not in self.rules.moves:
            raise EngineError(f"unknown move {move_id!r}")
        raw = self.canonical_dict()
        for move in raw["rules"]["moves"]:
            if move["id"] == move_id:
                for key, value in patch.items():
                    if key == "hit_window":
                        move["hit_window"] = dict(value)
                    elif key == "cancel_window":
                        move["cancel_window"] = dict(value)
                    elif key == "buffer_frames":
                        move["buffer_frames"] = value
                    elif key == "recovery_frames":
                        move["recovery_frames"] = value
                    elif key == "startup_frames":
                        move["startup_frames"] = value
                    elif key == "transitions":
                        move["transitions"] = list(value)
                    else:
                        raise EngineError(f"unsupported move patch field: {key}")
                break
        return Scenario.from_dict(raw["rules"], raw)


def students_in_order(
    raw_players: Sequence[Dict[str, Any]], student_ids: Sequence[str]
) -> List[str]:
    ordered = []
    for raw in raw_players:
        student = raw.get("student_id", raw.get("player_id"))
        if student is not None:
            ordered.append(str(student))
    for student in student_ids:
        if student not in ordered:
            ordered.append(student)
    return ordered


@dataclass
class MoveRun:
    run_id: str
    student_id: str
    move_id: str
    move: MoveSpec
    start_frame: int
    order_index: int
    end_frame: Optional[int] = None
    end_kind: str = "pending"
    transitioned_to: Optional[str] = None
    transitioned_from: Optional[str] = None
    recovery_settled_frames: int = 0
    recovery_truncated_frames: int = 0

    @property
    def natural_end_frame(self) -> int:
        return self.start_frame + self.move.duration - 1

    def local_frame(self, frame: int) -> int:
        return frame - self.start_frame + 1

    def absolute_window(self, window: FrameWindow) -> FrameWindow:
        return FrameWindow(
            start=self.start_frame + window.start - 1,
            end=self.start_frame + window.end - 1,
        )

    def close(self, end_frame: int, end_kind: str) -> None:
        if end_frame < self.start_frame - 1:
            raise EngineError(
                f"{self.run_id}: cannot end at {end_frame} before start {self.start_frame}"
            )
        self.end_frame = end_frame
        self.end_kind = end_kind
        local_end = min(end_frame - self.start_frame + 1, self.move.duration)
        settled = max(0, local_end - self.move.hit_window.end)
        if end_kind == "natural":
            self.recovery_settled_frames = self.move.recovery_frames
            self.recovery_truncated_frames = 0
        else:
            self.recovery_settled_frames = min(settled, self.move.recovery_frames)
            self.recovery_truncated_frames = (
                self.move.recovery_frames - self.recovery_settled_frames
            )


@dataclass
class PlanResult:
    runs: List[MoveRun]
    input_contexts: Dict[int, Dict[str, Any]]
    transitions: List[Dict[str, Any]]


class Planner:
    def __init__(self, scenario: Scenario):
        self.scenario = scenario
        self._run_counter = 0

    def _new_run(self, student_id: str, move_id: str, start_frame: int, order_index: int) -> MoveRun:
        self._run_counter += 1
        return MoveRun(
            run_id=f"run-{student_id}-{self._run_counter:04d}",
            student_id=student_id,
            move_id=move_id,
            move=self.scenario.rules.moves[move_id],
            start_frame=start_frame,
            order_index=order_index,
        )

    def plan(self) -> PlanResult:
        all_runs: List[MoveRun] = []
        all_contexts: Dict[int, Dict[str, Any]] = {}
        all_transitions: List[Dict[str, Any]] = []
        inputs_by_student: Dict[str, List[InputEvent]] = {}
        for event in self.scenario.inputs:
            inputs_by_student.setdefault(event.student_id, []).append(event)
        for events in inputs_by_student.values():
            events.sort(key=lambda item: (item.frame, item.input_index))

        for student_id, drill in self.scenario.drills.items():
            runs, contexts, transitions = self._plan_player(
                drill, inputs_by_student.get(student_id, [])
            )
            all_runs.extend(runs)
            all_contexts.update(contexts)
            all_transitions.extend(transitions)
        all_runs.sort(key=lambda run: (run.student_id, run.start_frame, run.run_id))
        return PlanResult(all_runs, all_contexts, all_transitions)

    def _plan_player(
        self, drill: PlayerDrill, inputs: List[InputEvent]
    ) -> Tuple[List[MoveRun], Dict[int, Dict[str, Any]], List[Dict[str, Any]]]:
        runs: List[MoveRun] = []
        contexts: Dict[int, Dict[str, Any]] = {}
        transitions: List[Dict[str, Any]] = []
        current: Optional[MoveRun] = None
        next_order_index = 0
        next_start = drill.start_frame
        seen_by_frame: Dict[int, set] = {}

        def start_at(move_id: str, frame: int, order_index: int) -> MoveRun:
            nonlocal current, next_order_index, next_start
            run = self._new_run(drill.student_id, move_id, frame, order_index)
            runs.append(run)
            current = run
            next_order_index = order_index + 1
            next_start = frame + run.move.duration
            return run

        def close_natural(run: MoveRun) -> None:
            nonlocal current, next_start
            run.close(run.natural_end_frame, "natural")
            current = None
            next_start = run.natural_end_frame + 1

        def ensure_sequence_at(frame: int) -> None:
            nonlocal current
            while current is not None and current.natural_end_frame < frame:
                close_natural(current)
            while current is None and next_order_index < len(drill.move_order):
                if next_start > frame:
                    return
                start_at(drill.move_order[next_order_index], next_start, next_order_index)
                if current is not None and current.natural_end_frame < frame:
                    close_natural(current)
                    continue
                return

        for event in inputs:
            ensure_sequence_at(event.frame)
            seen = seen_by_frame.setdefault(event.frame, set())
            duplicate = False
            if event.move_key in self.scenario.rules.moves:
                if event.move_key in seen:
                    duplicate = True
                else:
                    seen.add(event.move_key)

            context: Dict[str, Any] = {
                "input_index": event.input_index,
                "student_id": event.student_id,
                "frame": event.frame,
                "move_key": event.move_key,
                "accepted": not duplicate,
                "action": "duplicate" if duplicate else "ignored",
                "run_id": None,
                "context_move_id": None,
                "context_local_frame": None,
                "context_state": None,
                "context_flags": None,
                "transition_to": None,
            }
            if duplicate:
                contexts[event.input_index] = context
                continue
            if current is None:
                contexts[event.input_index] = context
                continue

            local_frame = current.local_frame(event.frame)
            flags = current.move.local_flags(
                local_frame, self.scenario.rules.buffer_for(current.move_id)
            )
            context.update(
                {
                    "run_id": current.run_id,
                    "context_move_id": current.move_id,
                    "context_local_frame": local_frame,
                    "context_state": flags["state"],
                    "context_flags": flags,
                }
            )

            if event.move_key == current.move_id:
                context["action"] = "judge_current"
                contexts[event.input_index] = context
                continue

            if event.move_key in current.move.transitions:
                if flags["in_cancel_window"]:
                    old = current
                    old.close(event.frame - 1, "transition")
                    target_index = self._target_order_index(drill, old.order_index, event.move_key)
                    new_run = start_at(event.move_key, event.frame, target_index)
                    old.transitioned_to = new_run.run_id
                    new_run.transitioned_from = old.run_id
                    context["action"] = "transition"
                    context["transition_to"] = new_run.run_id
                    contexts[event.input_index] = context
                    transitions.append(
                        {
                            "student_id": drill.student_id,
                            "frame": event.frame,
                            "from_run_id": old.run_id,
                            "from_move_id": old.move_id,
                            "to_run_id": new_run.run_id,
                            "to_move_id": new_run.move_id,
                            "input_index": event.input_index,
                        }
                    )
                else:
                    context["action"] = "uncancelable"
                    contexts[event.input_index] = context
                continue

            context["action"] = "buffer_future"
            contexts[event.input_index] = context

        while current is not None or next_order_index < len(drill.move_order):
            if current is not None:
                close_natural(current)
            if next_order_index < len(drill.move_order):
                start_at(drill.move_order[next_order_index], next_start, next_order_index)
            else:
                break

        return runs, contexts, transitions

    @staticmethod
    def _target_order_index(
        drill: PlayerDrill, current_order_index: int, target_move_id: str
    ) -> int:
        try:
            return drill.move_order.index(target_move_id)
        except ValueError:
            return len(drill.move_order)


def load_scenario(moves_path: str | Path, inputs_path: str | Path) -> Scenario:
    return Scenario.from_files(moves_path, inputs_path)


def dump_json(path: str | Path, data: Any) -> None:
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


class Adjudicator:
    def __init__(
        self,
        scenario: Scenario,
        plan: Optional[PlanResult] = None,
        scope_move_ids: Optional[Iterable[str]] = None,
        scope_frame_ranges: Optional[Dict[str, Tuple[int, int]]] = None,
    ):
        self.scenario = scenario
        self.plan = plan or Planner(scenario).plan()
        self.scope_move_ids = set(scope_move_ids) if scope_move_ids is not None else None
        self.scope_frame_ranges = scope_frame_ranges
        self.inputs_by_index = {
            event.input_index: event
            for event in self.scenario.inputs
        }
        self.contexts_by_frame: Dict[Tuple[str, int], List[Dict[str, Any]]] = {}
        for context in self.plan.input_contexts.values():
            self.contexts_by_frame.setdefault(
                (context["student_id"], context["frame"]), []
            ).append(context)
        for contexts in self.contexts_by_frame.values():
            contexts.sort(key=lambda item: item["input_index"])
        self.run_by_id = {run.run_id: run for run in self.plan.runs}
        self.runs_by_student: Dict[str, List[MoveRun]] = {}
        for run in self.plan.runs:
            self.runs_by_student.setdefault(run.student_id, []).append(run)
        for runs in self.runs_by_student.values():
            runs.sort(key=lambda item: (item.start_frame, item.run_id))
        self.buffers: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        for student_id in self.scenario.drills:
            for move_id in self.scenario.rules.moves:
                self.buffers[(student_id, move_id)] = []
        self.input_results: Dict[int, Dict[str, Any]] = {}
        self.hits: List[Dict[str, Any]] = []
        self._hit_frames: Dict[Tuple[str, int], bool] = {}
        self.buffer_logs: List[Dict[str, Any]] = []
        self.buffer_events: List[Dict[str, Any]] = []
        self.attributions: List[Dict[str, Any]] = []
        self._attribution_counter = 0
        self._queue_events_this_frame: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}

    def _move_in_scope(self, move_id: str) -> bool:
        return self.scope_move_ids is None or move_id in self.scope_move_ids

    def _frame_in_scope(self, student_id: str, frame: int) -> bool:
        if self.scope_frame_ranges is None:
            return True
        start, end = self.scope_frame_ranges.get(student_id, (frame, frame))
        return start <= frame <= end

    def _context_in_scope(self, context: Dict[str, Any]) -> bool:
        if self.scope_move_ids is None:
            return True
        return context.get("move_key") in self.scope_move_ids

    def run_at(self, student_id: str, frame: int) -> Optional[MoveRun]:
        for run in self.runs_by_student.get(student_id, []):
            if run.start_frame <= frame <= (run.end_frame or run.start_frame):
                return run
        return None

    def next_run_of_move(
        self, student_id: str, move_id: str, from_frame: int
    ) -> Optional[MoveRun]:
        candidates = [
            run
            for run in self.runs_by_student.get(student_id, [])
            if run.move_id == move_id and run.start_frame >= from_frame
        ]
        if candidates:
            return min(candidates, key=lambda run: (run.start_frame, run.run_id))
        candidates = [
            run
            for run in self.runs_by_student.get(student_id, [])
            if run.move_id == move_id
        ]
        if candidates:
            return max(candidates, key=lambda run: (run.start_frame, run.run_id))
        return None

    def _input_result(self, context: Dict[str, Any]) -> Dict[str, Any]:
        event = self.inputs_by_index[context["input_index"]]
        return {
            "input_index": event.input_index,
            "student_id": event.student_id,
            "frame": event.frame,
            "move_key": event.move_key,
            "accepted": context["accepted"],
            "result": "pending",
            "cause": None,
            "run_id": context.get("run_id"),
            "hit_frame": None,
            "release_frame": None,
            "expired_frame": None,
            "enqueued_frame": None,
            "judgment": None,
            "transition_to": context.get("transition_to"),
        }

    def _event_name(self, event: InputEvent) -> str:
        return f"{event.student_id}:{event.input_index}"

    def _append_queue_event(
        self,
        student_id: str,
        move_id: str,
        frame: int,
        event: Dict[str, Any],
        queue_length: int,
    ) -> None:
        event = dict(event)
        event.update(
            {
                "student_id": student_id,
                "target_move_id": move_id,
                "frame": frame,
                "queue_length": queue_length,
            }
        )
        self._queue_events_this_frame.setdefault((student_id, move_id), []).append(event)
        self.buffer_events.append(event)

    def _target_run_for_entry(self, entry: Dict[str, Any], student_id: str, frame: int) -> Optional[MoveRun]:
        target_run_id = entry.get("target_run_id")
        if target_run_id is not None:
            return self.run_by_id.get(target_run_id)
        current = self.run_at(student_id, frame)
        if current is not None and current.move_id == entry["target_move_id"]:
            return current
        return None

    @staticmethod
    def _entry_deadline(
        entry: Dict[str, Any], run: Optional[MoveRun], buffer_frames: int
    ) -> int:
        if run is not None:
            hit_start = run.start_frame + run.move.hit_window.start - 1
            hit_end = run.start_frame + run.move.hit_window.end - 1
            if entry["press_frame"] < hit_start:
                return entry["press_frame"] + buffer_frames
            if entry["press_frame"] > hit_end:
                return hit_end + buffer_frames
        return entry["press_frame"] + buffer_frames

    def _can_release(
        self, entry: Dict[str, Any], run: Optional[MoveRun], frame: int, buffer_frames: int
    ) -> bool:
        if run is None or run.end_frame is None:
            return False
        current = self.run_at(entry["student_id"], frame)
        if current is None or current.run_id != run.run_id:
            return False
        hit_start = run.start_frame + run.move.hit_window.start - 1
        hit_end = run.start_frame + run.move.hit_window.end - 1
        grace_end = hit_end + buffer_frames
        if frame < hit_start or frame > grace_end:
            return False
        if frame < entry["press_frame"]:
            return False
        if frame > run.end_frame:
            return False
        deadline = self._entry_deadline(entry, run, buffer_frames)
        return frame <= deadline

    def _attribution(
        self,
        *,
        student_id: str,
        move_id: str,
        run: Optional[MoveRun],
        input_index: int,
        press_frame: int,
        category: str,
        context_state: Optional[str],
        extra: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        self._attribution_counter += 1
        window_start: Optional[int] = None
        window_end: Optional[int] = None
        cancel_start: Optional[int] = None
        cancel_end: Optional[int] = None
        suggested_frame: Optional[int] = None
        signed_offset: Optional[int] = None
        direction: Optional[str] = None
        boundary_frame: Optional[int] = None
        if run is not None:
            hit_window = run.absolute_window(run.move.hit_window)
            cancel_window = run.absolute_window(run.move.cancel_window)
            window_start, window_end = hit_window.start, hit_window.end
            cancel_start, cancel_end = cancel_window.start, cancel_window.end
            if category == CAUSE_EARLY:
                boundary_frame = hit_window.start
                signed_offset = hit_window.start - press_frame
            elif category == CAUSE_LATE:
                boundary_frame = hit_window.end
                signed_offset = hit_window.end - press_frame
            elif category == CAUSE_UNCANCELABLE:
                if press_frame < cancel_window.start:
                    boundary_frame = cancel_window.start
                else:
                    boundary_frame = cancel_window.end
                signed_offset = boundary_frame - press_frame
            if boundary_frame is not None:
                suggested_frame = boundary_frame
                if signed_offset is None or signed_offset == 0:
                    direction = "无需调整"
                elif signed_offset > 0:
                    direction = "延后"
                else:
                    direction = "提前"
        item: Dict[str, Any] = {
            "attribution_id": f"att-{input_index:04d}-{category}",
            "input_index": input_index,
            "student_id": student_id,
            "move_id": move_id,
            "run_id": run.run_id if run is not None else None,
            "category": category,
            "press_frame": press_frame,
            "window_state_at_press": context_state,
            "hit_window": (
                {"start": window_start, "end": window_end}
                if window_start is not None
                else None
            ),
            "cancel_window": (
                {"start": cancel_start, "end": cancel_end}
                if cancel_start is not None
                else None
            ),
            "boundary_frame": boundary_frame,
            "suggested_frame": suggested_frame,
            "offset_frames": abs(signed_offset) if signed_offset is not None else None,
            "signed_offset_frames": signed_offset,
            "direction": direction,
        }
        if extra:
            item.update(extra)
        self.attributions.append(item)
        return item

    def _expire_entry(
        self,
        student_id: str,
        move_id: str,
        entry: Dict[str, Any],
        frame: int,
        run: Optional[MoveRun],
        reason: str,
    ) -> None:
        buffer_frames = self.scenario.rules.buffer_for(move_id)
        if run is None:
            run = self.next_run_of_move(student_id, move_id, entry["press_frame"])
        hit_start = (
            run.start_frame + run.move.hit_window.start - 1 if run is not None else None
        )
        hit_end = (
            run.start_frame + run.move.hit_window.end - 1 if run is not None else None
        )
        if hit_start is not None and entry["press_frame"] < hit_start:
            category = CAUSE_EARLY
        elif hit_end is not None and entry["press_frame"] > hit_end:
            category = CAUSE_LATE
        elif hit_start is not None:
            category = CAUSE_EARLY
        else:
            category = CAUSE_LATE
        result = self.input_results[entry["input_index"]]
        result.update(
            {
                "result": "expired",
                "cause": category,
                "expired_frame": frame,
            }
        )
        extra = {
            "expired_frame": frame,
            "expire_reason": reason,
            "buffer_frames": buffer_frames,
        }
        if hit_start is not None:
            extra["lead_frames"] = max(0, hit_start - entry["press_frame"])
        if hit_end is not None:
            extra["late_frames"] = max(0, entry["press_frame"] - hit_end)
            extra["exceeds_buffer"] = (
                entry["press_frame"] > hit_end + buffer_frames
            )
        self._attribution(
            student_id=student_id,
            move_id=move_id,
            run=run,
            input_index=entry["input_index"],
            press_frame=entry["press_frame"],
            category=category,
            context_state=entry.get("context_state"),
            extra=extra,
        )

    def _release_entry(
        self,
        student_id: str,
        move_id: str,
        entry: Dict[str, Any],
        frame: int,
        run: MoveRun,
        queue_length: int,
    ) -> None:
        hit_end = run.start_frame + run.move.hit_window.end - 1
        result = self.input_results[entry["input_index"]]
        result.update(
            {
                "result": "hit_via_buffer",
                "hit_frame": frame,
                "release_frame": frame,
                "judgment": "late_buffer_release" if frame > hit_end else "early_buffer_release",
            }
        )
        self._append_queue_event(
            student_id,
            move_id,
            frame,
            {
                "event": "release",
                "input_index": entry["input_index"],
                "press_frame": entry["press_frame"],
                "release_frame": frame,
            },
            queue_length,
        )
        self._record_hit(
            student_id=student_id,
            run=run,
            input_index=entry["input_index"],
            press_frame=entry["press_frame"],
            hit_frame=frame,
            judgment=result["judgment"],
        )

    def _record_hit(
        self,
        *,
        student_id: str,
        run: MoveRun,
        input_index: int,
        press_frame: int,
        hit_frame: int,
        judgment: str,
    ) -> None:
        if not self._move_in_scope(run.move_id):
            return
        self.hits.append(
            {
                "student_id": student_id,
                "move_id": run.move_id,
                "run_id": run.run_id,
                "hit_frame": hit_frame,
                "press_frame": press_frame,
                "input_index": input_index,
                "judgment": judgment,
            }
        )
        self._hit_frames[(run.run_id, hit_frame)] = True

    def _process_queues(self, student_id: str, frame: int) -> None:
        move_ids = (
            self.scope_move_ids
            if self.scope_move_ids is not None
            else self.scenario.rules.moves.keys()
        )
        for move_id in move_ids:
            queue = self.buffers[(student_id, move_id)]
            buffer_frames = self.scenario.rules.buffer_for(move_id)
            while queue:
                entry = queue[0]
                run = self._target_run_for_entry(entry, student_id, frame)
                if self._can_release(entry, run, frame, buffer_frames):
                    queue.pop(0)
                    self._release_entry(
                        student_id, move_id, entry, frame, run, len(queue)
                    )
                    break
                deadline = self._entry_deadline(entry, run, buffer_frames)
                if frame >= deadline:
                    queue.pop(0)
                    self._append_queue_event(
                        student_id,
                        move_id,
                        frame,
                        {
                            "event": "expire",
                            "input_index": entry["input_index"],
                            "press_frame": entry["press_frame"],
                            "expired_frame": frame,
                            "reason": "deadline",
                        },
                        len(queue),
                    )
                    self._expire_entry(
                        student_id, move_id, entry, frame, run, "deadline"
                    )
                    continue
                break

    def _enqueue(
        self,
        context: Dict[str, Any],
        target_run: Optional[MoveRun],
        frame: int,
    ) -> None:
        event = self.inputs_by_index[context["input_index"]]
        move_id = event.move_key
        buffer_frames = self.scenario.rules.buffer_for(move_id)
        queue = self.buffers[(event.student_id, move_id)]
        capacity = max(1, buffer_frames)
        while len(queue) >= capacity and queue:
            old = queue.pop(0)
            old_run = self._target_run_for_entry(old, event.student_id, frame)
            self._append_queue_event(
                event.student_id,
                move_id,
                frame,
                {
                    "event": "expire",
                    "input_index": old["input_index"],
                    "press_frame": old["press_frame"],
                    "expired_frame": frame,
                    "reason": "capacity_overflow",
                },
                len(queue),
            )
            self._expire_entry(
                event.student_id, move_id, old, frame, old_run, "capacity_overflow"
            )
        entry = {
            "student_id": event.student_id,
            "input_index": event.input_index,
            "press_frame": event.frame,
            "target_move_id": move_id,
            "target_run_id": target_run.run_id if target_run is not None else None,
            "context_state": context.get("context_state"),
        }
        queue.append(entry)
        self._append_queue_event(
            event.student_id,
            move_id,
            frame,
            {
                "event": "enqueue",
                "input_index": event.input_index,
                "press_frame": event.frame,
            },
            len(queue),
        )
        result = self.input_results[event.input_index]
        result.update({"result": "buffered", "enqueued_frame": frame})
        if buffer_frames == 0:
            queue.pop(0)
            self._append_queue_event(
                event.student_id,
                move_id,
                frame,
                {
                    "event": "expire",
                    "input_index": event.input_index,
                    "press_frame": event.frame,
                    "expired_frame": frame,
                    "reason": "zero_buffer",
                },
                len(queue),
            )
            self._expire_entry(
                event.student_id, move_id, entry, frame, target_run, "zero_buffer"
            )

    def _uncancelable_attribution(self, context: Dict[str, Any]) -> None:
        run = self.run_by_id.get(context["run_id"])
        self._attribution(
            student_id=context["student_id"],
            move_id=context["move_key"],
            run=run,
            input_index=context["input_index"],
            press_frame=context["frame"],
            category=CAUSE_UNCANCELABLE,
            context_state=context.get("context_state"),
            extra={
                "buffer_frames": self.scenario.rules.buffer_for(context["move_key"]),
                "transition_allowed": list(run.move.transitions) if run is not None else [],
            },
        )

    def _process_inputs(self, student_id: str, frame: int) -> None:
        for context in self.contexts_by_frame.get((student_id, frame), []):
            if not self._context_in_scope(context):
                continue
            result = self.input_results[context["input_index"]]
            action = context["action"]
            if action == "duplicate":
                result.update({"result": "duplicate", "cause": "duplicate_same_frame"})
                continue
            if action == "transition":
                result.update(
                    {
                        "result": "transition",
                        "transition_to": context["transition_to"],
                        "hit_frame": None,
                    }
                )
                continue
            if action == "uncancelable":
                result.update({"result": "uncancelable", "cause": CAUSE_UNCANCELABLE})
                self._uncancelable_attribution(context)
                continue
            if action == "ignored":
                result.update({"result": "ignored"})
                continue
            if action == "judge_current":
                run = self.run_by_id.get(context["run_id"])
                flags = context.get("context_flags") or {}
                if run is not None and flags.get("in_hit_window"):
                    result.update(
                        {
                            "result": "hit",
                            "hit_frame": frame,
                            "judgment": "direct",
                        }
                    )
                    self._record_hit(
                        student_id=student_id,
                        run=run,
                        input_index=context["input_index"],
                        press_frame=frame,
                        hit_frame=frame,
                        judgment="direct",
                    )
                else:
                    self._enqueue(context, run, frame)
                continue
            if action == "buffer_future":
                target = self.next_run_of_move(
                    student_id, context["move_key"], frame
                )
                self._enqueue(context, target, frame)
                continue
            result.update({"result": "ignored"})

    def _initial_results(self) -> None:
        for input_index in sorted(self.inputs_by_index):
            context = self.plan.input_contexts.get(input_index)
            if context is None:
                event = self.inputs_by_index[input_index]
                context = {
                    "input_index": input_index,
                    "student_id": event.student_id,
                    "frame": event.frame,
                    "move_key": event.move_key,
                    "accepted": True,
                    "action": "ignored",
                    "run_id": None,
                    "context_state": None,
                    "transition_to": None,
                }
            self.input_results[input_index] = self._input_result(context)

    def adjudicate(self) -> Dict[str, Any]:
        self._initial_results()
        student_starts: Dict[str, int] = {}
        for student_id, drill in self.scenario.drills.items():
            frames = [drill.start_frame]
            frames.extend(
                event.frame
                for event in self.scenario.inputs
                if event.student_id == student_id
            )
            frames.extend(
                run.start_frame
                for run in self.runs_by_student.get(student_id, [])
            )
            student_starts[student_id] = min(frames)
        max_frame = max(
            [event.frame for event in self.scenario.inputs]
            + [
                run.end_frame or run.start_frame
                for run in self.plan.runs
            ]
            + [drill.start_frame for drill in self.scenario.drills.values()]
            + [0]
        )
        max_buffer = max(
            [self.scenario.rules.buffer_for(move_id) for move_id in self.scenario.rules.moves]
            + [0]
        )
        horizon = max_frame + max_buffer + 2
        for student_id in self.scenario.drills:
            if self.scope_frame_ranges is None:
                start_frame = student_starts[student_id]
                end_frame = horizon
            else:
                start_frame, end_frame = self.scope_frame_ranges.get(
                    student_id, (student_starts[student_id], horizon)
                )
                end_frame = min(end_frame, horizon)
            for frame in range(start_frame, end_frame + 1):
                self._queue_events_this_frame = {}
                self._process_queues(student_id, frame)
                self._process_inputs(student_id, frame)
                self._process_queues(student_id, frame)
                move_ids = (
                    self.scope_move_ids
                    if self.scope_move_ids is not None
                    else self.scenario.rules.moves.keys()
                )
                for move_id in move_ids:
                    events = self._queue_events_this_frame.get(
                        (student_id, move_id), []
                    )
                    queue_length = len(self.buffers[(student_id, move_id)])
                    self.buffer_logs.append(
                        {
                            "student_id": student_id,
                            "move_id": move_id,
                            "frame": frame,
                            "queue_length": queue_length,
                            "events": events,
                        }
                    )
        return self._build_result(horizon)

    def _build_result(self, horizon: int) -> Dict[str, Any]:
        state_rows: List[Dict[str, Any]] = []
        state_events: List[Dict[str, Any]] = []
        for run in self.plan.runs:
            if run.end_frame is None:
                continue
            if not self._move_in_scope(run.move_id):
                continue
            previous_state = "idle"
            for frame in range(run.start_frame, run.end_frame + 1):
                local_frame = run.local_frame(frame)
                flags = run.move.local_flags(
                    local_frame, self.scenario.rules.buffer_for(run.move_id)
                )
                row = {
                    "student_id": run.student_id,
                    "move_id": run.move_id,
                    "run_id": run.run_id,
                    "frame": frame,
                    "local_frame": local_frame,
                    "state": flags["state"],
                    "primary_phase": flags["primary_phase"],
                    "in_startup": flags["in_startup"],
                    "in_hit_window": flags["in_hit_window"],
                    "in_cancel_window": flags["in_cancel_window"],
                    "in_recovery_window": flags["in_recovery_window"],
                    "hit_received": self._hit_frames.get((run.run_id, frame), False),
                    "run_end_kind": run.end_kind,
                }
                state_rows.append(row)
                if row["state"] != previous_state:
                    state_events.append(
                        {
                            "student_id": run.student_id,
                            "move_id": run.move_id,
                            "run_id": run.run_id,
                            "frame": frame,
                            "from": previous_state,
                            "to": row["state"],
                        }
                    )
                    previous_state = row["state"]
            state_events.append(
                {
                    "student_id": run.student_id,
                    "move_id": run.move_id,
                    "run_id": run.run_id,
                    "frame": run.end_frame + 1,
                    "from": previous_state,
                    "to": "transitioned" if run.transitioned_to else "completed",
                }
            )

        run_plan = []
        for run in self.plan.runs:
            if run.end_frame is None:
                continue
            if not self._move_in_scope(run.move_id):
                continue
            run_plan.append(
                {
                    "student_id": run.student_id,
                    "move_id": run.move_id,
                    "run_id": run.run_id,
                    "start_frame": run.start_frame,
                    "end_frame": run.end_frame,
                    "natural_end_frame": run.natural_end_frame,
                    "duration_frames": run.move.duration,
                    "end_kind": run.end_kind,
                    "transitioned_to": run.transitioned_to,
                    "transitioned_from": run.transitioned_from,
                    "recovery_frames": run.move.recovery_frames,
                    "recovery_settled_frames": run.recovery_settled_frames,
                    "recovery_truncated_frames": run.recovery_truncated_frames,
                }
            )

        transition_events: List[Dict[str, Any]] = []
        for planned in self.plan.transitions:
            old = self.run_by_id[planned["from_run_id"]]
            new = self.run_by_id[planned["to_run_id"]]
            if not self._move_in_scope(old.move_id) and not self._move_in_scope(new.move_id):
                continue
            transition_events.append(
                {
                    "student_id": old.student_id,
                    "frame": planned["frame"],
                    "input_index": planned["input_index"],
                    "from_run_id": old.run_id,
                    "from_move_id": old.move_id,
                    "to_run_id": new.run_id,
                    "to_move_id": new.move_id,
                    "old_recovery_frames": old.move.recovery_frames,
                    "old_recovery_settled_frames": old.recovery_settled_frames,
                    "old_recovery_remaining_frames": old.recovery_truncated_frames,
                    "old_recovery_truncated_frames": old.recovery_truncated_frames,
                    "new_recovery_frames": new.move.recovery_frames,
                    "new_recovery_settled_frames": new.recovery_settled_frames,
                    "new_recovery_truncated_frames": new.recovery_truncated_frames,
                    "new_starts_at_startup_frame": 1,
                    "old_recovery_backfilled": False,
                }
            )

        input_results = [
            self.input_results[index]
            for index in sorted(self.input_results)
            if (
                self.scope_move_ids is None
                or self.inputs_by_index[index].move_key in self.scope_move_ids
            )
        ]
        hints = build_hints(self.attributions)
        scoped_inputs = {
            item["input_index"]: self.inputs_by_index[item["input_index"]]
            for item in input_results
        }
        truth_check = compare_truth(scoped_inputs, self.input_results)
        summary = {
            "input_count": len(self.input_results),
            "hit_count": len(self.hits),
            "direct_hit_count": sum(
                1 for hit in self.hits if hit["judgment"] == "direct"
            ),
            "buffer_release_count": sum(
                1 for hit in self.hits if hit["judgment"] != "direct"
            ),
            "expired_count": sum(
                1 for result in input_results if result["result"] == "expired"
            ),
            "duplicate_count": sum(
                1 for result in input_results if result["result"] == "duplicate"
            ),
            "transition_count": len(transition_events),
            "attribution_count": len(self.attributions),
            "attribution_by_cause": {
                cause: sum(
                    1 for item in self.attributions if item["category"] == cause
                )
                for cause in (CAUSE_EARLY, CAUSE_LATE, CAUSE_UNCANCELABLE)
            },
            "truth_match": truth_check["all_match"],
            "truth_mismatch_count": len(truth_check["mismatches"]),
            "horizon_frame": horizon,
        }
        state_rows.sort(
            key=lambda item: (
                item["student_id"],
                item["frame"],
                item["move_id"],
                item["run_id"],
            )
        )
        state_events.sort(
            key=lambda item: (
                item["student_id"],
                item["frame"],
                item["move_id"],
                item["run_id"],
            )
        )
        self.hits.sort(
            key=lambda item: (
                item["student_id"],
                item["hit_frame"],
                item["move_id"],
                item["input_index"],
            )
        )
        self.buffer_logs.sort(
            key=lambda item: (item["student_id"], item["frame"], item["move_id"])
        )
        self.buffer_events.sort(
            key=lambda item: (
                item["frame"],
                item["student_id"],
                item["target_move_id"],
                item["event"],
                item["input_index"],
            )
        )
        transition_events.sort(
            key=lambda item: (item["student_id"], item["frame"], item["input_index"])
        )
        attributions_sorted = sorted(
            self.attributions,
            key=lambda item: (item["press_frame"], item["input_index"], item["attribution_id"]),
        )
        return {
            "meta": {
                "engine": "combo_engine",
                "schema_version": 1,
                "seed": self.scenario.seed,
                "config_hash": self.scenario.config_hash(),
                "generator": self.scenario.metadata.get("generator"),
            },
            "config": self.scenario.canonical_dict(),
            "run_plan": run_plan,
            "state_transition_table": state_rows,
            "state_transition_events": state_events,
            "hits": self.hits,
            "input_results": input_results,
            "buffer_log": self.buffer_logs,
            "buffer_events": self.buffer_events,
            "transitions": transition_events,
            "attributions": attributions_sorted,
            "correction_hints": hints,
            "truth_check": truth_check,
            "summary": summary,
        }


def _hint_case(attribution: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "attribution_id": attribution["attribution_id"],
        "input_index": attribution["input_index"],
        "press_frame": attribution["press_frame"],
        "suggested_frame": attribution["suggested_frame"],
        "boundary_frame": attribution["boundary_frame"],
        "offset_frames": attribution["offset_frames"],
        "signed_offset_frames": attribution["signed_offset_frames"],
        "direction": attribution["direction"],
        "window_state_at_press": attribution["window_state_at_press"],
    }


def build_hints(attributions: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    ordered = sorted(
        attributions,
        key=lambda item: (
            item["student_id"],
            item["move_id"],
            item["press_frame"],
            item["input_index"],
            item["attribution_id"],
        ),
    )
    grouped: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for item in ordered:
        grouped.setdefault((item["student_id"], item["move_id"]), []).append(item)
    groups = sorted(
        grouped.values(),
        key=lambda group: (
            group[0]["student_id"],
            group[0]["move_id"],
            group[0]["press_frame"],
            group[0]["input_index"],
        ),
    )
    hints: List[Dict[str, Any]] = []
    for group in groups:
        first = group[0]
        count = len(group)
        offsets = [case["offset_frames"] for case in group]
        directions = sorted({case["direction"] for case in group if case["direction"]})
        if len(set(offsets)) == 1:
            offset_frames: Any = offsets[0]
        else:
            offset_frames = {"min": min(offsets), "max": max(offsets)}
        if len(directions) == 1:
            direction = directions[0]
        else:
            direction = "混合"
        categories = sorted({case["category"] for case in group})
        category: Any = categories[0] if len(categories) == 1 else "mixed"
        if len(categories) == 1 and categories[0] == CAUSE_EARLY:
            text = f"建议将按键延后至判定窗口起始帧 {first['boundary_frame']}"
        elif len(categories) == 1 and categories[0] == CAUSE_LATE:
            text = f"建议将按键提前至判定窗口终止帧 {first['boundary_frame']}"
        else:
            text = "按各条案例的窗口边界调整按键帧位"
        if count > 1:
            text += f"；同一招式连续断连 {count} 次，合并提示"
        hints.append(
            {
                "student_id": first["student_id"],
                "move_id": first["move_id"],
                "category": category,
                "categories": categories,
                "occurrence_count": count,
                "input_indices": [case["input_index"] for case in group],
                "press_frames": [case["press_frame"] for case in group],
                "offset_frames": offset_frames,
                "direction": direction,
                "boundary_frames": [case["boundary_frame"] for case in group],
                "cases": [_hint_case(case) for case in group],
                "hint": text,
            }
        )
    return hints


def compare_truth(
    inputs_by_index: Dict[int, InputEvent],
    input_results: Dict[int, Dict[str, Any]],
) -> Dict[str, Any]:
    comparisons = []
    mismatches = []
    checked = 0
    for input_index in sorted(inputs_by_index):
        event = inputs_by_index[input_index]
        if event.expected is None:
            continue
        checked += 1
        actual = input_results[input_index]
        expected_result = event.expected.get("result", event.expected.get("kind"))
        expected_release = event.expected.get("release_frame")
        expected_cause = event.expected.get("cause")
        match = actual["result"] == expected_result
        if expected_release is not None:
            match = match and actual.get("release_frame") == expected_release
        if expected_cause is not None:
            match = match and actual.get("cause") == expected_cause
        item = {
            "input_index": input_index,
            "student_id": event.student_id,
            "move_key": event.move_key,
            "expected": event.expected,
            "actual_result": actual["result"],
            "actual_cause": actual.get("cause"),
            "actual_release_frame": actual.get("release_frame"),
            "match": match,
        }
        comparisons.append(item)
        if not match:
            mismatches.append(item)
    return {
        "checked_count": checked,
        "all_match": not mismatches,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "comparisons": comparisons,
    }


def adjudicate(scenario: Scenario) -> Dict[str, Any]:
    return Adjudicator(scenario).adjudicate()


