"""Revision validation, application and dependency analysis (reqs 4-6)."""

from __future__ import annotations

from dataclasses import replace

from . import errors
from .model import Project, Revision, Skin, PathElement, Segment
from . import texture

SKIN_SCALAR_FIELDS = {
    "pattern_seed",
    "gradient.angle_deg",
    "gradient.offset",
    "gradient.frame_drift",
}


def validate_revision(project: Project, revision: Revision,
                      current_baseline: int) -> tuple[int, str | None]:
    """Return ``(business_code, human_reason)``; ``errors.OK`` when valid."""
    if revision.kind not in ("skin", "path"):
        return errors.ERR_REVISION_MALFORMED, \
            errors.ERROR_MESSAGES[errors.ERR_REVISION_MALFORMED]
    if not (0 <= revision.frame < project.frame.frame_count):
        return errors.ERR_FRAME_OUT_OF_RANGE, \
            f"{errors.ERROR_MESSAGES[errors.ERR_FRAME_OUT_OF_RANGE]}: " \
            f"frame {revision.frame} not in 0..{project.frame.frame_count - 1}"
    if revision.baseline != current_baseline:
        return errors.ERR_BASELINE_STALE, \
            f"{errors.ERROR_MESSAGES[errors.ERR_BASELINE_STALE]}: " \
            f"revision expects {revision.baseline}, committed is " \
            f"{current_baseline}"

    if revision.kind == "skin":
        path = revision.target.get("path")
        if not path:
            return errors.ERR_REVISION_MALFORMED, \
                "skin revision target requires a 'path'"
        if path in SKIN_SCALAR_FIELDS:
            return errors.OK, None
        if path.startswith("octaves."):
            parts = path.split(".")
            if len(parts) != 3 or parts[2] not in (
                "frequency", "amplitude", "noise", "region"
            ):
                return errors.ERR_SKIN_FIELD_UNKNOWN, \
                    f"unknown skin field {path}"
            try:
                layer = int(parts[1])
            except ValueError:
                return errors.ERR_REVISION_MALFORMED, \
                    f"layer index is not an integer: {parts[1]}"
            if not any(octave.index == layer for octave in project.skin.octaves):
                return errors.ERR_LAYER_OUT_OF_RANGE, \
                    f"{errors.ERROR_MESSAGES[errors.ERR_LAYER_OUT_OF_RANGE]}: " \
                    f"layer {layer}"
            return errors.OK, None
        return errors.ERR_SKIN_FIELD_UNKNOWN, \
            f"{errors.ERROR_MESSAGES[errors.ERR_SKIN_FIELD_UNKNOWN]}: {path}"

    if not revision.element_id:
        return errors.ERR_REVISION_MALFORMED, \
            "path revision requires element_id"
    if project.element(revision.element_id) is None:
        return errors.ERR_ELEMENT_NOT_FOUND, \
            f"{errors.ERROR_MESSAGES[errors.ERR_ELEMENT_NOT_FOUND]}: " \
            f"{revision.element_id}"
    if "translate" not in revision.target:
        return errors.ERR_REVISION_MALFORMED, \
            "path revision target requires a 'translate' vector"
    vector = revision.target["translate"]
    if not (isinstance(vector, (list, tuple)) and len(vector) == 2):
        return errors.ERR_REVISION_MALFORMED, \
            "'translate' must be a two-component vector"
    return errors.OK, None


def _set_skin_path(skin: Skin, path: str, value) -> Skin:
    if path == "pattern_seed":
        return replace(skin, pattern_seed=int(value))
    if path.startswith("gradient."):
        key = path.split(".", 1)[1]
        gradient = dict(skin.gradient)
        gradient[key] = float(value)
        return replace(skin, gradient=gradient)
    parts = path.split(".")
    if parts[0] == "octaves":
        layer = int(parts[1])
        field = parts[2]
        octaves = []
        for octave in skin.octaves:
            if octave.index == layer:
                if field == "region":
                    new_region = tuple(value) if value is not None else None
                    octaves.append(replace(octave, region=new_region))
                elif field == "noise":
                    octaves.append(replace(octave, noise=str(value)))
                else:
                    octaves.append(
                        replace(octave, **{field: float(value)})
                    )
            else:
                octaves.append(octave)
        return replace(skin, octaves=tuple(octaves), version=skin.version + 1)
    raise ValueError(f"unwritable skin field {path}")


def apply_skin_revision(project: Project, revision: Revision) -> Project:
    new_skin = _set_skin_path(
        project.skin, revision.target["path"], revision.target["value"]
    )
    if "pattern_seed" not in revision.target["path"]:
        new_skin = replace(new_skin, version=project.skin.version + 1)
    return replace(project, skin=new_skin)


def _translate_element(element: PathElement, dx: float, dy: float) -> PathElement:
    contours = []
    for contour in element.contours:
        segments = []
        for segment in contour.segments:
            new_to = (segment.to[0] + dx, segment.to[1] + dy)
            c1 = ((segment.control1[0] + dx, segment.control1[1] + dy)
                  if segment.control1 else None)
            c2 = ((segment.control2[0] + dx, segment.control2[1] + dy)
                  if segment.control2 else None)
            segments.append(Segment(
                type=segment.type, to=new_to,
                control1=c1, control2=c2,
            ))
        contours.append(replace(contour, segments=tuple(segments)))
    return replace(element, contours=tuple(contours))


def apply_path_revision(project: Project, revision: Revision) -> Project:
    dx, dy = revision.target["translate"]
    paths = tuple(
        _translate_element(path, float(dx), float(dy))
        if path.id == revision.element_id else path
        for path in project.paths
    )
    new_skin = replace(project.skin, version=project.skin.version + 1)
    return replace(project, paths=paths, skin=new_skin)


def skin_dependencies(project: Project, revision: Revision):
    """Return ``(affected_tiles, affected_octaves, scope)`` for a skin edit."""
    cols, rows = project.tile_grid()
    all_tiles = {(tx, ty) for tx in range(cols) for ty in range(rows)}
    path = revision.target["path"]
    if path == "pattern_seed":
        return all_tiles, [octave.index for octave in project.skin.octaves], \
            "pattern_seed"
    if path.startswith("gradient."):
        return all_tiles, [], "gradient"
    if path.startswith("octaves."):
        layer = int(path.split(".")[1])
        octave = next(o for o in project.skin.octaves if o.index == layer)
        return texture.octave_tiles(octave, project), [layer], \
            f"octave:{layer}"
    return all_tiles, [], "unknown"


def affected_text_langs(project: Project, element_id: str) -> list[str]:
    return [spec.lang for spec in project.texts if spec.bar_id == element_id]
