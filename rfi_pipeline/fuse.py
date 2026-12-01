"""融合模型概率、分歧度、归因候选与增益证据，产出最终标签与置信度。"""

RFI_SHIFT_FULL = 0.45
RFI_SHIFT_WEAK = 0.10
DISAGREEMENT_PENALTY = 0.3


def fuse(base_p_astro, dis, attribution, threshold):
    evidence = []
    if dis["label_conflict"]:
        evidence.append(f"MODEL_DISAGREEMENT:LABEL_CONFLICT:score={dis['score']:.6f}")
    elif dis["type"] == "PROB_DIVERGENCE":
        evidence.append(f"MODEL_DISAGREEMENT:PROB_DIVERGENCE:spread={dis['prob_spread']:.6f}")
    else:
        label = "ASTRO" if base_p_astro >= 0.5 else "RFI"
        evidence.append(f"MODEL_CONSENSUS:{label}:median_p_astro={base_p_astro:.6f}")

    shift = 0.0
    if attribution is not None:
        if attribution["attributed"]:
            best = attribution["candidates"][0]
            evidence.append(
                f"MORPHOLOGY_MATCH:{best['source_id']}:conf={best['confidence']:.6f}"
            )
            g_min, g_max = best["gain_range_db"]
            evidence.append(f"GAIN_RANGE:{best['source_id']}:[{g_min:.2f},{g_max:.2f}]dB")
            if best["sidelobe_entry_possible"]:
                evidence.append(f"SIDELOBE_ENTRY_POSSIBLE:{best['source_id']}")
                shift = RFI_SHIFT_FULL * best["confidence"]
            else:
                shift = RFI_SHIFT_WEAK * best["confidence"]
        else:
            evidence.append(f"UNATTRIBUTED:{attribution['unattributed_reason']}")

    fused_p_astro = min(0.99, max(0.01, base_p_astro - shift))
    final_label = "ASTRO" if fused_p_astro >= 0.5 else "RFI"
    confidence = abs(fused_p_astro - 0.5) + 0.5
    if dis["score"] >= threshold:
        confidence *= 1.0 - DISAGREEMENT_PENALTY * min(dis["score"], 1.0)
    return {
        "final_label": final_label,
        "fused_confidence": round(confidence, 6),
        "fused_p_astro": round(fused_p_astro, 6),
        "evidence": evidence,
    }
