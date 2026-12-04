from .utils import clamp, safe_div


DEFAULT_WEIGHTS = {
    "tool": 0.34,
    "contact": 0.22,
    "hand": 0.15,
    "visibility": 0.15,
    "interaction": 0.07,
    "workpiece": 0.04,
    "histogram": 0.03,
}


def _component(deviation, weight):
    deviation = clamp(deviation)
    return {
        "deviation": round(deviation, 6),
        "weight": float(weight),
        "cost": round(deviation * weight, 6),
    }


def stage_evidence(stage):
    summary = stage["feature_summary"]
    return {
        "dominant_tool": summary.get("dominant_tool"),
        "hand_present_ratio": round(float(summary.get("hand_present_ratio", 0.0)), 6),
        "contact_level": int(summary.get("contact_level", 0)),
        "contact_ratio_mean": round(float(summary.get("contact_ratio_mean", 0.0)), 6),
        "tool_visible_ratio_mean": round(float(summary.get("tool_visible_ratio_mean", 0.0)), 6),
        "interaction_strength_mean": round(float(summary.get("interaction_strength_mean", 0.0)), 6),
        "histogram_match_mean": round(float(summary.get("histogram_match_mean", 0.0)), 6),
    }


def match_stage_to_step(stage, step, weights=None, contact_threshold=0.08):
    weights = weights or DEFAULT_WEIGHTS
    evidence = stage_evidence(stage)
    criteria = step["criteria"]

    tool_deviation = 0.0 if evidence["dominant_tool"] == criteria["tool_category"] else 1.0
    contact_deviation = abs(evidence["contact_level"] - int(criteria["contact_level"])) / 2.0
    actual_hand = evidence["hand_present_ratio"] >= 0.5
    hand_deviation = 0.0 if actual_hand == bool(criteria["hand_required"]) else 1.0
    min_visibility = float(criteria["min_tool_visible_ratio"])
    visibility_deviation = clamp(
        safe_div(max(0.0, min_visibility - evidence["tool_visible_ratio_mean"]), max(0.05, min_visibility))
    )
    min_interaction = float(criteria["min_interaction_strength"])
    interaction_deviation = clamp(
        safe_div(
            max(0.0, min_interaction - evidence["interaction_strength_mean"]),
            max(0.10, min_interaction),
        )
    )
    actual_workpiece_contact = evidence["contact_ratio_mean"] >= contact_threshold
    required_workpiece_contact = bool(criteria["workpiece_contact_required"])
    workpiece_deviation = 0.0 if actual_workpiece_contact == required_workpiece_contact else 1.0
    histogram_deviation = clamp(1.0 - evidence["histogram_match_mean"])

    components = {
        "tool": _component(tool_deviation, weights["tool"]),
        "contact": _component(contact_deviation, weights["contact"]),
        "hand": _component(hand_deviation, weights["hand"]),
        "visibility": _component(visibility_deviation, weights["visibility"]),
        "interaction": _component(interaction_deviation, weights["interaction"]),
        "workpiece": _component(workpiece_deviation, weights["workpiece"]),
        "histogram": _component(histogram_deviation, weights["histogram"]),
    }
    total = clamp(sum(item["cost"] for item in components.values()))
    return {
        "components": components,
        "total": round(total, 6),
        "feature_match_strength": round(1.0 - total, 6),
    }


def _transition(source_step, target_step, template, costs):
    if source_step is None:
        return {
            "type": "start",
            "components": {"jump": 0.0, "undeclared": 0.0},
            "total": 0.0,
            "undeclared": False,
            "skipped_steps": [],
        }
    if source_step == target_step:
        return {
            "type": "repeat",
            "components": {"jump": float(costs["repeat"]), "undeclared": 0.0},
            "total": float(costs["repeat"]),
            "undeclared": False,
            "skipped_steps": [],
        }
    ordered_steps = template["step_numbers"]
    source_index = ordered_steps.index(source_step)
    target_index = ordered_steps.index(target_step)
    if target_index < source_index:
        return {
            "type": "backward",
            "components": {"jump": float(costs["backward"]), "undeclared": 0.0},
            "total": float(costs["backward"]),
            "undeclared": False,
            "skipped_steps": [],
        }

    skipped = ordered_steps[source_index + 1 : target_index]
    declared = target_step in template["transitions"].get(source_step, [])
    if declared:
        total = float(costs["next"])
        transition_type = "next" if not skipped else "declared_jump"
        jump_component = 0.0
        undeclared_component = 0.0
    elif skipped:
        total = float(costs["skip"])
        transition_type = "skip"
        jump_component = float(costs["skip"])
        undeclared_component = 0.0
    else:
        total = float(costs["undeclared"])
        transition_type = "undeclared"
        jump_component = 0.0
        undeclared_component = float(costs["undeclared"])
    return {
        "type": transition_type,
        "components": {
            "jump": round(jump_component, 6),
            "undeclared": round(undeclared_component, 6),
        },
        "total": round(total, 6),
        "undeclared": not declared,
        "skipped_steps": list(skipped),
    }


