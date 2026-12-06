from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable


def load_json(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    return [str(item) for item in value if str(item).strip()]


@dataclass(frozen=True)
class TermEntry:
    canonical: str
    kind: str
    aliases: tuple[str, ...]
    predictable: bool = True


@dataclass(frozen=True)
class Relation:
    rule_id: str
    parent: str
    child: str


@dataclass(frozen=True)
class Exclusion:
    rule_id: str
    left: str
    right: str
    symmetric_declared: bool = False

    def key(self) -> tuple[str, str]:
        return self.left, self.right


@dataclass
class Catalog:
    version: str
    terms: list[TermEntry]
    known_labels: set[str]
    predictable_labels: set[str]
    parent_relations: list[Relation] = field(default_factory=list)
    exclusions: list[Exclusion] = field(default_factory=list)

    def __post_init__(self) -> None:
        alias_map: dict[str, list[TermEntry]] = {}
        for entry in self.terms:
            for surface in {entry.canonical, *entry.aliases}:
                surface = surface.strip()
                if surface:
                    alias_map.setdefault(surface, []).append(entry)
        self.alias_map = alias_map
        self.term_by_canonical = {entry.canonical: entry for entry in self.terms}

    def canonicalize_label(self, label: str) -> str:
        matches = self.alias_map.get(str(label).strip())
        if not matches:
            return str(label).strip()
        return sorted(matches, key=lambda item: (not item.predictable, item.canonical))[0].canonical


def _coerce_term(raw: Any, default_kind: str) -> TermEntry | None:
    if isinstance(raw, str):
        name = raw.strip()
        if not name:
            return None
        return TermEntry(name, default_kind, (), True)
    if not isinstance(raw, dict):
        return None
    name = str(raw.get("name") or raw.get("label") or raw.get("canonical") or "").strip()
    if not name:
        return None
    kind = str(raw.get("type") or raw.get("kind") or default_kind)
    aliases = _string_list(raw.get("aliases") or raw.get("alias"))
    predictable = bool(raw.get("predictable", kind not in {"trait", "quality_trait"}))
    return TermEntry(name, kind, tuple(aliases), predictable)


def _relations_from_items(items: Iterable[Any], prefix: str) -> list[Relation]:
    relations: list[Relation] = []
    for index, raw in enumerate(items, start=1):
        if not isinstance(raw, dict):
            continue
        parent = str(
            raw.get("parent")
            or raw.get("father")
            or raw.get("parent_label")
            or raw.get("parent_name")
            or ""
        ).strip()
        child = str(
            raw.get("child")
            or raw.get("son")
            or raw.get("child_label")
            or raw.get("child_name")
            or raw.get("label")
            or ""
        ).strip()
        if not parent or not child:
            continue
        rule_id = str(raw.get("rule_id") or raw.get("id") or f"{prefix}{index:03d}")
        relations.append(Relation(rule_id=rule_id, parent=parent, child=child))
    return relations


def _exclusions_from_items(items: Iterable[Any], prefix: str) -> list[Exclusion]:
    exclusions: list[Exclusion] = []
    for index, raw in enumerate(items, start=1):
        if isinstance(raw, (list, tuple)) and len(raw) >= 2:
            left, right = str(raw[0]).strip(), str(raw[1]).strip()
            if left and right:
                rule_id = f"{prefix}{index:03d}"
                exclusions.extend(
                    [
                        Exclusion(rule_id, left, right, True),
                        Exclusion(rule_id, right, left, True),
                    ]
                )
            continue
        if not isinstance(raw, dict):
            continue
        left = str(
            raw.get("from")
            or raw.get("left")
            or raw.get("a")
            or raw.get("label_a")
            or ""
        ).strip()
        right = str(
            raw.get("to")
            or raw.get("right")
            or raw.get("b")
            or raw.get("label_b")
            or ""
        ).strip()
        labels = raw.get("labels")
        rule_id = str(raw.get("rule_id") or raw.get("id") or f"{prefix}{index:03d}")
        symmetric = bool(raw.get("symmetric", False))
        if not left or not right:
            if isinstance(labels, (list, tuple)) and len(labels) >= 2:
                left, right = str(labels[0]).strip(), str(labels[1]).strip()
                symmetric = True
        if not left or not right:
            continue
        exclusions.append(Exclusion(rule_id, left, right, symmetric))
        if symmetric:
            exclusions.append(Exclusion(rule_id, right, left, True))
    return exclusions


def load_catalog(path: str | Path) -> Catalog:
    data = load_json(path)
    if not isinstance(data, dict):
        raise ValueError("catalog must be a JSON object")

    version = str(data.get("version") or "catalog-unknown")
    terms: list[TermEntry] = []
    seen_terms: set[str] = set()

    def add_term(entry: TermEntry | None) -> None:
        if entry is None or entry.canonical in seen_terms:
            return
        seen_terms.add(entry.canonical)
        terms.append(entry)

    for raw in data.get("labels", []):
        add_term(_coerce_term(raw, "label"))

    section_kinds = (
        ("parents", "parent"),
        ("categories", "parent"),
        ("parent_labels", "parent"),
        ("seeds", "seed"),
        ("seed_categories", "seed"),
        ("seed_classes", "seed"),
        ("seed_types", "seed"),
        ("quality_traits", "trait"),
        ("quality_terms", "trait"),
        ("traits", "trait"),
    )
    for section, default_kind in section_kinds:
        for raw in data.get(section, []):
            add_term(_coerce_term(raw, default_kind))

    alias_data = data.get("aliases", [])
    if isinstance(alias_data, dict):
        alias_items = [
            {"canonical": canonical, "alias": surface}
            for canonical, surfaces in alias_data.items()
            for surface in _string_list(surfaces)
        ]
    else:
        alias_items = alias_data
    for raw in alias_items:
        if not isinstance(raw, dict):
            continue
        canonical = str(raw.get("canonical") or raw.get("label") or raw.get("name") or "").strip()
        alias = str(raw.get("alias") or raw.get("surface") or raw.get("value") or "").strip()
        if not canonical or not alias:
            continue
        base = next((entry for entry in terms if entry.canonical == canonical), None)
        if base is None:
            terms.append(TermEntry(canonical, "label", (alias,), True))
        else:
            terms[terms.index(base)] = TermEntry(
                base.canonical,
                base.kind,
                tuple(sorted(set(base.aliases) | {alias})),
                base.predictable,
            )

    parent_relations: list[Relation] = []
    for key in (
        "parent_relations",
        "parent_child",
        "parent_child_relations",
        "parent_rules",
        "hierarchy_rules",
    ):
        parent_relations.extend(_relations_from_items(data.get(key, []), "CH"))
    for entry in terms:
        raw = next(
            (
                item
                for item in data.get("labels", [])
                if isinstance(item, dict)
                and str(item.get("name") or item.get("label") or item.get("canonical") or "").strip()
                == entry.canonical
            ),
            None,
        )
        if isinstance(raw, dict):
            parent = str(raw.get("parent") or "").strip()
            if parent:
                parent_relations.append(
                    Relation(str(raw.get("rule_id") or f"CH-{entry.canonical}"), parent, entry.canonical)
                )

    exclusions: list[Exclusion] = []
    for key in (
        "mutual_exclusions",
        "mutually_exclusive",
        "mutual_exclusion_rules",
        "exclusions",
        "exclusion_rules",
        "exclusive_labels",
    ):
        exclusions.extend(_exclusions_from_items(data.get(key, []), "CX"))

    known_labels = {entry.canonical for entry in terms}
    predictable_labels = {entry.canonical for entry in terms if entry.predictable}
    return Catalog(
        version=version,
        terms=terms,
        known_labels=known_labels,
        predictable_labels=predictable_labels,
        parent_relations=parent_relations,
        exclusions=exclusions,
    )


def load_applications(path: str | Path) -> list[dict[str, Any]]:
    data = load_json(path)
    if isinstance(data, dict):
        items = (
            data.get("applications")
            or data.get("items")
            or data.get("documents")
            or data.get("data")
            or []
        )
    elif isinstance(data, list):
        items = data
    else:
        raise ValueError("applications JSON must be a list or an object containing applications")

    applications: list[dict[str, Any]] = []
    for index, raw in enumerate(items, start=1):
        if not isinstance(raw, dict):
            continue
        app_id = str(
            raw.get("application_id")
            or raw.get("application_no")
            or raw.get("application_number")
            or raw.get("id")
            or f"APP-{index:04d}"
        ).strip()
        text = str(
            raw.get("text")
            or raw.get("content")
            or raw.get("raw_text")
            or raw.get("application_text")
            or ""
        )
        labels = raw.get("labels")
        if labels is None:
            labels = raw.get("ground_truth") or raw.get("label_set")
        if isinstance(labels, dict):
            labels = [label for value in labels.values() for label in _string_list(value)]
        if labels is None:
            labels = []
            for key in (
                "seed_labels",
                "seed_label",
                "category_labels",
                "category_label",
                "quality_labels",
                "quality_label",
                "quality_characteristics",
                "annotations",
            ):
                value = raw.get(key)
                if value is not None:
                    labels.extend(_string_list(value))
        else:
            labels = _string_list(labels)
        applications.append(
            {
                "id": app_id,
                "text": text,
                "labels": [str(label).strip() for label in labels if str(label).strip()],
                "metadata": raw.get("metadata", {}),
            }
        )
    return applications
