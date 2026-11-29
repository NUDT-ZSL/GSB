"""台账与序列校验，输出带标识与逻辑时刻的错误清单。"""

from __future__ import annotations

from .model import (
    AggNode,
    Gateway,
    Instrument,
    OfflineEvent,
    Scenario,
    ValidationCode,
)


def _err(code, object_id, slot, message):
    return {"code": code, "object_id": object_id, "slot": slot, "message": message}


def _is_nonneg_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_pos_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def validate_and_build(data: dict) -> tuple[Scenario | None, list]:
    """校验输入数据并构建 Scenario。

    错误不阻断：可修复对象继续参与推演，严重结构错误才返回 None。
    """
    errors: list = []
    horizon = data.get("horizon")
    if not _is_pos_int(horizon):
        errors.append(_err(ValidationCode.SERIES_VALUE_INVALID, "SCENARIO", None,
                           "horizon 必须为正整数"))
        return None, errors

    gateways: dict = {}
    for raw in data.get("gateways", []):
        gid = raw.get("gateway_id")
        if not _is_nonneg_int(raw.get("buffer_cap")):
            errors.append(_err(ValidationCode.NODE_BUFFER_INVALID, gid, None,
                               "缓冲上限必须为非负整数"))
        if not _is_nonneg_int(raw.get("service_rate")):
            errors.append(_err(ValidationCode.NODE_RATE_INVALID, gid, None,
                               "处理速率上界必须为非负整数"))
        takeover = raw.get("takeover_rate", 0)
        if not _is_nonneg_int(takeover):
            errors.append(_err(ValidationCode.NODE_RATE_INVALID, gid, None,
                               "承接上界必须为非负整数"))
        if gid and _is_nonneg_int(raw.get("buffer_cap", -1)) and \
                _is_nonneg_int(raw.get("service_rate", -1)):
            gateways[gid] = Gateway(
                gateway_id=gid,
                agg_node_id=raw.get("agg_node_id"),
                buffer_cap=raw["buffer_cap"],
                service_rate=raw["service_rate"],
                is_backup=bool(raw.get("is_backup", False)),
                takeover_rate=takeover,
            )

    aggnodes: dict = {}
    for raw in data.get("aggnodes", []):
        aid = raw.get("agg_node_id")
        if not _is_nonneg_int(raw.get("buffer_cap")):
            errors.append(_err(ValidationCode.NODE_BUFFER_INVALID, aid, None,
                               "汇聚节点缓冲上限必须为非负整数"))
        if not _is_nonneg_int(raw.get("service_rate")):
            errors.append(_err(ValidationCode.NODE_RATE_INVALID, aid, None,
                               "汇聚节点处理速率必须为非负整数"))
        if aid and _is_nonneg_int(raw.get("buffer_cap", -1)) and \
                _is_nonneg_int(raw.get("service_rate", -1)):
            aggnodes[aid] = AggNode(aid, raw["buffer_cap"], raw["service_rate"])

    for gid, gw in gateways.items():
        if gw.agg_node_id not in aggnodes:
            errors.append(_err(ValidationCode.AGG_GATEWAY_MISSING, gid, None,
                               f"网关 {gid} 指向的汇聚节点 {gw.agg_node_id} 不存在"))

    instruments: dict = {}
    for raw in data.get("instruments", []):
        iid = raw.get("instrument_id")
        gid = raw.get("gateway_id")
        instrument_errors = []
        if gid not in gateways:
            instrument_errors.append(_err(ValidationCode.INSTR_GATEWAY_MISSING, iid, None,
                                          f"仪器 {iid} 所属网关 {gid} 不存在"))
        if not _is_pos_int(raw.get("period")):
            instrument_errors.append(_err(ValidationCode.INSTR_PERIOD_INVALID, iid, None,
                                          "采样周期必须为正整数"))
        if not _is_pos_int(raw.get("importance", 1)) or not _is_pos_int(raw.get("payload", 1)):
            instrument_errors.append(_err(ValidationCode.SERIES_VALUE_INVALID, iid, None,
                                          "重要度与单周期报文量必须为正整数"))
        errors.extend(instrument_errors)
        if instrument_errors:
            continue
        instruments[iid] = Instrument(
            instrument_id=iid,
            gateway_id=gid,
            period=raw["period"],
            importance=raw["importance"],
            payload=raw["payload"],
        )

    def _check_series(series, node_index, code_unknown, label):
        cleaned = {}
        for node_id, values in series.items():
            if node_id not in node_index:
                continue
            if len(values) != horizon:
                errors.append(_err(ValidationCode.SERIES_VALUE_INVALID, node_id, None,
                                   f"{label} 序列长度应为 {horizon}"))
                continue
            good = True
            for slot, value in enumerate(values):
                if not _is_nonneg_int(value):
                    errors.append(_err(ValidationCode.SERIES_VALUE_INVALID, node_id, slot,
                                       f"{label}必须为非负整数"))
                    good = False
                    break
            if good:
                cleaned[node_id] = list(values)
        return cleaned

    offered = _check_series(data.get("offered", {}), instruments,
                            ValidationCode.SERIES_INSTR_UNKNOWN, "仪器上报序列")
    observed_success = _check_series(data.get("observed_success", {}), instruments,
                                     ValidationCode.SERIES_INSTR_UNKNOWN, "成功量序列")
    observed_delay = _check_series(data.get("observed_delay", {}), instruments,
                                   ValidationCode.SERIES_INSTR_UNKNOWN, "排队时延序列")
    _flag_unknown_instrument_series(data, instruments, errors,
                                    ("offered", "observed_success", "observed_delay"))
    health_gateway = _check_health(data.get("health_gateway", {}), gateways, errors, horizon)
    health_agg = _check_health(data.get("health_agg", {}), aggnodes, errors, horizon)

    for iid in observed_success:
        for slot in range(horizon):
            if observed_success[iid][slot] > offered.get(iid, [0] * horizon)[slot]:
                errors.append(_err(ValidationCode.SERIES_SUCCESS_EXCEEDS, iid, slot,
                                   "成功量不得超过上报量"))
                break

    events = []
    for raw in data.get("events", []):
        eid = raw.get("event_id")
        gid = raw.get("gateway_id")
        start, end = raw.get("start_slot"), raw.get("end_slot")
        if gid not in gateways:
            errors.append(_err(ValidationCode.EVENT_GATEWAY_UNKNOWN, eid, None,
                               f"事件 {eid} 的网关 {gid} 不存在"))
            continue
        if not (_is_nonneg_int(start) and _is_nonneg_int(end) and start <= end
                and end < horizon):
            errors.append(_err(ValidationCode.EVENT_RANGE_INVALID, gid, None,
                               f"事件 {eid} 离线区间非法"))
            continue
        events.append(OfflineEvent(eid, gid, start, end, raw.get("cause", "MAINTENANCE")))
    events.sort(key=lambda event: (event.start_slot, event.gateway_id, event.event_id))

    scenario = Scenario(
        horizon=horizon,
        instruments=instruments,
        gateways=gateways,
        aggnodes=aggnodes,
        events=events,
        offered=offered,
        observed_success=observed_success,
        observed_delay=observed_delay,
        health_gateway=health_gateway,
        health_agg=health_agg,
        seed=int(data.get("seed", 0)),
    )
    return scenario, errors


