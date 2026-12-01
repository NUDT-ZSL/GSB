from __future__ import annotations

from typing import Any, Iterable

from .db import LedgerDB
from .input import sha256_json
from .model import Config, Event, Generation, GenerationMember, Number


SCHEMA_VERSION = 1


class StateError(RuntimeError):
    pass


def _barrier_state(status: str) -> str:
    return "waiting" if status == "open" else status


def _config_fingerprint(config: Config) -> dict[str, Any]:
    return {
        "seed": config.seed,
        "start_time": config.start_time,
        "timeout_ticks": config.timeout_ticks,
        "stages": [stage.to_dict() for stage in config.stages],
        "terminals": [
            {
                "id": terminal.terminal_id,
                "name": terminal.name,
                "online": terminal.online,
            }
            for terminal in sorted(
                config.terminals.values(), key=lambda item: item.terminal_id
            )
        ],
    }


class BarrierEngine:
    def __init__(
        self,
        config: Config,
        events: tuple[Event, ...],
        db: LedgerDB,
    ):
        self.config = config
        self.events = events
        self.db = db
        self.config_sha256 = sha256_json(_config_fingerprint(config))
        self.events_sha256 = sha256_json(
            [event.fingerprint_dict() for event in events]
        )
        self.generations: dict[str, Generation] = {}
        self.active: dict[str, dict[str, Any]] = {}
        self.next_queue: list[dict[str, Any]] = []
        self.current_id: str | None = None
        self.last_event_index = 0
        self.frame_no = 0
        self.gen_seq = 0
        self._load_or_initialize()

    @property
    def current(self) -> Generation | None:
        if self.current_id is None:
            return None
        return self.generations.get(self.current_id)

    def _load_or_initialize(self) -> None:
        runtime = self.db.load_runtime()
        if runtime is None:
            with self.db.conn:
                self._initialize_state()
            return

        stored_config_hash = self.db.get_meta("config_sha256")
        stored_events_hash = self.db.get_meta("events_sha256")
        if stored_config_hash != self.config_sha256:
            raise StateError(
                "SQLite 账目对应的输入配置不一致；如需重新开始，请使用 --reset"
            )
        if stored_events_hash != self.events_sha256:
            raise StateError(
                "SQLite 账目对应的事件流不一致；如需重新开始，请使用 --reset"
            )
        if runtime.get("schema_version") != SCHEMA_VERSION:
            raise StateError("SQLite 账目版本不兼容")

        self.gen_seq = int(runtime["gen_seq"])
        self.current_id = runtime.get("current_id")
        self.last_event_index = int(runtime.get("last_event_index", 0))
        self.frame_no = int(runtime.get("frame_no", 0))
        self.generations = {
            generation_id: Generation.from_dict(payload)
            for generation_id, payload in runtime.get("generations", {}).items()
        }
        self.active = dict(runtime.get("active", {}))
        self.next_queue = list(runtime.get("next_queue", []))
        self._normalise_active_state()

        expected_events = self.db.processed_event_count()
        if self.last_event_index != expected_events:
            raise StateError(
                "运行态事件游标与已处理事件账目不一致，账目可能被外部修改"
            )
        if self.last_event_index > len(self.events):
            raise StateError("运行态事件游标超过当前事件流长度")

    def _initialize_state(self) -> None:
        self.gen_seq = 0
        self.generations = {}
        self.current_id = None
        self.last_event_index = 0
        self.frame_no = 0
        self.next_queue = []
        self.active = {}
        for terminal in sorted(self.config.terminals.values(), key=lambda item: item.terminal_id):
            self.active[terminal.terminal_id] = {
                "online": terminal.online,
                "joined_at": self.config.start_time if terminal.online else None,
                "left_at": None,
                "last_heartbeat_at": None,
                "last_event_id": "__init__" if terminal.online else None,
            }

        generation = self._open_generation(
            stage_no=1,
            opened_at=self.config.start_time,
            member_ids=list(self.config.initial_online),
            join_event_id="__init__",
        )
        self._emit_frame(
            generation=generation,
            logical_time=self.config.start_time,
            event_index=None,
            event_id="__init__",
            event_type="open",
            decision="barrier_opened",
            detail="按固定种子输入建立首个屏障，初始在线终端全部进入等待集合",
            membership_before=[],
            membership_after=generation.participants,
        )
        self.db.set_meta("config_sha256", self.config_sha256)
        self.db.set_meta("events_sha256", self.events_sha256)
        self.db.set_meta("schema_version", str(SCHEMA_VERSION))
        self._save_runtime()

    def _normalise_active_state(self) -> None:
        for terminal_id in self.config.terminals:
            self.active.setdefault(
                terminal_id,
                {
                    "online": False,
                    "joined_at": None,
                    "left_at": None,
                    "last_heartbeat_at": None,
                    "last_event_id": None,
                },
            )

    def _state_dict(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "gen_seq": self.gen_seq,
            "current_id": self.current_id,
            "last_event_index": self.last_event_index,
            "frame_no": self.frame_no,
            "active": self.active,
            "next_queue": self.next_queue,
            "generations": {
                generation_id: generation.to_dict()
                for generation_id, generation in sorted(self.generations.items())
            },
        }

    def _save_runtime(self) -> None:
        self.db.save_runtime(self._state_dict())

    def _persist_generation(self, generation: Generation) -> None:
        self.db.upsert_generation(generation)

    def _deadline_for(self, opened_at: Number) -> Number:
        return opened_at + self.config.timeout_ticks

    def _open_generation(
        self,
        stage_no: int,
        opened_at: Number,
        member_ids: Iterable[str],
        join_event_id: str | None,
    ) -> Generation:
        stage = self.config.stage(stage_no)
        self.gen_seq += 1
        generation_id = f"S{stage_no:02d}-G{self.gen_seq:03d}"
        generation = Generation(
            generation_id=generation_id,
            stage_no=stage_no,
            stage_code=stage.code,
            stage_name=stage.name,
            gen_seq=self.gen_seq,
            status="open",
            opened_at=opened_at,
            deadline_at=self._deadline_for(opened_at),
        )
        for terminal_id in sorted(set(member_ids)):
            generation.members[terminal_id] = GenerationMember(
                terminal_id=terminal_id,
                status="pending",
                joined_at=opened_at,
                join_event_id=join_event_id,
                last_seen_at=opened_at,
                join_history=[
                    {
                        "at": opened_at,
                        "event_id": join_event_id,
                        "basis": "barrier_open",
                    }
                ],
            )
        self.generations[generation_id] = generation
        self.current_id = generation_id
        self._persist_generation(generation)
        return generation

    def _release_snapshot(
        self,
        generation: Generation,
        trigger: str,
        basis: str,
        event_id: str | None,
    ) -> dict[str, Any]:
        laggards = generation.laggards
        arrived = self.db._member_details(generation, "arrived")
        exited = self.db._member_details(generation, "exited")
        snapshot = {
            "participants": sorted(generation.members),
            "active_participants": generation.participants,
            "arrived": arrived,
            "exited": exited,
            "laggards": laggards,
            "duplicate_acks": list(generation.duplicate_acks),
            "ack_history": list(generation.ack_history),
            "evidence": {
                "trigger": trigger,
                "basis": basis,
                "event_id": event_id,
                "release_at": generation.release_at,
                "arrived_count": len(generation.arrived),
                "pending_count_at_release": len(laggards),
                "laggards": laggards,
                "active_participants": generation.participants,
                "duplicate_ack_event_ids": [
                    item["event_id"] for item in generation.duplicate_acks
                ],
                "ack_history": list(generation.ack_history),
            },
        }
        return snapshot

    def _release(
        self,
        trigger: str,
        at: Number,
        event_id: str | None,
        basis: str,
    ) -> dict[str, Any] | None:
        generation = self.current
        if generation is None or generation.status != "open":
            return None

        generation.status = "degraded" if trigger == "timeout_degraded" else "released"
        generation.release_at = at
        generation.trigger = trigger
        generation.release_basis = basis
        generation.release_event_id = event_id
        generation.release_snapshot = self._release_snapshot(
            generation, trigger, basis, event_id
        )

        for terminal_id in generation.release_snapshot["laggards"]:
            self.db.upsert_pending_confirmation(
                barrier_generation_id=generation.generation_id,
                stage_no=generation.stage_no,
                terminal_id=terminal_id,
                created_at=at,
                reason="timeout_degraded",
            )

        self.current_id = None
        next_generation: Generation | None = None
        tasks: list[dict[str, Any]] = []
        next_stage_no = generation.stage_no + 1
        if next_stage_no <= len(self.config.stages):
            confirmed = [
                terminal_id
                for terminal_id in generation.arrived
                if self.active.get(terminal_id, {}).get("online", False)
            ]
            claimed_queue: list[dict[str, Any]] = []
            remaining_queue: list[dict[str, Any]] = []
            for item in self.next_queue:
                target_stage = int(item["target_stage_no"])
                if (
                    target_stage <= next_stage_no
                    and self.active.get(item["terminal_id"], {}).get("online", False)
                ):
                    claimed_queue.append(item)
                else:
                    remaining_queue.append(item)
            self.next_queue = remaining_queue
            participant_ids = sorted(
                set(confirmed) | {item["terminal_id"] for item in claimed_queue}
            )
            next_generation = self._open_generation(
                stage_no=next_stage_no,
                opened_at=at,
                member_ids=participant_ids,
                join_event_id=event_id,
            )
            generation.next_generation_id = next_generation.generation_id
            reason = (
                "timeout_degraded_release"
                if trigger == "timeout_degraded"
                else "barrier_release"
            )
            tasks = self._dispatch_tasks(
                participant_ids=participant_ids,
                stage_no=next_stage_no,
                barrier_generation_id=generation.generation_id,
                trigger_event_id=event_id,
                trigger_time=at,
                reason=reason,
            )

        self._persist_generation(generation)
        return {
            "generation": generation,
            "next_generation": next_generation,
            "tasks": tasks,
        }

    def _dispatch_tasks(
        self,
        participant_ids: Iterable[str],
        stage_no: int,
        barrier_generation_id: str,
        trigger_event_id: str | None,
        trigger_time: Number,
        reason: str,
    ) -> list[dict[str, Any]]:
        stage = self.config.stage(stage_no)
        inserted: list[dict[str, Any]] = []
        for terminal_id in sorted(set(participant_ids)):
            added = self.db.insert_task(
                terminal_id=terminal_id,
                stage_no=stage_no,
                stage_name=stage.name,
                barrier_generation_id=barrier_generation_id,
                trigger_event_id=trigger_event_id,
                trigger_time=trigger_time,
                reason=reason,
            )
            if added:
                inserted.append(
                    {
                        "terminal_id": terminal_id,
                        "stage_no": stage_no,
                        "stage_name": stage.name,
                        "barrier_generation_id": barrier_generation_id,
                        "trigger_event_id": trigger_event_id,
                        "trigger_time": trigger_time,
                        "reason": reason,
                    }
                )
        return inserted

    def _emit_frame(
        self,
        generation: Generation | None,
        logical_time: Number,
        event_index: int | None,
        event_id: str | None,
        event_type: str | None,
        decision: str,
        detail: str,
        membership_before: Iterable[str] | None = None,
        membership_after: Iterable[str] | None = None,
        ignored_ack_event_ids: Iterable[str] | None = None,
        dispatch_tasks: list[dict[str, Any]] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.frame_no += 1
        if generation is None:
            participants: list[str] = []
            arrived: list[str] = []
            laggards: list[str] = []
            exited: list[str] = []
            state = "idle"
            all_members: list[str] = []
        else:
            participants = generation.participants
            arrived = generation.arrived
            exited = generation.exited
            all_members = sorted(generation.members)
            if generation.release_snapshot is not None:
                laggards = list(generation.release_snapshot.get("laggards", []))
                state = _barrier_state(generation.status)
            else:
                laggards = generation.laggards
                state = _barrier_state(generation.status)

        before = (
            sorted(set(membership_before))
            if membership_before is not None
            else list(participants)
        )
        after = (
            sorted(set(membership_after))
            if membership_after is not None
            else list(participants)
        )
        snapshot: dict[str, Any] = {
            "frame_no": self.frame_no,
            "logical_time": logical_time,
            "event_index": event_index,
            "event_id": event_id,
            "event_type": event_type,
            "generation_id": generation.generation_id if generation else None,
            "stage_no": generation.stage_no if generation else None,
            "stage_name": generation.stage_name if generation else None,
            "gen_seq": generation.gen_seq if generation else None,
            "state": state,
            "decision": decision,
            "detail": detail,
            "participants": participants,
            "all_members": all_members,
            "arrived": arrived,
            "laggards": laggards,
            "exited": exited,
            "membership": {
                "before": before,
                "after": after,
                "added": sorted(set(after) - set(before)),
                "removed": sorted(set(before) - set(after)),
                "basis": detail,
            },
            "ignored_ack_event_ids": sorted(set(ignored_ack_event_ids or [])),
            "dispatch_plan": list(dispatch_tasks or []),
        }
        if generation is not None:
            snapshot["duplicate_ack_event_ids"] = [
                item["event_id"] for item in generation.duplicate_acks
            ]
        else:
            snapshot["duplicate_ack_event_ids"] = []
        if extra:
            snapshot.update(extra)
        self.db.insert_frame(snapshot)
        return snapshot

    def _maybe_timeout(
        self, logical_time: Number, inclusive: bool = False
    ) -> None:
        while True:
            generation = self.current
            if (
                generation is None
                or generation.status != "open"
                or generation.deadline_at is None
            ):
                return
            if generation.deadline_at > logical_time:
                return
            if generation.deadline_at == logical_time and not inclusive:
                return
            release_at = generation.deadline_at
            result = self._release(
                trigger="timeout_degraded",
                at=release_at,
                event_id="__timeout__",
                basis=(
                    f"等待超过 {self.config.timeout_ticks} 个逻辑时间单位，"
                    "按降级规则放行"
                ),
            )
            if result is None:
                return
            self._emit_frame(
                generation=result["generation"],
                logical_time=release_at,
                event_index=None,
                event_id="__timeout__",
                event_type="timeout",
                decision="timeout_degraded",
                detail=(
                    f"代次 {result['generation'].generation_id} 超时降级；"
                    f"落后终端={','.join(result['generation'].release_snapshot['laggards']) or '无'}"
                ),
                dispatch_tasks=result["tasks"],
                extra={
                    "timeout_deadline": release_at,
                    "next_generation_id": (
                        result["next_generation"].generation_id
                        if result["next_generation"]
                        else None
                    ),
                },
            )

    def _maybe_timeout_after_group(self, group_time: Number) -> None:
        self._maybe_timeout(group_time, inclusive=True)

    def _join_target(self, event: Event) -> tuple[str, int | None]:
        current = self.current
        position = event.payload.get("stage_position")
        raw_stage = event.payload.get(
            "stage_no", event.payload.get("join_stage_no", event.payload.get("stage"))
        )
        explicit_stage: int | None = None
        if raw_stage is not None:
            try:
                explicit_stage = int(raw_stage)
            except (TypeError, ValueError) as exc:
                raise StateError(
                    f"加入事件 {event.event_id} 的 stage_no 必须是整数"
                ) from exc

        if position == "current":
            if current is None:
                return "ignored", None
            if explicit_stage is not None and explicit_stage != current.stage_no:
                return "ignored", explicit_stage
            return "current", current.stage_no
        if position == "next":
            if current is None:
                return "ignored", explicit_stage
            target = explicit_stage or current.stage_no + 1
            if target <= current.stage_no:
                return "ignored", target
            return "current" if target == current.stage_no else "queue", target

        if current is None:
            return "queue", explicit_stage
        if explicit_stage is None:
            return "current", current.stage_no
        if explicit_stage == current.stage_no:
            return "current", explicit_stage
        if explicit_stage > current.stage_no:
            return "queue", explicit_stage
        return "ignored", explicit_stage

    def _remove_from_queue(self, terminal_id: str) -> list[dict[str, Any]]:
        removed = [
            item for item in self.next_queue if item["terminal_id"] == terminal_id
        ]
        self.next_queue = [
            item for item in self.next_queue if item["terminal_id"] != terminal_id
        ]
        return removed

    def _handle_join(self, event: Event) -> None:
        generation = self.current
        before = generation.participants if generation else []
        target_kind, target_stage = self._join_target(event)
        terminal_id = event.terminal_id
        active = self.active[terminal_id]

        if target_kind == "ignored":
            self._emit_frame(
                generation=generation,
                logical_time=event.logical_time,
                event_index=event.index,
                event_id=event.event_id,
                event_type=event.type,
                decision="join_ignored",
                detail="加入事件声明的阶段已关闭或不适用，未改变当前代次",
                membership_before=before,
                membership_after=generation.participants if generation else before,
                extra={"join_target_stage": target_stage},
            )
            return

        active["online"] = True
        active["joined_at"] = event.logical_time
        active["left_at"] = None
        active["last_event_id"] = event.event_id

        if target_kind == "queue":
            already = bool(
                self.next_queue
                and any(
                    item["terminal_id"] == terminal_id
                    and int(item["target_stage_no"]) == target_stage
                    for item in self.next_queue
                )
            )
            removed: list[dict[str, Any]] = []
            if target_stage is None:
                decision = "join_ignored"
                detail = "当前没有可排队的目标阶段"
            elif already:
                decision = "join_next_duplicate"
                detail = (
                    f"终端 {terminal_id} 已在阶段 {target_stage} 的下一待建代次队列中"
                )
            else:
                removed = self._remove_from_queue(terminal_id)
                self.next_queue.append(
                    {
                        "terminal_id": terminal_id,
                        "target_stage_no": target_stage,
                        "join_event_id": event.event_id,
                        "joined_at": event.logical_time,
                    }
                )
                decision = "join_queued_next"
                detail = (
                    f"终端 {terminal_id} 声明加入阶段 {target_stage}；"
                    "仅登记到下一待建代次队列，不影响当前屏障到达记录"
                )
            self._emit_frame(
                generation=generation,
                logical_time=event.logical_time,
                event_index=event.index,
                event_id=event.event_id,
                event_type=event.type,
                decision=decision,
                detail=detail,
                membership_before=before,
                membership_after=generation.participants if generation else before,
                extra={
                    "join_target_stage": target_stage,
                    "queue_removed_before_add": [item["join_event_id"] for item in removed],
                },
            )
            return

        if generation is None:
            self._emit_frame(
                generation=None,
                logical_time=event.logical_time,
                event_index=event.index,
                event_id=event.event_id,
                event_type=event.type,
                decision="join_ignored",
                detail="屏障流程已结束，无法加入当前代次",
                membership_before=[],
                membership_after=[],
            )
            return

        self._remove_from_queue(terminal_id)
        existing = generation.members.get(terminal_id)
        if existing is not None and existing.status in {"pending", "arrived"}:
            self._persist_generation(generation)
            self._emit_frame(
                generation=generation,
                logical_time=event.logical_time,
                event_index=event.index,
                event_id=event.event_id,
                event_type=event.type,
                decision="join_duplicate",
                detail=f"终端 {terminal_id} 已在当前参与集合中，加入事件未改变集合",
                membership_before=before,
                membership_after=generation.participants,
            )
            return

        previous_status = existing.status if existing is not None else None
        history = list(existing.join_history) if existing is not None else []
        history.append(
            {
                "at": event.logical_time,
                "event_id": event.event_id,
                "previous_status": previous_status,
                "basis": "rejoin_current" if existing else "join_current",
            }
        )
        generation.members[terminal_id] = GenerationMember(
            terminal_id=terminal_id,
            status="pending",
            joined_at=event.logical_time,
            join_event_id=event.event_id,
            last_seen_at=event.logical_time,
            join_history=history,
        )
        self._persist_generation(generation)
        self._emit_frame(
            generation=generation,
            logical_time=event.logical_time,
            event_index=event.index,
            event_id=event.event_id,
            event_type=event.type,
            decision="join_current",
            detail=(
                f"终端 {terminal_id} 加入当前代次 {generation.generation_id}，"
                "补录为待确认状态"
                + ("；重连后需重新确认当前阶段" if previous_status == "exited" else "")
            ),
            membership_before=before,
            membership_after=generation.participants,
            extra={"previous_member_status": previous_status},
        )

    def _mark_exit(
        self,
        generation: Generation,
        terminal_id: str,
        at: Number,
        event_id: str,
        reason: str,
    ) -> None:
        member = generation.members[terminal_id]
        member.status = "exited"
        member.exited_at = at
        member.exit_event_id = event_id
        member.exit_reason = reason

    def _handle_leave(self, event: Event, reason: str = "leave") -> None:
        generation = self.current
        before = generation.participants if generation else []
        terminal_id = event.terminal_id
        active = self.active[terminal_id]
        active["online"] = False
        active["left_at"] = event.logical_time
        active["last_event_id"] = event.event_id
        removed_queue = self._remove_from_queue(terminal_id)

        if generation is None or terminal_id not in generation.members:
            if generation is not None:
                self._persist_generation(generation)
            self._emit_frame(
                generation=generation,
                logical_time=event.logical_time,
                event_index=event.index,
                event_id=event.event_id,
                event_type=event.type,
                decision="leave_queued" if removed_queue else "leave_ignored",
                detail=(
                    f"终端 {terminal_id} 退出；已移出下一待建代次队列"
                    if removed_queue
                    else f"终端 {terminal_id} 不在当前参与集合中，仅更新在线状态"
                ),
                membership_before=before,
                membership_after=generation.participants if generation else before,
                extra={
                    "removed_queued_join_events": [
                        item["join_event_id"] for item in removed_queue
                    ]
                },
            )
            return

        member = generation.members[terminal_id]
        if member.status == "exited":
            self._persist_generation(generation)
            self._emit_frame(
                generation=generation,
                logical_time=event.logical_time,
                event_index=event.index,
                event_id=event.event_id,
                event_type=event.type,
                decision="leave_duplicate",
                detail=f"终端 {terminal_id} 已是退出状态，集合未变化",
                membership_before=before,
                membership_after=generation.participants,
            )
            return

        self._mark_exit(
            generation,
            terminal_id=terminal_id,
            at=event.logical_time,
            event_id=event.event_id,
            reason=reason,
        )
        if not generation.laggards:
            result = self._release(
                trigger="member_exit",
                at=event.logical_time,
                event_id=event.event_id,
                basis=(
                    f"成员退出后未到达成员数归零；退出终端={terminal_id}；"
                    f"退出原因={reason}"
                ),
            )
            assert result is not None
            self._emit_frame(
                generation=result["generation"],
                logical_time=event.logical_time,
                event_index=event.index,
                event_id=event.event_id,
                event_type=event.type,
                decision="member_exit_release",
                detail=(
                    f"终端 {terminal_id} 退出后无待确认成员，"
                    f"代次 {result['generation'].generation_id} 立即放行"
                ),
                membership_before=before,
                membership_after=result["generation"].participants,
                dispatch_tasks=result["tasks"],
                extra={
                    "exit_reason": reason,
                    "next_generation_id": (
                        result["next_generation"].generation_id
                        if result["next_generation"]
                        else None
                    ),
                },
            )
            return

        self._persist_generation(generation)
        self._emit_frame(
            generation=generation,
            logical_time=event.logical_time,
            event_index=event.index,
            event_id=event.event_id,
            event_type=event.type,
            decision="member_exit_waiting",
            detail=(
                f"终端 {terminal_id} 退出并移出参与集合；"
                f"仍有落后终端={','.join(generation.laggards)}"
            ),
            membership_before=before,
            membership_after=generation.participants,
            extra={"exit_reason": reason},
        )

    def _handle_heartbeat(self, event: Event) -> None:
        terminal_id = event.terminal_id
        active = self.active[terminal_id]
        raw_status = str(
            event.payload.get("status", event.payload.get("state", "online"))
        ).lower()
        lost = raw_status in {"lost", "offline", "timeout", "timed_out", "missing"}
        if event.payload.get("online") is False:
            lost = True
        if lost:
            self._handle_leave(event, reason="heartbeat_lost")
            return

        active["online"] = True
        active["last_heartbeat_at"] = event.logical_time
        active["last_event_id"] = event.event_id
        generation = self.current
        if generation is not None and terminal_id in generation.members:
            generation.members[terminal_id].last_seen_at = event.logical_time
            self._persist_generation(generation)
        self._emit_frame(
            generation=generation,
            logical_time=event.logical_time,
            event_index=event.index,
            event_id=event.event_id,
            event_type=event.type,
            decision="heartbeat",
            detail=f"终端 {terminal_id} 心跳正常；不改变参与集合与到达记录",
            membership_before=generation.participants if generation else [],
            membership_after=generation.participants if generation else [],
        )

    def _find_late_generation(
        self, terminal_id: str, stage_no: int | None
    ) -> Generation | None:
        candidates = [
            generation
            for generation in self.generations.values()
            if generation.status in {"released", "degraded"}
            and generation.members.get(terminal_id) is not None
            and generation.members[terminal_id].status == "pending"
        ]
        if stage_no is not None:
            candidates = [
                generation
                for generation in candidates
                if generation.stage_no == stage_no
            ]
        if not candidates:
            return None
        return max(candidates, key=lambda generation: generation.gen_seq)

    def _handle_late_ack(
        self,
        event: Event,
        generation: Generation,
    ) -> None:
        member = generation.members[event.terminal_id]
        pending = self.db.queued_for_terminal(event.terminal_id)
        has_pending = any(
            row["barrier_generation_id"] == generation.generation_id
            and row["resolved_at"] is None
            for row in pending
        )
        if member.status == "pending" and has_pending:
            member.status = "arrived"
            member.arrived_at = event.logical_time
            member.ack_event_id = event.event_id
            generation.ack_history.append(
                {
                    "terminal_id": event.terminal_id,
                    "event_id": event.event_id,
                    "at": event.logical_time,
                    "decision": "late_ack_resolved",
                }
            )
            self.db.resolve_pending_confirmation(
                barrier_generation_id=generation.generation_id,
                terminal_id=event.terminal_id,
                resolved_at=event.logical_time,
                late_ack_event_id=event.event_id,
            )
            self._persist_generation(generation)
            self._emit_frame(
                generation=generation,
                logical_time=event.logical_time,
                event_index=event.index,
                event_id=event.event_id,
                event_type=event.type,
                decision="late_ack_resolved",
                detail=(
                    f"终端 {event.terminal_id} 补确认阶段 {generation.stage_no}；"
                    "仅销账待补确认记录，不重复下发已完成阶段任务"
                ),
                extra={"late_generation_id": generation.generation_id},
            )
            return

        if member.status == "arrived":
            duplicate = {
                "terminal_id": event.terminal_id,
                "event_id": event.event_id,
                "at": event.logical_time,
            }
            generation.duplicate_acks.append(duplicate)
            self._persist_generation(generation)
            self._emit_frame(
                generation=generation,
                logical_time=event.logical_time,
                event_index=event.index,
                event_id=event.event_id,
                event_type=event.type,
                decision="late_ack_duplicate",
                detail=f"终端 {event.terminal_id} 已确认该阶段，迟到回执被忽略",
                ignored_ack_event_ids=[event.event_id],
                extra={"late_generation_id": generation.generation_id},
            )
            return

        self._emit_frame(
            generation=generation,
            logical_time=event.logical_time,
            event_index=event.index,
            event_id=event.event_id,
            event_type=event.type,
            decision="late_ack_ignored",
            detail=f"终端 {event.terminal_id} 无可销账的待补确认记录",
            ignored_ack_event_ids=[event.event_id],
            extra={"late_generation_id": generation.generation_id},
        )

    def _handle_ack(self, event: Event) -> None:
        current = self.current
        raw_stage = event.payload.get(
            "stage_no", event.payload.get("ack_stage_no", event.payload.get("stage"))
        )
        stage_no: int | None = None
        if raw_stage is not None:
            try:
                stage_no = int(raw_stage)
            except (TypeError, ValueError) as exc:
                raise StateError(
                    f"回执事件 {event.event_id} 的 stage_no 必须是整数"
                ) from exc

        generation: Generation | None = None
        if current is not None and (
            stage_no is None or stage_no == current.stage_no
        ):
            generation = current
        elif stage_no is not None:
            generation = max(
                (
                    item
                    for item in self.generations.values()
                    if item.stage_no == stage_no
                ),
                key=lambda item: item.gen_seq,
                default=None,
            )
        if generation is None and current is None:
            generation = self._find_late_generation(event.terminal_id, stage_no)

        if generation is None:
            self._emit_frame(
                generation=None,
                logical_time=event.logical_time,
                event_index=event.index,
                event_id=event.event_id,
                event_type=event.type,
                decision="ack_ignored",
                detail="回执没有对应的屏障代次",
                ignored_ack_event_ids=[event.event_id],
            )
            return

        if generation.status != "open":
            self._handle_late_ack(event, generation)
            return

        member = generation.members.get(event.terminal_id)
        if member is None:
            fallback = self._find_late_generation(event.terminal_id, stage_no)
            if fallback is not None:
                self._handle_late_ack(event, fallback)
                return
            self._emit_frame(
                generation=generation,
                logical_time=event.logical_time,
                event_index=event.index,
                event_id=event.event_id,
                event_type=event.type,
                decision="ack_ignored",
                detail=f"终端 {event.terminal_id} 不在当前参与集合中，回执忽略",
                ignored_ack_event_ids=[event.event_id],
            )
            return

        if member.status == "arrived":
            duplicate = {
                "terminal_id": event.terminal_id,
                "event_id": event.event_id,
                "at": event.logical_time,
            }
            generation.duplicate_acks.append(duplicate)
            self._persist_generation(generation)
            self._emit_frame(
                generation=generation,
                logical_time=event.logical_time,
                event_index=event.index,
                event_id=event.event_id,
                event_type=event.type,
                decision="ack_duplicate",
                detail=(
                    f"终端 {event.terminal_id} 针对阶段 {generation.stage_no} "
                    "的第一份回执已到达，本回执被忽略"
                ),
                ignored_ack_event_ids=[event.event_id],
            )
            return

        if member.status == "exited":
            self._emit_frame(
                generation=generation,
                logical_time=event.logical_time,
                event_index=event.index,
                event_id=event.event_id,
                event_type=event.type,
                decision="ack_ignored",
                detail=f"终端 {event.terminal_id} 已退出当前参与集合，回执忽略",
                ignored_ack_event_ids=[event.event_id],
            )
            return

        member.status = "arrived"
        member.arrived_at = event.logical_time
        member.ack_event_id = event.event_id
        generation.ack_history.append(
            {
                "terminal_id": event.terminal_id,
                "event_id": event.event_id,
                "at": event.logical_time,
                "decision": "accepted",
            }
        )
        before = generation.participants
        if not generation.laggards:
            confirmed_count = len(generation.arrived)
            result = self._release(
                trigger="all_confirmed",
                at=event.logical_time,
                event_id=event.event_id,
                basis=(
                    f"参与集合内全部 {confirmed_count} "
                    "台终端均已收到当前阶段首份回执"
                ),
            )
            assert result is not None
            self._emit_frame(
                generation=result["generation"],
                logical_time=event.logical_time,
                event_index=event.index,
                event_id=event.event_id,
                event_type=event.type,
                decision="all_confirmed_release",
                detail=(
                    f"最后一份回执来自终端 {event.terminal_id}；"
                    f"代次 {result['generation'].generation_id} 放行"
                ),
                membership_before=before,
                membership_after=result["generation"].participants,
                dispatch_tasks=result["tasks"],
                extra={
                    "arrived_terminal": event.terminal_id,
                    "next_generation_id": (
                        result["next_generation"].generation_id
                        if result["next_generation"]
                        else None
                    ),
                },
            )
            return

        self._persist_generation(generation)
        self._emit_frame(
            generation=generation,
            logical_time=event.logical_time,
            event_index=event.index,
            event_id=event.event_id,
            event_type=event.type,
            decision="ack_waiting",
            detail=(
                f"终端 {event.terminal_id} 首份回执到达；"
                f"已到达={','.join(generation.arrived)}；"
                f"落后终端={','.join(generation.laggards)}"
            ),
            membership_before=before,
            membership_after=generation.participants,
            extra={"arrived_terminal": event.terminal_id},
        )

    def _handle_event(self, event: Event) -> None:
        self._maybe_timeout(event.logical_time, inclusive=False)
        if event.type == "join":
            self._handle_join(event)
        elif event.type == "leave":
            self._handle_leave(event)
        elif event.type == "heartbeat":
            self._handle_heartbeat(event)
        elif event.type == "ack":
            self._handle_ack(event)
        else:
            raise StateError(f"未知事件类型: {event.type}")

        is_last_in_group = (
            event.index >= len(self.events)
            or self.events[event.index].logical_time != event.logical_time
        )
        if is_last_in_group:
            self._maybe_timeout_after_group(event.logical_time)

    def run(self, max_events: int | None = None) -> int:
        processed = 0
        start = self.last_event_index
        for event in self.events[start:]:
            if max_events is not None and processed >= max_events:
                break
            with self.db.conn:
                self._handle_event(event)
                self.last_event_index = event.index
                self.db.record_event(event)
                self._save_runtime()
            processed += 1
        return processed

    def build_report(self) -> dict[str, Any]:
        report = self.db.build_report()
        current = self.current
        unresolved = [
            item
            for item in report["pending_confirmations"]
            if item["resolved_at"] is None
        ]
        report["summary"] = {
            "complete": self.last_event_index == len(self.events) and current is None,
            "processed_event_count": self.last_event_index,
            "total_event_count": len(self.events),
            "remaining_event_count": len(self.events) - self.last_event_index,
            "generation_count": len(report["generations"]),
            "dispatch_task_count": len(report["dispatch_plan"]),
            "unresolved_late_confirmation_count": len(unresolved),
            "current_generation_id": (
                current.generation_id if current is not None else None
            ),
            "current_generation_state": (
                _barrier_state(current.status) if current is not None else None
            ),
            "active_terminals": sorted(
                terminal_id
                for terminal_id, state in self.active.items()
                if state.get("online")
            ),
            "queued_joins": list(self.next_queue),
        }
        report["config"] = _config_fingerprint(self.config)
        report["runtime"] = {
            "active": self.active,
            "gen_seq": self.gen_seq,
            "last_event_index": self.last_event_index,
            "frame_no": self.frame_no,
        }
        return report
