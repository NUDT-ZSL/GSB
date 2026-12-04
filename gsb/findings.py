from .utils import clamp, safe_div


def _visibility_quality(entry):
    return clamp(float(entry.get("evidence", {}).get("tool_visible_ratio_mean", 0.0)))


def _alignment_certainty(entries, review_cost_threshold):
    if not entries:
        return 0.0
    costs = [float(entry.get("match", {}).get("total", 0.0)) for entry in entries]
    average = sum(costs) / len(costs)
    return clamp(1.0 - average / max(1e-6, 2.0 * review_cost_threshold))


def _transition_certainty(cost):
    return clamp(1.0 - float(cost) / 0.50)


def _feature_match(entries):
    if not entries:
        return 0.0
    return safe_div(
        sum(float(entry.get("match", {}).get("feature_match_strength", 0.0)) for entry in entries),
        len(entries),
    )


def _confidence_components(entries, transition_cost, review_cost_threshold, visibility_threshold):
    feature = _feature_match(entries)
    visibility_raw = safe_div(sum(_visibility_quality(entry) for entry in entries), len(entries))
    visibility = clamp(visibility_raw / max(1e-6, visibility_threshold))
    alignment = _alignment_certainty(entries, review_cost_threshold)
    transition = _transition_certainty(transition_cost)
    return {
        "feature_match": round(feature, 6),
        "visibility": round(visibility, 6),
        "alignment_certainty": round(alignment, 6),
        "transition_cost": round(float(transition_cost), 6),
        "transition_certainty": round(transition, 6),
    }, feature, visibility_raw, alignment, transition


def _omission_confidence(
    entries, transition_cost, weights, review_cost_threshold, visibility_threshold
):
    components, feature, visibility_raw, alignment, transition = _confidence_components(
        entries, transition_cost, review_cost_threshold, visibility_threshold
    )
    confidence = (
        weights.get("feature_match", 0.30) * feature
        + weights.get("visibility", 0.25) * clamp(visibility_raw)
        + weights.get("alignment_certainty", 0.25) * alignment
        + weights.get("transition_certainty", 0.20) * transition
    )
    return clamp(confidence), components


def _bracket_for_missing(missing_step, path):
    right_index = None
    for index, entry in enumerate(path):
        if entry["step_no"] >= missing_step:
            right_index = index
            break
    if right_index is None:
        right_index = len(path) - 1
    right = path[right_index]
    left = path[right_index - 1] if right_index > 0 else right
    return left, right


def _review_ids_for_span(clips, start_frame, end_frame):
    return sorted(
        {
            clip["clip_id"]
            for clip in clips
            if clip["start_frame"] <= end_frame and clip["end_frame"] >= start_frame
        }
    )


