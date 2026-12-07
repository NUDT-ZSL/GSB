from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .reference import Gallery, ReferencePlate, estimate_oxides_from_reference
from .textutil import clamp, sha256_json, stable_id, stable_seed


FIELD_ALIASES = {
    "试片": "trial_id",
    "trial": "trial_id",
    "trial_id": "trial_id",
    "配方": "recipe_id",
    "recipe": "recipe_id",
    "recipe_id": "recipe_id",
    "釉色": "glaze_name",
    "glaze": "glaze_name",
    "glaze_name": "glaze_name",
    "配比": "oxides",
    "氧化物": "oxides",
    "oxides": "oxides",
    "窑温": "kiln_temp",
    "kiln": "kiln_temp",
    "kiln_temp": "kiln_temp",
    "纹样": "patterns",
    "patterns": "patterns",
    "帧数": "frame_count",
    "frames": "frame_count",
    "frame_count": "frame_count",
}


@dataclass
class ParsedTrial:
    trial_id: str
    recipe_id: str
    glaze_name: str | None
    oxides: dict[str, float]
    kiln_temp: float | None
    patterns: dict[str, float]
    frame_count: int
    source_id: str
    source_line: str
    warnings: list[dict[str, Any]] = field(default_factory=list)

    @property
    def frame_ids(self) -> list[str]:
        return [f"{self.trial_id}-F{index + 1:02d}" for index in range(self.frame_count)]

    def to_record(self) -> dict[str, Any]:
        return {
            "trial_id": self.trial_id,
            "recipe_id": self.recipe_id,
            "glaze_name": self.glaze_name,
            "oxides": self.oxides,
            "kiln_temp": self.kiln_temp,
            "patterns": self.patterns,
            "frame_count": self.frame_count,
            "source_id": self.source_id,
            "source_line": self.source_line,
            "warning_ids": [warning["warning_id"] for warning in self.warnings],
        }


@dataclass
class PreparedTrial:
    trial: ParsedTrial
    resolved_glaze_name: str
    reference: ReferencePlate
    oxide_values: dict[str, float]
    kiln_temp: float
    patterns: dict[str, float]
    provenance_components: list[dict[str, Any]]
    condition_trusted: bool
    untrusted_reasons: list[str]
    warnings: list[dict[str, Any]]

    @property
    def frame_ids(self) -> list[str]:
        return self.trial.frame_ids

    def to_record(self) -> dict[str, Any]:
        return {
            "trial_id": self.trial.trial_id,
            "recipe_id": self.trial.recipe_id,
            "requested_glaze_name": self.trial.glaze_name,
            "resolved_glaze_name": self.resolved_glaze_name,
            "reference_id": self.reference.reference_id,
            "oxide_values": self.oxide_values,
            "kiln_temp": self.kiln_temp,
            "patterns": self.patterns,
            "frame_ids": self.frame_ids,
            "condition_trusted": self.condition_trusted,
            "untrusted_reasons": self.untrusted_reasons,
            "warning_ids": [warning["warning_id"] for warning in self.warnings],
            "provenance_components": self.provenance_components,
        }


def _split_list(value: str) -> list[str]:
    normalized = value.replace("，", ",").replace("；", ";").replace("、", ",")
    return [
        item.strip()
        for part in normalized.replace(";", ",").split(",")
        for item in [part.strip()]
        if item
    ]


def _parse_number(value: str) -> float | None:
    try:
        return float(value.strip())
    except (TypeError, ValueError):
        return None


def _raw_warning(
    code: str,
    detail: str,
    *,
    severity: str = "error",
    component: str | None = None,
) -> dict[str, Any]:
    return {
        "code": code,
        "severity": severity,
        "detail": detail,
        "component": component,
    }


