"""Rule-based Chinese query parser and text/screenshot constraint merger."""

from __future__ import annotations

from typing import Any

from .errors import business_error
from .layout_templates import template_elements
from .models import LayoutElement, ParseConflict, ParsedQuery
from .text_index import normalize_text


TYPE_TERMS: dict[str, str] = {
    "内容面板": "card",
    "信息卡片": "card",
    "数据卡片": "card",
    "商品卡片": "card",
    "摘要卡": "card",
    "内容卡": "card",
    "圆角卡片": "card",
    "卡片": "card",
    "卡": "card",
    "按钮": "button",
    "列表项": "list_item",
    "列表行": "list_item",
    "列表": "list_item",
    "横幅": "banner",
    "运营图": "banner",
    "弹窗": "dialog",
    "对话框": "dialog",
    "模态框": "dialog",
    "表单": "form",
    "表格": "table",
    "标签页": "tab",
    "选项卡": "tab",
    "菜单": "menu",
    "导航栏": "menu",
    "提示条": "alert",
    "警告条": "alert",
    "提示": "alert",
    "头像": "avatar",
    "徽标": "badge",
    "角标": "badge",
}

TYPE_ALIASES = {
    "card": {"card", "卡片", "信息卡片"},
    "button": {"button", "按钮"},
    "list_item": {"list_item", "list", "列表项", "列表"},
    "banner": {"banner", "横幅"},
    "dialog": {"dialog", "modal", "弹窗"},
    "form": {"form", "表单"},
    "table": {"table", "表格"},
    "tab": {"tab", "标签页", "选项卡"},
    "menu": {"menu", "菜单"},
    "alert": {"alert", "提示条", "警告"},
    "avatar": {"avatar", "头像"},
    "badge": {"badge", "徽标", "角标"},
}

COLOR_TERMS = {
    "蓝色": "blue",
    "蓝": "blue",
    "红色": "red",
    "红": "red",
    "绿色": "green",
    "绿": "green",
    "橙色": "orange",
    "橙": "orange",
    "紫色": "purple",
    "紫": "purple",
    "黄色": "yellow",
    "黄": "yellow",
    "黑色": "black",
    "黑": "black",
    "白色": "white",
    "白": "white",
    "青色": "teal",
    "青": "teal",
}

ORIENTATION_FALSE_TERMS = ("纵向排列", "纵向", "竖向", "上下", "垂直排列", "垂直")
ORIENTATION_TRUE_TERMS = ("横向排列", "横向", "左右", "水平", "横排")
CONSTRAINT_FIELDS = (
    "component_type",
    "rounded",
    "subtitle",
    "orientation",
    "primary_color",
)


