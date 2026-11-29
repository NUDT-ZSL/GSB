"""统一流转模型：按警情编号索引归并各环节时刻，并识别结构化异常。

异常类型：
  missing_field  缺失时刻（字段为空）
  out_of_order   倒序时刻（后段时刻早于前段）
异常警情不参与后续时效核算。
"""

from .loader import SEGMENT_BOUNDS, TIMESTAMP_FIELDS

# 时刻字段 -> 以其为结束边界的分段（用于缺失定位）
_FIELD_SEGMENT = {}
for _seg, (_a, _b) in SEGMENT_BOUNDS.items():
    _FIELD_SEGMENT.setdefault(_a, _seg)
    _FIELD_SEGMENT[_b] = _seg


def build_flow_model(flows):
    """返回 (valid_flows, anomalies)。valid_flows 按警情编号索引。"""
    anomalies = []
    valid = {}
    for flow in flows:
        inc_id = flow["id"]
        times = flow["times"]
        bad = False
        for field in TIMESTAMP_FIELDS:
            if times[field] is None:
                anomalies.append(
                    {
                        "incident_id": inc_id,
                        "segment": _FIELD_SEGMENT.get(field),
                        "field": field,
                        "anomaly_type": "missing_field",
                        "detail": "时刻字段为空",
                    }
                )
                bad = True
        if bad:
            continue
        for seg, (start_field, end_field) in SEGMENT_BOUNDS.items():
            if times[end_field] < times[start_field]:
                anomalies.append(
                    {
                        "incident_id": inc_id,
                        "segment": seg,
                        "field": end_field,
                        "anomaly_type": "out_of_order",
                        "detail": "%s(%d) 早于 %s(%d)"
                        % (
                            end_field,
                            times[end_field],
                            start_field,
                            times[start_field],
                        ),
                    }
                )
                bad = True
        if not bad:
            valid[inc_id] = flow
    return valid, anomalies
