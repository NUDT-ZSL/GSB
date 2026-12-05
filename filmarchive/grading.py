"""按分区阈值裁定归档/发布用途结论，并验证回退档位。"""

from . import config as C


def evaluate_purpose(zone_scores, purpose_thresholds):
    """返回是否合格及触发的具体分区阈值项。"""
    triggers = []
    for zone in C.GRADED_ZONES:
        rule = purpose_thresholds.rules[zone]
        score = zone_scores[zone]
        if score["min_psnr"] < rule.min_block_psnr:
            triggers.append(
                {
                    "zone": zone,
                    "zone_name": C.ZONE_NAMES[zone],
                    "metric": "min_block_psnr",
                    "threshold": rule.min_block_psnr,
                    "actual": score["min_psnr"],
                }
            )
        if score["mean_ssim"] < rule.min_block_ssim:
            triggers.append(
                {
                    "zone": zone,
                    "zone_name": C.ZONE_NAMES[zone],
                    "metric": "mean_block_ssim",
                    "threshold": rule.min_block_ssim,
                    "actual": score["mean_ssim"],
                }
            )
    return len(triggers) == 0, triggers


def _fallback_chain(candidates, candidate):
    """同格式下质量更高的候选（PNG 无损/ WebP 无损不参与有损回退）。"""
    same_format = [
        item
        for item in candidates
        if item.fmt == candidate.fmt and item.lossless == candidate.lossless
    ]
    same_format = sorted(same_format, key=lambda item: item.quality)
    index = next(
        (i for i, item in enumerate(same_format) if item.combo_id == candidate.combo_id),
        -1,
    )
    return list(reversed(same_format[index + 1 :]))


def grade_results(combo_results, candidates, threshold_config):
    """逐组合、逐用途分级并给出回退验证结论。"""
    threshold_config.validate()
    by_id = {result.candidate.combo_id: result for result in combo_results}
    graded = []

    for result in combo_results:
        entry = {
            "combo_id": result.candidate.combo_id,
            "label": result.candidate.as_label(),
            "format": result.candidate.fmt,
            "quality": result.candidate.quality,
            "lossless": bool(result.candidate.lossless),
            "payload_bytes": result.payload_bytes,
            "purposes": {},
        }
        for purpose, purpose_cfg in threshold_config.purposes.items():
            passed, triggers = evaluate_purpose(result.zone_scores, purpose_cfg)
            fallback = _verify_fallback(
                result.candidate,
                candidates,
                by_id,
                purpose_cfg,
                triggers,
            )
            entry["purposes"][purpose] = {
                "passed": passed,
                "triggers": triggers,
                "fallback": fallback,
            }
        graded.append(entry)

    for purpose in threshold_config.purposes:
        _assign_ranks(graded, purpose)
    return graded


def _verify_fallback(candidate, candidates, by_id, purpose_cfg, triggers):
    """对不合格组合验证同格式更高档位是否把触发分区拉回阈值内。"""
    if not triggers:
        return {"status": "not_needed", "fallback_combo": None, "verified": None}
    trigger_zones = {item["zone"] for item in triggers}
    for higher in _fallback_chain(candidates, candidate):
        candidate_result = by_id[higher.combo_id]
        fallback_ok = True
        verified = []
        for zone in trigger_zones:
            rule = purpose_cfg.rules[zone]
            score = candidate_result.zone_scores[zone]
            psnr_ok = score["min_psnr"] >= rule.min_block_psnr
            ssim_ok = score["mean_ssim"] >= rule.min_block_ssim
            verified.append(
                {
                    "zone_name": C.ZONE_NAMES[zone],
                    "min_psnr": score["min_psnr"],
                    "mean_ssim": score["mean_ssim"],
                    "psnr_ok": psnr_ok,
                    "ssim_ok": ssim_ok,
                }
            )
            fallback_ok = fallback_ok and psnr_ok and ssim_ok
        if fallback_ok:
            return {
                "status": "fallback_available",
                "fallback_combo": higher.combo_id,
                "verified": verified,
            }
    return {"status": "no_fallback_available", "fallback_combo": None, "verified": None}


def _assign_ranks(graded, purpose):
    """合格组合排名：归档看最差分区 PSNR，发布看编码体积。"""
    eligible = [entry for entry in graded if entry["purposes"][purpose]["passed"]]
    eligible.sort(
        key=lambda entry: (
            -entry["payload_bytes"] if purpose == "archive" else entry["payload_bytes"]
        )
    )
    for entry in graded:
        entry["purposes"][purpose]["rank"] = "rejected"
        entry["purposes"][purpose]["reject_reason"] = _reject_reason(
            entry["purposes"][purpose]["triggers"]
        )
    if not eligible:
        return
    best = eligible[0]["combo_id"]
    second = eligible[1]["combo_id"] if len(eligible) > 1 else None
    for entry in eligible:
        if entry["combo_id"] == best:
            entry["purposes"][purpose]["rank"] = "preferred"
        elif entry["combo_id"] == second:
            entry["purposes"][purpose]["rank"] = "second"
        else:
            entry["purposes"][purpose]["rank"] = "qualified"


def _reject_reason(triggers):
    if not triggers:
        return None
    parts = [
        "%s.%s=%.3f<阈值%.3f"
        % (item["zone_name"], item["metric"], item["actual"], item["threshold"])
        for item in triggers
    ]
    return "; ".join(parts)
