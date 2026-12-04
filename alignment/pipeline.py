"""对齐流水线：事件检测、配对、时钟拟合、校正时间线与局部重算。"""
from .clockfit import (build_out_of_tolerance, correct_vib_time,
                       fit_clock_model, residual_stats)
from .detect import detect_vib_events, detect_video_events
from .pair import estimate_coarse_offset, pair_events


def detect_all(sample, cfg):
    """按配置对两路数据做事件检测。"""
    meta = sample["meta"]
    vib_events = detect_vib_events(
        sample["accel"]["xyz"],
        meta["accel"]["sample_rate_hz"],
        meta["accel"]["start_time_ms"],
        cfg["accel"]["threshold"],
        cfg["accel"]["min_interval_ms"],
    )
    video_events = detect_video_events(
        sample["frames"]["brightness"],
        sample["frames"]["motion"],
        meta["video"]["fps"],
        meta["video"]["start_time_ms"],
        cfg["video"]["brightness_diff_threshold"],
        cfg["video"]["motion_threshold"],
        cfg["video"]["max_keep_per_run"],
        cfg["video"]["motion_weight"],
    )
    return vib_events, video_events


def apply_start_revision(events, device, revision):
    """按启动时刻修订平移指定设备的事件时刻，返回 (事件, 受影响下标)。"""
    if not revision or revision.get("device") != device:
        return events, set()
    delta = revision["new_start_time_ms"] - revision["old_start_time_ms"]
    effective_from = revision.get("effective_from_ms")
    shifted = []
    affected = set()
    for idx, event in enumerate(events):
        if effective_from is None or event["time_ms"] >= effective_from:
            event = dict(event, time_ms=event["time_ms"] + delta)
            affected.add(idx)
        shifted.append(event)
    return shifted, affected


def build_timeline(pairs, vib_by_id, vid_by_id, model, keep_set):
    """展开逐事件校正时刻，并检查校正时刻随采样序号单调不减。"""
    timeline = []
    warnings = []
    prev_vib = None
    prev_vid = None
    for seq, pair in enumerate(pairs, start=1):
        corrected_vib = correct_vib_time(pair["vib_time_ms"],
                                         model["offset_ms"],
                                         model["drift"])
        corrected_vid = int(pair["video_time_ms"])
        entry = {
            "pair_seq": seq,
            "pair_id": pair["pair_id"],
            "vib_event_id": pair["vib_event_id"],
            "video_event_id": pair["video_event_id"],
            "vib_sample_idx": vib_by_id[pair["vib_event_id"]]["sample_idx"],
            "video_frame_idx": vid_by_id[pair["video_event_id"]]["frame_idx"],
            "vib_time_ms": pair["vib_time_ms"],
            "video_time_ms": pair["video_time_ms"],
            "corrected_vib_ms": corrected_vib,
            "corrected_video_ms": corrected_vid,
            "residual_ms": corrected_vib - corrected_vid,
            "inlier": (seq - 1) in keep_set,
        }
        if prev_vib is not None and corrected_vib < prev_vib:
            warnings.append({
                "pair_id": pair["pair_id"],
                "device": "accel",
                "message": "校正后振动时刻不再单调不减",
                "previous_ms": prev_vib,
                "current_ms": corrected_vib,
            })
        if prev_vid is not None and corrected_vid < prev_vid:
            warnings.append({
                "pair_id": pair["pair_id"],
                "device": "video",
                "message": "校正后画面时刻不再单调不减",
                "previous_ms": prev_vid,
                "current_ms": corrected_vid,
            })
        prev_vib = corrected_vib
        prev_vid = corrected_vid
        timeline.append(entry)
    return timeline, warnings


