"""已知干扰源清单匹配与天线方向图增益换算。"""

ATTRIBUTION_MIN_CONFIDENCE = 0.5


def _band_score(seg_fmin, seg_fmax, peak_freq, spike, band, excess_fraction):
    lo, hi = float(band[0]), float(band[1])
    if spike:
        if lo <= peak_freq <= hi:
            return 1.0, ""
        return 0.0, f"窄带峰值频率{peak_freq:.1f}MHz不在源频段[{lo:.0f},{hi:.0f}]内"
    score = min(1.0, max(0.0, excess_fraction))
    reason = "" if score >= 0.2 else (
        f"片段超额功率仅{score:.2f}落在源频段[{lo:.0f},{hi:.0f}]内")
    return score, reason


def _shape_score(shape, spike, ripple, elevated_fraction):
    ripple = ripple if ripple is not None else 0.0
    elevated = elevated_fraction if elevated_fraction is not None else 0.0
    if shape == "narrowband":
        matched = bool(spike)
    elif shape == "broadband":
        matched = (not spike) and elevated >= 0.1
    elif shape == "ripple":
        matched = ripple >= 0.04 and elevated < 0.1
    else:
        matched = False
    if matched:
        return 1.0, ""
    return 0.2, (f"形态不匹配:源为{shape},片段spike={spike},"
                 f"ripple={ripple:.3f},elevated={elevated:.3f}")


def _azimuth_score(az_range, src_az):
    a0, a1 = az_range
    s0, s1 = float(src_az[0]), float(src_az[1])
    if a1 >= s0 and a0 <= s1:
        return 1.0, ""
    gap = min(abs(a0 - s1), abs(a1 - s0), abs(a0 - s0), abs(a1 - s1))
    score = max(0.0, 1.0 - gap / 30.0)
    reason = "" if score > 0 else (
        f"指向方位[{a0:.1f},{a1:.1f}]与源方位[{s0:.0f},{s1:.0f}]间隔{gap:.1f}度"
    )
    return score, reason


def gain_db(offset_deg, pattern):
    """相对主瓣峰值的天线增益（dB）。主瓣高斯近似，之外为旁瓣/后瓣电平。"""
    hpbw = float(pattern["hpbw_deg"])
    if offset_deg <= 1.5 * hpbw:
        return -12.0 * (offset_deg / hpbw) ** 2
    if offset_deg <= 90.0:
        return float(pattern["sidelobe_level_db"])
    return float(pattern["backlobe_level_db"])


def offset_range(az_range, src_az):
    """指向方位区间与源方位区间之间的角距离范围 [dmin, dmax]。"""
    a0, a1 = az_range
    s0, s1 = float(src_az[0]), float(src_az[1])
    pairs = [abs(a0 - s0), abs(a0 - s1), abs(a1 - s0), abs(a1 - s1)]
    dmin = 0.0 if (a1 >= s0 and a0 <= s1) else min(pairs)
    return dmin, max(pairs)


def match_segment(morph, seg_fmin, seg_fmax, az_range, catalog, pattern,
                  band_excess=None):
    """对单个高分歧片段逐一匹配清单中的干扰源，返回排序候选与增益区间。"""
    candidates = []
    for src in catalog["sources"]:
        band_s, band_reason = _band_score(
            seg_fmin, seg_fmax, morph["peak_freq_mhz"] or 0.0,
            bool(morph["narrowband_spike"]), src["band_mhz"],
            (band_excess or {}).get(src["source_id"], 0.0),
        )
        shape_s, shape_reason = _shape_score(
            src["shape"], morph["narrowband_spike"], morph["inband_ripple"],
            morph["elevated_fraction"],
        )
        az_s, az_reason = _azimuth_score(az_range, src["azimuth_deg"])
        conf = round(0.4 * band_s + 0.3 * shape_s + 0.3 * az_s, 6)

        dmin, dmax = offset_range(az_range, src["azimuth_deg"])
        g_max = gain_db(dmin, pattern)
        g_min = gain_db(dmax, pattern)
        sidelobe_possible = g_max >= float(pattern["sidelobe_level_db"]) - 3.0

        excluded = [r for r in (band_reason, az_reason) if r]
        candidates.append({
            "source_id": src["source_id"],
            "confidence": conf,
            "band_score": round(band_s, 6),
            "shape_score": round(shape_s, 6),
            "azimuth_score": round(az_s, 6),
            "az_offset_range_deg": [round(dmin, 6), round(dmax, 6)],
            "gain_range_db": [round(g_min, 6), round(g_max, 6)],
            "sidelobe_entry_possible": sidelobe_possible,
            "exclusion_reasons": excluded,
        })
    candidates.sort(key=lambda c: (-c["confidence"], c["source_id"]))

    best = candidates[0] if candidates else None
    attributed = best is not None and best["confidence"] >= ATTRIBUTION_MIN_CONFIDENCE
    result = {
        "attributed": attributed,
        "candidates": candidates,
        "unattributed_reason": None,
    }
    if not attributed:
        if best is None:
            result["unattributed_reason"] = "干扰源清单为空"
        else:
            reasons = []
            for c in candidates:
                reasons.extend(f"{c['source_id']}:{r}" for r in c["exclusion_reasons"])
            if not reasons:
                reasons.append(
                    f"最高置信度{best['confidence']:.3f}低于阈值{ATTRIBUTION_MIN_CONFIDENCE}"
                )
            result["unattributed_reason"] = "; ".join(reasons)
    return result
