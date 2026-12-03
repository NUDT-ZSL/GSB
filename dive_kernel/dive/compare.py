"""跨版本一致性比对。

只读取适配后的内部模型与内核结果，不读取版本号、不做版本例外处理。
"""

from .model import HOPS

COMPARED_SPEC_FIELDS = (
    "start_time",
    "retry_budget",
    "ratios",
    "timeout_ms",
    "allocation",
)


def compare_internal_models(adapted_projects):
    """比对多个适配工程的内部调用模型。"""
    normalized = [
        {spec.call_id: _spec_view(spec) for spec in project["calls"]}
        for project in adapted_projects
    ]
    baseline = normalized[0]
    labels = [project["adapter_id"] for project in adapted_projects]
    for call_id in sorted(baseline):
        for index, candidate in enumerate(normalized[1:], start=1):
            if call_id not in candidate:
                return _mismatch(
                    call_id,
                    "$",
                    "missing_call",
                    baseline_label=labels[0],
                    candidate_label=labels[index],
                )
            field_mismatch = _compare_values(
                call_id, baseline[call_id], candidate[call_id]
            )
            if field_mismatch is not None:
                field_mismatch["baseline_adapter"] = labels[0]
                field_mismatch["candidate_adapter"] = labels[index]
                field_mismatch["consistent"] = False
                return field_mismatch
    return {
        "consistent": True,
        "first_mismatch": None,
        "compared_adapters": labels,
        "call_count": len(baseline),
    }


def compare_engine_runs(run_results):
    """比对不同版本工程跑完整流程后的剩余预算序列与逐次终态。"""
    baseline = run_results[0]
    labels = [result["adapter_id"] for result in run_results]
    for call_id in sorted(baseline["state"]["calls"]):
        base_call = baseline["state"]["calls"][call_id]
        for index, candidate_result in enumerate(run_results[1:], start=1):
            candidate_call = candidate_result["state"]["calls"].get(call_id)
            if candidate_call is None:
                return {
                    "consistent": False,
                    "first_mismatch": {
                        "call_id": call_id,
                        "field": "$",
                        "reason": "missing_call",
                        "baseline_adapter": labels[0],
                        "candidate_adapter": labels[index],
                    },
                }
            mismatch = _compare_run_call(call_id, base_call, candidate_call)
            if mismatch is not None:
                mismatch["baseline_adapter"] = labels[0]
                mismatch["candidate_adapter"] = labels[index]
                mismatch["consistent"] = False
                return {"consistent": False, "first_mismatch": mismatch}
    return {
        "consistent": True,
        "first_mismatch": None,
        "compared_adapters": labels,
        "call_count": len(baseline["state"]["calls"]),
    }


def _spec_view(spec):
    view = {
        "start_time": spec.start_time,
        "retry_budget": spec.retry_budget,
        "ratios": list(spec.ratios),
        "timeout_ms": spec.timeout_ms,
        "allocation": {hop: spec.allocation[hop] for hop in HOPS},
        "events": [
            {
                "logical_time": event.logical_time,
                "event_type": event.event_type,
                "hop": event.hop,
                "retry_flag": event.retry_flag,
                "reason": event.reason,
            }
            for event in spec.events
        ],
    }
    return view


def _compare_values(call_id, expected, observed, prefix=""):
    keys = sorted(set(expected) | set(observed))
    for key in keys:
        field_name = f"{prefix}.{key}" if prefix else key
        if key not in expected or key not in observed:
            return {
                "call_id": call_id,
                "field": field_name,
                "expected": expected.get(key),
                "observed": observed.get(key),
            }
        if isinstance(expected[key], dict) and isinstance(observed[key], dict):
            nested = _compare_values(call_id, expected[key], observed[key], field_name)
            if nested is not None:
                return nested
        elif isinstance(expected[key], list) and isinstance(observed[key], list):
            for index, (left, right) in enumerate(zip(expected[key], observed[key])):
                if left != right:
                    return {
                        "call_id": call_id,
                        "field": f"{field_name}[{index}]",
                        "expected": left,
                        "observed": right,
                    }
            if len(expected[key]) != len(observed[key]):
                return {
                    "call_id": call_id,
                    "field": field_name,
                    "expected_length": len(expected[key]),
                    "observed_length": len(observed[key]),
                }
        elif expected[key] != observed[key]:
            return {
                "call_id": call_id,
                "field": field_name,
                "expected": expected[key],
                "observed": observed[key],
            }
    return None


def _compare_run_call(call_id, expected, observed):
    for hop_index, hop_name in enumerate(HOPS):
        if expected["remaining"][hop_index] != observed["remaining"][hop_index]:
            return {
                "call_id": call_id,
                "field": f"remaining.{hop_name}",
                "expected": expected["remaining"][hop_index],
                "observed": observed["remaining"][hop_index],
            }
        if expected["allocation"][hop_index] != observed["allocation"][hop_index]:
            return {
                "call_id": call_id,
                "field": f"allocation.{hop_name}",
                "expected": expected["allocation"][hop_index],
                "observed": observed["allocation"][hop_index],
            }
    if expected["terminal"] != observed["terminal"]:
        return {
            "call_id": call_id,
            "field": "terminal",
            "expected": expected["terminal"],
            "observed": observed["terminal"],
        }
    if expected["terminal_time"] != observed["terminal_time"]:
        return {
            "call_id": call_id,
            "field": "terminal_time",
            "expected": expected["terminal_time"],
            "observed": observed["terminal_time"],
        }
    expected_series = [entry["remaining_after"] for entry in expected["trajectory"]]
    observed_series = [entry["remaining_after"] for entry in observed["trajectory"]]
    if expected_series != observed_series:
        return {
            "call_id": call_id,
            "field": "trajectory.remaining_after",
            "expected": expected_series,
            "observed": observed_series,
        }
    return None


def _mismatch(call_id, field, reason, baseline_label, candidate_label):
    return {
        "consistent": False,
        "first_mismatch": {
            "call_id": call_id,
            "field": field,
            "reason": reason,
            "baseline_adapter": baseline_label,
            "candidate_adapter": candidate_label,
        },
    }
