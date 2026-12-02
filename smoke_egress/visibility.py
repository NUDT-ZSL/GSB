"""Visibility-segment classification and remediation recommendations
(requirement 6).

The viewpoint sequence samples the evacuation centreline; each interval between
consecutive viewpoints is a route segment.  A segment is invisible when its
worst endpoint smoke illuminance is below the configured visibility threshold
(default 1.0 lx for evacuation walkways).  For every invisible segment we
compute:

* the measured illuminance / threshold deficit;
* a concrete power boost for the most effective existing emergency light using
  the cached per-lumen viewpoint response (with the legal power ceiling);
* a smoke-exhaust target: the extinction-field scale factor ``kappa`` that
  would bring the segment to the safety-margin illuminance under the inferred
  effective Beer transmission.
"""

from __future__ import annotations

from typing import Any, Sequence

import numpy as np

from . import POWER_MAX_LM
from .config import SolveConfig


def classify_segments(viewpoints: Sequence[dict[str, Any]],
                      e_smoke: np.ndarray, e_base: np.ndarray,
                      threshold: float) -> list[dict[str, Any]]:
    segments: list[dict[str, Any]] = []
    for k in range(len(viewpoints) - 1):
        v0, v1 = viewpoints[k], viewpoints[k + 1]
        e0 = float(e_smoke[k])
        e1 = float(e_smoke[k + 1])
        e_base_0 = float(e_base[k])
        e_base_1 = float(e_base[k + 1])
        worst = k if e0 <= e1 else k + 1
        e_min = min(e0, e1)
        deficit = max(0.0, threshold - e_min)
        status = "invisible" if e_min < threshold - 1e-12 else "visible"
        segments.append({
            "segment_id": f"SEG-{k:02d}",
            "index": k,
            "vp_from": v0["vp_id"],
            "vp_to": v1["vp_id"],
            "s_from": float(v0["s"]),
            "s_to": float(v1["s"]),
            "length_m": float(v1["s"] - v0["s"]),
            "E_from_smoke_lux": e0,
            "E_to_smoke_lux": e1,
            "E_min_smoke_lux": e_min,
            "E_mid_smoke_lux": 0.5 * (e0 + e1),
            "E_from_base_lux": e_base_0,
            "E_to_base_lux": e_base_1,
            "E_min_base_lux": min(e_base_0, e_base_1),
            "worst_vp": viewpoints[worst]["vp_id"],
            "worst_vp_index": worst,
            "threshold_lux": float(threshold),
            "deficit_lux": float(deficit),
            "margin_lux": float(e_min - threshold),
            "status": status,
        })
    return segments


