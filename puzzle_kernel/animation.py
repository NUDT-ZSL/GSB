"""机关动画时序推导与错序核验。"""
from __future__ import annotations

from typing import Any

from .engine import SimResult
from .model import Project

ANIM_BEFORE = "ANIM_BEFORE_TRIGGER"
ANIM_AFTER = "ANIM_AFTER_TRIGGER"
ANIM_RESET_NOT_CONVERGED = "ANIM_RESET_NOT_CONVERGED"
ANIM_MULTI_CONFLICT = "ANIM_MULTI_SEGMENT_CONFLICT"
ANIM_NO_FIRE = "ANIM_TRIGGER_MIGRATION_MISSING"

ERROR_LABELS = {
    ANIM_BEFORE: "动画先于触发",
    ANIM_AFTER: "动画晚于触发",
    ANIM_RESET_NOT_CONVERGED: "复位后动画未收束",
    ANIM_MULTI_CONFLICT: "同一机关多段动画冲突",
    ANIM_NO_FIRE: "触发动画缺少机关触发迁移",
}


def _resolve_segment(seg: dict[str, Any], outcome: dict[str, Any]) -> dict[str, Any] | None:
    anchor = seg.get("anchor", "migration")
    maps_to = seg.get("maps_to", "triggered")
    offset = int(seg.get("offset_steps", 0))
    duration = int(seg.get("duration_steps", 1))
    if anchor == "migration":
        if maps_to == "triggered":
            anchor_step = outcome.get("fire_step")
            anchor_tick = outcome.get("fire_tick")
        elif maps_to == "reset":
            anchor_step = outcome.get("reset_step")
            anchor_tick = outcome.get("reset_tick")
        elif maps_to == "held":
            hold_steps = outcome.get("hold_steps", [])
            anchor_step = hold_steps[0] if hold_steps else outcome.get("fire_step")
            anchor_tick = None
        else:
            anchor_step = None
            anchor_tick = None
        if anchor_step is None:
            return None
        start_step = int(anchor_step) + offset
    elif anchor == "step":
        start_step = int(seg["start_step"]) + offset
        anchor_tick = None
    else:
        return None
    return {
        "start_step": start_step,
        "start_tick": anchor_tick,
        "end_step_inclusive": start_step + max(duration, 1) - 1,
        "duration_steps": max(duration, 1),
    }