def derive_findings(alignment, stages, template, review_clips, config, fps):
    finding_config = config.get("findings", {})
    review_config = config.get("review", {})
    low_confidence_threshold = float(finding_config.get("low_confidence_threshold", 0.62))
    review_cost_threshold = float(
        config.get("alignment", {}).get("review_cost_threshold", 0.22)
    )
    visibility_threshold = float(
        finding_config.get(
            "visibility_review_threshold",
            review_config.get("tool_visibility_threshold", 0.45),
        )
    )
    omission_weights = finding_config.get(
        "omission_weights",
        {
            "feature_match": 0.30,
            "visibility": 0.25,
            "alignment_certainty": 0.25,
            "transition_certainty": 0.20,
        },
    )
    path = alignment["path"]
    omissions = []
    inversions = []
    rollbacks = []

    for missing_step in alignment["missing_steps"]:
        left, right = _bracket_for_missing(missing_step, path)
        bracketing_entries = [left] if left is right else [left, right]
        transition_cost = float(right.get("transition", {}).get("total", 0.0))
        confidence, components = _omission_confidence(
            bracketing_entries,
            transition_cost,
            omission_weights,
            review_cost_threshold,
            visibility_threshold,
        )
        start_frame = int(left["stage_start_frame"])
        end_frame = int(right["stage_end_frame"])
        review_ids = _review_ids_for_span(review_clips, start_frame, end_frame)
        reasons = []
        if confidence < low_confidence_threshold:
            reasons.append("低置信度：阶段特征、可见比例或对齐代价不足")
            status = "uncertain_missing"
        else:
            status = "omitted"
        if review_ids:
            reasons.append("遗漏判定落入人工复核区间")
        minimum_visibility = min(
            _visibility_quality(entry) for entry in bracketing_entries
        )
        if review_ids and minimum_visibility < visibility_threshold and status == "omitted":
            status = "uncertain_missing"
            reasons.append("复核区间内工具可见比例持续偏低，不能直接确认遗漏")
        omitted = {
            "finding_id": f"O{len(omissions) + 1:02d}",
            "kind": "omission",
            "step_no": int(missing_step),
            "step_name": template["step_by_no"][missing_step]["name"],
            "status": status,
            "low_confidence": status == "uncertain_missing",
            "confidence": round(confidence, 6),
            "confidence_components": components,
            "downgrade_reasons": reasons,
            "in_review": bool(review_ids),
            "review_clip_ids": review_ids,
            "bracketing_stages": {
                "left_stage_index": int(left["stage_index"]),
                "left_step_no": int(left["step_no"]),
                "right_stage_index": int(right["stage_index"]),
                "right_step_no": int(right["step_no"]),
                "start_frame": start_frame,
                "end_frame": end_frame,
            },
        }
        omissions.append(omitted)

    seen_steps = set()
    for index, entry in enumerate(path):
        if index == 0:
            seen_steps.add(entry["step_no"])
            continue
        previous = path[index - 1]
        if entry["step_no"] < previous["step_no"]:
            previous_occurrences = [
                earlier
                for earlier in path[:index]
                if earlier["step_no"] == entry["step_no"]
            ]
            entries = [previous, entry]
            transition_cost = float(entry["transition"]["total"])
            components, feature, visibility_raw, alignment, transition = _confidence_components(
                entries, transition_cost, review_cost_threshold, visibility_threshold
            )
            confidence = clamp(
                0.35 * feature
                + 0.25 * clamp(visibility_raw)
                + 0.25 * alignment
                + 0.15 * transition
            )
            start_frame = int(previous["stage_start_frame"])
            end_frame = int(entry["stage_end_frame"])
            review_ids = _review_ids_for_span(review_clips, start_frame, end_frame)
            if not previous_occurrences:
                inversions.append(
                    {
                        "finding_id": f"I{len(inversions) + 1:02d}",
                        "kind": "inversion",
                        "position_pair": [
                            int(previous["step_no"]),
                            int(entry["step_no"]),
                        ],
                        "stage_indices": [
                            int(previous["stage_index"]),
                            int(entry["stage_index"]),
                        ],
                        "start_frame": start_frame,
                        "end_frame": end_frame,
                        "confidence": round(confidence, 6),
                        "confidence_components": components,
                        "status": "detected",
                        "in_review": bool(review_ids),
                        "review_clip_ids": review_ids,
                    }
                )
            else:
                previous_occurrence = previous_occurrences[-1]
                resume = None
                for later in path[index + 1 :]:
                    if later["step_no"] == previous["step_no"]:
                        resume = later
                        break
                interval_end = int(resume["stage_end_frame"]) if resume else end_frame
                interval_review = _review_ids_for_span(
                    review_clips, start_frame, interval_end
                )
                rollbacks.append(
                    {
                        "finding_id": f"B{len(rollbacks) + 1:02d}",
                        "kind": "rollback",
                        "from_step": int(previous["step_no"]),
                        "to_step": int(entry["step_no"]),
                        "previous_occurrence_stage_index": int(
                            previous_occurrence["stage_index"]
                        ),
                        "repeat_stage_index": int(entry["stage_index"]),
                        "start_frame": start_frame,
                        "end_frame": interval_end,
                        "start_time_sec": float(previous["stage_start_time_sec"]),
                        "end_time_sec": round(float(interval_end) / float(fps), 6),
                        "confidence": round(confidence, 6),
                        "confidence_components": components,
                        "status": "detected",
                        "in_review": bool(interval_review),
                        "review_clip_ids": interval_review,
                    }
                )
        seen_steps.add(entry["step_no"])

    return {"omissions": omissions, "inversions": inversions, "rollbacks": rollbacks}
