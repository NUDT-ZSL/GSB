"""确定性事件流生成器（整数种子、无第三方依赖）。

覆盖四类关键生命周期：
- S1 断连早于预算耗尽；
- S2 多跳同时预算耗尽；
- S3 重试与超时同刻竞争；
- S4 重复重试；
另按整数种子追加确定性补充调用。所有时间均为 1000 的整数倍，
保证毫秒版本与秒版本之间无损换算。
"""

from .model import (
    EVENT_ARRIVE,
    EVENT_COMPLETE,
    EVENT_DISCONNECT,
    EVENT_FAIL,
    EVENT_RETRY,
    EVENT_TIMEOUT,
    Event,
    SourceRef,
    split_budget,
)
from .model import CallSpec

RATIOS = (0.5, 0.3, 0.2)


class DeterministicGenerator:
    def __init__(self, seed=42):
        self.seed = int(seed)
        self._counter = 0

    def _next(self, modulus):
        self._counter += 1
        value = (self.seed * 1103515245 + self._counter * 12345 + 7) % modulus
        return value

    def generate(self):
        specs = [
            self._scenario_disconnect_before_exhausted(),
            self._scenario_multi_hop_exhausted(),
            self._scenario_retry_timeout_tie(),
            self._scenario_duplicate_retries(),
        ]
        for index in range(4):
            specs.append(self._seeded_call(index))
        return specs

    def _make_spec(self, call_id, start, budget, timeout):
        source = SourceRef(adapter_id="generator", record_index=0)
        spec = CallSpec(
            call_id=call_id,
            start_time=start,
            retry_budget=budget,
            ratios=RATIOS,
            timeout_ms=timeout,
            source=source,
        )
        spec.allocation = split_budget(budget, RATIOS)
        return spec

    def _event(self, spec, index, time_value, event_type, hop, retry_flag=False, reason="none"):
        return Event(
            call_id=spec.call_id,
            logical_time=time_value,
            event_type=event_type,
            hop=hop,
            retry_flag=retry_flag,
            reason=reason,
            source=SourceRef(adapter_id="generator", record_index=0, event_index=index),
        )

    def _scenario_disconnect_before_exhausted(self):
        # 预算 10 -> 分配 [5,3,2]；第 1 跳先断连重试，之后才在第 2 跳耗尽。
        spec = self._make_spec("S1-disconnect-before-exhaust", 1000, 10, 30000)
        spec.events = [
            self._event(spec, 0, 1000, EVENT_ARRIVE, 1),
            self._event(spec, 1, 2000, EVENT_DISCONNECT, 1),
            self._event(spec, 2, 3000, EVENT_ARRIVE, 2),
            self._event(spec, 3, 4000, EVENT_FAIL, 2, retry_flag=True, reason="transient"),
            self._event(spec, 4, 5000, EVENT_RETRY, 2, retry_flag=True, reason="transient"),
            self._event(spec, 5, 6000, EVENT_FAIL, 2, retry_flag=True, reason="transient"),
            self._event(spec, 6, 7000, EVENT_RETRY, 2, retry_flag=True, reason="transient"),
            self._event(spec, 7, 8000, EVENT_FAIL, 2, retry_flag=True, reason="transient"),
            self._event(spec, 8, 9000, EVENT_RETRY, 2, retry_flag=True, reason="transient"),
            self._event(spec, 9, 10000, EVENT_FAIL, 2, retry_flag=True, reason="transient"),
            self._event(spec, 10, 11000, EVENT_RETRY, 2, retry_flag=True, reason="transient"),
        ]
        return spec

    def _scenario_multi_hop_exhausted(self):
        # 预算 5 -> 向下取整 [2,1,1]，余数补采集接入跳 -> [3,1,1]；
        # 第 1、2 跳在同刻 6000 分别耗尽。
        spec = self._make_spec("S2-multi-hop-exhaust", 2000, 5, 30000)
        spec.events = [
            self._event(spec, 0, 2000, EVENT_ARRIVE, 1),
            self._event(spec, 1, 3000, EVENT_RETRY, 1, retry_flag=True),
            self._event(spec, 2, 4000, EVENT_RETRY, 1, retry_flag=True),
            self._event(spec, 3, 5000, EVENT_RETRY, 1, retry_flag=True),
            self._event(spec, 4, 5000, EVENT_ARRIVE, 2),
            self._event(spec, 5, 6000, EVENT_RETRY, 1, retry_flag=True),
            self._event(spec, 6, 6000, EVENT_RETRY, 2, retry_flag=True),
            self._event(spec, 7, 7000, EVENT_ARRIVE, 3),
            self._event(spec, 8, 8000, EVENT_RETRY, 3, retry_flag=True),
        ]
        return spec

    def _scenario_retry_timeout_tie(self):
        # 同刻 5000 的 retry 与 timeout 竞争：事件类型序号 retry(5)>timeout(4)，
        # retry 先消耗预算，timeout 被压制；后续 6000 再次超时成功裁决。
        spec = self._make_spec("S3-retry-timeout-tie", 3000, 4, 30000)
        spec.events = [
            self._event(spec, 0, 3000, EVENT_ARRIVE, 1),
            self._event(spec, 1, 4000, EVENT_FAIL, 1, retry_flag=True, reason="transient"),
            self._event(spec, 2, 5000, EVENT_RETRY, 1, retry_flag=True),
            self._event(spec, 3, 5000, EVENT_TIMEOUT, 1),
            self._event(spec, 4, 6000, EVENT_TIMEOUT, 1),
        ]
        return spec

    def _scenario_duplicate_retries(self):
        # 同类型重复重试不互相压制，连续两次各扣一份预算。
        spec = self._make_spec("S4-duplicate-retries", 4000, 4, 30000)
        spec.events = [
            self._event(spec, 0, 4000, EVENT_ARRIVE, 1),
            self._event(spec, 1, 5000, EVENT_FAIL, 1, retry_flag=True, reason="transient"),
            self._event(spec, 2, 6000, EVENT_RETRY, 1, retry_flag=True),
            self._event(spec, 3, 6000, EVENT_RETRY, 1, retry_flag=True),
            self._event(spec, 4, 7000, EVENT_COMPLETE, 1),
        ]
        return spec

    def _seeded_call(self, index):
        budget = 3 + self._next(8)
        start = 5000 + index * 7000
        spec = self._make_spec(f"G{index + 1}-seeded", start, budget, 30000)
        events = [self._event(spec, 0, start, EVENT_ARRIVE, 1)]
        cursor = start
        event_index = 1
        hop = 1
        allocation = spec.allocation
        while hop <= 3:
            slot_budget = allocation[("acquire", "quality", "alert")[hop - 1]]
            failures = self._next(slot_budget + 1)
            for _ in range(failures):
                cursor += 1000
                events.append(
                    self._event(
                        spec,
                        event_index,
                        cursor,
                        EVENT_RETRY,
                        hop,
                        retry_flag=True,
                        reason="transient",
                    )
                )
                event_index += 1
            cursor += 1000
            if hop == 3:
                if self._next(2) == 0:
                    events.append(self._event(spec, event_index, cursor, EVENT_TIMEOUT, hop))
                else:
                    events.append(self._event(spec, event_index, cursor, EVENT_COMPLETE, hop))
                event_index += 1
            else:
                events.append(self._event(spec, event_index, cursor, EVENT_ARRIVE, hop + 1))
                event_index += 1
            hop += 1
        spec.events = events
        return spec

    def canonical_project(self):
        return {
            "schema_version": "canonical",
            "generator_seed": self.seed,
            "ratios": list(RATIOS),
            "calls": [spec.to_dict() for spec in self.generate()],
        }
