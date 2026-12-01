"""Deterministic local component-library and query-set generator."""

from __future__ import annotations

import json
import math
import shutil
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .layout_templates import COMPONENT_TYPES, template_elements
from .models import Component, LayoutElement, LayoutRecord
from .pngio import write_png


TYPE_CN = {
    "card": "卡片",
    "button": "按钮",
    "list_item": "列表项",
    "banner": "横幅",
    "dialog": "弹窗",
    "form": "表单",
    "table": "表格",
    "tab": "标签页",
    "menu": "菜单",
    "alert": "提示条",
    "avatar": "头像",
    "badge": "徽标",
}

TYPE_ALIASES = {
    "card": ["卡片", "信息卡", "内容卡", "内容面板", "摘要卡"],
    "button": ["按钮", "操作按钮", "按钮控件", "提交控件"],
    "list_item": ["列表项", "列表行", "条目", "行项目"],
    "banner": ["横幅", "运营图", "Banner", "宣传条"],
    "dialog": ["弹窗", "对话框", "模态框", "Dialog"],
    "form": ["表单", "录入表单", "表单项", "Form"],
    "table": ["表格", "数据表", "列表表", "Table"],
    "tab": ["标签页", "选项卡", "页签", "Tab"],
    "menu": ["菜单", "导航栏", "下拉菜单", "Menu"],
    "alert": ["提示条", "警告条", "通知条", "Alert"],
    "avatar": ["头像", "用户头像", "个人头像", "Avatar"],
    "badge": ["徽标", "角标", "状态标", "Badge"],
}

TYPE_DESCRIPTIONS = {
    "card": "承载标题、副标题、摘要与图标的卡片容器",
    "button": "触发单一操作的按钮控件",
    "list_item": "列表中的可复用条目，可放置图标与两行文字",
    "banner": "用于活动推广或全局通知的横幅",
    "dialog": "用于确认、提示或补充操作的弹窗",
    "form": "带标签、输入控件和提交按钮的表单区域",
    "table": "展示结构化数据的表格",
    "tab": "在同一区域切换内容的标签页",
    "menu": "包含多个导航选项的菜单",
    "alert": "表达成功、警告或错误状态的提示条",
    "avatar": "展示用户或实体身份的头像",
    "badge": "表达状态、数量或分类的紧凑徽标",
}

NAME_QUALIFIERS = [
    "简约",
    "圆角",
    "横向",
    "纵向",
    "轻盈",
    "标准",
    "紧凑",
    "图文",
    "内容",
    "数据",
    "基础",
    "品牌",
    "描边",
    "柔和",
    "模块化",
    "信息",
    "详情",
    "陈列",
    "聚合",
    "日常",
]

COLOR_ORDER = ["blue", "red", "green", "orange", "purple", "teal", "yellow", "black", "white"]
COLOR_CN = {
    "blue": "蓝色",
    "red": "红色",
    "green": "绿色",
    "orange": "橙色",
    "purple": "紫色",
    "teal": "青色",
    "yellow": "黄色",
    "black": "黑色",
    "white": "白色",
}
COLOR_RGB = {
    "blue": (52, 112, 224),
    "red": (218, 70, 82),
    "green": (48, 164, 105),
    "orange": (239, 139, 54),
    "purple": (132, 85, 205),
    "teal": (30, 158, 160),
    "yellow": (235, 187, 48),
    "black": (62, 66, 74),
    "white": (241, 241, 238),
}

SUBTITLE_TYPES = {"card", "list_item", "banner", "alert"}
ORIENTATION_TYPES = {"card", "list_item", "banner", "alert"}
VERTICAL_DEFAULT_TYPES = {"dialog", "form", "table", "menu", "avatar", "badge"}
TYPE_EXTRA_TAGS = {
    "card": ["内容展示", "信息容器", "图文卡片"],
    "button": ["操作", "点击", "主操作"],
    "list_item": ["列表", "条目", "左图标右文字"],
    "banner": ["活动", "推广", "运营"],
    "dialog": ["确认", "中断", "覆盖层"],
    "form": ["输入", "录入", "校验"],
    "table": ["数据", "行列", "信息密度"],
    "tab": ["切换", "分段", "页签导航"],
    "menu": ["导航", "选项", "下拉"],
    "alert": ["反馈", "状态", "通知"],
    "avatar": ["用户", "身份", "人物"],
    "badge": ["状态", "计数", "分类"],
}