def _check_health(series, node_index, errors, horizon):
    cleaned = {}
    for node_id, values in series.items():
        if node_id not in node_index:
            errors.append(_err(ValidationCode.SERIES_NODE_UNKNOWN, node_id, None,
                               f"健康分序列节点 {node_id} 未登记"))
            continue
        if len(values) != horizon:
            errors.append(_err(ValidationCode.SERIES_VALUE_INVALID, node_id, None,
                               f"健康分序列长度应为 {horizon}"))
            continue
        good = True
        for slot, value in enumerate(values):
            if not (isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 100):
                errors.append(_err(ValidationCode.HEALTH_OUT_OF_RANGE, node_id, slot,
                                   "链路健康分必须落在 0-100"))
                good = False
                break
        if good:
            cleaned[node_id] = list(values)
    return cleaned


def _flag_unknown_instrument_series(data, instruments, errors, series_names):
    known = set(instruments)
    reported = set()
    labels = {"offered": "仪器上报序列",
              "observed_success": "成功量序列",
              "observed_delay": "排队时延序列"}
    for name in series_names:
        for node_id in data.get(name, {}):
            if node_id not in known and (node_id, name) not in reported:
                errors.append(_err(ValidationCode.SERIES_INSTR_UNKNOWN, node_id, None,
                                   f"{labels[name]} {node_id} 的仪器未在台账中登记"))
                reported.add((node_id, name))

