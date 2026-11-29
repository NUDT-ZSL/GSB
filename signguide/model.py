from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any


PROJECT_SCHEMA = "signguide.project.v1"


class ProjectValidationError(ValueError):
    """Raised when an engineering project violates the local schema."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ProjectValidationError(message)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _validate_vec(value: Any, length: int, label: str) -> None:
    _require(isinstance(value, list) and len(value) == length, f"{label} must be a list of {length} numbers")
    _require(all(_is_number(item) for item in value), f"{label} contains a non-finite or non-numeric value")


def _validate_keyframes(keyframes: Any, label: str) -> None:
    _require(isinstance(keyframes, list) and keyframes, f"{label} must be a non-empty list")
    previous = -1
    for index, keyframe in enumerate(keyframes):
        _require(isinstance(keyframe, dict), f"{label}[{index}] must be an object")
        frame = keyframe.get("frame")
        _require(isinstance(frame, int) and not isinstance(frame, bool) and frame >= 0, f"{label}[{index}].frame is invalid")
        _require(frame > previous, f"{label} frames must be strictly increasing")
        previous = frame


def validate_project(project: dict[str, Any]) -> None:
    _require(isinstance(project, dict), "project must be an object")
    _require(project.get("schema") == PROJECT_SCHEMA, f"schema must be {PROJECT_SCHEMA}")
    _require(isinstance(project.get("project_id"), str) and project["project_id"], "project_id is required")
    _require(isinstance(project.get("version"), int) and project["version"] > 0, "version must be a positive integer")
    _require(_is_number(project.get("fps")) and project["fps"] > 0, "fps must be positive")

    settings = project.get("timing")
    _require(isinstance(settings, dict), "timing is required")
    _require(_is_number(settings.get("chars_per_second")) and settings["chars_per_second"] > 0, "timing.chars_per_second must be positive")
    _require(isinstance(settings.get("min_sentence_frames"), int) and settings["min_sentence_frames"] > 0, "timing.min_sentence_frames must be positive")
    _require(isinstance(settings.get("default_transition_frames"), int) and settings["default_transition_frames"] >= 0, "timing.default_transition_frames must be non-negative")

    policy = project.get("race_policy")
    _require(isinstance(policy, dict), "race_policy is required")
    _require(policy.get("winner") in {"subtitle", "hotspot"}, "race_policy.winner must be subtitle or hotspot")
    _require(isinstance(policy.get("declaration"), str) and policy["declaration"], "race_policy.declaration is required")

    sentences = project.get("sentences")
    _require(isinstance(sentences, list) and sentences, "sentences must be a non-empty list")
    sentence_ids: set[str] = set()
    for index, sentence in enumerate(sentences):
        _require(isinstance(sentence, dict), f"sentences[{index}] must be an object")
        sentence_id = sentence.get("id")
        _require(isinstance(sentence_id, str) and sentence_id, f"sentences[{index}].id is required")
        _require(sentence_id not in sentence_ids, f"duplicate sentence id: {sentence_id}")
        sentence_ids.add(sentence_id)
        _require(isinstance(sentence.get("translation"), str) and sentence["translation"], f"{sentence_id}.translation is required")
        _require(_is_number(sentence.get("rhythm_weight")) and sentence["rhythm_weight"] > 0, f"{sentence_id}.rhythm_weight must be positive")
        if "duration_frames" in sentence:
            _require(isinstance(sentence["duration_frames"], int) and sentence["duration_frames"] > 0, f"{sentence_id}.duration_frames is invalid")
        subtitle = sentence.get("subtitle")
        _require(isinstance(subtitle, dict), f"{sentence_id}.subtitle is required")
        _require(isinstance(subtitle.get("event_id"), str) and subtitle["event_id"], f"{sentence_id}.subtitle.event_id is required")
        _require(isinstance(subtitle.get("text"), str) and subtitle["text"], f"{sentence_id}.subtitle.text is required")
        _validate_anchor(subtitle.get("anchor"), f"{sentence_id}.subtitle.anchor")
        transition = sentence.get("transition_after")
        if transition is not None:
            _require(isinstance(transition, dict), f"{sentence_id}.transition_after must be an object")
            _require(isinstance(transition.get("frames"), int) and transition["frames"] >= 0, f"{sentence_id}.transition_after.frames is invalid")
            if transition.get("target") is not None:
                _require(isinstance(transition["target"], str), f"{sentence_id}.transition_after.target must be a string")

    hotspots = project.get("hotspots", [])
    _require(isinstance(hotspots, list), "hotspots must be a list")
    hotspot_ids: set[str] = set()
    for index, hotspot in enumerate(hotspots):
        _require(isinstance(hotspot, dict), f"hotspots[{index}] must be an object")
        hotspot_id = hotspot.get("id")
        _require(isinstance(hotspot_id, str) and hotspot_id, f"hotspots[{index}].id is required")
        _require(hotspot_id not in hotspot_ids, f"duplicate hotspot id: {hotspot_id}")
        hotspot_ids.add(hotspot_id)
        _require(hotspot.get("sentence_id") in sentence_ids, f"{hotspot_id}.sentence_id is unknown")
        _validate_anchor(hotspot.get("anchor"), f"{hotspot_id}.anchor")
        polygon = hotspot.get("polygon")
        _require(isinstance(polygon, list) and len(polygon) >= 3, f"{hotspot_id}.polygon needs at least 3 points")
        for point_index, point in enumerate(polygon):
            _validate_vec(point, 2, f"{hotspot_id}.polygon[{point_index}]")
        if "jump_to" in hotspot:
            _require(hotspot["jump_to"] in sentence_ids, f"{hotspot_id}.jump_to is unknown")
        if "race_priority" in hotspot:
            _require(isinstance(hotspot["race_priority"], int), f"{hotspot_id}.race_priority must be an integer")
    for hotspot in hotspots:
        if hotspot.get("jump_to") is not None:
            _require(hotspot["jump_to"] in sentence_ids, f"{hotspot['id']}.jump_to is unknown")
    for sentence in sentences:
        transition = sentence.get("transition_after")
        if transition is not None and transition.get("target") is not None:
            _require(transition["target"] in sentence_ids, f"{sentence['id']}.transition_after.target is unknown")

    skeleton = project.get("skeleton")
    _require(isinstance(skeleton, dict), "skeleton is required")
    joints = skeleton.get("joints")
    _require(isinstance(joints, list) and joints, "skeleton.joints must be a non-empty list")
    joint_names: set[str] = set()
    for index, joint in enumerate(joints):
        _require(isinstance(joint, dict), f"skeleton.joints[{index}] must be an object")
        name = joint.get("name")
        _require(isinstance(name, str) and name, f"skeleton.joints[{index}].name is required")
        _require(name not in joint_names, f"duplicate joint: {name}")
        joint_names.add(name)
        _validate_vec(joint.get("offset"), 3, f"{name}.offset")
        if joint.get("parent") is not None:
            _require(isinstance(joint["parent"], str), f"{name}.parent must be a joint name or null")
        if "rest_rotation" in joint:
            _validate_vec(joint["rest_rotation"], 4, f"{name}.rest_rotation")
    roots = [joint["name"] for joint in joints if joint.get("parent") is None]
    _require(len(roots) == 1, "skeleton must contain exactly one root joint")
    for joint in joints:
        parent = joint.get("parent")
        if parent is not None:
            _require(parent in joint_names, f"{joint['name']}.parent is unknown")
    _require(skeleton.get("root") == roots[0], "skeleton.root must name the root joint")

    root_keys = skeleton.get("root_translation_keyframes")
    _validate_keyframes(root_keys, "skeleton.root_translation_keyframes")
    for index, keyframe in enumerate(root_keys):
        _validate_vec(keyframe.get("value"), 3, f"skeleton.root_translation_keyframes[{index}].value")

    rotations = skeleton.get("rotation_keyframes")
    _require(isinstance(rotations, dict), "skeleton.rotation_keyframes must be an object")
    for joint_name in joint_names:
        _require(joint_name in rotations, f"missing rotation keyframes for joint: {joint_name}")
        _validate_keyframes(rotations[joint_name], f"rotation_keyframes.{joint_name}")
        for index, keyframe in enumerate(rotations[joint_name]):
            _validate_vec(keyframe.get("value"), 4, f"rotation_keyframes.{joint_name}[{index}].value")
            norm = math.sqrt(sum(float(component) ** 2 for component in keyframe["value"]))
            _require(abs(norm - 1.0) <= 1e-6, f"rotation_keyframes.{joint_name}[{index}] must be unit length")

    reach = project.get("reach")
    _require(isinstance(reach, dict), "reach is required")
    _require(_is_number(reach.get("root_limit")) and reach["root_limit"] >= 0, "reach.root_limit is invalid")
    _validate_vec(reach.get("root_origin"), 3, "reach.root_origin")
    for arm_name in ("left", "right"):
        arm = reach.get(arm_name)
        _require(isinstance(arm, dict), f"reach.{arm_name} is required")
        for key in ("shoulder", "elbow", "hand"):
            _require(arm.get(key) in joint_names, f"reach.{arm_name}.{key} names an unknown joint")
        _require(_is_number(arm.get("radius")) and arm["radius"] > 0, f"reach.{arm_name}.radius must be positive")
        _require(_is_number(arm.get("forearm_limit")) and arm["forearm_limit"] > 0, f"reach.{arm_name}.forearm_limit must be positive")

    colliders = project.get("colliders")
    _require(isinstance(colliders, list) and colliders, "colliders must be a non-empty list")
    collider_ids: set[str] = set()
    for index, collider in enumerate(colliders):
        _require(isinstance(collider, dict), f"colliders[{index}] must be an object")
        collider_id = collider.get("id")
        _require(isinstance(collider_id, str) and collider_id, f"colliders[{index}].id is required")
        _require(collider_id not in collider_ids, f"duplicate collider id: {collider_id}")
        collider_ids.add(collider_id)
        _require(collider.get("kind") in {"torso", "board"}, f"{collider_id}.kind must be torso or board")
        _require(collider.get("owner") == "world" or collider.get("owner") in joint_names, f"{collider_id}.owner is invalid")
        _validate_vec(collider.get("local_center"), 3, f"{collider_id}.local_center")
        _validate_vec(collider.get("half_extents"), 3, f"{collider_id}.half_extents")
        _require(all(float(component) > 0 for component in collider["half_extents"]), f"{collider_id}.half_extents must be positive")
        if "orientation" in collider:
            _validate_vec(collider["orientation"], 4, f"{collider_id}.orientation")

    _require(_is_number(project.get("hand_radius")) and project["hand_radius"] > 0, "hand_radius must be positive")


def _validate_anchor(anchor: Any, label: str) -> None:
    _validate_vec(anchor, 2, label)
    _require(0.0 <= anchor[0] <= 1.0 and 0.0 <= anchor[1] <= 1.0, f"{label} must lie in [0, 1]")
    _require(anchor[0] <= anchor[1], f"{label} start must not exceed end")


def load_project(path: str | Path) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as handle:
        project = json.load(handle)
    validate_project(project)
    return project


def dump_project(project: dict[str, Any], path: str | Path) -> None:
    validate_project(project)
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(project, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def canonical_project_json(project: dict[str, Any]) -> str:
    return json.dumps(project, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def project_fingerprint(project: dict[str, Any]) -> str:
    """Return a stable content fingerprint, including the explicit version tag."""

    return hashlib.sha256(canonical_project_json(project).encode("utf-8")).hexdigest()