def _parse_record(
    raw_line: str, source_id: str, vocab: dict[str, Any]
) -> ParsedTrial:
    stripped = raw_line.strip()
    if stripped.startswith("{"):
        payload = json.loads(stripped)
        assignments = dict(payload)
        trial_id = str(payload.get("trial_id") or payload.get("trial") or "")
    else:
        assignments: dict[str, str] = {}
        trial_id = ""
        for position, segment in enumerate(stripped.split("|")):
            segment = segment.strip()
            if not segment:
                continue
            if "=" not in segment:
                if position == 0 and not trial_id:
                    trial_id = segment
                continue
            key, value = segment.split("=", 1)
            canonical = FIELD_ALIASES.get(key.strip(), key.strip())
            assignments[canonical] = value.strip()

    if not trial_id:
        trial_id = str(assignments.get("trial_id") or "").strip()
    if not trial_id:
        trial_id = stable_id("T", source_id)
    recipe_id = str(assignments.get("recipe_id") or "").strip()
    if not recipe_id:
        raise ValueError(f"{source_id} 缺少配方编号")

    warnings: list[dict[str, Any]] = []
    glaze_raw = assignments.get("glaze_name")
    glaze_name = str(glaze_raw).strip() if glaze_raw is not None else None
    if not glaze_name:
        glaze_name = None
    elif glaze_name not in vocab["glaze_colors"]:
        warnings.append(
            _raw_warning(
                "E_GLAZE_UNKNOWN",
                f"釉色名 {glaze_name!r} 不在约定词表，使用该配方默认参考片补齐。",
                component="glaze_name",
            )
        )

    oxide_bounds: dict[str, list[float]] = vocab["oxide_bounds"]
    oxides: dict[str, float] = {}
    oxide_text = assignments.get("oxides")
    if oxide_text:
        for part in _split_list(str(oxide_text)):
            if ":" not in part:
                warnings.append(
                    _raw_warning(
                        "E_OXIDE_SYNTAX",
                        f"配比项 {part!r} 不是 oxide:value 形式，按缺失处理。",
                        component="oxides",
                    )
                )
                continue
            key, value_text = part.split(":", 1)
            oxide = key.strip()
            if oxide not in oxide_bounds:
                warnings.append(
                    _raw_warning(
                        "E_OXIDE_UNKNOWN",
                        f"氧化物 {oxide!r} 不在约定配比分项中，已忽略。",
                        component=f"oxide.{oxide}",
                    )
                )
                continue
            number = _parse_number(value_text)
            if number is None:
                warnings.append(
                    _raw_warning(
                        "E_OXIDE_SYNTAX",
                        f"氧化物 {oxide} 的值 {value_text!r} 无法解析，按缺失处理。",
                        component=f"oxide.{oxide}",
                    )
                )
                continue
            low, high = oxide_bounds[oxide]
            if number < low or number > high:
                warnings.append(
                    _raw_warning(
                        "E_OXIDE_RANGE",
                        f"{oxide}={number:.6g} 超出约定范围 [{low:g}, {high:g}]，"
                        "使用参考釉片统计补齐。",
                        component=f"oxide.{oxide}",
                    )
                )
            oxides[oxide] = number

    kiln_temp: float | None = None
    kiln_raw = assignments.get("kiln_temp")
    if kiln_raw is not None and str(kiln_raw).strip():
        kiln_temp = _parse_number(str(kiln_raw))
        if kiln_temp is None:
            warnings.append(
                _raw_warning(
                    "E_KILN_SYNTAX",
                    f"窑温 {kiln_raw!r} 无法解析，使用默认窑温。",
                    component="kiln_temp",
                )
            )
    else:
        warnings.append(
            _raw_warning(
                "E_KILN_MISSING",
                "描述缺失窑温，使用默认窑温补齐。",
                severity="warning",
                component="kiln_temp",
            )
        )

    pattern_vocabulary = set(vocab["pattern_vocabulary"])
    patterns: dict[str, float] = {}
    pattern_text = assignments.get("patterns")
    if pattern_text:
        for part in _split_list(str(pattern_text)):
            if ":" not in part:
                warnings.append(
                    _raw_warning(
                        "E_PATTERN_SYNTAX",
                        f"纹样项 {part!r} 不是 pattern:strength 形式，已忽略。",
                        component="patterns",
                    )
                )
                continue
            key, value_text = part.split(":", 1)
            pattern = key.strip()
            number = _parse_number(value_text)
            if number is None:
                warnings.append(
                    _raw_warning(
                        "E_PATTERN_SYNTAX",
                        f"纹样 {pattern} 的强度 {value_text!r} 无法解析，已忽略。",
                        component=f"pattern.{pattern}",
                    )
                )
                continue
            if pattern not in pattern_vocabulary:
                warnings.append(
                    _raw_warning(
                        "E_PATTERN_UNKNOWN",
                        f"纹样 {pattern!r} 不在约定词表，保留数值但不进入固定纹样通道。",
                        component=f"pattern.{pattern}",
                    )
                )
            if pattern in patterns and abs(patterns[pattern] - number) > 1e-12:
                warnings.append(
                    _raw_warning(
                        "E_PATTERN_CONFLICT",
                        f"纹样 {pattern} 重复声明 {patterns[pattern]:.6g} 与 "
                        f"{number:.6g}，保留首次声明。",
                        component=f"pattern.{pattern}",
                    )
                )
                continue
            patterns[pattern] = round(float(number), 6)

    frame_count = 3
    frame_raw = assignments.get("frame_count")
    if frame_raw is not None and str(frame_raw).strip():
        parsed_frames = _parse_number(str(frame_raw))
        if parsed_frames is None or int(parsed_frames) != parsed_frames:
            warnings.append(
                _raw_warning(
                    "E_FRAME_COUNT",
                    f"帧数 {frame_raw!r} 不是整数，使用默认值 3。",
                )
            )
        else:
            frame_count = int(parsed_frames)

    return ParsedTrial(
        trial_id=trial_id,
        recipe_id=recipe_id,
        glaze_name=glaze_name,
        oxides=oxides,
        kiln_temp=kiln_temp,
        patterns=patterns,
        frame_count=frame_count,
        source_id=source_id,
        source_line=raw_line.rstrip("\n"),
        warnings=warnings,
    )