def parse_query(
    raw_query: dict[str, Any],
    data_root: str = "",
) -> ParsedQuery:
    del data_root
    if not isinstance(raw_query, dict):
        raise business_error(
            "E_QUERY_INVALID",
            reason="query record must be an object",
        )
    query_id = str(raw_query.get("query_id") or raw_query.get("id") or "").strip()
    trace_id = query_id or "query"
    text = raw_query.get("text", "")
    if text is None:
        text = ""
    if not isinstance(text, str):
        raise business_error(
            "E_QUERY_INVALID",
            trace_id=trace_id,
            reason="text must be a string",
        )
    screenshot = raw_query.get("screenshot")
    if screenshot is not None and not isinstance(screenshot, str):
        raise business_error(
            "E_QUERY_INVALID",
            trace_id=trace_id,
            reason="screenshot must be a path string",
        )
    if screenshot is not None and not screenshot.strip():
        screenshot = None

    normalized = normalize_text(text)
    if not normalized and not screenshot:
        raise business_error(
            "E_EMPTY_QUERY",
            trace_id=trace_id,
            reason="empty_text_and_screenshot",
        )

    text_constraints, parse_evidence = _parse_text_constraints(text)
    screenshot_constraints = _normalise_screenshot_constraints(
        raw_query.get("screenshot_constraints", {})
    )
    merged: dict[str, Any] = {}
    conflicts: list[ParseConflict] = []
    for field in CONSTRAINT_FIELDS:
        screenshot_value = screenshot_constraints.get(field)
        text_value = text_constraints.get(field)
        if text_value is not None and screenshot_value is not None:
            if text_value != screenshot_value:
                conflicts.append(
                    ParseConflict(
                        field=field,
                        text_value=text_value,
                        screenshot_value=screenshot_value,
                    )
                )
            merged[field] = text_value
        elif text_value is not None:
            merged[field] = text_value
        elif screenshot_value is not None:
            merged[field] = screenshot_value
    if conflicts:
        parse_evidence["resolution"] = (
            "explicit text constraints win; screenshot values are preserved "
            "under preserved_overridden_screenshot_constraint"
        )

    explicit_layout = raw_query.get("layout")
    if explicit_layout is not None:
        layout_target = _parse_layout_payload(explicit_layout, trace_id)
        parse_evidence["layout_target_source"] = "explicit_query_layout"
    else:
        component_type = merged.get("component_type", "unknown")
        orientation = merged.get("orientation", _default_orientation(component_type))
        subtitle = bool(merged.get("subtitle", False))
        layout_target = template_elements(
            str(component_type), str(orientation), subtitle
        )
        parse_evidence["layout_target_source"] = (
            "orientation_intent"
            if "orientation" in text_constraints
            else "component_type_default"
        )

    disable_vision = bool(raw_query.get("disable_vision", False))
    if screenshot and text:
        query_type = "text_visual"
    elif screenshot:
        query_type = "visual"
    elif "orientation" in merged:
        query_type = "text_layout"
    else:
        query_type = "text"

    return ParsedQuery(
        query_id=query_id,
        text=text,
        normalized_text=normalized,
        screenshot=screenshot,
        screenshot_constraints=screenshot_constraints,
        text_constraints=text_constraints,
        constraints=merged,
        conflicts=conflicts,
        disable_vision=disable_vision,
        layout_target=layout_target,
        query_type=query_type,
        parse_evidence=parse_evidence,
    )


