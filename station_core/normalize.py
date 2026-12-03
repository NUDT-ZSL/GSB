"""把多固件版本的原始探测记录归一为统一观测模型。"""

from __future__ import annotations

import hashlib
from typing import Any, Optional

from .model import (
    Observation, NormalizationError,
    normalize_response_code, parse_firmware_version, parse_timeout_flag,
    result_of_code, CODE_SEVERITY,
)
from .timeutil import to_epoch_seconds, TimeParseError, to_iso_cst
from .generator import iter_raw_rows


# 各固件方言的字段改名映射与单位约定。
LAYOUTS: dict[str, dict[str, Any]] = {
    "v1": {
        "major": 1,
        "terminal": ["terminal_sn", "term_id", "terminal_id"],
        "project": ["item_code", "project_code", "project_id"],
        "instance": ["service_id", "instance_id", "service"],
        "time": ["probe_time", "probe_ts", "ts"],
        "time_unit": "s",
        "firmware": ["fw_version", "firmware", "fw"],
        "code": ["resp_code", "response_code", "code"],
        "latency": ["latency_ms", "latency", "rtt_ms"],
        "latency_unit": "ms",
        "timeout": ["timeout", "is_timeout", "timed_out", "timeout_flag"],
    },
    "v2": {
        "major": 2,
        "terminal": ["terminal_id", "terminal_sn", "term_id"],
        "project": ["project_id", "project_code", "item_code"],
        "instance": ["instance_id", "service_id", "svc"],
        "time": ["logical_ts", "probe_time", "ts"],
        "time_unit": "ms",
        "firmware": ["firmware", "fw_version", "fw"],
        "code": ["code", "resp_code", "response_code"],
        "latency": ["rtt_us", "latency_us", "latency_ms"],
        "latency_unit": "us",
        "timeout": ["timed_out", "timeout", "is_timeout"],
    },
    "v3": {
        "major": 3,
        "terminal": ["tid", "terminal_id", "terminal_sn"],
        "project": ["proj", "project_id", "item_code"],
        "instance": ["svc", "instance_id", "service_id"],
        "time": ["ts", "probe_time", "logical_ts"],
        "time_unit": "iso",
        "firmware": ["fw_ver", "fw_version", "firmware"],
        "code": ["status", "code", "resp_code"],
        "latency": ["delay_ms", "latency_ms", "latency"],
        "latency_unit": "ms",
        "timeout": ["timeout_flag", "timed_out", "timeout", "is_timeout"],
    },
}

UNIVERSAL_ALIASES = {
    "terminal": ["terminal_sn", "terminal_id", "tid", "term_id"],
    "project": ["item_code", "project_code", "project_id", "proj"],
    "instance": ["service_id", "instance_id", "svc", "service"],
    "firmware": ["fw_version", "firmware", "fw_ver", "fw"],
    "time": ["probe_time", "probe_ts", "logical_ts", "ts"],
    "code": ["resp_code", "response_code", "code", "status"],
    "latency": ["latency_ms", "latency_us", "rtt_us", "rtt_ms", "delay_ms", "latency"],
    "timeout": ["timeout", "is_timeout", "timed_out", "timeout_flag"],
}


def _first_present(raw: dict[str, Any], keys: list[str]) -> tuple[Optional[str], Any]:
    for key in keys:
        if key in raw and raw[key] is not None and raw[key] != "":
            return key, raw[key]
    return None, None


def _best_effort(raw: dict[str, Any], field_name: str) -> str:
    _, value = _first_present(raw, UNIVERSAL_ALIASES[field_name])
    if value is None:
        return ""
    return str(value)


def _observation_uid(row_no: int, terminal_id: str, instance_id: str, logical_time: int) -> str:
    digest = hashlib.sha1(
        f"{instance_id}|{logical_time}|{terminal_id}|{row_no}".encode("utf-8")
    ).hexdigest()[:16]
    return f"obs-{digest}"


