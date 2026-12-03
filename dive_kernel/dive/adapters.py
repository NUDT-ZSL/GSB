"""schema 版本适配器与统一装配工厂。

新增版本只需追加一个适配器并在 ``ADAPTERS`` 注册，
预算推进与裁决逻辑只依赖内部模型，不感知版本号。
"""

from abc import ABC, abstractmethod

from .errors import (
    DiveError,
    E_BAD_FIELD,
    E_RATIO_SUM,
    E_UNKNOWN_UNIT,
    E_UNKNOWN_VERSION,
)
from .model import (
    CallSpec,
    Event,
    HOP_INDEX,
    SourceRef,
    split_budget,
)

MS_PER_SECOND = 1000
RATIO_EPSILON = 1e-9


def _require(mapping, key, adapter_id, index):
    if not isinstance(mapping, dict) or key not in mapping:
        raise DiveError(
            E_BAD_FIELD,
            f"缺少必需字段 {key}",
            field=f"records[{index}].{key}",
            value=None,
        )
    return mapping[key]


def _to_int(value, field_name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DiveError(E_BAD_FIELD, f"字段 {field_name} 必须是数值", field=field_name, value=value)
    return int(value)


class BaseAdapter(ABC):
    """适配器基类：子类只描述字段命名、单位与重试标志语义。"""

    adapter_id = ""
    schema_version = ""
    time_unit = ""

    def to_ms(self, value, field_name):
        """把该版本的时间数值换算为毫秒；子类可覆盖单位解析。"""
        raise NotImplementedError

    @abstractmethod
    def parse_retry(self, event_payload):
        """把布尔标志或原因枚举解析为 (retry_flag, reason)。"""

    @abstractmethod
    def extract_event(self, raw_event):
        """提取事件的原始公共字段。"""

    def adapt(self, record, index):
        self._unit_override = self._record_unit(record, index)
        try:
            return self._adapt(record, index)
        finally:
            del self._unit_override

    def _record_unit(self, record, index):
        return None

    def _adapt(self, record, index):
        call_id = _require(record, self._f_call_id(), self.adapter_id, index)
        start_time = self.to_ms(
            _require(record, self._f_start(), self.adapter_id, index),
            f"records[{index}].{self._f_start()}",
        )
        retry_budget = _to_int(
            _require(record, self._f_budget(), self.adapter_id, index),
            f"records[{index}].{self._f_budget()}",
        )
        ratios = self._parse_ratios(
            _require(record, self._f_ratios(), self.adapter_id, index), index
        )
        timeout_ms = self.to_ms(
            _require(record, self._f_timeout(), self.adapter_id, index),
            f"records[{index}].{self._f_timeout()}",
        )
        source = SourceRef(adapter_id=self.adapter_id, record_index=index)
        spec = CallSpec(
            call_id=str(call_id),
            start_time=start_time,
            retry_budget=retry_budget,
            ratios=tuple(ratios),
            timeout_ms=timeout_ms,
            source=source,
        )
        raw_events = record.get(self._f_events(), [])
        for event_index, raw_event in enumerate(raw_events):
            spec.events.append(self._adapt_event(spec, raw_event, event_index))
        spec.allocation = split_budget(spec.retry_budget, spec.ratios)
        return spec

    def _parse_ratios(self, raw, index):
        if not isinstance(raw, (list, tuple)) or len(raw) != 3:
            raise DiveError(
                E_BAD_FIELD,
                "跳预算比例必须是长度为 3 的序列",
                field=f"records[{index}].{self._f_ratios()}",
                value=raw,
            )
        ratios = []
        for value in raw:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise DiveError(
                    E_BAD_FIELD,
                    "跳预算比例必须是数值",
                    field=f"records[{index}].{self._f_ratios()}",
                    value=value,
                )
            ratios.append(float(value))
        if abs(sum(ratios) - 1.0) > RATIO_EPSILON:
            raise DiveError(
                E_RATIO_SUM,
                "跳预算比例之和必须等于 1",
                field=f"records[{index}].{self._f_ratios()}",
                value=ratios,
            )
        return ratios

    def _adapt_event(self, spec, raw_event, event_index):
        call_id, time_value, event_type, hop_value = self.extract_event(raw_event)
        retry_flag, reason = self.parse_retry(raw_event)
        hop_name = str(hop_value)
        if hop_name not in HOP_INDEX:
            raise DiveError(
                E_BAD_FIELD,
                "跳标识无法识别",
                field=f"events[{event_index}].hop",
                value=hop_value,
            )
        canonical_type = self._canonical_event_type(event_type)
        return Event(
            call_id=spec.call_id,
            logical_time=self.to_ms(
                time_value, f"records[{spec.source.record_index}].events[{event_index}].time"
            ),
            event_type=canonical_type,
            hop=HOP_INDEX[hop_name],
            retry_flag=retry_flag,
            reason=reason,
            source=SourceRef(
                adapter_id=self.adapter_id,
                record_index=spec.source.record_index,
                event_index=event_index,
            ),
        )

    def _canonical_event_type(self, value):
        mapping = self.event_vocabulary()
        key = str(value)
        if key not in mapping:
            raise DiveError(
                E_BAD_FIELD, "事件类型无法识别", field="event_type", value=value
            )
        return mapping[key]

    def event_vocabulary(self):
        raise NotImplementedError

    def _f_call_id(self):
        raise NotImplementedError

    def _f_start(self):
        raise NotImplementedError

    def _f_budget(self):
        raise NotImplementedError

    def _f_ratios(self):
        raise NotImplementedError

    def _f_timeout(self):
        raise NotImplementedError

    def _f_events(self):
        raise NotImplementedError


class V1Adapter(BaseAdapter):
    """v1：snake_case、毫秒、布尔重试标志。"""

    adapter_id = "adapter-v1"
    schema_version = "1.0"
    time_unit = "ms"

    def to_ms(self, value, field_name):
        return _to_int(value, field_name)

    def parse_retry(self, event_payload):
        flag = bool(event_payload.get("is_retry", False))
        if flag:
            return True, "retry"
        return False, "permanent" if event_payload.get("event_type") == "fail" else "none"

    def extract_event(self, raw_event):
        return (
            raw_event.get("call_id"),
            raw_event.get("logical_time"),
            raw_event.get("event_type"),
            raw_event.get("hop"),
        )

    def event_vocabulary(self):
        return {
            "arrive": "arrive",
            "complete": "complete",
            "fail": "fail",
            "disconnect": "disconnect",
            "retry": "retry",
            "timeout": "timeout",
        }

    def _f_call_id(self):
        return "call_id"

    def _f_start(self):
        return "start_time_ms"

    def _f_budget(self):
        return "retry_budget"

    def _f_ratios(self):
        return "hop_ratios"

    def _f_timeout(self):
        return "timeout_ms"

    def _f_events(self):
        return "events"


class V2Adapter(BaseAdapter):
    """v2：camelCase、秒、原因枚举形式的重试标志。"""

    adapter_id = "adapter-v2"
    schema_version = "2.0"
    time_unit = "s"

    RETRY_REASONS = {"transient", "retryable", "network_flap"}
    NON_RETRY_REASONS = {"none", "permanent", "fatal", "rejected"}

    def to_ms(self, value, field_name):
        return _to_int(value, field_name) * MS_PER_SECOND

    def parse_retry(self, event_payload):
        reason = str(event_payload.get("retryReason", "none"))
        if reason in self.RETRY_REASONS:
            return True, "retry"
        if reason in self.NON_RETRY_REASONS:
            if reason in ("permanent", "fatal", "rejected"):
                return False, "permanent"
            return False, "none"
        raise DiveError(
            E_BAD_FIELD, "重试原因枚举无法识别", field="retryReason", value=reason
        )

    def extract_event(self, raw_event):
        return (
            raw_event.get("callId"),
            raw_event.get("logicalTimeSec"),
            raw_event.get("eventType"),
            raw_event.get("hopName"),
        )

    def event_vocabulary(self):
        return {
            "ARRIVAL": "arrive",
            "DONE": "complete",
            "FAILURE": "fail",
            "DISCONNECTED": "disconnect",
            "RETRY_REQUEST": "retry",
            "TIMED_OUT": "timeout",
        }

    def _f_call_id(self):
        return "callId"

    def _f_start(self):
        return "startTimeSec"

    def _f_budget(self):
        return "retryBudget"

    def _f_ratios(self):
        return "hopRatioList"

    def _f_timeout(self):
        return "timeoutSec"

    def _f_events(self):
        return "eventList"


class V3Adapter(BaseAdapter):
    """v3：kebab-case、带显式单位、布尔标志加原因枚举并存。"""

    adapter_id = "adapter-v3"
    schema_version = "3.0"
    time_unit = "ms"

    def to_ms(self, value, field_name):
        unit = getattr(self, "_unit_override", None) or self.time_unit
        if unit == "ms":
            return _to_int(value, field_name)
        if unit == "s":
            return _to_int(value, field_name) * MS_PER_SECOND
        raise DiveError(E_UNKNOWN_UNIT, "时间单位无法识别", field=field_name, value=unit)

    def _record_unit(self, record, index):
        unit = record.get("time-unit", self.time_unit)
        if unit not in ("ms", "s"):
            raise DiveError(
                E_UNKNOWN_UNIT,
                "时间单位无法识别",
                field=f"records[{index}].time-unit",
                value=unit,
            )
        return unit

    def parse_retry(self, event_payload):
        flag = bool(event_payload.get("retry-flag", False))
        reason = str(event_payload.get("retry-code", "none"))
        if flag:
            return True, "retry"
        return False, "permanent" if event_payload.get("event-kind") == "evt.fail" else "none"

    def extract_event(self, raw_event):
        return (
            raw_event.get("call-id"),
            raw_event.get("logical-time"),
            raw_event.get("event-kind"),
            raw_event.get("hop"),
        )

    def event_vocabulary(self):
        return {
            "evt.arrive": "arrive",
            "evt.complete": "complete",
            "evt.fail": "fail",
            "evt.disconnect": "disconnect",
            "evt.retry": "retry",
            "evt.timeout": "timeout",
        }

    def _f_call_id(self):
        return "call-id"

    def _f_start(self):
        return "start-time"

    def _f_budget(self):
        return "retry-budget"

    def _f_ratios(self):
        return "hop-ratios"

    def _f_timeout(self):
        return "timeout"

    def _f_events(self):
        return "event-seq"


ADAPTERS = {
    V1Adapter.adapter_id: V1Adapter,
    V2Adapter.adapter_id: V2Adapter,
    V3Adapter.adapter_id: V3Adapter,
}

# 工程文件中允许出现的版本标识与适配器的映射。
VERSION_TOKENS = {
    "1.0": V1Adapter,
    "v1": V1Adapter,
    "2.0": V2Adapter,
    "v2": V2Adapter,
    "3.0": V3Adapter,
    "v3": V3Adapter,
}


def get_adapter(version_token):
    adapter_cls = VERSION_TOKENS.get(str(version_token))
    if adapter_cls is None:
        raise DiveError(
            E_UNKNOWN_VERSION,
            "未知 schema 版本标识",
            field="schema_version",
            value=version_token,
        )
    return adapter_cls()


def adapt_project(project_payload):
    """统一工厂：按工程版本标识选择适配器并装配内部调用模型。"""
    if not isinstance(project_payload, dict):
        raise DiveError(E_BAD_FIELD, "工程文件必须是 JSON 对象", field="$", value=type(project_payload).__name__)
    version_token = project_payload.get("schema_version")
    adapter = get_adapter(version_token)
    records = project_payload.get("records")
    if not isinstance(records, list):
        raise DiveError(
            E_BAD_FIELD, "工程 records 必须是数组", field="records", value=type(records).__name__
        )
    specs = [adapter.adapt(record, index) for index, record in enumerate(records)]
    return {
        "adapter_id": adapter.adapter_id,
        "schema_version": adapter.schema_version,
        "calls": specs,
    }