def _parse_text_constraints(
    text: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    normalized = normalize_text(text)
    constraints: dict[str, Any] = {}
    evidence: dict[str, Any] = {
        "matched_type_terms": [],
        "matched_modifier_terms": [],
    }

    type_matches: list[tuple[int, str, str]] = []
    for term, component_type in TYPE_TERMS.items():
        start = normalized.find(normalize_text(term))
        if start >= 0:
            type_matches.append((start, term, component_type))
    if type_matches:
        # Prefer the longest matched type term, not the earliest substring:
        # e.g. "圆角标签页" must be a tab, not an accidental "角标" badge.
        type_matches.sort(key=lambda item: (-len(item[1]), item[0]))
        constraints["component_type"] = type_matches[0][2]
        evidence["matched_type_terms"] = sorted(
            {term for _, term, _ in type_matches},
            key=lambda value: (-len(value), value),
        )
        if len({component_type for _, _, component_type in type_matches}) > 1:
            evidence["type_term_conflict_candidates"] = [
                {"term": term, "type": component_type}
                for _, term, component_type in type_matches
            ]

    if any(term in normalized for term in ("无圆角", "直角", "尖角", "方形")):
        constraints["rounded"] = False
        evidence["matched_modifier_terms"].append("rounded=false")
    elif any(term in normalized for term in ("圆角", "胶囊", "全圆角")):
        constraints["rounded"] = True
        evidence["matched_modifier_terms"].append("rounded=true")

    if any(term in normalized for term in ("无副标题", "不带副标题", "不要副标题")):
        constraints["subtitle"] = False
        evidence["matched_modifier_terms"].append("subtitle=false")
    elif any(
        term in normalized
        for term in ("副标题", "副标", "二级标题", "上下两行文字")
    ):
        constraints["subtitle"] = True
        evidence["matched_modifier_terms"].append("subtitle=true")

    if any(term in normalized for term in ORIENTATION_FALSE_TERMS):
        constraints["orientation"] = "vertical"
        evidence["matched_modifier_terms"].append("orientation=vertical")
    elif any(term in normalized for term in ORIENTATION_TRUE_TERMS):
        constraints["orientation"] = "horizontal"
        evidence["matched_modifier_terms"].append("orientation=horizontal")

    color_matches = []
    for term, color in COLOR_TERMS.items():
        start = normalized.find(normalize_text(term))
        if start >= 0:
            color_matches.append((start, -len(term), term, color))
    if color_matches:
        color_matches.sort()
        constraints["primary_color"] = color_matches[0][3]
        evidence["matched_modifier_terms"].append(
            f"primary_color={constraints['primary_color']}"
        )
        evidence["matched_color_term"] = color_matches[0][2]

    evidence["text_normalized"] = normalized
    return constraints, evidence


def _normalise_screenshot_constraints(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise business_error(
            "E_QUERY_INVALID",
            reason="screenshot_constraints must be an object",
        )
    normalised: dict[str, Any] = {}
    for field, value in raw.items():
        if field not in CONSTRAINT_FIELDS:
            continue
        if field == "component_type":
            normalised[field] = _canonical_component_type(value)
        elif field == "orientation":
            normalised[field] = _canonical_orientation(value)
        elif field == "primary_color":
            normalised[field] = _canonical_color(value)
        elif field in ("rounded", "subtitle"):
            if isinstance(value, bool):
                normalised[field] = value
            elif str(value).lower() in ("true", "1", "yes"):
                normalised[field] = True
            elif str(value).lower() in ("false", "0", "no"):
                normalised[field] = False
            else:
                raise business_error(
                    "E_QUERY_INVALID",
                    reason=f"invalid boolean screenshot constraint: {field}",
                )
    return normalised


def _canonical_component_type(value: Any) -> str:
    text = normalize_text(str(value))
    for canonical, aliases in TYPE_ALIASES.items():
        if text in {normalize_text(alias) for alias in aliases}:
            return canonical
    if text in TYPE_ALIASES:
        return text
    return str(value)


def _canonical_orientation(value: Any) -> str:
    text = normalize_text(str(value))
    if text in {normalize_text(term) for term in ORIENTATION_FALSE_TERMS} or text in (
        "vertical",
        "v",
        "纵向",
    ):
        return "vertical"
    if text in {normalize_text(term) for term in ORIENTATION_TRUE_TERMS} or text in (
        "horizontal",
        "h",
        "横向",
    ):
        return "horizontal"
    return str(value)


def _canonical_color(value: Any) -> str:
    text = normalize_text(str(value)).lower()
    for term, canonical in COLOR_TERMS.items():
        if text == normalize_text(term) or text == canonical:
            return canonical
    return text


def _default_orientation(component_type: str) -> str:
    if component_type in ("dialog", "form", "table", "menu", "avatar", "badge"):
        return "vertical"
    return "horizontal"


def _parse_layout_payload(
    payload: Any, trace_id: str
) -> tuple[LayoutElement, ...]:
    if not isinstance(payload, list) or not payload:
        raise business_error(
            "E_QUERY_INVALID",
            trace_id=trace_id,
            reason="layout must be a non-empty list",
        )
    elements = []
    for item in payload:
        if not isinstance(item, dict):
            raise business_error(
                "E_QUERY_INVALID",
                trace_id=trace_id,
                reason="layout element must be an object",
            )
        role = str(item.get("role", "other"))
        bbox = item.get("bbox")
        if not isinstance(bbox, list) or len(bbox) != 4:
            raise business_error(
                "E_QUERY_INVALID",
                trace_id=trace_id,
                reason="layout bbox must have four numbers",
            )
        try:
            x, y, width, height = (float(value) for value in bbox)
        except (TypeError, ValueError) as exc:
            raise business_error(
                "E_QUERY_INVALID",
                trace_id=trace_id,
                reason="layout bbox contains non-numeric value",
            ) from exc
        if width <= 0 or height <= 0:
            raise business_error(
                "E_LAYOUT_INVALID",
                trace_id=trace_id,
                reason="layout bbox width and height must be positive",
            )
        elements.append(LayoutElement(role=role, bbox=(x, y, width, height)))
    return tuple(elements)