def normalize_sample(sample: dict[str, Any]) -> tuple[list[Observation], list[NormalizationError]]:
    """归一整个样本集；返回（接受的观测列表，错误清单）。"""
    observations: list[Observation] = []
    errors: list[NormalizationError] = []

    for batch_id, row_no, _local_row, raw in iter_raw_rows(sample):
        if not isinstance(raw, dict):
            errors.append(NormalizationError(
                row_no=row_no, batch_id=batch_id, terminal_id="", project_id="",
                instance_id="", firmware="", reasons=["原始记录不是 JSON 对象"],
            ))
            continue

        terminal_guess = _best_effort(raw, "terminal") or "UNKNOWN"
        project_guess = _best_effort(raw, "project")
        instance_guess = _best_effort(raw, "instance")
        firmware_guess = _best_effort(raw, "firmware")
        reasons: list[str] = []

        # 1) 固件版本必填且可解析，并据此选择方言布局
        fw_raw_key, fw_raw = _first_present(raw, UNIVERSAL_ALIASES["firmware"])
        fw_tuple: Optional[tuple[int, int, int]] = None
        firmware_text = ""
        family: Optional[str] = None
        if fw_raw is None:
            reasons.append("固件版本为必填字段但缺失（fw_version/firmware/fw_ver/fw 均未提供）")
        else:
            firmware_text = str(fw_raw).strip()
            try:
                fw_tuple = parse_firmware_version(fw_raw)
            except ValueError as exc:
                reasons.append(f"固件版本非法: {exc}")
            else:
                for family_name, layout in LAYOUTS.items():
                    if layout["major"] == fw_tuple[0]:
                        family = family_name
                        break
                if family is None:
                    reasons.append(f"不支持的固件主版本: {fw_tuple[0]}（仅支持 1.x/2.x/3.x 方言）")

        layout = LAYOUTS[family] if family else None

        def extract(field_name: str) -> Any:
            keys = layout[field_name] if layout else UNIVERSAL_ALIASES[field_name]
            _key, value = _first_present(raw, keys)
            return value

        # 2) 必填标识字段
        terminal_id = extract("terminal")
        if terminal_id is None:
            reasons.append("终端标识为必填字段但缺失（terminal_sn/terminal_id/tid）")
            terminal_id = terminal_guess if terminal_guess != "UNKNOWN" else ""
        else:
            terminal_id = str(terminal_id).strip()

        project_id = extract("project")
        if project_id is None:
            reasons.append("所属检测项目为必填字段但缺失（item_code/project_id/proj）")
            project_id = project_guess
        else:
            project_id = str(project_id).strip()

        instance_id = extract("instance")
        if instance_id is None:
            reasons.append("服务实例标识为必填字段但缺失（service_id/instance_id/svc）")
            instance_id = instance_guess
        else:
            instance_id = str(instance_id).strip()

        # 3) 探测逻辑时刻（按方言单位解析）
        logical_time: Optional[int] = None
        time_raw = extract("time")
        if time_raw is None:
            reasons.append("探测逻辑时刻为必填字段但缺失（probe_time/logical_ts/ts）")
        else:
            try:
                unit = layout["time_unit"] if layout else None
                if unit == "iso":
                    logical_time = to_epoch_seconds(time_raw)
                else:
                    logical_time = to_epoch_seconds(time_raw, unit=unit)
            except (TimeParseError, ValueError) as exc:
                reasons.append(f"探测逻辑时刻非法: {exc}")

        # 4) 响应码归一
        response_code: Optional[int] = None
        code_raw = extract("code")
        if code_raw is None:
            reasons.append("响应码字段缺失（resp_code/code/status）")
        else:
            try:
                response_code = normalize_response_code(code_raw)
            except ValueError as exc:
                reasons.append(str(exc))

        # 5) 应答时延单位换算与合法性
        latency_ms: Optional[float] = None
        latency_raw = extract("latency")
        if latency_raw is None:
            reasons.append("应答时延字段缺失")
        else:
            try:
                latency_value = float(latency_raw)
                if latency_value != latency_value:  # NaN
                    raise ValueError("时延为 NaN")
                if latency_value < 0:
                    raise ValueError(f"时延为负: {latency_raw}")
                unit = layout["latency_unit"] if layout else "ms"
                latency_ms = latency_value / 1000.0 if unit == "us" else latency_value
            except (TypeError, ValueError) as exc:
                reasons.append(f"应答时延非法（{exc}）")

        # 6) 超时标记解析（缺失时由 504 码推断）
        is_timeout = False
        timeout_raw = extract("timeout")
        if timeout_raw is not None:
            try:
                parsed = parse_timeout_flag(timeout_raw)
                if parsed is not None:
                    is_timeout = parsed
            except ValueError as exc:
                reasons.append(f"超时标记非法: {exc}")

        if response_code == 504:
            is_timeout = True

        # 存在任何硬性问题 -> 输出错误清单并跳过
        hard_fail = (
            fw_tuple is None or family is None
            or not terminal_id or not project_id or not instance_id
            or logical_time is None or response_code is None or latency_ms is None
            or any("非法" in r or "缺失" in r or "无法" in r or "不支持" in r for r in reasons)
        )
        if reasons or hard_fail:
            errors.append(NormalizationError(
                row_no=row_no, batch_id=batch_id,
                terminal_id=str(terminal_id or terminal_guess or ""),
                project_id=str(project_id or project_guess or ""),
                instance_id=str(instance_id or instance_guess or ""),
                firmware=firmware_text, reasons=reasons or ["记录校验未通过"],
            ))
            continue

        assert fw_tuple is not None and family is not None
        observation = Observation(
            uid=_observation_uid(row_no, terminal_id, instance_id, logical_time),
            row_no=row_no,
            batch_id=batch_id,
            terminal_id=terminal_id,
            project_id=project_id,
            instance_id=instance_id,
            logical_time=logical_time,
            firmware=firmware_text,
            fw_tuple=fw_tuple,
            response_code=response_code,
            code_severity=CODE_SEVERITY[response_code],
            latency_ms=round(float(latency_ms), 3),
            is_timeout=bool(is_timeout),
            result=result_of_code(response_code, bool(is_timeout)),
            source_firmware_family=family,
        )
        observations.append(observation)

    observations.sort(key=lambda o: (o.instance_id, o.logical_time, o.row_no))
    return observations, errors


def error_to_report(err: NormalizationError) -> dict[str, Any]:
    data = err.to_dict()
    data["logical_hint"] = ""
    return data


def observation_iso(obs: Observation) -> str:
    return to_iso_cst(obs.logical_time)
