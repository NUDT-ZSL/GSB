"""独立参考推进器。

与内核不同的实现方式：不维护全局提交状态、不写快照、不使用引擎类，
对每个调用单独做单遍扫描，用局部变量直接推演剩余预算与终态，
产出逐跳剩余预算序列与终态真值供内核核对。
"""

from .model import (
    EVENT_ARRIVE,
    EVENT_COMPLETE,
    EVENT_DISCONNECT,
    EVENT_FAIL,
    EVENT_RETRY,
    EVENT_TIMEOUT,
    EVENT_TYPE_ORDER,
    HOPS,
    TERM_REJECTED,
    TERM_RETRY_EXHAUSTED,
    TERM_SUCCESS,
    TERM_TIMEOUT,
    split_budget,
)


class ReferenceAdvancer:
    """只读内部模型的参考真值实现。"""

    def advance_call(self, spec):
        allocation = split_budget(spec.retry_budget, spec.ratios)
        remaining = [allocation[hop] for hop in HOPS]
        budget_series = [list(remaining)]
        terminal = None
        terminal_time = None
        terminal_hop = None
        hop_terminal = [None, None, None]
        rejected = False

        for same_time_events in self._iter_time_groups(spec.events):
            ordered = self._order(same_time_events, spec.start_time)
            active_by_hop = {}
            for event in ordered:
                if rejected:
                    continue
                if hop_terminal[event.hop - 1] is not None:
                    continue
                kind = event.event_type
                active_type, active_hop = active_by_hop.get(event.hop, (None, None))
                if (
                    active_type is not None
                    and kind != active_type
                    and self._competing(kind, active_type)
                ):
                    continue
                if kind in (EVENT_DISCONNECT, EVENT_TIMEOUT, EVENT_RETRY, EVENT_COMPLETE):
                    active_by_hop[event.hop] = (kind, event.hop)
                if kind == EVENT_ARRIVE:
                    continue
                if kind == EVENT_FAIL:
                    if not event.retry_flag:
                        terminal = TERM_REJECTED
                        terminal_time = event.logical_time
                        terminal_hop = event.hop
                        rejected = True
                        hop_terminal = [TERM_REJECTED, TERM_REJECTED, TERM_REJECTED]
                        break
                    continue
                slot = event.hop - 1
                if kind == EVENT_COMPLETE:
                    hop_terminal[event.hop - 1] = TERM_SUCCESS
                    terminal, terminal_time, terminal_hop = (
                        TERM_SUCCESS,
                        event.logical_time,
                        event.hop,
                    )
                elif kind == EVENT_TIMEOUT:
                    hop_terminal[event.hop - 1] = TERM_TIMEOUT
                    terminal, terminal_time, terminal_hop = (
                        TERM_TIMEOUT,
                        event.logical_time,
                        event.hop,
                    )
                elif kind in (EVENT_RETRY, EVENT_DISCONNECT):
                    if rejected:
                        continue
                    if remaining[slot] > 0:
                        remaining[slot] -= 1
                        budget_series.append(list(remaining))
                    else:
                        hop_terminal[event.hop - 1] = TERM_RETRY_EXHAUSTED
                        terminal, terminal_time, terminal_hop = (
                            TERM_RETRY_EXHAUSTED,
                            event.logical_time,
                            event.hop,
                        )
        budget_series.append(list(remaining))

        return {
            "call_id": spec.call_id,
            "allocation": [allocation[hop] for hop in HOPS],
            "budget_series": budget_series,
            "terminal": terminal,
            "terminal_time": terminal_time,
            "terminal_hop": terminal_hop,
        }

    def advance_all(self, specs):
        return {spec.call_id: self.advance_call(spec) for spec in specs}

    def _iter_time_groups(self, events):
        groups = {}
        order = []
        for event in events:
            if event.logical_time not in groups:
                groups[event.logical_time] = []
                order.append(event.logical_time)
            groups[event.logical_time].append(event)
        for time_value in order:
            yield groups[time_value]

    def _order(self, events, start_time):
        return sorted(
            events,
            key=lambda event: (
                -EVENT_TYPE_ORDER[event.event_type],
                event.hop,
                start_time,
                event.source.event_index,
            ),
        )

    def _competing(self, kind_a, kind_b):
        competing = (EVENT_DISCONNECT, EVENT_TIMEOUT, EVENT_RETRY, EVENT_COMPLETE)
        return kind_a in competing and kind_b in competing and kind_a != kind_b


def verify_against_reference(specs, engine_state):
    """逐调用逐跳核对内核与参考推进器，返回首个不一致位置。"""
    reference = ReferenceAdvancer()
    mismatches = []
    for spec in specs:
        truth = reference.advance_call(spec)
        call_state = engine_state["calls"][spec.call_id]
        observed_series = _observed_series(spec, call_state)
        observed_terminal = call_state["terminal"]
        first_mismatch = _first_series_mismatch(
            spec.call_id, truth["budget_series"], observed_series
        )
        if first_mismatch is not None:
            mismatches.append(first_mismatch)
            break
        if observed_terminal != truth["terminal"]:
            mismatches.append({
                "call_id": spec.call_id,
                "field": "terminal",
                "expected": truth["terminal"],
                "observed": observed_terminal,
            })
            break
    return {
        "matched": not mismatches,
        "first_mismatch": mismatches[0] if mismatches else None,
        "checked_calls": len(specs),
    }


def _observed_series(spec, call_state):
    allocation = [spec.allocation[hop] for hop in HOPS]
    series = [list(allocation)]
    for entry in call_state["trajectory"]:
        if entry["action"] in ("retry_consumed", "disconnect_consumed"):
            series.append(list(entry["remaining_after"]))
    if call_state["terminal"] is not None:
        series.append(list(call_state["remaining"]))
    return series


def _first_series_mismatch(call_id, expected, observed):
    max_length = max(len(expected), len(observed))
    for index in range(max_length):
        if index >= len(expected) or index >= len(observed):
            return {
                "call_id": call_id,
                "field": f"budget_series[{index}]",
                "expected": expected[index] if index < len(expected) else None,
                "observed": observed[index] if index < len(observed) else None,
            }
        for hop_index in range(3):
            if expected[index][hop_index] != observed[index][hop_index]:
                return {
                    "call_id": call_id,
                    "field": f"budget_series[{index}].{HOPS[hop_index]}",
                    "expected": expected[index][hop_index],
                    "observed": observed[index][hop_index],
                }
    return None
