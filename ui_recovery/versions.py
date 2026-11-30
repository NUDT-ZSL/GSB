"""Cross-theme and cross-scale matching plus explicit conflicts."""

from __future__ import annotations

import re
from typing import Any, Iterable

from .geometry import iou


THEME_TOKENS = {
    "light": "light",
    "l": "light",
    "day": "light",
    "浅色": "light",
    "dark": "dark",
    "d": "dark",
    "night": "dark",
    "深色": "dark",
}


def parse_image_identity(path_name: str) -> tuple[str, str | None, float | None]:
    normalized_path = path_name.replace("\\", "/")
    basename = normalized_path.rsplit("/", 1)[-1]
    stem = re.sub(r"\.[^.]+$", "", basename).lower()
    path_without_extension = re.sub(r"\.[^.]+$", "", normalized_path).lower()
    tokens = [
        token for token in re.split(r"[^a-z0-9\u4e00-\u9fff]+", path_without_extension) if token
    ]
    theme: str | None = None
    scale: float | None = None
    screen_tokens: list[str] = []
    for token in tokens:
        if token in THEME_TOKENS:
            theme = THEME_TOKENS[token]
            continue
        scale_match = re.fullmatch(
            r"(?:scale|zoom|at|s)?(100|150|1x|1_5x|150pct|100pct|百分之100|百分之150)",
            token,
        )
        if scale_match:
            value = scale_match.group(1)
            scale = 1.0 if value == "100" else 1.5
            continue
        if re.fullmatch(r"(?:hover|focused|focus|overlay|mask|adhesion|touching|images?|screenshots?)", token):
            continue
        screen_tokens.append(token)
    if theme is None:
        if "light" in stem:
            theme = "light"
        elif "dark" in stem:
            theme = "dark"
    if scale is None:
        match = re.search(r"(?:^|[_\-.@])(100|150)(?:$|[_\-.])", stem)
        if match:
            scale = 1.0 if match.group(1) == "100" else 1.5
        elif "1.5x" in stem or "150%" in stem:
            scale = 1.5
        elif "1x" in stem:
            scale = 1.0
    key = "_".join(screen_tokens) if screen_tokens else "screen"
    return key, theme, scale


def _norm_box(control: dict[str, Any]) -> list[float]:
    value = control.get("bbox_normalized")
    if isinstance(value, list) and len(value) == 4:
        return [float(item) for item in value]
    return control.get("bbox_reference", [0.0, 0.0, 0.0, 0.0])


def annotate_identities(image_record: dict[str, Any]) -> None:
    screen, theme, scale = parse_image_identity(str(image_record.get("image", "")))
    image_record["screen"] = screen
    image_record["theme"] = theme or image_record.get("theme") or "unknown"
    image_record["scale"] = image_record.get("scale") or scale or 1.0


def find_cross_version_conflicts(
    images: list[dict[str, Any]],
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    threshold = float(config["thresholds"]["version_match_iou"])
    groups: dict[str, list[dict[str, Any]]] = {}
    for image in images:
        identify = str(image.get("screen") or image.get("image") or "")
        groups.setdefault(identify, []).append(image)
    conflicts: list[dict[str, Any]] = []
    for screen, versions in sorted(groups.items()):
        if len(versions) < 2:
            continue
        # Use each image's controls as anchors and greedily match one control
        # per other version. A control participates in at most one chain.
        chains: list[list[tuple[dict[str, Any], dict[str, Any]]]] = []
        used: dict[str, set[str]] = {str(image["image"]): set() for image in versions}
        for anchor_index, anchor_image in enumerate(versions):
            for anchor in anchor_image.get("controls", []):
                anchor_id = str(anchor["id"])
                if anchor_id in used[str(anchor_image["image"])]:
                    continue
                chain: list[tuple[dict[str, Any], dict[str, Any]]] = [(anchor_image, anchor)]
                used[str(anchor_image["image"])].add(anchor_id)
                box = _norm_box(anchor)
                for other_image in versions[anchor_index + 1 :]:
                    image_key = str(other_image["image"])
                    best: tuple[float, dict[str, Any]] | None = None
                    for other in other_image.get("controls", []):
                        if str(other["id"]) in used[image_key]:
                            continue
                        value = iou(box, _norm_box(other))
                        if value >= threshold and (best is None or value > best[0]):
                            best = (value, other)
                    if best is not None:
                        used[image_key].add(str(best[1]["id"]))
                        chain.append((other_image, best[1]))
                if len(chain) >= 2:
                    chains.append(chain)
        chain_counter = 0
        for chain in chains:
            chain_counter += 1
            chain_id = f"{screen}:match_{chain_counter:03d}"
            members = [
                {
                    "image": image["image"],
                    "control_id": control["id"],
                    "theme": image.get("theme"),
                    "scale": image.get("scale"),
                }
                for image, control in chain
            ]
            for image, control in chain:
                control["cross_version_group"] = chain_id
                control.setdefault("conflicts", [])
            category_values: dict[str, str] = {}
            value_keys: dict[str, int] = {}
            for image, control in chain:
                base_key = f'{image.get("theme", "unknown")}@{image.get("scale", "?")}'
                value_keys[base_key] = value_keys.get(base_key, 0) + 1
                key = (
                    base_key
                    if value_keys[base_key] == 1
                    else f"{base_key}[{image['image']}]"
                )
                category_values[key] = str(control.get("category"))
            if len(set(category_values.values())) > 1:
                conflict = {
                    "id": f"{chain_id}:category",
                    "screen": screen,
                    "cross_version_group": chain_id,
                    "kind": "category",
                    "values": category_values,
                    "members": members,
                    "resolution": "reported_not_silently_selected",
                }
                conflicts.append(conflict)
                for image, control in chain:
                    control["conflicts"].append(conflict["id"])
            state_names = ("enabled", "disabled", "selected", "focused")
            for state_name in state_names:
                values: dict[str, bool] = {}
                state_keys: dict[str, int] = {}
                for image, control in chain:
                    base_key = f'{image.get("theme", "unknown")}@{image.get("scale", "?")}'
                    state_keys[base_key] = state_keys.get(base_key, 0) + 1
                    key = (
                        base_key
                        if state_keys[base_key] == 1
                        else f"{base_key}[{image['image']}]"
                    )
                    values[key] = bool(control.get("states", {}).get(state_name, False))
                if len(set(values.values())) > 1:
                    conflict = {
                        "id": f"{chain_id}:state:{state_name}",
                        "screen": screen,
                        "cross_version_group": chain_id,
                        "kind": "state",
                        "state": state_name,
                        "values": values,
                        "members": members,
                        "resolution": "reported_not_silently_selected",
                    }
                    conflicts.append(conflict)
                    for image, control in chain:
                        control["conflicts"].append(conflict["id"])
    return conflicts
