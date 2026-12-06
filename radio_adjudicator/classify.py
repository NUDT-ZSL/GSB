"""特征组合规则、二分判定、可信度打分与可追溯证据条目。

规则链（阈值全部来自 config/analysis_config.json，证据带 config_version）:
R1 决定性设备签名: 窄带平顶陡边 CW / 宽带极陡短脉冲 -> 射频干扰（高可信）。
R2 指向门限天体规则: 形态似天体(形状相似度>=门限)且对其参考源指向一致，
   并有宽弱天体签名或形态分不弱于干扰 -> 天体信号。
R3 形态-指向矛盾分支: 形态强似天体但指向门限失败:
   - 若干扰形态分反超且周期开关签名成立 -> 判射频干扰并标记已消解矛盾;
   - 否则按保守组合规则判射频干扰，可信度封顶，标记未消解矛盾、优先复核。
R4 比分兜底: 按天体/干扰类别得分差映射可信度。
"""
from __future__ import annotations

import json
from typing import Any

LABEL_ZH = {"astro": "天体信号", "rfi": "射频干扰"}


def clip(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _evidence(
    evidence_id: str,
    component: str,
    rule_id: str,
    threshold: str,
    observed: Any,
    similarity: float | None,
    supports: str,
    weight: float,
    config_version: str,
    detail: str,
    ref_id: str | None = None,
) -> dict[str, Any]:
    return {
        "evidence_id": evidence_id,
        "component": component,
        "rule_id": rule_id,
        "ref_id": ref_id,
        "threshold": threshold,
        "observed": observed,
        "similarity": round(float(similarity), 4) if similarity is not None else None,
        "supports": supports,
        "weight": round(float(weight), 4),
        "config_version": config_version,
        "detail": detail,
    }


def _signature_rules(values: dict[str, Any], rules_cfg: dict[str, Any]) -> list[dict[str, Any]]:
    fired: list[dict[str, Any]] = []
    if (
        values["bandwidth_mhz"] <= float(rules_cfg["cw_bandwidth_mhz_max"])
        and values["peak_mean_ratio"] <= float(rules_cfg["cw_peak_mean_ratio_max"])
        and int(values["fluctuation_periods"]) <= 1
        and (
            values["rise_frac"] <= float(rules_cfg.get("cw_rise_frac_max", 0.15))
            or values["rise_sharpness"] >= float(rules_cfg["cw_rise_sharpness_min"])
        )
    ):
        criteria = {
            "bandwidth_mhz_max": rules_cfg["cw_bandwidth_mhz_max"],
            "peak_mean_ratio_max": rules_cfg["cw_peak_mean_ratio_max"],
            "fluctuation_periods_max": 1,
            "cw_rise_frac_max": rules_cfg.get("cw_rise_frac_max", 0.15),
            "rise_sharpness_min": rules_cfg["cw_rise_sharpness_min"],
        }
        fired.append(
            {
                "rule_id": "SIG-RFI-CW-CARRIER",
                "polarity": "rfi",
                "decisive": True,
                "name": "窄带平顶、少起伏、陡边连续波载波签名",
                "criteria": criteria,
                "observed": {
                    k: values[k]
                    for k in ("bandwidth_mhz", "peak_mean_ratio", "fluctuation_periods", "rise_frac", "rise_sharpness")
                },
            }
        )
    if (
        int(values["fluctuation_periods"]) >= int(rules_cfg["periodic_min_cycles"])
        and values["rise_sharpness"] >= float(rules_cfg["periodic_rise_sharpness_min"])
    ):
        criteria = {
            "periodic_min_cycles": rules_cfg["periodic_min_cycles"],
            "periodic_rise_sharpness_min": rules_cfg["periodic_rise_sharpness_min"],
        }
        fired.append(
            {
                "rule_id": "SIG-RFI-PERIODIC-SWITCH",
                "polarity": "rfi",
                "decisive": False,
                "name": "多周期陡边开关签名（与脉冲星闪烁形态部分重叠，需结合指向）",
                "criteria": criteria,
                "observed": {k: values[k] for k in ("fluctuation_periods", "rise_sharpness", "decay_sharpness")},
            }
        )
    if (
        values["duration_s"] <= float(rules_cfg.get("impulse_max_duration_s", 25.0))
        and values["bandwidth_mhz"] >= float(rules_cfg.get("impulse_min_bandwidth_mhz", 30.0))
        and values["rise_sharpness"] >= float(rules_cfg.get("impulse_min_rise_sharpness", 0.5))
        and int(values["fluctuation_periods"]) <= int(rules_cfg.get("impulse_max_periods", 2))
    ):
        criteria = {
            "impulse_max_duration_s": rules_cfg.get("impulse_max_duration_s", 25.0),
            "impulse_min_bandwidth_mhz": rules_cfg.get("impulse_min_bandwidth_mhz", 30.0),
            "impulse_min_rise_sharpness": rules_cfg.get("impulse_min_rise_sharpness", 0.5),
            "impulse_max_periods": rules_cfg.get("impulse_max_periods", 2),
        }
        fired.append(
            {
                "rule_id": "SIG-RFI-BROADBAND-IMPULSE",
                "polarity": "rfi",
                "decisive": True,
                "name": "宽带、短历时、极陡边沿脉冲签名",
                "criteria": criteria,
                "observed": {k: values[k] for k in ("duration_s", "bandwidth_mhz", "rise_sharpness", "fluctuation_periods")},
            }
        )
    if (
        values["bandwidth_mhz"] >= float(rules_cfg["wide_bandwidth_mhz_min"])
        and values["peak_mean_ratio"] <= float(rules_cfg["wide_peak_mean_ratio_max"])
        and values["duration_s"] >= float(rules_cfg["wide_duration_s_min"])
    ):
        criteria = {
            "wide_bandwidth_mhz_min": rules_cfg["wide_bandwidth_mhz_min"],
            "wide_peak_mean_ratio_max": rules_cfg["wide_peak_mean_ratio_max"],
            "wide_duration_s_min": rules_cfg["wide_duration_s_min"],
        }
        fired.append(
            {
                "rule_id": "SIG-ASTRO-WIDE-WEAK",
                "polarity": "astro",
                "decisive": False,
                "name": "宽频、低峰均比、较长平滑包络的弱天体签名",
                "criteria": criteria,
                "observed": {k: values[k] for k in ("bandwidth_mhz", "peak_mean_ratio", "duration_s")},
            }
        )
    return fired


def classify_segment(seg: dict[str, Any], ana_cfg: dict[str, Any]) -> dict[str, Any]:
    ccfg = ana_cfg["classification"]
    feat_cfg = ana_cfg["features"]
    config_version = ana_cfg["config_version"]
    rules_cfg = ccfg["rules"]
    weights = ccfg["component_weights"]

    features = seg["features"]
    values = features["values"]
    pointing = features.get("pointing", {})
    refs = features["similarities"]
    astro_refs = [r for r in refs if r["origin"] == "astro"]
    rfi_refs = [r for r in refs if r["origin"] == "rfi"]
    best_astro = max(astro_refs, key=lambda r: float(r["shape_similarity"]))
    best_rfi = max(rfi_refs, key=lambda r: float(r["total_similarity"]))

    astro_shape = float(best_astro["shape_similarity"])
    astro_total = float(best_astro["total_similarity"])
    rfi_total = float(best_rfi["total_similarity"])
    astro_point_score = float(best_astro["components"].get("pointing", 0.0))

    tol_deg = float(feat_cfg["pointing_tolerance_deg"])
    astro_source_id = best_astro.get("catalog_source_id")
    sep_to_astro_source = None
    if pointing.get("available") and astro_source_id:
        sep_to_astro_source = float(pointing["separation_to_sources_deg"].get(astro_source_id, 999.0))
    pointing_pass = sep_to_astro_source is not None and sep_to_astro_source <= tol_deg

    signature_rules = _signature_rules(values, rules_cfg)
    decisive_rfi = [r for r in signature_rules if r["polarity"] == "rfi" and r["decisive"]]
    periodic_rule = next((r for r in signature_rules if r["rule_id"] == "SIG-RFI-PERIODIC-SWITCH"), None)
    wide_astro_rule = next((r for r in signature_rules if r["rule_id"] == "SIG-ASTRO-WIDE-WEAK"), None)

    pointing_conflict = (
        pointing.get("available", False)
        and astro_shape >= float(ccfg["contradiction_shape_threshold"])
        and not pointing_pass
    )

    floor = float(ccfg["confidence_floor"])
    ceiling = float(ccfg["confidence_ceiling"])
    cap = float(ccfg["contradiction_confidence_cap"])
    confidence_reason = ""
    conflict_resolution: str | None = None

    if decisive_rfi:
        label = "rfi"
        decision_rule_id = "DEC-RFI-DEVICE-SIGNATURE"
        confidence = clip(
            0.90 + 0.06 * rfi_total + 0.03 * max(0.0, rfi_total - astro_shape),
            floor,
            ceiling,
        )
        confidence_reason = (
            f"命中高精度设备签名 {[r['rule_id'] for r in decisive_rfi]}；"
            f"干扰参考总分 {rfi_total:.3f}，天体形状分 {astro_shape:.3f}。"
        )
        if pointing_conflict:
            conflict_resolution = "decisive_rfi_signature"
    elif pointing_conflict:
        strong_rfi_resolve = (
            periodic_rule is not None
            and rfi_total >= float(ccfg["rfi_strong_threshold"])
            and rfi_total >= astro_shape - 0.02
        )
        if strong_rfi_resolve:
            label = "rfi"
            decision_rule_id = "DEC-POINTING-CONFLICT-RFI-RESOLVED"
            confidence = clip(
                0.74 + 0.16 * rfi_total + 0.08 * max(0.0, rfi_total - astro_shape),
                floor,
                0.95,
            )
            confidence_reason = (
                "形态似天体但指向门限失败；周期开关干扰形态分反超天体形状分且签名成立，"
                "矛盾按设备干扰消解。"
            )
            conflict_resolution = "strong_periodic_rfi_match"
        else:
            label = "rfi"
            decision_rule_id = "DEC-POINTING-VETO-CONTRADICTION"
            confidence = cap
            confidence_reason = (
                "形态强烈匹配天体参考但天线指向不满足；干扰形态未形成反超或决定性签名，"
                "按保守组合规则判为射频干扰，可信度封顶并标记未消解矛盾，送高分辨率复核。"
            )
            conflict_resolution = "unresolved_needs_high_res_review"
    elif pointing_pass and astro_shape >= float(ccfg["astro_shape_threshold"]) and (
        wide_astro_rule is not None or astro_shape >= rfi_total - 0.08
    ):
        label = "astro"
        decision_rule_id = "DEC-ASTRO-MORPH-POINTING-GATED"
        confidence = clip(
            0.70
            + 0.20 * astro_shape
            + 0.05 * astro_point_score
            + 0.06 * max(0.0, astro_shape - rfi_total),
            floor,
            ceiling,
        )
        confidence_reason = (
            f"天体形状相似度 {astro_shape:.3f} 超过门限 {ccfg['astro_shape_threshold']}，"
            f"指向 {astro_source_id} 角距 {sep_to_astro_source:.2f}° <= {tol_deg}° 门限，"
            f"宽弱天体签名={'命中' if wide_astro_rule else '未命中'}；干扰总分 {rfi_total:.3f}。"
        )
    else:
        astro_score = astro_total
        rfi_score = rfi_total
        for rule in signature_rules:
            astro_score = min(1.0, astro_score + (0.05 if rule["polarity"] == "astro" else 0.0))
            rfi_score = min(1.0, rfi_score + (0.05 if rule["polarity"] == "rfi" else 0.0))
        if astro_score >= rfi_score:
            label = "astro"
            margin = astro_score - rfi_score
        else:
            label = "rfi"
            margin = rfi_score - astro_score
        confidence = clip(0.52 + 0.45 * abs(margin), floor, ceiling)
        decision_rule_id = "DEC-SCORE-MARGIN-FALLBACK"
        confidence_reason = f"规则链未命中专用分支，按类别得分差 {margin:.3f} 映射可信度。"

    if confidence >= float(ccfg["low_confidence_threshold"]):
        band = "high" if confidence >= 0.85 else "medium"
    else:
        band = "review"

    contradictions: list[dict[str, Any]] = []
    if pointing_conflict:
        contradictions.append(
            {
                "type": "astro_morphology_pointing_mismatch",
                "category": "pointing_consistency",
                "category_zh": "形态似天体源但指向一致性不满足",
                "best_astro_ref": best_astro["ref_id"],
                "astro_shape_score": round(astro_shape, 4),
                "source_id": astro_source_id,
                "angular_separation_deg": round(sep_to_astro_source, 3) if sep_to_astro_source is not None else None,
                "pointing_tolerance_deg": tol_deg,
                "rfi_score": round(rfi_total, 4),
                "contradiction_resolved": conflict_resolution not in (None, "unresolved_needs_high_res_review"),
                "resolution": conflict_resolution or "unknown",
                "description": (
                    f"形态对 {best_astro['ref_id']} 的形状相似度 {astro_shape:.2f}（矛盾门限 "
                    f"{ccfg['contradiction_shape_threshold']}），但片段期间天线指向距参考源 "
                    f"{astro_source_id} 为 {sep_to_astro_source:.2f}°，超过 {tol_deg}° 容差。"
                ),
            }
        )
    if abs(astro_shape - rfi_total) <= float(ccfg["ambiguous_score_gap"]):
        contradictions.append(
            {
                "type": "astro_rfi_morphology_ambiguous",
                "category": "morphology_overlap",
                "category_zh": "天体源与干扰形态相似度接近、判据互相竞争",
                "astro_shape_score": round(astro_shape, 4),
                "rfi_score": round(rfi_total, 4),
                "score_gap": round(abs(astro_shape - rfi_total), 4),
                "gap_threshold": float(ccfg["ambiguous_score_gap"]),
                "contradiction_resolved": decision_rule_id != "DEC-SCORE-MARGIN-FALLBACK",
                "resolution": decision_rule_id,
                "description": (
                    f"天体形状分 {astro_shape:.2f} 与最佳干扰总分 {rfi_total:.2f} 差距小于 "
                    f"{ccfg['ambiguous_score_gap']}，由指向门限或签名规则打破竞争。"
                ),
            }
        )

    evidence: list[dict[str, Any]] = []
    counter = 0

    def next_id(prefix: str) -> str:
        nonlocal counter
        counter += 1
        return f"EV-{prefix}-{counter:03d}"

    component_rule_map = {
        "duration": ("SIM-DURATION", "时长区间匹配"),
        "bandwidth": ("SIM-BANDWIDTH", "带宽区间匹配"),
        "envelope": ("SIM-ENVELOPE", "上升/衰减形态匹配"),
        "peak_mean": ("SIM-PEAK-MEAN", "峰均比匹配"),
        "periodicity": ("SIM-PERIODICITY", "起伏周期数匹配"),
        "pointing": ("SIM-POINTING", "指向一致性匹配"),
    }
    for ref_record, polarity in ((best_astro, "astro"), (best_rfi, "rfi")):
        for comp, (rule_id, comp_name) in component_rule_map.items():
            if comp == "pointing" and not ref_record.get("pointing_required"):
                continue
            score = float(ref_record["components"][comp])
            detail_map = ref_record.get("component_details", {})
            if comp == "envelope":
                observed = {
                    "rise_frac": values["rise_frac"],
                    "decay_frac": values["decay_frac"],
                    "rise_sharpness": values["rise_sharpness"],
                    "decay_sharpness": values["decay_sharpness"],
                }
                threshold = "rise/decay_frac 与 rise/decay_sharpness 参考区间软匹配均值"
            elif comp == "pointing":
                observed = {
                    "source_id": ref_record.get("catalog_source_id"),
                    "angular_separation_deg": sep_to_astro_source,
                    "tolerance_deg": tol_deg,
                    "pointing_score": astro_point_score,
                }
                threshold = f"角距 <= {tol_deg}° 得满分，线性衰减至 0"
            else:
                match_key = {
                    "duration": "duration_s",
                    "bandwidth": "bandwidth_mhz",
                    "peak_mean": "peak_mean_ratio",
                    "periodicity": "fluctuation_periods",
                }[comp]
                det = detail_map.get(match_key, {})
                rng = det.get("ref_range")
                threshold = f"参考区间 {rng}（soft={det.get('soft')}）" if rng else "参考形态区间匹配"
                observed = values[match_key]
            evidence.append(
                _evidence(
                    next_id(polarity.upper()),
                    comp,
                    rule_id,
                    threshold,
                    observed,
                    score,
                    polarity if score >= 0.5 else "neutral",
                    weights.get(comp, 0.0),
                    config_version,
                    f"{comp_name}：最佳{polarity == 'astro' and '天体' or '干扰'}参考 {ref_record['ref_id']}，"
                    f"分量相似度 {score:.3f}，形状分 {ref_record['shape_similarity']:.3f}，"
                    f"参考总分 {ref_record['total_similarity']:.3f}。",
                    ref_id=ref_record["ref_id"],
                )
            )

    evidence.append(
        _evidence(
            next_id("GATE"),
            "pointing_gate",
            "GATE-ASTRO-POINTING",
            f"pointing_tolerance_deg={tol_deg}",
            {
                "best_astro_shape_ref": best_astro["ref_id"],
                "source_id": astro_source_id,
                "angular_separation_deg": sep_to_astro_source,
                "pointing_pass": pointing_pass,
            },
            1.0 if pointing_pass else 0.0,
            "astro" if pointing_pass else "rfi",
            weights.get("pointing", 0.2),
            config_version,
            ("天线指向与最佳形态天体参考源一致，天体裁定的指向门限通过。"
             if pointing_pass
             else f"天线指向距 {astro_source_id} 为 {sep_to_astro_source:.2f}°，超过 {tol_deg}° 门限，"
                  "天体来源的指向条件不满足，触发形态-指向矛盾分支。"),
            ref_id=best_astro["ref_id"],
        )
    )

    for rule in signature_rules:
        evidence.append(
            _evidence(
                next_id("RULE"),
                "signature",
                rule["rule_id"],
                json.dumps(rule["criteria"], ensure_ascii=False, sort_keys=True),
                rule["observed"],
                1.0,
                rule["polarity"],
                0.1,
                config_version,
                f"签名规则{'（决定性）' if rule['decisive'] else ''}命中：{rule['name']}。",
            )
        )

    return {
        "label": label,
        "label_zh": LABEL_ZH[label],
        "confidence": round(float(confidence), 4),
        "confidence_band": band,
        "decision_rule_id": decision_rule_id,
        "confidence_reason": confidence_reason,
        "scores": {
            "best_astro_ref": best_astro["ref_id"],
            "best_rfi_ref": best_rfi["ref_id"],
            "astro_similarity_total": round(astro_total, 4),
            "astro_shape_similarity": round(astro_shape, 4),
            "rfi_similarity_total": round(rfi_total, 4),
            "astro_decision_score": round(astro_total, 4),
            "rfi_decision_score": round(rfi_total, 4),
            "pointing_pass_for_best_astro": bool(pointing_pass),
            "signature_rules_fired": [r["rule_id"] for r in signature_rules],
        },
        "contradictions": contradictions,
        "has_contradiction": bool(contradictions),
        "unresolved_contradiction": any(not c["contradiction_resolved"] for c in contradictions),
        "evidence": evidence,
        "config_version": config_version,
        "verdict_source": "rule_engine",
        "from_history": False,
    }