def run(sample, cfg, revision=None):
    """执行完整对齐流程，返回确定性结果字典。"""
    vib_events, video_events = detect_all(sample, cfg)
    vib_events, affected_vib = apply_start_revision(
        vib_events, "accel", revision)
    video_events, affected_vid = apply_start_revision(
        video_events, "video", revision)
    pair_cfg = cfg["pairing"]
    coarse = estimate_coarse_offset(
        [e["time_ms"] for e in vib_events],
        [e["time_ms"] for e in video_events],
        pair_cfg["coarse_search_ms"],
        pair_cfg["coarse_bin_ms"],
    )
    pairs, unmatched_vib, unmatched_video = pair_events(
        vib_events, video_events, coarse,
        pair_cfg["window_ms"], pair_cfg["weight_peak"],
        pair_cfg["weight_diff"])
    model = fit_clock_model(pairs, cfg["fit"]["mad_k"],
                            cfg["fit"]["mad_floor_ms"])
    keep_set = set(model["keep"])
    vib_by_id = {e["event_id"]: e for e in vib_events}
    vid_by_id = {e["event_id"]: e for e in video_events}
    timeline, warnings = build_timeline(pairs, vib_by_id, vid_by_id,
                                        model, keep_set)
    outliers = []
    for idx in model["drop"]:
        entry = dict(timeline[idx])
        entry["observation_ms"] = pairs[idx]["observation_ms"]
        outliers.append(entry)
    inlier_residuals = [t["residual_ms"] for t in timeline if t["inlier"]]
    stats = residual_stats(inlier_residuals) if inlier_residuals else None
    out_of_tolerance = build_out_of_tolerance(
        timeline, cfg["residual"]["tolerance_ms"])
    result = {
        "segment_id": sample["meta"]["segment_id"],
        "summary": {
            "offset_ms": round(model["offset_ms"], 3),
            "drift_ppm": round(model["drift_ppm"], 3),
            "coarse_offset_ms": round(coarse, 3),
            "vib_event_count": len(vib_events),
            "video_event_count": len(video_events),
            "pair_count": len(pairs),
            "inlier_count": len(model["keep"]),
            "outlier_count": len(model["drop"]),
            "unmatched_vib_count": len(unmatched_vib),
            "unmatched_video_count": len(unmatched_video),
        },
        "clock_model": {
            "offset_ms": round(model["offset_ms"], 6),
            "drift_ppm": round(model["drift_ppm"], 6),
            "mad_ms": model["mad_ms"],
            "reject_limit_ms": model["reject_limit_ms"],
            "time_base": "video_clock",
            "formula": "t_unified = (t_vib - offset_ms) / (1 + drift_ppm * 1e-6)",
        },
        "vib_events": vib_events,
        "video_events": video_events,
        "pairs": pairs,
        "outliers": outliers,
        "unmatched": {"vib": unmatched_vib, "video": unmatched_video},
        "residuals": stats,
        "out_of_tolerance": out_of_tolerance,
        "timeline": timeline,
        "monotonicity_warnings": warnings,
    }
    if revision:
        result["start_time_revision"] = revision
        result["_affected"] = {"accel": affected_vib, "video": affected_vid}
    return result


def local_recompute(sample, cfg, revision):
    """启动时刻修订后的局部重算，并与全量重算逐事件比对。"""
    # 仅对修订设备受影响事件所覆盖的片段区间重新拟合时钟模型；
    # 全量重算对整段重新执行完整流程；两者在共有配对上比较残差。
    full = run(sample, cfg, revision=revision)
    affected = full.pop("_affected")
    device = revision["device"]
    affected_ids = set()
    events = full["vib_events"] if device == "accel" else full["video_events"]
    id_key = "vib_event_id" if device == "accel" else "video_event_id"
    for idx in sorted(affected[device]):
        affected_ids.add(events[idx]["event_id"])
    local_pairs = [p for p in full["pairs"] if p[id_key] in affected_ids]
    local_model = fit_clock_model(local_pairs, cfg["fit"]["mad_k"],
                                  cfg["fit"]["mad_floor_ms"])
    full_model = {
        "offset_ms": full["clock_model"]["offset_ms"],
        "drift": full["clock_model"]["drift_ppm"] * 1e-6,
    }
    compared = 0
    divergent = []
    for pair in local_pairs:
        local_corr = correct_vib_time(pair["vib_time_ms"],
                                      local_model["offset_ms"],
                                      local_model["drift"])
        full_corr = correct_vib_time(pair["vib_time_ms"],
                                     full_model["offset_ms"],
                                     full_model["drift"])
        local_resid = local_corr - pair["video_time_ms"]
        full_resid = full_corr - pair["video_time_ms"]
        compared += 1
        if local_resid != full_resid:
            divergent.append({
                "pair_id": pair["pair_id"],
                "vib_event_id": pair["vib_event_id"],
                "video_event_id": pair["video_event_id"],
                "vib_time_ms": pair["vib_time_ms"],
                "video_time_ms": pair["video_time_ms"],
                "observation_ms": pair["observation_ms"],
                "local_residual_ms": local_resid,
                "full_residual_ms": full_resid,
            })
    if local_pairs:
        interval = {
            "start_unified_ms": min(p["video_time_ms"]
                                    for p in local_pairs),
            "end_unified_ms": max(p["video_time_ms"]
                                  for p in local_pairs),
            "pair_count": len(local_pairs),
        }
    else:
        interval = {"start_unified_ms": None, "end_unified_ms": None,
                    "pair_count": 0}
    local_result = {
        "revision": revision,
        "affected_interval": interval,
        "local_model": {
            "offset_ms": round(local_model["offset_ms"], 6),
            "drift_ppm": round(local_model["drift_ppm"], 6),
            "pair_count": len(local_pairs),
            "outlier_count": len(local_model["drop"]),
        },
        "full_model": {
            "offset_ms": full["clock_model"]["offset_ms"],
            "drift_ppm": full["clock_model"]["drift_ppm"],
            "pair_count": full["summary"]["pair_count"],
        },
        "comparison": {
            "compared_pairs": compared,
            "divergent_pairs": len(divergent),
            "consistent": not divergent,
            "first_divergence": divergent[0] if divergent else None,
            "divergences": divergent,
        },
    }
    return full, local_result