def build_recommendations(segments: Sequence[dict[str, Any]],
                           viewpoints: Sequence[dict[str, Any]],
                           lights: Sequence[dict[str, Any]],
                           view_resp: np.ndarray,
                           e_smoke: np.ndarray, e_base: np.ndarray,
                           config: SolveConfig) -> list[dict[str, Any]]:
    threshold = config.visibility_threshold_lux
    safety = config.recommend_safety_factor
    target_e = threshold * safety
    recommendations: list[dict[str, Any]] = []

    for seg in segments:
        if seg["status"] != "invisible":
            recommendations.append({
                "segment_id": seg["segment_id"],
                "status": "visible",
                "recommended_action": "none",
                "reason": f"最低照度 {seg['E_min_smoke_lux']:.3f} lx >= 阈值 {threshold:.2f} lx",
            })
            continue

        w = int(seg["worst_vp_index"])
        e_now = float(e_smoke[w])
        e_no_smoke = float(e_base[w])
        need_power_lux = max(0.0, target_e - e_now)

        light_options = []
        best_s = 0
        best_resp = -1.0
        for s_idx, light in enumerate(lights):
            resp = float(view_resp[w, s_idx])
            current_power = float(light["power_lm"])
            delta_power = need_power_lux / resp if resp > 1e-12 else float("inf")
            new_power = current_power + delta_power if math_isfinite(delta_power) else float("inf")
            feasible = math_isfinite(new_power) and new_power <= POWER_MAX_LM
            light_options.append({
                "light_id": light["light_id"],
                "name": light["name"],
                "response_lux_per_lm": resp,
                "current_power_lm": current_power,
                "required_added_power_lm": float(delta_power) if math_isfinite(delta_power) else None,
                "proposed_power_lm": float(new_power) if math_isfinite(new_power) else None,
                "within_legal_range": bool(feasible),
                "legal_max_lm": POWER_MAX_LM,
            })
            if resp > best_resp:
                best_resp = resp
                best_s = s_idx

        best_option = light_options[best_s]
        power_feasible = bool(best_option["within_legal_range"])

        # ---- smoke exhaust target (effective Beer attenuation) ----
        t_eff = e_now / max(e_no_smoke, 1e-300)
        t_eff = min(1.0, max(0.0, t_eff))
        tau_eff = -np.log(max(t_eff, 1e-12)) if t_eff > 1e-12 else float("inf")
        if e_no_smoke >= target_e and math_isfinite(tau_eff) and tau_eff > 1e-12:
            kappa = float(np.log(e_no_smoke / target_e) / tau_eff)
            kappa = min(1.0, max(0.0, kappa))
            exhaust = {
                "effective_transmittance": float(t_eff),
                "effective_optical_depth": float(tau_eff),
                "target_beta_scale": kappa,
                "required_extinction_reduction_percent": float((1.0 - kappa) * 100.0),
                "target_illuminance_lux": float(target_e),
                "feasible_by_exhaust": kappa < 0.999,
            }
        else:
            exhaust = {
                "effective_transmittance": float(t_eff),
                "effective_optical_depth": float(tau_eff),
                "target_beta_scale": 0.0,
                "required_extinction_reduction_percent": 100.0,
                "target_illuminance_lux": float(target_e),
                "feasible_by_exhaust": False,
                "reason": "无烟尘基础照度本身低于安全目标，单纯排烟无法达标，需补光/增设灯具",
            }

        if power_feasible and exhaust["feasible_by_exhaust"]:
            action = "power_boost_or_exhaust"
            rationale = ("补光与排烟均可使该段达标；优先采用对演练调整更直接的补光功率方案，"
                         "同时给出排烟目标作为备选。")
        elif power_feasible:
            action = "power_boost"
            rationale = "排烟无法单独补足（基础照度不足），应提升最近应急灯功率。"
        elif exhaust["feasible_by_exhaust"]:
            action = "smoke_exhaust"
            rationale = "单灯功率提升将超过合法上限，应优先机械排烟降低该段消光系数。"
        else:
            action = "add_fixture_and_exhaust"
            rationale = "现有灯具功率已达上限且排烟不足以恢复照度，应增设应急灯具并加强排烟。"

        recommendations.append({
            "segment_id": seg["segment_id"],
            "vp_range": [seg["vp_from"], seg["vp_to"]],
            "route_interval_m": [seg["s_from"], seg["s_to"]],
            "worst_vp": seg["worst_vp"],
            "status": "invisible",
            "measured_min_illuminance_lux": seg["E_min_smoke_lux"],
            "threshold_lux": threshold,
            "threshold_deficit_lux": seg["deficit_lux"],
            "safety_target_lux": float(target_e),
            "recommended_action": action,
            "rationale": rationale,
            "power_recommendation": {
                "preferred_light_id": lights[best_s]["light_id"],
                "preferred_light_name": lights[best_s]["name"],
                "best_response_lux_per_lm": float(best_resp),
                "options": light_options,
            },
            "smoke_exhaust_recommendation": exhaust,
        })
    return recommendations


def math_isfinite(value: float) -> bool:
    import math
    return isinstance(value, (int, float)) and math.isfinite(value)


def invisible_segment_list(segments: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    return [s for s in segments if s["status"] == "invisible"]
