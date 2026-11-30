"""Category dictionary parsing with tolerant schema handling."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import BusinessError, E_CLASS_DICTIONARY


CANONICAL_CATEGORIES = ("button", "input", "dropdown", "checkbox")

ALIASES: dict[str, str] = {
    "button": "button",
    "buttons": "button",
    "pushbutton": "button",
    "push_button": "button",
    "btn": "button",
    "按钮": "button",
    "input": "input",
    "inputs": "input",
    "textinput": "input",
    "text_input": "input",
    "textbox": "input",
    "text_box": "input",
    "edit": "input",
    "edittext": "input",
    "lineedit": "input",
    "输入框": "input",
    "文本框": "input",
    "dropdown": "dropdown",
    "drop_down": "dropdown",
    "select": "dropdown",
    "selector": "dropdown",
    "combobox": "dropdown",
    "combo_box": "dropdown",
    "combo": "dropdown",
    "picker": "dropdown",
    "下拉框": "dropdown",
    "下拉菜单": "dropdown",
    "checkbox": "checkbox",
    "check_box": "checkbox",
    "check": "checkbox",
    "toggle": "checkbox",
    "复选框": "checkbox",
    "勾选框": "checkbox",
}


def canonical_category(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    key = value.strip().lower().replace("-", "_").replace(" ", "_")
    if key in ALIASES:
        return ALIASES[key]
    compact = key.replace("_", "")
    return ALIASES.get(compact)


def _name_of(entry: Any, index: int) -> str:
    if isinstance(entry, str) and entry.strip():
        return entry.strip()
    if isinstance(entry, dict):
        for key in ("name", "id", "key", "class", "type", "label", "display_name", "类别", "名称"):
            value = entry.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    raise BusinessError(
        E_CLASS_DICTIONARY,
        f"category entry {index} has no usable name",
        {"index": index},
    )


def _iter_entries(raw: Any) -> list[Any]:
    if isinstance(raw, list):
        return raw
    if not isinstance(raw, dict):
        raise BusinessError(E_CLASS_DICTIONARY, "class dictionary root must be an object or array")
    for key in ("classes", "categories", "class_dictionary", "labels", "types", "控件类别"):
        value = raw.get(key)
        if isinstance(value, list):
            return value
        if isinstance(value, dict):
            entries: list[Any] = []
            for name, template in value.items():
                if isinstance(template, dict):
                    item = dict(template)
                    item.setdefault("name", name)
                    entries.append(item)
                else:
                    entries.append({"name": name, "template": template})
            return entries
    if "name" in raw or "id" in raw:
        return [raw]
    # A bare mapping of category name to scalar template is also accepted.
    if raw and all(isinstance(value, (dict, list, str, int, float, bool)) for value in raw.values()):
        entries = []
        for name, template in raw.items():
            item: dict[str, Any] = {"name": name}
            if isinstance(template, dict):
                item.update(template)
            else:
                item["template"] = template
            entries.append(item)
        return entries
    raise BusinessError(E_CLASS_DICTIONARY, "cannot locate category entries in class dictionary")


def _walk(value: Any, path: tuple[str, ...] = ()) -> list[tuple[tuple[str, ...], Any]]:
    found: list[tuple[tuple[str, ...], Any]] = []
    if isinstance(value, dict):
        for key, child in value.items():
            found.append((path + (str(key).lower().replace("-", "_"),), child))
            found.extend(_walk(child, path + (str(key).lower().replace("-", "_"),)))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            found.extend(_walk(child, path + (str(index),)))
    return found


def _first_by_keys(template: Any, keys: set[str]) -> Any:
    for path, value in _walk(template):
        if path and path[-1] in keys and not isinstance(value, (dict, list)):
            return value
    return None


def _parse_aspect(template: Any) -> tuple[float | None, float | None]:
    if not isinstance(template, dict):
        return None, None
    candidates: list[Any] = []
    for path, value in _walk(template):
        if path and path[-1] in {
            "aspect",
            "aspect_ratio",
            "aspect_range",
            "width_height_ratio",
            "ratio",
            "宽高比",
        }:
            candidates.append(value)
    for value in candidates:
        if isinstance(value, (list, tuple)) and len(value) >= 2:
            low, high = value[0], value[1]
            if isinstance(low, (int, float)) and isinstance(high, (int, float)):
                return float(min(low, high)), float(max(low, high))
        if isinstance(value, dict):
            low = value.get("min", value.get("minimum", value.get("low")))
            high = value.get("max", value.get("maximum", value.get("high")))
            if isinstance(low, (int, float)) and isinstance(high, (int, float)):
                return float(min(low, high)), float(max(low, high))
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            numeric = float(value)
            if numeric > 0:
                return numeric / 1.25, numeric * 1.25
    return None, None


def _parse_colors(template: Any) -> list[list[int]]:
    colors: list[list[int]] = []
    for path, value in _walk(template):
        if not path:
            continue
        leaf = path[-1]
        if leaf in {"color", "colors", "fill_color", "fill_colors", "border_color", "accent", "rgb"}:
            if isinstance(value, (list, tuple)) and len(value) == 3 and all(
                isinstance(item, (int, float)) for item in value
            ):
                colors.append([int(max(0, min(255, item))) for item in value])
            elif isinstance(value, (list, tuple)):
                for item in value:
                    if (
                        isinstance(item, (list, tuple))
                        and len(item) == 3
                        and all(isinstance(component, (int, float)) for component in item)
                    ):
                        colors.append([int(max(0, min(255, component))) for component in item])
    return colors


@dataclass
class ClassTemplate:
    name: str
    category: str
    aspect_min: float | None = None
    aspect_max: float | None = None
    marker: str | None = None
    fill_style: str | None = None
    colors: list[list[int]] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)
    required: bool = True


@dataclass
class CategoryDictionary:
    templates: dict[str, ClassTemplate]
    source: str | None = None
    raw: Any = None

    def get(self, category: str) -> ClassTemplate:
        return self.templates[category]

    def metadata(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "categories": {
                name: {
                    "name": template.name,
                    "aspect_range": [template.aspect_min, template.aspect_max]
                    if template.aspect_min is not None
                    else None,
                    "marker": template.marker,
                    "fill_style": template.fill_style,
                }
                for name, template in self.templates.items()
            },
        }


def load_category_dictionary(path: str | Path) -> CategoryDictionary:
    source = Path(path)
    if not source.is_file():
        raise BusinessError(
            E_CLASS_DICTIONARY,
            f"class dictionary not found: {source}",
            {"path": str(source)},
        )
    try:
        with source.open("r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise BusinessError(
            E_CLASS_DICTIONARY,
            f"cannot read class dictionary: {source}",
            {"path": str(source), "reason": str(exc)},
        ) from exc
    entries = _iter_entries(raw)
    templates: dict[str, ClassTemplate] = {}
    unknown: list[str] = []
    for index, entry in enumerate(entries):
        name = _name_of(entry, index)
        category = canonical_category(name)
        template_body = entry
        if isinstance(entry, dict):
            for key in ("template", "template_features", "features", "pattern"):
                if isinstance(entry.get(key), dict):
                    # Keep outer values too (they may carry aspect/marker).
                    template_body = dict(entry)
                    break
        if category is None:
            unknown.append(name)
            continue
        aspect_min, aspect_max = _parse_aspect(template_body)
        marker_value = _first_by_keys(
            template_body,
            {"marker", "markers", "icon", "indicator", "has_chevron", "chevron", "标记"},
        )
        marker = str(marker_value).strip().lower() if marker_value is not None else None
        fill_value = _first_by_keys(
            template_body,
            {"fill", "fill_style", "surface", "background", "background_style", "填充"},
        )
        fill_style = str(fill_value).strip().lower() if fill_value is not None else None
        required_value = entry.get("required", True) if isinstance(entry, dict) else True
        templates[category] = ClassTemplate(
            name=name,
            category=category,
            aspect_min=aspect_min,
            aspect_max=aspect_max,
            marker=marker,
            fill_style=fill_style,
            colors=_parse_colors(template_body),
            raw=entry if isinstance(entry, dict) else {"name": entry},
            required=bool(required_value),
        )

    missing = [category for category in CANONICAL_CATEGORIES if category not in templates]
    if missing:
        raise BusinessError(
            E_CLASS_DICTIONARY,
            "class dictionary is missing required categories: " + ", ".join(missing),
            {"missing": missing, "unknown": unknown, "path": str(source)},
        )
    for category in CANONICAL_CATEGORIES:
        if not templates[category].required:
            raise BusinessError(
                E_CLASS_DICTIONARY,
                f"required category is marked non-required: {category}",
                {"category": category, "path": str(source)},
            )
    return CategoryDictionary(templates=templates, source=str(source), raw=raw)
