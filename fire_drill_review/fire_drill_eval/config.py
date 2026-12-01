from __future__ import annotations

from pathlib import Path
from typing import Any

from .errors import ConfigError
from .util import read_json

ACTION_TYPES = ("alarm", "voice", "impact", "water")
DETECTABLE_TYPES = ACTION_TYPES + ("unknown",)


def _number(value: Any, field: str, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{where} 的 {field} 必须是数字，实际为 {value!r}")
    result = float(value)
    if not np_finite(result):
        raise ConfigError(f"{where} 的 {field} 必须是有限数字")
    return result


def np_finite(value: float) -> bool:
    import math

    return math.isfinite(value)


def load_sample_config(path: str | Path) -> dict[str, Any]:
    config_path = Path(path)
    if not config_path.exists():
        raise ConfigError(f"合成样本配置不存在: {config_path}")
    cfg = read_json(config_path)
    if not isinstance(cfg, dict):
        raise ConfigError(f"样本配置根节点必须是对象: {config_path}")

    sample_rate = int(_number(cfg.get("sample_rate"), "sample_rate", "样本配置"))
    channels = int(_number(cfg.get("channels"), "channels", "样本配置"))
    duration = _number(cfg.get("duration_s"), "duration_s", "样本配置")
    seed = cfg.get("seed")
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise ConfigError("样本配置 seed 必须是整数")
    if not 8000 <= sample_rate <= 48000:
        raise ConfigError("sample_rate 必须位于 8000..48000 Hz")
    if not 4 <= channels <= 8:
        raise ConfigError("channels 必须位于 4..8 声道")
    if not 10.0 <= duration <= 120.0:
        raise ConfigError("duration_s 必须位于 10..120 秒")

    layout = cfg.get("mic_layout")
    if not isinstance(layout, list) or len(layout) != channels:
        raise ConfigError(
            f"mic_layout 必须包含 {channels} 个测点，实际为 {len(layout) if isinstance(layout, list) else '缺失'}"
        )
    seen_ids: set[str] = set()
    normalized_mics: list[dict[str, Any]] = []
    for index, mic in enumerate(layout):
        if not isinstance(mic, dict):
            raise ConfigError(f"mic_layout[{index}] 必须是对象")
        mic_id = str(mic.get("id") or mic.get("mic_id") or f"MIC{index + 1:02d}")
        if mic_id in seen_ids:
            raise ConfigError(f"测点编号重复: {mic_id}")
        seen_ids.add(mic_id)
        if "x" not in mic or "y" not in mic:
            raise ConfigError(f"测点 {mic_id} 缺少麦克风坐标 x/y，无法进行时延方位解算")
        mic_x = _number(mic["x"], "x", f"测点 {mic_id}")
        mic_y = _number(mic["y"], "y", f"测点 {mic_id}")
        mic_z = _number(mic.get("z", 1.2), "z", f"测点 {mic_id}")
        heading = _number(mic.get("heading_deg", 0.0), "heading_deg", f"测点 {mic_id}")
        normalized_mics.append(
            {"id": mic_id, "x": mic_x, "y": mic_y, "z": mic_z, "heading_deg": heading}
        )
    cfg["mic_layout"] = normalized_mics

    events = cfg.get("events")
    if not isinstance(events, list) or not events:
        raise ConfigError("events 必须是非空数组")
    normalized_events: list[dict[str, Any]] = []
    event_ids: set[str] = set()
    for index, event in enumerate(events):
        if not isinstance(event, dict):
            raise ConfigError(f"events[{index}] 必须是对象")
        event_id = str(event.get("id") or f"EV_CFG_{index + 1:02d}")
        if event_id in event_ids:
            raise ConfigError(f"事件配置编号重复: {event_id}")
        event_ids.add(event_id)
        event_type = event.get("type")
        if event_type not in ACTION_TYPES + ("device_noise",):
            raise ConfigError(
                f"事件 {event_id} 的 type={event_type!r} 不支持；可选 {ACTION_TYPES + ('device_noise',)}"
            )
        start = _number(event.get("start_s"), "start_s", f"事件 {event_id}")
        end = _number(event.get("end_s"), "end_s", f"事件 {event_id}")
        azimuth = _number(event.get("azimuth_deg"), "azimuth_deg", f"事件 {event_id}")
        if end <= start:
            raise ConfigError(f"事件 {event_id} 的 end_s 必须大于 start_s")
        if start < 0 or end > duration + 1e-6:
            raise ConfigError(f"事件 {event_id} 的起止时刻超出录音时长 {duration}s")
        event = dict(event)
        event.update(
            {
                "id": event_id,
                "start_s": start,
                "end_s": end,
                "azimuth_deg": azimuth % 360.0,
                "range_m": _number(event.get("range_m", cfg.get("source_range_m", 12.0)), "range_m", f"事件 {event_id}"),
                "snr_db": _number(event.get("snr_db", cfg.get("default_snr_db", 12.0)), "snr_db", f"事件 {event_id}"),
            }
        )
        normalized_events.append(event)
    cfg["events"] = normalized_events
    cfg.setdefault("sound_speed_mps", 343.0)
    cfg.setdefault("azimuth_convention", "atan2(y,x), counterclockwise from +x")
    return cfg


def load_plan_config(path: str | Path) -> dict[str, Any]:
    plan_path = Path(path)
    if not plan_path.exists():
        raise ConfigError(f"预案配置不存在: {plan_path}")
    plan = read_json(plan_path)
    if not isinstance(plan, dict):
        raise ConfigError(f"预案配置根节点必须是对象: {plan_path}")

    steps = plan.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ConfigError("预案配置必须包含非空 steps 数组")
    normalized_steps: list[dict[str, Any]] = []
    step_ids: set[str] = set()
    orders: set[int] = set()
    for index, step in enumerate(steps):
        if not isinstance(step, dict):
            raise ConfigError(f"预案 steps[{index}] 必须是对象")
        step_id = str(step.get("step_id") or f"S{index + 1}")
        if step_id in step_ids:
            raise ConfigError(f"预案步骤编号重复: {step_id}")
        step_ids.add(step_id)
        where = f"预案步骤 {step_id}"
        name = str(step.get("name") or step_id)
        required_type = step.get("required_type")
        if required_type not in ACTION_TYPES:
            raise ConfigError(f"{where}（{name}）的 required_type={required_type!r} 不是四类动作声之一")
        order = step.get("order", index + 1)
        if isinstance(order, bool) or not isinstance(order, int):
            raise ConfigError(f"{where} 的 order 必须是整数")
        if order in orders:
            raise ConfigError(f"{where} 的 order={order} 与其他步骤重复")
        orders.add(order)
        if "target_time_s" not in step:
            raise ConfigError(f"{where}（{name}）缺少 target_time_s 目标时刻")
        target = _number(step["target_time_s"], "target_time_s", where)
        if "tolerance_s" not in step or step["tolerance_s"] is None:
            raise ConfigError(f"{where}（{name}）缺少 tolerance_s 时限容差，不能输出无依据考评结论")
        tolerance = _number(step["tolerance_s"], "tolerance_s", where)
        if tolerance < 0:
            raise ConfigError(f"{where}（{name}）的 tolerance_s 不能为负数")

        point = step.get("work_point")
        if not isinstance(point, dict):
            raise ConfigError(f"{where}（{name}）缺少 work_point 作业点坐标范围")
        point_id = str(point.get("point_id") or f"WP-{step_id}")
        point_x_raw = point.get("x", point.get("x_m"))
        point_y_raw = point.get("y", point.get("y_m"))
        if point_x_raw is None or point_y_raw is None:
            raise ConfigError(f"{where}（{name}）的作业点 {point_id} 缺少坐标 x/y，无法核对方位命中")
        point_x = _number(point_x_raw, "x/x_m", f"{where}作业点 {point_id}")
        point_y = _number(point_y_raw, "y/y_m", f"{where}作业点 {point_id}")
        radius = _number(point.get("radius_m", 2.0), "radius_m", f"{where}作业点 {point_id}")
        az_tol = _number(point.get("azimuth_tolerance_deg", 15.0), "azimuth_tolerance_deg", f"{where}作业点 {point_id}")
        normalized_point = {
            "point_id": point_id,
            "name": str(point.get("name") or point_id),
            "x_m": point_x,
            "y_m": point_y,
            "radius_m": radius,
            "azimuth_tolerance_deg": az_tol,
        }
        normalized_steps.append(
            {
                "step_id": step_id,
                "order": order,
                "name": name,
                "required_type": required_type,
                "target_time_s": target,
                "tolerance_s": tolerance,
                "window_start_s": target - tolerance,
                "window_end_s": target + tolerance,
                "work_point": normalized_point,
            }
        )
    plan["steps"] = sorted(normalized_steps, key=lambda item: item["order"])
    plan.setdefault("array_origin_m", [0.0, 0.0])
    return plan