def align_stages(stages, template, config):
    alignment_config = config.get("alignment", {})
    weights = alignment_config.get("weights", DEFAULT_WEIGHTS)
    costs = alignment_config.get(
        "transition_cost",
        {
            "start": 0.0,
            "next": 0.0,
            "backward": 0.08,
            "skip": 0.13,
            "undeclared": 0.18,
            "repeat": 0.06,
        },
    )
    contact_threshold = config.get("detection", {}).get("contact_level_thresholds", [0.08, 0.30])[0]
    step_numbers = template["step_numbers"]
    step_by_no = template["step_by_no"]
    stage_count = len(stages)
    step_count = len(step_numbers)
    if stage_count == 0:
        return {
            "path": [],
            "path_string": "",
            "cumulative_cost": 0.0,
            "cumulative_match_cost": 0.0,
            "cumulative_transition_cost": 0.0,
            "mapped_steps": [],
            "missing_steps": list(step_numbers),
            "step_stage_map": {},
        }

    matrix = [[None for _ in range(step_count)] for _ in range(stage_count)]
    back = [[None for _ in range(step_count)] for _ in range(stage_count)]

    for stage_index, stage in enumerate(stages):
        for target_index, target_step in enumerate(step_numbers):
            match = match_stage_to_step(
                stage, step_by_no[target_step], weights, contact_threshold
            )
            if stage_index == 0:
                transition = _transition(None, target_step, template, costs)
                candidate_total = match["total"] + transition["total"]
                best = (candidate_total, None, target_index, match, transition)
            else:
                candidates = []
                for source_index, source_step in enumerate(step_numbers):
                    previous = matrix[stage_index - 1][source_index]
                    if previous is None:
                        continue
                    transition = _transition(source_step, target_step, template, costs)
                    total = previous["total_cost"] + match["total"] + transition["total"]
                    candidates.append(
                        (
                            round(total, 12),
                            source_index,
                            target_index,
                            match,
                            transition,
                        )
                    )
                if not candidates:
                    continue
                best = min(candidates, key=lambda item: (item[0], item[1], item[2]))
            total_cost, previous_index, current_index, match, transition = best
            matrix[stage_index][target_index] = {
                "total_cost": float(total_cost),
                "previous_index": None if stage_index == 0 else previous_index,
                "match": match,
                "transition": transition,
                "step_no": target_step,
            }

    last_candidates = [
        (state["total_cost"], target_index)
        for target_index, state in enumerate(matrix[-1])
        if state is not None
    ]
    if not last_candidates:
        raise RuntimeError("阶段序列无法与模板形成对齐路径")
    _, final_index = min(last_candidates)
    chosen = []
    target_index = final_index
    for stage_index in range(stage_count - 1, -1, -1):
        state = matrix[stage_index][target_index]
        chosen.append((stage_index, target_index, state))
        previous_index = state["previous_index"]
        if stage_index > 0 and previous_index is None:
            raise RuntimeError("对齐回溯缺失前驱")
        target_index = previous_index
    chosen.reverse()

    path = []
    cumulative_match = 0.0
    cumulative_transition = 0.0
    previous_step_no = None
    for path_position, (stage_index, target_index, state) in enumerate(chosen):
        step_no = step_numbers[target_index]
        stage = stages[stage_index]
        cumulative_match += state["match"]["total"]
        cumulative_transition += state["transition"]["total"]
        cumulative = cumulative_match + cumulative_transition
        entry = {
            "path_position": path_position,
            "stage_index": int(stage_index),
            "stage_start_frame": int(stage["start_frame"]),
            "stage_end_frame": int(stage["end_frame"]),
            "stage_start_time_sec": float(stage["start_time_sec"]),
            "stage_end_time_sec": float(stage["end_time_sec"]),
            "step_no": int(step_no),
            "step_name": step_by_no[step_no]["name"],
            "previous_step_no": previous_step_no,
            "evidence": stage_evidence(stage),
            "match": state["match"],
            "transition": state["transition"],
            "cumulative_cost": round(cumulative, 6),
        }
        path.append(entry)
        previous_step_no = step_no

    mapped_steps = sorted(set(item["step_no"] for item in path))
    missing_steps = [step_no for step_no in step_numbers if step_no not in mapped_steps]
    mapping = {}
    for entry in path:
        mapping.setdefault(str(entry["step_no"]), []).append(entry["stage_index"])
    aligned = {
        "path": path,
        "path_string": " → ".join(
            f"S{entry['stage_index']}:{entry['step_no']}" for entry in path
        ),
        "cumulative_cost": round(cumulative_match + cumulative_transition, 6),
        "cumulative_match_cost": round(cumulative_match, 6),
        "cumulative_transition_cost": round(cumulative_transition, 6),
        "mapped_steps": mapped_steps,
        "missing_steps": missing_steps,
        "step_stage_map": mapping,
    }
    return aligned


def attach_alignment(stages, alignment):
    by_stage = {entry["stage_index"]: entry for entry in alignment["path"]}
    for stage in stages:
        stage["aligned_step_no"] = by_stage.get(stage["stage_index"], {}).get("step_no")
        stage["alignment"] = by_stage.get(stage["stage_index"])
    return stages
