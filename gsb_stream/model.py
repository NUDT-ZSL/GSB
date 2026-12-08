"""Canonical event model shared by the streaming and whole-document parsers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class XmlNode:
    """A deterministic representation of one XML element subtree."""

    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    children: list["XmlNode"] = field(default_factory=list)
    text_parts: list[str] = field(default_factory=list)

    def add_text(self, value: str) -> None:
        if value:
            self.text_parts.append(value)

    def add_child(self, child: "XmlNode") -> None:
        self.children.append(child)

    def to_dict(self) -> dict[str, Any]:
        return {
            "tag": self.tag,
            "attrs": dict(self.attrs),
            "text": "".join(self.text_parts),
            "children": [child.to_dict() for child in self.children],
        }


@dataclass(frozen=True)
class PagePayload:
    """The semantic content of one complete ``<page>`` element."""

    page_id: str
    node: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {"page_id": self.page_id, "node": self.node}


def page_id_from_node(node: dict[str, Any], fallback_index: int) -> str:
    attrs = node.get("attrs", {})
    for key in ("id", "page-id", "folio", "page"):
        value = attrs.get(key)
        if value is not None and value != "":
            return value
    return f"page-{fallback_index + 1}"