def generate_dataset(
    data_root: str | Path,
    per_type: int = 20,
    overwrite: bool = True,
) -> dict[str, Any]:
    root = Path(data_root)
    directories = {
        "thumbnails": root / "thumbnails",
        "layouts": root / "layouts",
        "screenshots": root / "screenshots",
    }
    for directory in directories.values():
        if overwrite and directory.exists():
            shutil.rmtree(directory)
        directory.mkdir(parents=True, exist_ok=True)
    (root / "components.jsonl").parent.mkdir(parents=True, exist_ok=True)

    components: list[Component] = []
    records: list[dict[str, Any]] = []
    for type_index, component_type in enumerate(COMPONENT_TYPES):
        for variant in range(per_type):
            component = _build_component(component_type, type_index, variant, root)
            components.append(component)
            records.append(_component_record(component))

    invalid_records, invalid_layout = _build_invalid_records(root, components[0])
    records.extend(invalid_records)
    (root / "components.jsonl").write_text(
        "\n".join(json.dumps(record, ensure_ascii=False) for record in records) + "\n",
        encoding="utf-8",
    )
    (root / "layouts" / "invalid_empty_layout.json").write_text(
        json.dumps({"component_id": "invalid_empty_layout", "elements": []}, ensure_ascii=False),
        encoding="utf-8",
    )

    queries = _build_queries(components, root)
    (root / "queries.json").write_text(
        json.dumps(
            {
                "description": (
                    "手工构造的本地查询集；relevance 为 0-3 级人工相关性等级"
                ),
                "queries": queries,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return {
        "data_root": str(root),
        "valid_components": len(components),
        "component_records": len(records),
        "queries": len(queries),
        "thumbnails": len(list((root / "thumbnails").glob("*.png"))),
        "layouts": len(list((root / "layouts").glob("*.json"))),
        "screenshots": len(list((root / "screenshots").glob("*.png"))),
    }


def _build_component(
    component_type: str,
    type_index: int,
    variant: int,
    root: Path,
) -> Component:
    color = COLOR_ORDER[variant % len(COLOR_ORDER)]
    rounded = variant % 3 != 1
    if component_type in SUBTITLE_TYPES:
        subtitle = variant % 3 != 2
    else:
        subtitle = False
    if component_type in ORIENTATION_TYPES:
        orientation = "horizontal" if variant % 2 == 0 else "vertical"
    else:
        orientation = (
            "vertical" if component_type in VERTICAL_DEFAULT_TYPES else "horizontal"
        )
    component_id = f"cmp_{component_type}_{variant:02d}"
    alias = TYPE_ALIASES[component_type][variant % len(TYPE_ALIASES[component_type])]
    name = f"{NAME_QUALIFIERS[variant]}{alias}"
    description = _description(component_type, color, rounded, subtitle, orientation)
    tags = _tags(component_type, color, rounded, subtitle, orientation)
    popularity = float((variant * 29 + type_index * 17 + 13) % 100)
    base_elements = template_elements(component_type, orientation, subtitle)
    elements = _perturb_elements(base_elements, variant, type_index)
    layout = LayoutRecord(component_id=component_id, elements=elements)

    thumbnail = f"thumbnails/{component_id}.png"
    layout_path = f"layouts/{component_id}.json"
    _write_layout(root / layout_path, component_id, elements)
    image = render_component_image(
        attributes={
            "component_type": component_type,
            "rounded": rounded,
            "subtitle": subtitle,
            "orientation": orientation,
            "primary_color": color,
        },
        elements=elements,
        width=96,
        height=64,
    )
    write_png(root / thumbnail, image)
    return Component(
        component_id=component_id,
        name=name,
        description=description,
        tags=tuple(tags),
        thumbnail=thumbnail,
        layout_path=layout_path,
        attributes={
            "component_type": component_type,
            "rounded": rounded,
            "subtitle": subtitle,
            "orientation": orientation,
            "primary_color": color,
        },
        popularity=popularity,
        layout=layout,
    )


def _description(
    component_type: str,
    color: str,
    rounded: bool,
    subtitle: bool,
    orientation: str,
) -> str:
    return (
        f"{TYPE_DESCRIPTIONS[component_type]}。"
        f"{'圆角' if rounded else '直角'}外观，主色{COLOR_CN[color]}，"
        f"{'横向' if orientation == 'horizontal' else '纵向'}排列，"
        f"{'带副标题与说明文字' if subtitle else '单行标题、无副标题'}。"
    )


def _tags(
    component_type: str,
    color: str,
    rounded: bool,
    subtitle: bool,
    orientation: str,
) -> list[str]:
    tags = [
        *TYPE_ALIASES[component_type],
        *TYPE_EXTRA_TAGS[component_type],
        COLOR_CN[color],
        f"主色{COLOR_CN[color]}",
        "圆角" if rounded else "直角",
        "横向排列" if orientation == "horizontal" else "纵向排列",
        "带副标题" if subtitle else "无副标题",
    ]
    if component_type in ORIENTATION_TYPES:
        tags.append("左图标右文字" if orientation == "horizontal" else "上图标下文字")
    if component_type == "card":
        tags.extend(["内容摘要", "带图标", "承载信息"])
    if component_type == "button":
        tags.extend(["可点击", "操作入口"])
    if component_type == "list_item":
        tags.extend(["左图标右文字", "两行文字", "可复用条目"])
    if component_type == "dialog":
        tags.extend(["确认弹窗", "标题正文", "遮罩层"])
    return list(dict.fromkeys(tags))


def _perturb_elements(
    elements: Iterable[LayoutElement], variant: int, type_index: int
) -> tuple[LayoutElement, ...]:
    shift_x = ((variant + type_index) % 5 - 2) * 0.003
    shift_y = ((variant * 3 + type_index) % 7 - 3) * 0.002
    scale = 1.0 + ((variant % 4) - 1.5) * 0.012
    output = []
    for element in elements:
        x, y, width, height = element.bbox
        cx = x + width / 2.0
        cy = y + height / 2.0
        scaled_width = width * scale
        scaled_height = height * scale
        new_x = max(0.0, min(1.0 - scaled_width, cx - scaled_width / 2.0 + shift_x))
        new_y = max(0.0, min(1.0 - scaled_height, cy - scaled_height / 2.0 + shift_y))
        output.append(
            LayoutElement(
                role=element.role,
                bbox=(new_x, new_y, scaled_width, scaled_height),
            )
        )
    return tuple(output)


def _write_layout(path: Path, component_id: str, elements: Iterable[LayoutElement]) -> None:
    payload = {
        "component_id": component_id,
        "coordinate_system": "relative_xywh",
        "elements": [
            {"role": element.role, "bbox": [round(value, 6) for value in element.bbox]}
            for element in elements
        ],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _component_record(component: Component) -> dict[str, Any]:
    return {
        "component_id": component.component_id,
        "name": component.name,
        "description": component.description,
        "tags": list(component.tags),
        "thumbnail": component.thumbnail,
        "layout_path": component.layout_path,
        "attributes": component.attributes,
        "popularity": component.popularity,
    }


def _build_invalid_records(
    root: Path, valid: Component
) -> tuple[list[dict[str, Any]], Path]:
    missing_name = {
        "component_id": "invalid_missing_name",
        "description": "故意缺少 name 字段的异常组件",
        "tags": ["异常"],
        "thumbnail": valid.thumbnail,
        "layout_path": valid.layout_path,
        "attributes": {"component_type": "card", "primary_color": "blue"},
        "popularity": 0,
    }
    empty_layout = {
        "component_id": "invalid_empty_layout",
        "name": "空版式异常组件",
        "description": "故意使用空版式的异常组件",
        "tags": ["异常"],
        "thumbnail": valid.thumbnail,
        "layout_path": "layouts/invalid_empty_layout.json",
        "attributes": {"component_type": "card", "primary_color": "blue"},
        "popularity": 0,
    }
    del root
    return [missing_name, empty_layout], Path("invalid_empty_layout.json")


def _build_queries(components: list[Component], root: Path) -> list[dict[str, Any]]:
    by_id = {component.component_id: component for component in components}
    queries: list[dict[str, Any]] = []

    def target_by_type(component_type: str, variant: int) -> Component:
        return by_id[f"cmp_{component_type}_{variant:02d}"]

    def add(
        query_id: str,
        text: str,
        target: Component | None,
        *,
        screenshot: Component | None = None,
        screenshot_constraints: dict[str, Any] | None = None,
        disable_vision: bool = False,
        layout: list[dict[str, Any]] | None = None,
        relevance: dict[str, int] | None = None,
        top_k: int = 10,
        note: str = "",
    ) -> dict[str, Any]:
        record: dict[str, Any] = {
            "query_id": query_id,
            "text": text,
            "top_k": top_k,
            "note": note,
        }
        if screenshot is not None:
            relative = f"screenshots/{query_id}.png"
            image = render_component_image(
                attributes=screenshot.attributes,
                elements=screenshot.layout.elements,
                width=120,
                height=80,
            )
            write_png(root / relative, image)
            record["screenshot"] = relative
        if screenshot_constraints:
            record["screenshot_constraints"] = screenshot_constraints
        if disable_vision:
            record["disable_vision"] = True
        if layout:
            record["layout"] = layout
        record["relevance"] = relevance or (
            _relevance_for_target(target, components) if target else {}
        )
        queries.append(record)
        return record

    card_blue = target_by_type("card", 0)
    add(
        "q01_text_card",
        f"一个带副标题的圆角信息卡片，主色蓝色，横向排列。{_describe(card_blue)}",
        card_blue,
        note="标准文本查询，名称之外还表达类型、副标题、圆角、颜色与排列",
    )
    semantic_card = target_by_type("card", 18)
    add(
        "q02_semantic_alias",
        "内容面板样式，名称可能不同；要蓝色主色、圆角和副标题，横向摆放",
        semantic_card,
        relevance=_relevance_for_target(
            semantic_card,
            components,
            grade2_attrs={"rounded", "subtitle", "orientation"},
        ),
        note="不用规范组件名，验证语义相近但命名不同时仍可召回",
    )
    list_vertical = target_by_type("list_item", 3)
    add(
        "q03_vertical_list",
        "顶部图标叠加两行文字的纵向胶囊列表项，主色橙色，带副标题",
        list_vertical,
        note="显式布局意图：纵向图标文字",
    )
    card_visual = target_by_type("card", 10)
    add(
        "q04_visual_only",
        "",
        card_visual,
        screenshot=card_visual,
        screenshot_constraints=dict(card_visual.attributes),
        relevance=_relevance_for_target(
            card_visual,
            components,
            grade2_attrs={"primary_color", "orientation"},
        ),
        note="纯截图查询：文本单路无法表达",
    )
    button_target = target_by_type("button", 2)
    add(
        "q05_text_visual_button",
        f"{_describe(button_target)}，截图也来自同类组件",
        button_target,
        screenshot=button_target,
        screenshot_constraints={
            "component_type": "button",
            "primary_color": button_target.attributes["primary_color"],
        },
        note="文本与截图约束一致，用于融合召回",
    )
    conflict_text_target = target_by_type("card", 10)
    conflict_image_target = target_by_type("card", 9)
    add(
        "q06_conflict",
        f"{_describe(conflict_text_target)}，以这段文字约束为准",
        conflict_text_target,
        screenshot=conflict_image_target,
        screenshot_constraints=dict(conflict_image_target.attributes),
        note="文本为红色横向，截图为蓝色纵向；文本约束优先",
    )
    alert_target = target_by_type("alert", 4)
    add(
        "q07_vision_disabled",
        _describe(alert_target) + "，这次只看文本和版式",
        alert_target,
        screenshot=target_by_type("alert", 12),
        screenshot_constraints=dict(alert_target.attributes),
        disable_vision=True,
        note="视觉路显式关闭，重排应退回文本+布局可解释路径",
    )
    add(
        "q08_tab",
        _describe(target_by_type("tab", 5)),
        target_by_type("tab", 5),
        note="标签页文本查询",
    )
    add(
        "q09_dialog",
        _describe(target_by_type("dialog", 7)),
        target_by_type("dialog", 7),
        note="弹窗文本查询",
    )
    add(
        "q10_form",
        _describe(target_by_type("form", 3)),
        target_by_type("form", 3),
        note="表单文本查询",
    )
    add(
        "q11_table",
        _describe(target_by_type("table", 2)),
        target_by_type("table", 2),
        note="表格文本查询",
    )
    add(
        "q12_menu",
        _describe(target_by_type("menu", 11)),
        target_by_type("menu", 11),
        note="菜单文本查询",
    )
    add(
        "q13_avatar",
        _describe(target_by_type("avatar", 6)),
        target_by_type("avatar", 6),
        note="头像文本查询",
    )
    add(
        "q14_badge",
        _describe(target_by_type("badge", 1)),
        target_by_type("badge", 1),
        note="徽标文本查询",
    )
    banner_target = target_by_type("banner", 4)
    add(
        "q15_banner_multimodal",
        _describe(banner_target) + "，同时参考截图配色与区域结构",
        banner_target,
        screenshot=banner_target,
        screenshot_constraints=dict(banner_target.attributes),
        note="横幅文本+截图融合查询",
    )
    red_card = target_by_type("card", 10)
    add(
        "q16_explicit_layout",
        "红色横向卡片，带副标题，使用给定的图标文字版式",
        red_card,
        screenshot=red_card,
        layout=[
            {
                "role": element.role,
                "bbox": list(element.bbox),
            }
            for element in template_elements(
                "card",
                red_card.attributes["orientation"],
                bool(red_card.attributes["subtitle"]),
            )
        ],
        note="查询自带显式版式结构，可用于截图版式意图适配",
    )
    add(
        "q17_fuzzy_typo",
        "卡片上的副标提、园角、蓝",
        card_blue,
        relevance=_relevance_for_target(
            card_blue,
            components,
            grade2_attrs={"primary_color", "rounded", "subtitle"},
        ),
        note="未登录错词，验证近似标签匹配不会直接丢弃查询",
    )

    # Negative/error cases are first-class batch records.
    queries.extend(
        [
            {
                "query_id": "e01_empty",
                "text": "",
                "relevance": {},
                "note": "空文本且无截图，预期 E_EMPTY_QUERY",
            },
            {
                "query_id": "e02_missing_screenshot",
                "text": "蓝色圆角卡片",
                "screenshot": "screenshots/not_found.png",
                "relevance": {},
                "note": "截图不存在，预期 E_SCREENSHOT_NOT_FOUND",
            },
            {
                "query_id": "e03_corrupt_screenshot",
                "text": "带副标题的卡片截图",
                "screenshot": "screenshots/corrupt.png",
                "relevance": {},
                "note": "截图无法解码，预期 E_SCREENSHOT_DECODE",
            },
            {
                "query_id": "e04_bad_type",
                "text": 123,
                "relevance": {},
                "note": "text 字段类型错误，预期 E_QUERY_INVALID",
            },
            {
                "query_id": "e05_bad_topk",
                "text": "蓝色按钮",
                "top_k": "abc",
                "relevance": {},
                "note": "top_k 非整数，预期 E_QUERY_INVALID",
            },
        ]
    )
    (root / "screenshots" / "corrupt.png").write_bytes(
        b"\x89PNG\r\n\x1a\nthis is deliberately not a valid PNG chunk stream"
    )
    return queries


def _describe(component: Component) -> str:
    attrs = component.attributes
    color = COLOR_CN[str(attrs["primary_color"])]
    rounded_text = "圆角" if attrs["rounded"] else "直角"
    subtitle_text = "带副标题" if attrs["subtitle"] else "无副标题"
    orientation_text = (
        "横向排列" if attrs["orientation"] == "horizontal" else "纵向排列"
    )
    return (
        f"一个{color}{rounded_text}{TYPE_CN[str(attrs['component_type'])]}，"
        f"{subtitle_text}，{orientation_text}"
    )


def _relevance_for_target(
    target: Component | None,
    components: list[Component],
    grade2_attrs: set[str] | None = None,
) -> dict[str, int]:
    if target is None:
        return {}
    del grade2_attrs
    component_type = target.attributes["component_type"]
    relevance: dict[str, int] = {}
    for component in components:
        if component.attributes.get("component_type") != component_type:
            continue
        if component.component_id == target.component_id:
            relevance[component.component_id] = 3
            continue
        color_match = component.attributes.get(
            "primary_color"
        ) == target.attributes.get("primary_color")
        shape_match = component.attributes.get("rounded") == target.attributes.get(
            "rounded"
        )
        subtitle_match = component.attributes.get(
            "subtitle"
        ) == target.attributes.get("subtitle")
        orientation_match = component.attributes.get(
            "orientation"
        ) == target.attributes.get("orientation")
        if color_match and (shape_match or subtitle_match or orientation_match):
            relevance[component.component_id] = 2
        elif color_match or (shape_match and subtitle_match and orientation_match):
            relevance[component.component_id] = 1
    return relevance


def render_component_image(
    attributes: dict[str, Any],
    elements: Iterable[LayoutElement],
    width: int = 96,
    height: int = 64,
) -> np.ndarray:
    canvas = np.full((height, width, 3), (246, 247, 249), dtype=np.uint8)
    primary = np.asarray(
        COLOR_RGB.get(str(attributes.get("primary_color", "blue")), (52, 112, 224)),
        dtype=np.float32,
    )
    rounded = bool(attributes.get("rounded", True))
    for element in sorted(elements, key=lambda item: (-item.area, item.role)):
        x, y, box_width, box_height = element.bbox
        px = int(round(x * width))
        py = int(round(y * height))
        pw = max(1, int(round(box_width * width)))
        ph = max(1, int(round(box_height * height)))
        role = element.role
        if role == "surface":
            fill = _blend(primary, np.asarray((255, 255, 255)), 0.14)
            radius = min(pw, ph) * (0.30 if rounded else 0.05)
            _draw_box(canvas, px, py, pw, ph, fill, radius)
        elif role in {"icon", "media"}:
            fill = _blend(primary, np.asarray((25, 30, 40)), 0.22)
            radius = min(pw, ph) * (0.45 if str(attributes["component_type"]) == "avatar" else 0.22)
            _draw_box(canvas, px, py, pw, ph, fill, radius)
        elif role in {"button"}:
            fill = _blend(primary, np.asarray((20, 24, 30)), 0.35)
            _draw_box(canvas, px, py, pw, ph, fill, min(pw, ph) * 0.30)
        elif role in {"title", "heading", "text"}:
            _draw_text_lines(canvas, px, py, pw, ph, (54, 58, 66), 3)
        elif role in {"subtitle", "body", "description"}:
            _draw_text_lines(canvas, px, py, pw, ph, (116, 121, 132), 2)
        elif role in {"label"}:
            _draw_text_lines(canvas, px, py, pw, ph, (248, 249, 251), 2)
        elif role in {"header"}:
            _draw_text_lines(canvas, px, py, pw, ph, _blend(primary, np.asarray((255, 255, 255)), 0.55).astype(np.uint8), 2)
        elif role in {"row_a", "row_b", "item_a", "item_b", "item_c", "tab_a", "tab_b", "active_tab", "control"}:
            _draw_text_lines(canvas, px, py, pw, ph, (149, 153, 162), 2)
    return canvas


def _draw_box(
    canvas: np.ndarray,
    x: int,
    y: int,
    width: int,
    height: int,
    color: np.ndarray,
    radius: float,
) -> None:
    if width <= 0 or height <= 0:
        return
    x0 = max(0, x)
    y0 = max(0, y)
    x1 = min(canvas.shape[1], x + width)
    y1 = min(canvas.shape[0], y + height)
    if x1 <= x0 or y1 <= y0:
        return
    yy, xx = np.ogrid[y0:y1, x0:x1]
    local_x = xx - x
    local_y = yy - y
    radius = max(0.0, min(radius, width / 2.0, height / 2.0))
    if radius <= 0:
        mask = np.ones((y1 - y0, x1 - x0), dtype=bool)
    else:
        nearest_x = np.clip(local_x, radius, width - radius)
        nearest_y = np.clip(local_y, radius, height - radius)
        mask = (local_x - nearest_x) ** 2 + (local_y - nearest_y) ** 2 <= radius**2
    fill = np.clip(np.asarray(color, dtype=np.float32), 0, 255).astype(np.uint8)
    canvas[y0:y1, x0:x1][mask] = fill


def _draw_text_lines(
    canvas: np.ndarray,
    x: int,
    y: int,
    width: int,
    height: int,
    color: tuple[int, int, int] | np.ndarray,
    line_count: int,
) -> None:
    line_count = max(1, min(3, line_count))
    gap = max(1, height // (line_count * 3 + 1))
    line_height = max(1, (height - gap * (line_count + 1)) // line_count)
    for index in range(line_count):
        line_y = y + gap + index * (line_height + gap)
        line_width = int(width * (0.92 if index == 0 else 0.72))
        x0 = max(0, x)
        x1 = min(canvas.shape[1], x + line_width)
        y0 = max(0, line_y)
        y1 = min(canvas.shape[0], line_y + line_height)
        if x1 > x0 and y1 > y0:
            canvas[y0:y1, x0:x1] = np.clip(
                np.asarray(color, dtype=np.float32), 0, 255
            ).astype(np.uint8)


def _blend(
    left: np.ndarray, right: np.ndarray, ratio: float
) -> np.ndarray:
    return np.clip(left * (1.0 - ratio) + right * ratio, 0, 255).astype(np.float32)