def parse_descriptions(
    path: str | Path, vocab: dict[str, Any], frame_limit: int = 8
) -> tuple[list[ParsedTrial], list[dict[str, Any]]]:
    desc_path = Path(path)
    trials: list[ParsedTrial] = []
    all_warnings: list[dict[str, Any]] = []
    seen_trial_ids: set[str] = set()
    seen_recipe_ids: set[str] = set()
    for line_number, raw_line in enumerate(
        desc_path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        source_id = f"{desc_path.name}:L{line_number}"
        try:
            trial = _parse_record(raw_line, source_id, vocab)
        except Exception as exc:
            raise ValueError(f"{source_id} 解析失败：{exc}") from exc
        if trial.trial_id in seen_trial_ids:
            trial.warnings.append(
                _raw_warning("E_DUPLICATE_TRIAL", f"试片编号 {trial.trial_id} 重复。")
            )
        if trial.recipe_id in seen_recipe_ids:
            trial.warnings.append(
                _raw_warning(
                    "E_DUPLICATE_RECIPE",
                    f"同一输入中包含重复配方 {trial.recipe_id}，帧排序会以配方编号去重。",
                    severity="warning",
                )
            )
        seen_trial_ids.add(trial.trial_id)
        seen_recipe_ids.add(trial.recipe_id)
        if trial.frame_count < 1 or trial.frame_count > frame_limit:
            trial.warnings.append(
                _raw_warning(
                    "E_FRAME_RANGE",
                    f"帧数 {trial.frame_count} 超出 [1, {frame_limit}]，已截断。",
                )
            )
            trial.frame_count = int(clamp(trial.frame_count, 1, frame_limit))
        trials.append(trial)

    for index, warning in enumerate(
        (warning for trial in trials for warning in trial.warnings), start=1
    ):
        warning["warning_id"] = f"W-{index:04d}"
        warning["affected_frame_ids"] = []
    for trial in trials:
        for warning in trial.warnings:
            all_warnings.append(warning)
    return trials, all_warnings


def _provenance(
    *,
    component: str,
    value: Any,
    source_type: str,
    source_id: str,
    frame_ids: list[str],
    missing: bool = False,
    invalid: bool = False,
    trusted: bool = True,
    reference_id: str | None = None,
    detail: str = "",
) -> dict[str, Any]:
    return {
        "component": component,
        "value": value,
        "source_type": source_type,
        "source_id": source_id,
        "missing": bool(missing),
        "invalid": bool(invalid),
        "trusted": bool(trusted),
        "reference_id": reference_id,
        "frame_ids": list(frame_ids),
        "detail": detail,
    }


def prepare_trial(
    trial: ParsedTrial,
    gallery: Gallery,
    vocab: dict[str, Any],
    params: dict[str, Any],
    *,
    patch_components: set[str] | None = None,
    patch_id: str | None = None,
) -> PreparedTrial:
    patch_components = patch_components or set()
    frame_ids = trial.frame_ids
    provenance: list[dict[str, Any]] = []
    untrusted_reasons: list[str] = [warning["code"] for warning in trial.warnings]

    requested_glaze = trial.glaze_name
    resolved_glaze = requested_glaze
    reference: ReferencePlate | None = None
    glaze_source_type = "description"
    glaze_source_id = trial.source_id
    glaze_missing = False
    glaze_invalid = False

    if requested_glaze is None:
        glaze_missing = True
        reference = gallery.default(trial.recipe_id)
        resolved_glaze = reference.glaze_name if reference else ""
        glaze_source_type = "missing_filled"
        glaze_source_id = reference.reference_id if reference else trial.source_id
        untrusted_reasons.append("glaze_name_missing")
    elif requested_glaze not in vocab["glaze_colors"]:
        glaze_invalid = True
        reference = gallery.default(trial.recipe_id)
        resolved_glaze = reference.glaze_name if reference else requested_glaze
        glaze_source_type = "invalid_filled"
        glaze_source_id = reference.reference_id if reference else trial.source_id
        untrusted_reasons.append("glaze_name_invalid")
    else:
        reference = gallery.find(trial.recipe_id, requested_glaze)
        if reference is None:
            reference = gallery.default(trial.recipe_id)
            glaze_source_type = "fallback_reference"
            glaze_source_id = reference.reference_id if reference else trial.source_id
            resolved_glaze = reference.glaze_name if reference else requested_glaze
            untrusted_reasons.append("glaze_reference_fallback")

    if reference is None:
        raise ValueError(f"配方 {trial.recipe_id} 没有可用的默认参考釉片")

    glaze_component = "glaze_name"
    if "glaze_name" in patch_components:
        glaze_source_type = "description_patch"
        glaze_source_id = patch_id or "patch"
    provenance.append(
        _provenance(
            component=glaze_component,
            value=resolved_glaze,
            source_type=glaze_source_type,
            source_id=glaze_source_id,
            frame_ids=frame_ids,
            missing=glaze_missing,
            invalid=glaze_invalid,
            trusted=glaze_source_type in {"description", "description_patch"},
            reference_id=reference.reference_id,
            detail=(
                f"请求值={requested_glaze!r}；解析值={resolved_glaze!r}；"
                f"参考片={reference.reference_id}"
            ),
        )
    )

    oxide_bounds: dict[str, list[float]] = vocab["oxide_bounds"]
    estimated = estimate_oxides_from_reference(reference, oxide_bounds)
    oxide_values: dict[str, float] = {}
    for oxide, (low, high) in oxide_bounds.items():
        actual = trial.oxides.get(oxide)
        component = f"oxide.{oxide}"
        patched = component in patch_components
        if patched and actual is not None:
            oxide_values[oxide] = round(clamp(float(actual), low, high), 6)
            provenance.append(
                _provenance(
                    component=component,
                    value=oxide_values[oxide],
                    source_type="description_patch",
                    source_id=patch_id or "patch",
                    frame_ids=frame_ids,
                    detail=f"局部条件修改：{oxide}={oxide_values[oxide]}",
                )
            )
            continue
        if actual is None:
            oxide_values[oxide] = estimated[oxide]
            provenance.append(
                _provenance(
                    component=component,
                    value=estimated[oxide],
                    source_type="missing_filled",
                    source_id=reference.reference_id,
                    frame_ids=frame_ids,
                    missing=True,
                    trusted=False,
                    reference_id=reference.reference_id,
                    detail=(
                        f"描述缺失 {oxide}，以参考釉片 {reference.reference_id} "
                        "主色调/饱和度统计估算并夹紧到约定范围。"
                    ),
                )
            )
            untrusted_reasons.append(f"{oxide}_missing")
        elif actual < low or actual > high:
            oxide_values[oxide] = estimated[oxide]
            provenance.append(
                _provenance(
                    component=component,
                    value=estimated[oxide],
                    source_type="invalid_filled",
                    source_id=reference.reference_id,
                    frame_ids=frame_ids,
                    invalid=True,
                    trusted=False,
                    reference_id=reference.reference_id,
                    detail=(
                        f"越界值 {actual:.6g} 不属于 [{low:g}, {high:g}]，"
                        f"以参考釉片 {reference.reference_id} 统计值 {estimated[oxide]:.6g} 补齐。"
                    ),
                )
            )
            untrusted_reasons.append(f"{oxide}_out_of_bounds")
        else:
            oxide_values[oxide] = round(float(actual), 6)
            provenance.append(
                _provenance(
                    component=component,
                    value=oxide_values[oxide],
                    source_type="description",
                    source_id=trial.source_id,
                    frame_ids=frame_ids,
                    detail="来自试片描述文本。",
                )
            )

    temperature_range = params["temperature_range"]
    temperature_low, temperature_high = temperature_range
    kiln_temp = trial.kiln_temp
    if "kiln_temp" in patch_components and kiln_temp is not None:
        kiln_temp = round(float(kiln_temp), 6)
        provenance.append(
            _provenance(
                component="kiln_temp",
                value=kiln_temp,
                source_type="description_patch",
                source_id=patch_id or "patch",
                frame_ids=frame_ids,
                detail=f"局部条件修改：窑温={kiln_temp}℃",
            )
        )
    elif kiln_temp is None:
        kiln_temp = float(params["default_kiln_temp"])
        provenance.append(
            _provenance(
                component="kiln_temp",
                value=kiln_temp,
                source_type="assumed_default",
                source_id=trial.source_id,
                frame_ids=frame_ids,
                missing=True,
                trusted=False,
                detail=f"窑温缺失，采用默认 {kiln_temp:g}℃。",
            )
        )
        untrusted_reasons.append("kiln_temp_missing")
    elif kiln_temp < temperature_low or kiln_temp > temperature_high:
        original = kiln_temp
        kiln_temp = float(clamp(kiln_temp, temperature_low, temperature_high))
        provenance.append(
            _provenance(
                component="kiln_temp",
                value=kiln_temp,
                source_type="invalid_filled",
                source_id=trial.source_id,
                frame_ids=frame_ids,
                invalid=True,
                trusted=False,
                detail=(
                    f"窑温 {original:g}℃ 超出 [{temperature_low:g}, "
                    f"{temperature_high:g}]，夹紧到 {kiln_temp:g}℃。"
                ),
            )
        )
        untrusted_reasons.append("kiln_temp_out_of_bounds")
    else:
        kiln_temp = round(float(kiln_temp), 6)
        provenance.append(
            _provenance(
                component="kiln_temp",
                value=kiln_temp,
                source_type="description",
                source_id=trial.source_id,
                frame_ids=frame_ids,
                detail="来自试片描述文本。",
            )
        )

    patterns: dict[str, float] = {}
    for pattern, strength in trial.patterns.items():
        component = f"pattern.{pattern}"
        clamped = round(clamp(float(strength), 0.0, 1.0), 6)
        if component in patch_components:
            patterns[pattern] = clamped
            provenance.append(
                _provenance(
                    component=component,
                    value=clamped,
                    source_type="description_patch",
                    source_id=patch_id or "patch",
                    frame_ids=frame_ids,
                    detail=f"局部条件修改：纹样强度={clamped}",
                )
            )
            continue
        patterns[pattern] = clamped
        trusted_pattern = pattern in vocab["pattern_vocabulary"]
        provenance.append(
            _provenance(
                component=component,
                value=clamped,
                source_type="description" if trusted_pattern else "invalid_filled",
                source_id=trial.source_id,
                frame_ids=frame_ids,
                invalid=not trusted_pattern,
                trusted=trusted_pattern,
                detail="来自试片描述文本。",
            )
        )
        if not trusted_pattern:
            untrusted_reasons.append(f"pattern_{pattern}_unknown")

    if any(warning["code"] == "E_PATTERN_CONFLICT" for warning in trial.warnings):
        for component in sorted(
            {
                warning["component"]
                for warning in trial.warnings
                if warning["code"] == "E_PATTERN_CONFLICT" and warning.get("component")
            }
        ):
            for item in provenance:
                if item["component"] == component:
                    item["trusted"] = False
                    item["detail"] += " 同一纹样重复声明冲突，采用首次值。"

    stats = reference.stats
    provenance.append(
        _provenance(
            component="reference.main_rgb",
            value=list(stats.dominant_rgb),
            source_type="reference_stat",
            source_id=reference.reference_id,
            frame_ids=frame_ids,
            reference_id=reference.reference_id,
            detail="参考釉片主色调像素均值。",
        )
    )
    provenance.append(
        _provenance(
            component="reference.hue_hist",
            value=list(stats.hue_hist),
            source_type="reference_stat",
            source_id=reference.reference_id,
            frame_ids=frame_ids,
            reference_id=reference.reference_id,
            detail="参考釉片 12 分区色相直方图。",
        )
    )

    condition_trusted = not untrusted_reasons
    return PreparedTrial(
        trial=trial,
        resolved_glaze_name=resolved_glaze,
        reference=reference,
        oxide_values=oxide_values,
        kiln_temp=kiln_temp,
        patterns=patterns,
        provenance_components=provenance,
        condition_trusted=condition_trusted,
        untrusted_reasons=sorted(set(untrusted_reasons)),
        warnings=trial.warnings,
    )


def _glaze_embedding(glaze_name: str) -> list[float]:
    value = stable_seed("glaze-embedding", glaze_name)
    return [float((value >> bit) & 1) for bit in range(8)]


def build_frame_condition(
    prepared: PreparedTrial,
    frame_index: int,
    seed: int,
    vocab: dict[str, Any],
    temperature_range: list[float] | tuple[float, float] | None = None,
) -> dict[str, Any]:
    frame_id = f"{prepared.trial.trial_id}-F{frame_index + 1:02d}"
    frame_seed = stable_seed(seed, frame_id, "frame-seed")
    frame_phase = stable_seed(seed, frame_id, "frame-phase") / float(0x7FFFFFFFFFFFFFFF)
    stats = prepared.reference.stats
    oxide_bounds = vocab["oxide_bounds"]

    vector: list[float] = []
    layout: list[dict[str, Any]] = []

    def append(component: str, values: list[float]) -> None:
        offset = len(vector)
        layout.append({"component": component, "offset": offset, "length": len(values)})
        vector.extend(float(value) for value in values)

    for oxide, (low, high) in oxide_bounds.items():
        normalized = (prepared.oxide_values[oxide] - low) / (high - low)
        append(f"oxide.{oxide}", [normalized])
    low, high = temperature_range or (1180.0, 1360.0)
    append(
        "kiln_temp",
        [(prepared.kiln_temp - float(low)) / (float(high) - float(low))],
    )
    for pattern in vocab["pattern_vocabulary"]:
        append(f"pattern.{pattern}", [prepared.patterns.get(pattern, 0.0)])

    append("reference.main_rgb", [channel / 255.0 for channel in stats.dominant_rgb])
    append("reference.hue_hist", list(stats.hue_hist))
    hue_radians = math.radians(stats.dominant_hue_deg)
    append(
        "reference.dominant_hue",
        [math.sin(hue_radians), math.cos(hue_radians)],
    )
    append(
        "reference.saturation_value",
        [stats.mean_saturation, stats.mean_value],
    )
    append("glaze_embedding", _glaze_embedding(prepared.resolved_glaze_name))
    append(
        "frame.position",
        [
            frame_index / float(max(1, prepared.trial.frame_count)),
            math.sin(frame_phase * math.tau),
            math.cos(frame_phase * math.tau),
        ],
    )

    semantic = {
        "trial_id": prepared.trial.trial_id,
        "recipe_id": prepared.trial.recipe_id,
        "frame_index": frame_index,
        "frame_phase": frame_phase,
        "frame_seed": frame_seed,
        "requested_glaze_name": prepared.trial.glaze_name,
        "resolved_glaze_name": prepared.resolved_glaze_name,
        "reference_id": prepared.reference.reference_id,
        "reference_stats": stats.to_json(),
        "oxide_values": prepared.oxide_values,
        "kiln_temp": prepared.kiln_temp,
        "patterns": prepared.patterns,
    }
    return {
        "frame_id": frame_id,
        "trial_id": prepared.trial.trial_id,
        "recipe_id": prepared.trial.recipe_id,
        "frame_index": frame_index,
        "seed": seed,
        "frame_seed": frame_seed,
        "frame_phase": frame_phase,
        "reference_id": prepared.reference.reference_id,
        "resolved_glaze_name": prepared.resolved_glaze_name,
        "latent_layout": layout,
        "latent_vector": vector,
        "semantic": semantic,
        "provenance": prepared.provenance_components,
        "condition_trusted": prepared.condition_trusted,
        "untrusted_reasons": prepared.untrusted_reasons,
        "warning_ids": [warning["warning_id"] for warning in prepared.warnings],
        "provenance_sha256": sha256_json(prepared.provenance_components),
    }
