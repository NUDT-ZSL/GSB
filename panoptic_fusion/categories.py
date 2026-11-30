"""Loading, validation, and mapping of the unified category space."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Iterable, Mapping

from .errors import BusinessError


@dataclass(frozen=True)
class Category:
    name: str
    category_id: int
    semantic_index: int
    color_index: int
    countable: bool
    color: tuple[int, int, int]

    @property
    def kind(self) -> str:
        return "countable" if self.countable else "uncountable"

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "category_id": self.category_id,
            "semantic_index": self.semantic_index,
            "color_index": self.color_index,
            "countable": self.countable,
            "kind": self.kind,
            "color": list(self.color),
        }


@dataclass(frozen=True)
class CategorySpace:
    categories: tuple[Category, ...]
    by_name: Mapping[str, Category]
    by_category_id: Mapping[int, Category]
    by_semantic_index: Mapping[int, Category]

    @property
    def countable(self) -> tuple[Category, ...]:
        return tuple(category for category in self.categories if category.countable)

    @property
    def uncountable(self) -> tuple[Category, ...]:
        return tuple(category for category in self.categories if not category.countable)

    @property
    def channel_count(self) -> int:
        return len(self.categories)

    def resolve(
        self,
        *,
        name: Any = None,
        category_id: Any = None,
        color_index: Any = None,
        semantic_index: Any = None,
    ) -> tuple[Category | None, str | None]:
        """Resolve an input category and return ``(category, error)``.

        Multiple identifiers may be supplied. Every supplied identifier must
        agree with the resolved category.
        """

        candidates: list[tuple[str, Category]] = []
        if name is not None:
            category = self.by_name.get(str(name))
            if category is None:
                return None, f"unknown category name {name!r}"
            candidates.append(("name", category))
        if category_id is not None:
            try:
                parsed_id = int(category_id)
            except (TypeError, ValueError):
                return None, f"invalid category id {category_id!r}"
            category = self.by_category_id.get(parsed_id)
            if category is None:
                return None, f"unknown category id {parsed_id!r}"
            candidates.append(("category_id", category))
        if color_index is not None:
            try:
                parsed_color = int(color_index)
            except (TypeError, ValueError):
                return None, f"invalid color index {color_index!r}"
            category = next(
                (item for item in self.categories if item.color_index == parsed_color),
                None,
            )
            if category is None:
                return None, f"unknown color index {parsed_color!r}"
            candidates.append(("color_index", category))
        if semantic_index is not None:
            try:
                parsed_semantic = int(semantic_index)
            except (TypeError, ValueError):
                return None, f"invalid semantic index {semantic_index!r}"
            category = self.by_semantic_index.get(parsed_semantic)
            if category is None:
                return None, f"unknown semantic index {parsed_semantic!r}"
            candidates.append(("semantic_index", category))

        if not candidates:
            return None, "instance does not identify a category"
        first_name, first = candidates[0]
        for label, category in candidates[1:]:
            if category != first:
                return (
                    None,
                    f"category identifiers disagree: {first_name}={first.name!r} "
                    f"but {label}={category.name!r}",
                )
        return first, None

    def as_dict(self) -> dict[str, Any]:
        return {
            "categories": [category.as_dict() for category in self.categories],
            "countable": [category.name for category in self.countable],
            "uncountable": [category.name for category in self.uncountable],
            "channel_count": self.channel_count,
        }


def _pick(mapping: Mapping[str, Any], keys: Iterable[str]) -> Any:
    for key in keys:
        if key in mapping:
            return mapping[key]
    return None


def _iter_group(raw: Any) -> Iterable[tuple[str | None, Any]]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return [(None, item) for item in raw]
    if isinstance(raw, Mapping):
        return list(raw.items())
    raise ValueError("category group must be a list or object")


def _normalize_color(value: Any) -> tuple[int, int, int] | None:
    if value is None:
        return None
    if isinstance(value, (list, tuple)) and len(value) == 3:
        try:
            color = tuple(int(channel) for channel in value)
        except (TypeError, ValueError):
            return None
        if all(0 <= channel <= 255 for channel in color):
            return color
    return None


def _load_palette(data: Mapping[str, Any]) -> dict[int, tuple[int, int, int]]:
    raw_palette = data.get("palette")
    if raw_palette is None:
        return {}
    palette: dict[int, tuple[int, int, int]] = {}
    if isinstance(raw_palette, Mapping):
        iterable = raw_palette.items()
    elif isinstance(raw_palette, list):
        iterable = enumerate(raw_palette)
    else:
        raise ValueError("palette must be a list or object")
    for raw_index, raw_color in iterable:
        try:
            index = int(raw_index)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"invalid palette index {raw_index!r}") from exc
        color = _normalize_color(raw_color)
        if color is None:
            raise ValueError(f"invalid RGB color at palette index {index}")
        if index in palette:
            raise ValueError(f"duplicate palette index {index}")
        palette[index] = color
    return palette


def load_category_space(path: str | Path) -> CategorySpace:
    """Load and strictly validate the countable/uncountable category inventory."""

    path = Path(path)
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise BusinessError(
            "PF-001",
            f"cannot read category inventory: {exc}",
            source="categories",
            details={"path": str(path)},
        ) from exc
    if not isinstance(data, Mapping):
        raise BusinessError(
            "PF-001",
            "category inventory must be a JSON object",
            source="categories",
        )

    try:
        palette = _load_palette(data)
    except ValueError as exc:
        raise BusinessError("PF-007", str(exc), source="categories") from exc

    groups: list[tuple[bool, Any]] = []
    if "categories" in data:
        groups.append((True, data["categories"]))
    countable_raw = _pick(data, ("countable", "things", "thing"))
    uncountable_raw = _pick(data, ("uncountable", "stuff"))
    if countable_raw is None and uncountable_raw is None and "categories" not in data:
        raise BusinessError(
            "PF-001",
            "category inventory needs 'categories' or 'countable'/'uncountable' groups",
            source="categories",
        )
    if countable_raw is not None:
        groups.append((True, countable_raw))
    if uncountable_raw is not None:
        groups.append((False, uncountable_raw))

    entries: list[dict[str, Any]] = []
    for default_countable, raw_group in groups:
        try:
            group_items = list(_iter_group(raw_group))
        except ValueError as exc:
            raise BusinessError("PF-001", str(exc), source="categories") from exc
        for key_name, raw_entry in group_items:
            if isinstance(raw_entry, Mapping):
                entry = dict(raw_entry)
            elif isinstance(raw_entry, str):
                entry = {"name": raw_entry}
            else:
                raise BusinessError(
                    "PF-007",
                    f"category entry {raw_entry!r} must be an object or name",
                    source="categories",
                )
            if "name" not in entry and key_name is not None:
                entry["name"] = key_name
            if "countable" in entry:
                entry["_countable"] = bool(entry["countable"])
            elif "is_thing" in entry:
                entry["_countable"] = bool(entry["is_thing"])
            else:
                entry["_countable"] = default_countable
            entries.append(entry)

    if not entries:
        raise BusinessError("PF-007", "category inventory is empty", source="categories")

    names: dict[str, None] = {}
    category_ids: dict[int, None] = {}
    semantic_indices: dict[int, None] = {}
    color_indices: dict[int, None] = {}
    categories: list[Category] = []

    for order, entry in enumerate(entries):
        name_value = entry.get("name")
        if not isinstance(name_value, str) or not name_value.strip():
            raise BusinessError(
                "PF-007",
                f"category at position {order} has no non-empty name",
                source="categories",
            )
        name = name_value.strip()
        if name in names:
            raise BusinessError(
                "PF-007", f"duplicate category name {name!r}", source="categories"
            )

        raw_category_id = _pick(entry, ("category_id", "class_id", "id"))
        if raw_category_id is None:
            raise BusinessError(
                "PF-007",
                f"category {name!r} has no category_id",
                source="categories",
            )
        try:
            category_id = int(raw_category_id)
        except (TypeError, ValueError) as exc:
            raise BusinessError(
                "PF-007",
                f"category {name!r} has invalid category_id {raw_category_id!r}",
                source="categories",
            ) from exc
        if not 1 <= category_id <= 0xFFFF:
            raise BusinessError(
                "PF-007",
                f"category {name!r} id must be in [1, 65535] for panoptic encoding",
                source="categories",
            )
        if category_id in category_ids:
            raise BusinessError(
                "PF-007",
                f"duplicate category_id {category_id}",
                source="categories",
            )

        raw_semantic = _pick(entry, ("semantic_index", "channel", "semantic_channel"))
        raw_color = _pick(entry, ("color_index", "palette_index", "color_idx"))
        if raw_semantic is None:
            raw_semantic = raw_color
        if raw_color is None:
            raw_color = raw_semantic
        if raw_semantic is None:
            raise BusinessError(
                "PF-007",
                f"category {name!r} has no semantic_index/color_index",
                source="categories",
            )
        try:
            semantic_index = int(raw_semantic)
            color_index = int(raw_color)
        except (TypeError, ValueError) as exc:
            raise BusinessError(
                "PF-007",
                f"category {name!r} has invalid semantic/color index",
                source="categories",
            ) from exc
        if semantic_index < 0 or color_index < 0:
            raise BusinessError(
                "PF-007",
                f"category {name!r} indices must be non-negative",
                source="categories",
            )
        if semantic_index in semantic_indices:
            raise BusinessError(
                "PF-007",
                f"duplicate semantic_index {semantic_index}",
                source="categories",
            )
        if color_index in color_indices:
            raise BusinessError(
                "PF-007",
                f"duplicate color_index {color_index}",
                source="categories",
            )

        explicit_color = _normalize_color(
            _pick(entry, ("color", "rgb", "colour"))
        )
        palette_color = palette.get(color_index)
        if palette_color is not None and explicit_color is not None:
            if palette_color != explicit_color:
                raise BusinessError(
                    "PF-007",
                    f"category {name!r} color does not match palette[{color_index}]",
                    source="categories",
                )
        color = explicit_color or palette_color
        if color is None:
            raise BusinessError(
                "PF-007",
                f"category {name!r} has no RGB color for color_index {color_index}",
                source="categories",
            )

        countable = bool(entry.get("_countable", True))
        category = Category(
            name=name,
            category_id=category_id,
            semantic_index=semantic_index,
            color_index=color_index,
            countable=countable,
            color=color,
        )
        names[name] = None
        category_ids[category_id] = None
        semantic_indices[semantic_index] = None
        color_indices[color_index] = None
        categories.append(category)

    expected_semantic = set(range(len(categories)))
    if set(semantic_indices) != expected_semantic:
        raise BusinessError(
            "PF-007",
            "semantic_index values must be contiguous starting at 0 "
            f"(found {sorted(semantic_indices)})",
            source="categories",
        )
    if palette and set(color_indices) != set(palette):
        raise BusinessError(
            "PF-007",
            "palette entries and category color_index values must match exactly",
            source="categories",
            details={
                "palette_indices": sorted(palette),
                "category_indices": sorted(color_indices),
            },
        )

    categories.sort(key=lambda item: item.semantic_index)
    by_name = {category.name: category for category in categories}
    by_category_id = {category.category_id: category for category in categories}
    by_semantic_index = {
        category.semantic_index: category for category in categories
    }
    return CategorySpace(
        categories=tuple(categories),
        by_name=by_name,
        by_category_id=by_category_id,
        by_semantic_index=by_semantic_index,
    )