def check_animations(project: Project, sim: SimResult) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    order: list[dict[str, Any]] = []
    alignment: list[dict[str, Any]] = []

    for mech in sorted(project.mechanisms, key=lambda m: m["id"]):
        mid = mech["id"]
        anim = mech.get("animation")
        outcome = sim.mech_outcomes[mid]
        if not isinstance(anim, dict):
            continue
        track_id = anim.get("track") or f"ANIM_{mid}"
        segments = anim.get("segments", []) or []
        activate_starts: list[dict[str, Any]] = []

        for index, seg in enumerate(segments):
            sid = seg.get("id", f"{track_id}-seg{index}")
            resolved = _resolve_segment(seg, outcome)
            base_check = {
                "track_id": track_id,
                "mech": mid,
                "segment_id": sid,
                "segment_name": seg.get("name", sid),
                "role": seg.get("role", "activate" if seg.get("maps_to", "triggered") == "triggered" else seg.get("maps_to")),
                "anchor": seg.get("anchor", "migration"),
                "maps_to": seg.get("maps_to", "triggered"),
                "loop": bool(seg.get("loop", False)),
                "resolved": resolved,
                "status": "ok",
                "code": None,
                "message": None,
                "expected_step": outcome.get("fire_step"),
                "actual_step": resolved["start_step"] if resolved else None,
            }

            if resolved is None:
                if seg.get("role", "activate") == "activate" or seg.get("maps_to") == "triggered":
                    base_check["status"] = "unresolved"
                    base_check["code"] = ANIM_NO_FIRE
                    base_check["message"] = f"机关 {mid} 未迁移到已触发，动画段 {sid} 无锚点时刻"
                    errors.append({k: base_check[k] for k in ("code", "mech", "track_id", "segment_id", "segment_name", "expected_step", "actual_step", "message")})
                checks.append(base_check)
                continue

            start = resolved["start_step"]
            end = resolved["end_step_inclusive"]
            order.append({
                "order_key": [start, mid, sid],
                "step": start,
                "mech": mid,
                "track_id": track_id,
                "segment_id": sid,
                "segment_name": seg.get("name", sid),
                "role": base_check["role"],
            })

            is_activate = seg.get("role") == "activate" or (seg.get("maps_to", "triggered") == "triggered" and seg.get("role") not in ("sustain", "stop"))
            if is_activate:
                activate_starts.append({"segment_id": sid, "start_step": start})
                fire_step = outcome.get("fire_step")
                if fire_step is None:
                    base_check["status"] = "error"
                    base_check["code"] = ANIM_NO_FIRE
                    base_check["message"] = f"动画段 {sid} 已排到第 {start} 步，但机关 {mid} 从未迁移到已触发"
                    errors.append(_error_item(base_check))
                elif start != fire_step:
                    if start < fire_step:
                        base_check["status"] = "error"
                        base_check["code"] = ANIM_BEFORE
                        base_check["message"] = f"动画段 {sid} 于第 {start} 步播放，早于机关 {mid} 第 {fire_step} 步触发"
                    else:
                        base_check["status"] = "error"
                        base_check["code"] = ANIM_AFTER
                        base_check["message"] = f"动画段 {sid} 于第 {start} 步播放，晚于机关 {mid} 第 {fire_step} 步触发"
                    errors.append(_error_item(base_check))

            # 复位收束核验
            reset_step = outcome.get("reset_step")
            if reset_step is not None and start <= reset_step:
                extends_beyond = end > reset_step
                if seg.get("loop") or extends_beyond:
                    code = ANIM_RESET_NOT_CONVERGED
                    base_check["status"] = "error"
                    base_check["code"] = code
                    base_check["message"] = (
                        f"机关 {mid} 已于第 {reset_step} 步复位，但动画段 {sid}"
                        f"（第 {start}~{end} 步{'，循环播放' if seg.get('loop') else ''}）仍在播放/未收束"
                    )
                    errors.append(_error_item(base_check, extra={"reset_step": reset_step, "segment_end_step": end}))

            checks.append(base_check)

        # 同一机关多段触发动画冲突
        distinct_starts = sorted({item["start_step"] for item in activate_starts})
        if len(activate_starts) >= 2 and len(distinct_starts) >= 2:
            conflict = {
                "code": ANIM_MULTI_CONFLICT,
                "label": ERROR_LABELS[ANIM_MULTI_CONFLICT],
                "mech": mid,
                "track_id": track_id,
                "step": min(distinct_starts),
                "times": distinct_starts,
                "segments": activate_starts,
                "message": f"机关 {mid} 的 {len(activate_starts)} 段触发动画分别锚定到不同时刻 {distinct_starts}，存在多段冲突",
            }
            errors.append(conflict)
            for check in checks:
                if check["mech"] == mid and check.get("role") == "activate" and check.get("status") == "ok":
                    check["status"] = "conflict"
                    check["code"] = ANIM_MULTI_CONFLICT

        if outcome.get("fire_step") is not None:
            aligned = [c["segment_id"] for c in checks if c["mech"] == mid and c.get("role") == "activate"
                       and c.get("code") is None and c.get("actual_step") == outcome["fire_step"]]
            alignment.append({
                "mech": mid,
                "fire_step": outcome["fire_step"],
                "fire_tick": outcome["fire_tick"],
                "aligned_activate_segments": aligned,
                "anim_error_codes": sorted({e["code"] for e in errors if e.get("mech") == mid}),
            })

    order.sort(key=lambda item: (item["step"], item["mech"], item["segment_id"]))
    for index, item in enumerate(order):
        item["order_index"] = index + 1

    errors.sort(key=lambda e: (e.get("step") or e.get("expected_step") or 0, e.get("mech", ""), e["code"], str(e.get("segment_id", ""))))
    code_counts: dict[str, int] = {}
    for error in errors:
        code_counts[error["code"]] = code_counts.get(error["code"], 0) + 1

    return {
        "order": order,
        "checks": checks,
        "errors": errors,
        "alignment": alignment,
        "error_counts": code_counts,
        "labels": ERROR_LABELS,
        "all_trigger_animations_aligned": all(
            c["status"] == "ok" for c in checks if c.get("role") == "activate" and c.get("resolved") is not None
        ) and not any(e["code"] in (ANIM_BEFORE, ANIM_AFTER) for e in errors),
    }


def _error_item(check: dict[str, Any], extra: dict[str, Any] | None = None) -> dict[str, Any]:
    item = {
        "code": check["code"],
        "label": ERROR_LABELS.get(check["code"], check["code"]),
        "mech": check["mech"],
        "track_id": check["track_id"],
        "segment_id": check["segment_id"],
        "segment_name": check["segment_name"],
        "expected_step": check.get("expected_step"),
        "actual_step": check.get("actual_step"),
        "step": check.get("actual_step"),
        "message": check["message"],
    }
    if extra:
        item.update(extra)
    return item
