from __future__ import annotations

from typing import Any

from .errors import event_error
from .generator import canonical_json_bytes
from .models import EngineState, PreparedEvent, WheelConfig, WheelMessage
from .storage import StateStore


class TimeWheelEngine:
    def __init__(
        self,
        store: StateStore,
        config: WheelConfig,
        events: list[PreparedEvent],
    ) -> None:
        self.store = store
        self.config = config
        self.events = events
        self.state = store.load_state(config)
        self.processed = store.processed_events()
        self._validate_processed_events()

        self._new_insertions: list[dict[str, Any]] = []
        self._new_steps: list[dict[str, Any]] = []
        self._new_judgments: list[dict[str, Any]] = []
        self._new_deliveries: list[dict[str, Any]] = []
        self._new_cancellations: list[dict[str, Any]] = []
        self._new_processed_events: list[dict[str, Any]] = []

        self._first_step: dict[str, Any] | None = None
        self._first_event_application: dict[str, Any] | None = None
        self._did_work = False
        self._resumed = bool(self.processed) or (
            self.state.current_minute != config.start_minute
        )
        unprocessed = self._unprocessed_events()
        self.resume = {
            "resumed": self._resumed,
            "from_logical_minute": self.state.current_minute,
            "from_pointer": self.state.pointer,
            "processed_event_count": len(self.processed),
            "unprocessed_event_count": len(unprocessed),
            "unprocessed_event_ids": [event.event_id for event in unprocessed],
            "first_step": None,
            "first_event_application": None,
            "slot_basis": self._slot_basis_at(self.state.current_minute, self.state.pointer),
        }

    def _slot_basis_at(self, minute: int, pointer: int) -> str:
        step = (minute - self.config.start_minute) // self.config.tick_minutes
        next_minute = minute + self.config.tick_minutes
        next_step = step + 1
        next_slot = next_step % self.config.slots
        return (
            f"logical_minute={minute} -> step={step}, "
            f"pointer={step}%{self.config.slots}={pointer}; "
            f"next scan time={next_minute} -> step={next_step}, "
            f"slot={next_step}%{self.config.slots}={next_slot}"
        )

    def _fingerprint(self, event: PreparedEvent) -> str:
        return canonical_json_bytes(event.raw).decode("utf-8")

    def _validate_processed_events(self) -> None:
        by_id = {event.event_id: event for event in self.events}
        for event_id, stored in self.processed.items():
            event = by_id.get(event_id)
            if event is None:
                raise event_error(
                    "状态库中已处理的事件不在当前事件流中",
                    event_id=event_id,
                    field="event_id",
                )
            if self._fingerprint(event) != stored["fingerprint"]:
                raise event_error(
                    "当前事件内容与状态库中的处理指纹不一致",
                    event_id=event_id,
                    field="fingerprint",
                )
            if (
                event.logical_minute != stored["logical_minute"]
                or event.event_type != stored["event_type"]
            ):
                raise event_error(
                    "当前事件时刻或类型与状态库记录不一致",
                    event_id=event_id,
                    field="logical_minute/event_type",
                )

    def _unprocessed_events(self) -> list[PreparedEvent]:
        return [
            event for event in self.events if event.event_id not in self.processed
        ]

    def _checkpoint(self) -> None:
        self.store.checkpoint(
            self.state,
            self._new_insertions,
            self._new_steps,
            self._new_judgments,
            self._new_deliveries,
            self._new_cancellations,
            self._new_processed_events,
        )
        self._new_insertions.clear()
        self._new_steps.clear()
        self._new_judgments.clear()
        self._new_deliveries.clear()
        self._new_cancellations.clear()
        self._new_processed_events.clear()

    def _append_judgment(
        self,
        *,
        step_seq: int,
        message: WheelMessage,
        scan_minute: int,
        rounds_before: int,
        rounds_after: int,
        outcome: str,
        basis: str,
    ) -> dict[str, Any]:
        judgment = {
            "seq": self.state.next_judgment_seq,
            "step_seq": step_seq,
            "alarm_id": message.alarm_id,
            "station_id": message.station_id,
            "sensor_id": message.sensor_id,
            "scan_minute": scan_minute,
            "slot": message.slot,
            "due_minute": message.due_minute,
            "rounds_before": rounds_before,
            "rounds_after": rounds_after,
            "outcome": outcome,
            "basis": basis,
        }
        self.state.next_judgment_seq += 1
        self._new_judgments.append(judgment)
        return judgment

    def _process_slot(
        self,
        *,
        step_seq: int,
        scan_minute: int,
        slot: int,
    ) -> dict[str, Any]:
        candidates = sorted(
            (
                message
                for message in self.state.messages.values()
                if message.wheel_active and message.slot == slot
            ),
            key=lambda message: (message.due_minute, message.insert_seq),
        )
        tick_trace: dict[str, Any] = {
            "scan_minute": scan_minute,
            "slot": slot,
            "candidates": [
                {
                    "alarm_id": message.alarm_id,
                    "due_minute": message.due_minute,
                    "rounds": message.rounds,
                    "status": message.status,
                    "insert_seq": message.insert_seq,
                }
                for message in candidates
            ],
            "judgments": [],
        }

        for message in candidates:
            rounds_before = message.rounds
            if message.status == "CANCELED":
                message.wheel_active = False
                judgment = self._append_judgment(
                    step_seq=step_seq,
                    message=message,
                    scan_minute=scan_minute,
                    rounds_before=rounds_before,
                    rounds_after=rounds_before,
                    outcome="CANCELED_FILTERED",
                    basis=(
                        f"恢复事件 {message.cancel_event_id} 已于 "
                        f"{message.canceled_minute} 取消，不投递"
                    ),
                )
                tick_trace["judgments"].append(judgment)
                continue

            if message.status != "PENDING":
                message.wheel_active = False
                judgment = self._append_judgment(
                    step_seq=step_seq,
                    message=message,
                    scan_minute=scan_minute,
                    rounds_before=rounds_before,
                    rounds_after=rounds_before,
                    outcome="ALREADY_RESOLVED",
                    basis=f"状态为 {message.status}，从活动槽位移除",
                )
                tick_trace["judgments"].append(judgment)
                continue

            if rounds_before > 0:
                message.rounds -= 1
                judgment = self._append_judgment(
                    step_seq=step_seq,
                    message=message,
                    scan_minute=scan_minute,
                    rounds_before=rounds_before,
                    rounds_after=message.rounds,
                    outcome="ROUNDS_REMAIN",
                    basis=(
                        f"首次/再次经过槽位，圈数 {rounds_before} -> "
                        f"{message.rounds}，重新挂回槽位 {slot} 等待"
                    ),
                )
                tick_trace["judgments"].append(judgment)
                continue

            if message.due_minute != scan_minute:
                raise event_error(
                    "时间轮不变量被破坏：圈数归零但扫描时刻不等于固定到期时刻",
                    event_id=message.source_event_id,
                    field="due_minute",
                    value={
                        "alarm_id": message.alarm_id,
                        "due_minute": message.due_minute,
                        "scan_minute": scan_minute,
                    },
                )
            message.status = "DELIVERED"
            message.delivered_minute = scan_minute
            message.wheel_active = False
            delivery = {
                "seq": self.state.next_delivery_seq,
                "alarm_id": message.alarm_id,
                "delivery_minute": scan_minute,
                "due_minute": message.due_minute,
                "slot": message.slot,
                "insert_seq": message.insert_seq,
                "basis": (
                    f"扫描槽位 {slot} 时圈数已归零，且 "
                    f"scan_minute={scan_minute}=due_minute；按到期时刻升序、"
                    f"挂入序号 {message.insert_seq} 稳定排序后投递"
                ),
            }
            self.state.next_delivery_seq += 1
            self._new_deliveries.append(delivery)
            judgment = self._append_judgment(
                step_seq=step_seq,
                message=message,
                scan_minute=scan_minute,
                rounds_before=rounds_before,
                rounds_after=0,
                outcome="DELIVERED",
                basis=delivery["basis"],
            )
            tick_trace["judgments"].append(judgment)

        return tick_trace

    def advance_to(self, target_minute: int) -> dict[str, Any] | None:
        if target_minute < self.state.current_minute:
            raise event_error(
                "推进目标不得早于当前逻辑时刻",
                event_id=None,
                field="until",
                value=target_minute,
            )
        if target_minute % self.config.tick_minutes != 0:
            raise event_error(
                "推进目标必须是 tick_minutes 的整数倍",
                event_id=None,
                field="until",
                value=target_minute,
            )
        if target_minute == self.state.current_minute:
            return None

        from_minute = self.state.current_minute
        pointer_before = self.state.pointer
        expected_pointer = (
            (from_minute - self.config.start_minute) // self.config.tick_minutes
        ) % self.config.slots
        if pointer_before != expected_pointer:
            raise event_error(
                "持久化指针与当前逻辑时刻不一致",
                field="pointer",
                value={"pointer": pointer_before, "expected": expected_pointer},
            )

        step_seq = self.state.next_step_seq
        self.state.next_step_seq += 1
        traversed_slots: list[int] = []
        ticks: list[dict[str, Any]] = []

        while self.state.current_minute < target_minute:
            next_minute = self.state.current_minute + self.config.tick_minutes
            next_step = (next_minute - self.config.start_minute) // self.config.tick_minutes
            slot = next_step % self.config.slots
            self.state.current_minute = next_minute
            self.state.pointer = slot
            traversed_slots.append(slot)
            ticks.append(
                self._process_slot(
                    step_seq=step_seq,
                    scan_minute=next_minute,
                    slot=slot,
                )
            )

        step = {
            "seq": step_seq,
            "from_minute": from_minute,
            "to_minute": target_minute,
            "pointer_before": pointer_before,
            "pointer_after": self.state.pointer,
            "traversed_slots_json": canonical_json_bytes(traversed_slots).decode(
                "utf-8"
            ),
            "ticks_json": canonical_json_bytes(ticks).decode("utf-8"),
        }
        self._new_steps.append(step)
        self._did_work = True
        if self._first_step is None:
            self._first_step = {
                "seq": step_seq,
                "from_minute": from_minute,
                "to_minute": target_minute,
                "pointer_before": pointer_before,
                "pointer_after": self.state.pointer,
                "traversed_slots": traversed_slots,
                "ticks": ticks,
            }
        return step

    def _apply_events_at(self, logical_minute: int) -> int:
        events = [
            event
            for event in self._unprocessed_events()
            if event.logical_minute == logical_minute
        ]
        events.sort(key=lambda event: event.event_order)
        if not events:
            return 0

        if logical_minute != self.state.current_minute:
            raise event_error(
                "只能应用当前逻辑时刻的事件",
                field="logical_minute",
                value={
                    "event_time": logical_minute,
                    "current_time": self.state.current_minute,
                },
            )

        for event in events:
            if event.event_type == "OVERLIMIT":
                self._insert_alarm(event)
            elif event.event_type == "CANCEL":
                self._cancel_alarm(event)
            else:
                raise event_error(
                    "不支持的事件类型",
                    event_id=event.event_id,
                    field="event_type",
                    value=event.event_type,
                )

            processing = {
                "event_id": event.event_id,
                "event_order": event.event_order,
                "logical_minute": event.logical_minute,
                "event_type": event.event_type,
                "fingerprint": self._fingerprint(event),
                "processing_seq": self.state.next_processing_seq,
            }
            self.state.next_processing_seq += 1
            self._new_processed_events.append(processing)
            self.processed[event.event_id] = processing
            self._did_work = True

        if self._first_event_application is None and self.resume["resumed"]:
            self._first_event_application = {
                "logical_minute": logical_minute,
                "event_ids": [event.event_id for event in events],
                "basis": (
                    f"从持久化时刻 {logical_minute} 接续；该时刻小于下一刻度，"
                    "先应用当前时刻事件，再从下一 tick 开始扫描槽位"
                ),
            }
        return len(events)

    def _insert_alarm(self, event: PreparedEvent) -> None:
        if event.alarm_id is None or event.delay_minutes is None:
            raise event_error(
                "告警事件缺少 alarm_id 或 delay_minutes",
                event_id=event.event_id,
                field="alarm_id/delay_minutes",
            )
        if event.alarm_id in self.state.messages:
            raise event_error(
                "告警重复挂入",
                event_id=event.event_id,
                field="alarm_id",
                value=event.alarm_id,
            )
        current_step = (
            event.logical_minute - self.config.start_minute
        ) // self.config.tick_minutes
        offset_ticks = event.delay_minutes // self.config.tick_minutes
        target_step = current_step + offset_ticks
        slot = target_step % self.config.slots
        rounds = (offset_ticks - 1) // self.config.slots
        due_minute = event.logical_minute + event.delay_minutes
        if due_minute != self.config.start_minute + target_step * self.config.tick_minutes:
            raise event_error(
                "到期时刻与目标步不一致",
                event_id=event.event_id,
                field="delay_minutes",
            )
        formula = (
            f"target_step=({event.logical_minute}-{self.config.start_minute})"
            f"/{self.config.tick_minutes}+{event.delay_minutes}"
            f"/{self.config.tick_minutes}={target_step}; "
            f"slot={target_step}%{self.config.slots}={slot}; "
            f"rounds=floor(({offset_ticks}-1)/{self.config.slots})={rounds}; "
            f"due={event.logical_minute}+{event.delay_minutes}={due_minute}"
        )
        insert_seq = self.state.next_insert_seq
        self.state.next_insert_seq += 1
        message = WheelMessage(
            alarm_id=event.alarm_id,
            source_event_id=event.event_id,
            station_id=event.station_id,
            sensor_id=event.sensor_id,
            created_minute=event.logical_minute,
            due_minute=due_minute,
            delay_minutes=event.delay_minutes,
            slot=slot,
            rounds=rounds,
            insert_seq=insert_seq,
            formula=formula,
        )
        self.state.messages[message.alarm_id] = message
        self._new_insertions.append(
            {
                "seq": insert_seq,
                "event_id": event.event_id,
                "alarm_id": message.alarm_id,
                "station_id": message.station_id,
                "sensor_id": message.sensor_id,
                "created_minute": message.created_minute,
                "due_minute": message.due_minute,
                "delay_minutes": message.delay_minutes,
                "offset_ticks": offset_ticks,
                "target_step": target_step,
                "slot": slot,
                "rounds": rounds,
                "insert_seq": insert_seq,
                "formula": formula,
            }
        )

    def _cancel_alarm(self, event: PreparedEvent) -> None:
        if not event.target_alarm_id:
            raise event_error(
                "取消事件缺少 target_alarm_id",
                event_id=event.event_id,
                field="target_alarm_id",
            )
        message = self.state.messages.get(event.target_alarm_id)
        if message is None:
            raise event_error(
                "取消事件引用的告警不存在",
                event_id=event.event_id,
                field="target_alarm_id",
                value=event.target_alarm_id,
            )
        if (
            message.station_id != event.station_id
            or message.sensor_id != event.sensor_id
        ):
            raise event_error(
                "取消事件与目标告警不是同闸站同测点",
                event_id=event.event_id,
                field="station_id/sensor_id",
            )
        if message.status != "PENDING":
            raise event_error(
                "只能取消未投递、未取消的告警",
                event_id=event.event_id,
                field="target_alarm_id",
                value={"alarm_id": message.alarm_id, "status": message.status},
            )
        if event.logical_minute >= message.due_minute:
            raise event_error(
                "取消事件必须严格早于目标告警到期时刻",
                event_id=event.event_id,
                field="logical_minute",
                value={
                    "cancel_at": event.logical_minute,
                    "due_minute": message.due_minute,
                },
            )
        message.status = "CANCELED"
        message.cancel_event_id = event.event_id
        message.canceled_minute = event.logical_minute
        self._new_cancellations.append(
            {
                "seq": self.state.next_cancel_seq,
                "event_id": event.event_id,
                "alarm_id": message.alarm_id,
                "station_id": message.station_id,
                "sensor_id": message.sensor_id,
                "canceled_minute": event.logical_minute,
                "due_minute": message.due_minute,
                "slot": message.slot,
                "rounds": message.rounds,
                "basis": (
                    f"同闸站 {message.station_id} 同测点 {message.sensor_id} "
                    f"在到期前收到恢复事件，标记 {message.alarm_id} 作废；"
                    "该操作不修改其他消息的槽位、圈数或到期时刻"
                ),
            }
        )
        self.state.next_cancel_seq += 1

    def _next_active_due(self) -> int | None:
        dues = [
            message.due_minute
            for message in self.state.messages.values()
            if message.wheel_active
        ]
        return min(dues) if dues else None

    def run(self, until: int | None = None) -> dict[str, Any]:
        if until is not None:
            if until < self.state.current_minute:
                raise event_error(
                    "until 不得早于持久化接续时刻",
                    field="until",
                    value={
                        "until": until,
                        "from_logical_minute": self.state.current_minute,
                    },
                )
            if until % self.config.tick_minutes != 0:
                raise event_error(
                    "until 必须是 tick_minutes 的整数倍",
                    field="until",
                    value=until,
                )

        while True:
            unprocessed = self._unprocessed_events()
            if unprocessed:
                next_time = unprocessed[0].logical_minute
                if next_time < self.state.current_minute:
                    raise event_error(
                        "未处理事件早于持久化接续时刻，拒绝回填",
                        event_id=unprocessed[0].event_id,
                        field="logical_minute",
                        value={
                            "event_time": next_time,
                            "from_logical_minute": self.state.current_minute,
                        },
                    )
                if until is not None and next_time > until:
                    if self.state.current_minute < until:
                        self.advance_to(until)
                        self._checkpoint()
                    break
                if next_time > self.state.current_minute:
                    self.advance_to(next_time)
                    self._checkpoint()
                self._apply_events_at(next_time)
                self._checkpoint()
                continue

            if until is not None:
                if self.state.current_minute < until:
                    self.advance_to(until)
                    self._checkpoint()
                break

            horizon = self._next_active_due()
            if horizon is None:
                break
            if horizon < self.state.current_minute:
                raise event_error(
                    "存在到期早于当前时刻但仍活动的消息",
                    field="due_minute",
                    value=horizon,
                )
            if horizon == self.state.current_minute:
                raise event_error(
                    "当前时刻存在未扫描的活动消息，无法继续自动推进",
                    field="due_minute",
                    value=horizon,
                )
            self.advance_to(horizon)
            self._checkpoint()

        self.resume["first_step"] = self._first_step
        self.resume["first_event_application"] = self._first_event_application
        self.resume["stopped_logical_minute"] = self.state.current_minute
        self.resume["stopped_pointer"] = self.state.pointer
        self.resume["continuation_rule"] = (
            "重启时从 stopped_logical_minute 接续；已处理事件按 event_id "
            "与内容指纹跳过，未处理事件必须位于该时刻或之后。"
            "当前时刻事件先应用；随后每个 tick 依次扫描唯一后继槽位，"
            "跨多 tick 时逐槽处理，不合并。"
        )
        if self._did_work or self.store.get_meta("last_resume") in (None, "{}"):
            self.store.set_resume(self.resume)
        return {
            "from_logical_minute": self.resume["from_logical_minute"],
            "stopped_logical_minute": self.state.current_minute,
            "stopped_pointer": self.state.pointer,
            "unprocessed_event_count_at_start": self.resume[
                "unprocessed_event_count"
            ],
        }

