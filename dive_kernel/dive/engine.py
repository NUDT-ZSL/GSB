"""按逻辑时刻驱动的重试预算推进器（内核实现）。

推进器状态同时包含推进位点与每跳剩余重试预算；
所有输入在首次提交前完成校验，异常输入不会污染既有快照。
"""

from .arbiter import Arbiter
from .errors import DiveError, E_TIME_REGRESSION
from .model import (
    EVENT_ARRIVE,
    EVENT_COMPLETE,
    EVENT_DISCONNECT,
    EVENT_FAIL,
    EVENT_RETRY,
    EVENT_TIMEOUT,
    HOPS,
    TERM_REJECTED,
    TERM_RETRY_EXHAUSTED,
    TERM_SUCCESS,
    TERM_TIMEOUT,
)
from .snapshot import STATE_VERSION, load_snapshot, write_snapshot


class RetryEngine:
    def __init__(self, specs, snapshot_path=None):
        self.snapshot_path = snapshot_path
        self.arbiter = Arbiter()
        self.specs = {spec.call_id: spec for spec in specs}
        self.state = self._fresh_state()
        for spec in specs:
            self.state["calls"][spec.call_id] = self._fresh_call(spec)
        self.resolution_log = []
        if snapshot_path is not None:
            loaded = load_snapshot(snapshot_path)
            if loaded is not None:
                self._restore(loaded)
        self._validate_stream()

    def _fresh_state(self):
        return {
            "state_version": STATE_VERSION,
            "commit_seq": 0,
            "position": 0,
            "calls": {},
            "terminals": [],
            "processed_event_keys": [],
        }

    def _fresh_call(self, spec):
        allocation = [spec.allocation[hop] for hop in HOPS]
        return {
            "call_id": spec.call_id,
            "start_time": spec.start_time,
            "current_hop": 1,
            "allocation": allocation,
            "remaining": list(allocation),
            "trajectory": [],
            "terminal": None,
            "terminal_time": None,
            "terminal_hop": None,
            "terminal_basis": None,
            "first_fail_time": [None, None, None],
            "retry_attempts": [0, 0, 0],
            "retry_delays": [],
            "exhausted_before_terminal": [False, False, False],
            "ignored_retries": 0,
            "cursor": None,
            "hop_terminal": [None, None, None],
            "rejected": False,
        }

    def _validate_stream(self):
        """事件逻辑时刻严格不减校验；任何违规都在提交前拒绝。"""
        for call_id, spec in self.specs.items():
            previous = None
            for event in spec.events:
                if previous is not None and event.logical_time < previous:
                    raise DiveError(
                        E_TIME_REGRESSION,
                        "事件逻辑时刻倒退",
                        field=f"call={call_id} event_index={event.source.event_index}",
                        value={"previous": previous, "current": event.logical_time},
                    )
                previous = event.logical_time

    def _restore(self, loaded):
        if set(loaded["calls"]) != set(self.specs):
            raise DiveError(
                "E_SNAPSHOT_CORRUPT",
                "快照调用集合与当前工程不一致",
                field="calls",
                value=sorted(loaded["calls"]),
            )
        self.state = loaded
        self.resolution_log = list(loaded.get("resolution_log", []))

    def run(self, stop_after=None, save_every=1):
        """推进事件流；stop_after 限制本次新增提交数，用于中断续算演练。"""
        groups = self._group_events()
        processed = set(tuple(key) for key in self.state["processed_event_keys"])
        commits_done = 0
        for group_time, call_groups in groups:
            if stop_after is not None and commits_done >= stop_after:
                break
            resolutions = []
            ordered_groups = sorted(
                call_groups.items(),
                key=lambda item: self.arbiter.global_order_key(
                    group_time,
                    self.specs[item[0]].start_time,
                    item[0],
                ),
            )
            for call_id, events in ordered_groups:
                pending = [event for event in events if (call_id, event.source.event_index) not in processed]
                if not pending:
                    continue
                spec = self.specs[call_id]
                resolution = self.arbiter.resolve_group(pending, spec.start_time)
                resolutions.append({
                    "call_id": call_id,
                    "logical_time": group_time,
                    "ordered_event_index": resolution.ordered_keys,
                    "suppressed_event_index": sorted(resolution.suppressed_keys),
                    "winner_event_index": resolution.winner_key,
                    "bases": resolution.bases,
                })
                for event in sorted(pending, key=lambda item: resolution.ordered_keys.index(item.source.event_index)):
                    if resolution.is_suppressed(event):
                        self._append_trajectory(call_id, event, "suppressed", None)
                    else:
                        self._apply_event(call_id, event, resolution)
                    processed.add((call_id, event.source.event_index))
            self.state["position"] = group_time
            self.state["processed_event_keys"] = sorted(processed)
            self.state["terminals"] = self._collect_terminals()
            self.state["resolution_log"] = self.resolution_log + resolutions
            self.resolution_log = self.state["resolution_log"]
            self._commit(save_every)
            commits_done += 1
        if self.snapshot_path is not None:
            self._persist()
        return self.state

    def _group_events(self):
        grouped = {}
        for call_id, spec in self.specs.items():
            for event in spec.events:
                grouped.setdefault(event.logical_time, {}).setdefault(call_id, []).append(event)
        return sorted(grouped.items(), key=lambda item: item[0])

    def _commit(self, save_every):
        self.state["commit_seq"] += 1
        if self.snapshot_path is not None and self.state["commit_seq"] % save_every == 0:
            self._persist()

    def _persist(self):
        write_snapshot(self.snapshot_path, self.state)

    def _collect_terminals(self):
        terminals = []
        for call_id in sorted(self.state["calls"]):
            call_state = self.state["calls"][call_id]
            if call_state["terminal"] is not None:
                terminals.append({
                    "call_id": call_id,
                    "terminal": call_state["terminal"],
                    "logical_time": call_state["terminal_time"],
                    "hop": call_state["terminal_hop"],
                })
        return terminals

    def _apply_event(self, call_id, event, resolution):
        call_state = self.state["calls"][call_id]
        call_state["cursor"] = event.logical_time
        if call_state["rejected"]:
            if event.event_type in (EVENT_RETRY, EVENT_DISCONNECT):
                call_state["ignored_retries"] += 1
            self._append_trajectory(call_id, event, "rejected_no_propagation", None)
            return
        if call_state["hop_terminal"][event.hop - 1] is not None:
            if event.event_type in (EVENT_RETRY, EVENT_DISCONNECT):
                call_state["ignored_retries"] += 1
            self._append_trajectory(
                call_id,
                event,
                "ignored_after_hop_terminal",
                list(call_state["remaining"]),
            )
            return
        if event.event_type == EVENT_ARRIVE:
            call_state["current_hop"] = event.hop
            self._append_trajectory(call_id, event, "applied", None)
        elif event.event_type == EVENT_FAIL:
            self._handle_fail(call_id, event, resolution)
        elif event.event_type == EVENT_DISCONNECT:
            self._consume_or_terminate(call_id, event, resolution, via="disconnect")
        elif event.event_type == EVENT_RETRY:
            self._consume_or_terminate(call_id, event, resolution, via="retry")
        elif event.event_type == EVENT_TIMEOUT:
            self._terminal(call_id, call_state, TERM_TIMEOUT, event, resolution)
        elif event.event_type == EVENT_COMPLETE:
            self._terminal(call_id, call_state, TERM_SUCCESS, event, resolution)

    def _handle_fail(self, call_id, event, resolution):
        call_state = self.state["calls"][call_id]
        hop_slot = event.hop - 1
        if call_state["first_fail_time"][hop_slot] is None:
            call_state["first_fail_time"][hop_slot] = event.logical_time
        if not event.retry_flag:
            call_state["rejected"] = True
            self._terminal(
                call_id,
                call_state,
                TERM_REJECTED,
                event,
                resolution,
                freeze_all_hops=True,
            )
            return
        self._append_trajectory(call_id, event, "failure_recorded", None)

    def _consume_or_terminate(self, call_id, event, resolution, via):
        call_state = self.state["calls"][call_id]
        hop_slot = event.hop - 1
        if call_state["remaining"][hop_slot] > 0:
            call_state["remaining"][hop_slot] -= 1
            call_state["retry_attempts"][hop_slot] += 1
            if via == "retry":
                first_fail = call_state["first_fail_time"][hop_slot]
                delay = event.logical_time - first_fail if first_fail is not None else None
                call_state["retry_delays"].append({
                    "hop": event.hop,
                    "event_index": event.source.event_index,
                    "delay_ms": delay,
                })
            if call_state["remaining"][hop_slot] == 0:
                call_state["exhausted_before_terminal"][hop_slot] = True
            self._append_trajectory(
                call_id,
                event,
                f"{via}_consumed",
                list(call_state["remaining"]),
            )
        else:
            self._terminal(call_id, call_state, TERM_RETRY_EXHAUSTED, event, resolution)

    def _terminal(self, call_id, call_state, terminal, event, resolution, freeze_all_hops=False):
        call_state["hop_terminal"][event.hop - 1] = terminal
        call_state["terminal"] = terminal
        call_state["terminal_time"] = event.logical_time
        call_state["terminal_hop"] = event.hop
        call_state["terminal_basis"] = {
            "event_type": event.event_type,
            "event_type_seq": _event_seq(event.event_type),
            "hop": event.hop,
            "event_index": event.source.event_index,
            "resolution_winner": resolution.winner_key,
            "resolution_bases": resolution.bases,
        }
        if freeze_all_hops:
            call_state["hop_terminal"] = [terminal, terminal, terminal]
        self._append_trajectory(
            call_id, event, f"terminal:{terminal}", list(call_state["remaining"])
        )

    def _append_trajectory(self, call_id, event, action, remaining_after):
        self.state["calls"][call_id]["trajectory"].append({
            "logical_time": event.logical_time,
            "event_index": event.source.event_index,
            "event_type": event.event_type,
            "hop": event.hop,
            "action": action,
            "remaining_after": remaining_after,
        })


def _event_seq(event_type):
    from .model import EVENT_TYPE_ORDER

    return EVENT_TYPE_ORDER[event_type]
