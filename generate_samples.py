#!/usr/bin/env python3
"""Generate deterministic annotated screenshots for local acceptance tests."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont


PALETTES: dict[str, dict[str, tuple[int, int, int]]] = {
    "light": {
        "page": (245, 246, 248),
        "surface": (255, 255, 255),
        "text": (28, 32, 38),
        "muted": (112, 118, 128),
        "border": (169, 176, 188),
        "accent": (31, 111, 235),
        "accent_text": (255, 255, 255),
        "disabled_border": (211, 215, 222),
        "disabled_surface": (249, 250, 251),
        "disabled_text": (164, 170, 180),
    },
    "dark": {
        "page": (25, 28, 34),
        "surface": (38, 43, 52),
        "text": (236, 239, 245),
        "muted": (151, 160, 176),
        "border": (88, 97, 113),
        "accent": (89, 166, 255),
        "accent_text": (15, 23, 35),
        "disabled_border": (55, 61, 72),
        "disabled_surface": (32, 36, 43),
        "disabled_text": (105, 113, 127),
    },
}


@dataclass
class PlannedControl:
    name: str
    category: str
    x: int
    y: int
    w: int
    h: int
    states: dict[str, bool]
    row: int
    label: str | None = None
    hover: float = 0.0
    texts: dict[str, Any] = field(default_factory=dict)


def _font(size: int) -> ImageFont.ImageFont:
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _scale_box(control: PlannedControl, scale: float) -> tuple[int, int, int, int]:
    return (
        round(control.x * scale),
        round(control.y * scale),
        round((control.x + control.w) * scale),
        round((control.y + control.h) * scale),
    )


def _blend(color: tuple[int, int, int], other: tuple[int, int, int], alpha: float) -> tuple[int, int, int]:
    return tuple(round(a * (1.0 - alpha) + b * alpha) for a, b in zip(color, other))


def _draw_control(
    image: Image.Image,
    control: PlannedControl,
    scale: float,
    palette: dict[str, tuple[int, int, int]],
) -> None:
    draw = ImageDraw.Draw(image, "RGBA")
    x1, y1, x2, y2 = _scale_box(control, scale)
    radius = max(2, round((12 if control.category == "checkbox" else 8) * scale))
    disabled = bool(control.states.get("disabled"))
    focused = bool(control.states.get("focused"))
    selected = bool(control.states.get("selected"))
    if focused:
        ring = 3
        draw.rounded_rectangle(
            (x1 - ring * scale, y1 - ring * scale, x2 + ring * scale, y2 + ring * scale),
            radius=radius + ring,
            outline=(*palette["accent"], 255),
            width=max(1, round(2 * scale)),
        )
    if control.category == "button":
        fill = palette["disabled_surface"] if disabled else palette["accent"]
        outline = palette["disabled_border"] if disabled else palette["accent"]
        text_color = palette["disabled_text"] if disabled else palette["accent_text"]
        draw.rounded_rectangle((x1, y1, x2, y2), radius=radius, fill=(*fill, 255), outline=(*outline, 255), width=max(1, round(scale)))
    elif control.category in {"input", "dropdown"}:
        fill = palette["disabled_surface"] if disabled else palette["surface"]
        outline = palette["disabled_border"] if disabled else palette["border"]
        text_color = palette["disabled_text"] if disabled else palette["muted"]
        draw.rounded_rectangle((x1, y1, x2, y2), radius=radius, fill=(*fill, 255), outline=(*outline, 255), width=max(1, round(scale)))
    else:
        fill = palette["accent"] if selected else (palette["disabled_surface"] if disabled else palette["surface"])
        outline = palette["accent"] if selected else (palette["disabled_border"] if disabled else palette["border"])
        text_color = palette["accent_text"] if selected else palette["text"]
        draw.rounded_rectangle((x1, y1, x2, y2), radius=radius, fill=(*fill, 255), outline=(*outline, 255), width=max(1, round(scale)))

    font = _font(max(9, round(14 * scale)))
    if control.category == "input":
        text = str(control.texts.get("value", ""))
        draw.text((x1 + round(12 * scale), y1 + (y2 - y1) / 2), text, font=font, fill=(*text_color, 255), anchor="lm")
    elif control.category == "dropdown":
        text = str(control.texts.get("value", ""))
        draw.text((x1 + round(12 * scale), y1 + (y2 - y1) / 2), text, font=font, fill=(*text_color, 255), anchor="lm")
        cx = x2 - round(16 * scale)
        cy = y1 + (y2 - y1) / 2
        arrow = [
            (cx - 5 * scale, cy - 1 * scale),
            (cx + 5 * scale, cy - 1 * scale),
            (cx, cy + 4 * scale),
        ]
        draw.polygon(arrow, fill=(*text_color, 255))
    elif control.category == "button":
        text = str(control.texts.get("value", "Continue"))
        draw.text(((x1 + x2) / 2, (y1 + y2) / 2), text, font=font, fill=(*text_color, 255), anchor="mm")
        if disabled:
            draw.line((x1 + 10 * scale, y2 - 8 * scale, x2 - 10 * scale, y2 - 8 * scale), fill=(*palette["disabled_border"], 255))
    else:
        if selected:
            cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
            draw.line(
                (
                    cx - 5 * scale,
                    cy,
                    cx - 1 * scale,
                    cy + 4 * scale,
                    cx + 6 * scale,
                    cy - 5 * scale,
                ),
                fill=(*text_color, 255),
                width=max(1, round(2 * scale)),
            )
    if control.hover > 0:
        array = np.asarray(image, dtype=np.float32).copy()
        region = array[y1:y2, x1:x2]
        array[y1:y2, x1:x2] = region * (1.0 - control.hover) + 255.0 * control.hover
        image.paste(Image.fromarray(np.clip(array, 0, 255).astype(np.uint8), "RGB"))


def _plan_form() -> list[PlannedControl]:
    enabled = {"enabled": True, "disabled": False, "selected": False, "focused": False}
    plans: list[PlannedControl] = []
    rows = [
        (132, [("input", "Display name", "Ada Lovelace"), ("dropdown", "Timezone", "UTC+08:00")]),
        (232, [("input", "Email", "ada@example.com"), ("dropdown", "Language", "English")]),
    ]
    for row_index, (y, entries) in enumerate(rows, start=1):
        plans.append(
            PlannedControl(
                f"r{row_index}_label", "label", 72, y + 10, 135, 24, {}, row_index, label=None,
                texts={"value": entries[0][1]},
            )
        )
        plans.append(
            PlannedControl(
                f"r{row_index}_input", "input", 250, y, 370, 44, dict(enabled), row_index,
                label=f"r{row_index}_label", texts={"value": entries[0][2]},
            )
        )
        plans.append(
            PlannedControl(
                f"r{row_index}_dropdown", "dropdown", 650, y, 230, 44, dict(enabled), row_index,
                label=f"r{row_index}_input", texts={"value": entries[1][2]},
            )
        )
        plans.append(
            PlannedControl(
                f"r{row_index}_button", "button", 920, y, 180, 44, dict(enabled), row_index,
                label=f"r{row_index}_dropdown", texts={"value": "Save" if row_index == 1 else "Apply"},
            )
        )
    plans.append(PlannedControl("r3_label_a", "label", 72, 349, 112, 24, {}, 3, texts={"value": "Notifications"}))
    plans.append(PlannedControl("r3_check_a", "checkbox", 220, 338, 28, 28, dict(enabled), 3, label="r3_label_a"))
    plans.append(PlannedControl("r3_label_b", "label", 292, 349, 92, 24, {}, 3, texts={"value": "Newsletter"}))
    plans.append(
        PlannedControl(
            "r3_check_b", "checkbox", 410, 338, 28, 28,
            {"enabled": True, "disabled": False, "selected": True, "focused": False}, 3,
            label="r3_label_b",
        )
    )
    disabled_focus = {"enabled": False, "disabled": True, "selected": False, "focused": True}
    plans.append(PlannedControl("r3_disabled_focus", "button", 700, 330, 190, 44, disabled_focus, 3, texts={"value": "Unavailable"}))
    plans.append(
        PlannedControl("r3_button", "button", 930, 330, 170, 44, dict(enabled), 3, texts={"value": "Continue"})
    )
    plans.append(
        PlannedControl("r4_touch_left", "button", 90, 438, 210, 46, dict(enabled), 4, hover=0.30,
                       texts={"value": "Hovered"})
    )
    plans.append(PlannedControl("r4_touch_right", "button", 300, 438, 210, 46, dict(enabled), 4, texts={"value": "Adjacent"}))
    plans.append(PlannedControl("r4_dropdown", "dropdown", 560, 438, 250, 46, dict(enabled), 4, texts={"value": "Options"}))
    plans.append(
        PlannedControl(
            "r5_disabled_input", "input", 90, 540, 360, 44,
            {"enabled": False, "disabled": True, "selected": False, "focused": False}, 5,
            texts={"value": "Read only"},
        )
    )
    plans.append(
        PlannedControl(
            "r5_focus_input", "input", 500, 540, 350, 44,
            {"enabled": True, "disabled": False, "selected": False, "focused": True}, 5,
            texts={"value": "Focused value"},
        )
    )
    plans.append(PlannedControl("r5_button", "button", 900, 540, 200, 44, dict(enabled), 5, texts={"value": "Submit"}))
    return plans


def _render(theme: str, scale: float, plans: list[PlannedControl]) -> tuple[Image.Image, list[dict[str, Any]]]:
    palette = PALETTES[theme]
    width, height = round(1280 * scale), round(800 * scale)
    image = Image.new("RGB", (width, height), palette["page"])
    draw = ImageDraw.Draw(image)
    font = _font(max(10, round(15 * scale)))
    for control in plans:
        if control.category == "label":
            x1, y1, _, _ = _scale_box(control, scale)
            draw.text(
                (x1, y1),
                str(control.texts.get("value", control.name)),
                font=font,
                fill=(*palette["text"], 255),
            )
    for control in plans:
        if control.category != "label":
            _draw_control(image, control, scale, palette)
    truth_controls: list[dict[str, Any]] = []
    for control in plans:
        if control.category == "label":
            continue
        x1, y1, x2, y2 = _scale_box(control, scale)
        truth_controls.append(
            {
                "id": control.name,
                "category": control.category,
                "bbox": [x1, y1, x2 - x1, y2 - y1],
                "bbox_normalized": [
                    round(x1 / width, 7),
                    round(y1 / height, 7),
                    round((x2 - x1) / width, 7),
                    round((y2 - y1) / height, 7),
                ],
                "states": dict(control.states),
                "row_id": f"row_{control.row}",
                "group_id": f"group_{control.row}",
                "hover_overlay_alpha": control.hover,
                "label_for": control.label,
            }
        )
    return image, truth_controls


def generate(output_directory: str | Path) -> dict[str, Any]:
    output = Path(output_directory)
    images_dir = output / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    np.random.seed(20261130)
    plans = _plan_form()
    truth_images: list[dict[str, Any]] = []
    for theme in ("light", "dark"):
        for scale in (1.0, 1.5):
            image, controls = _render(theme, scale, plans)
            filename = f"form_{theme}_{round(scale * 100)}.png"
            image.save(images_dir / filename)
            truth_images.append(
                {
                    "image": filename,
                    "width": image.width,
                    "height": image.height,
                    "theme": theme,
                    "scale": scale,
                    "controls": controls,
                }
            )
    classes = {
        "version": 1,
        "classes": [
            {
                "name": "button",
                "aspect_ratio": [1.15, 7.0],
                "fill": "accent_or_disabled_surface",
                "marker": "none",
            },
            {
                "name": "input",
                "aspect_ratio": [2.0, 10.0],
                "fill": "neutral_surface",
                "marker": "none",
            },
            {
                "name": "dropdown",
                "aspect_ratio": [2.0, 8.0],
                "fill": "neutral_surface",
                "marker": "chevron",
            },
            {
                "name": "checkbox",
                "aspect_ratio": [0.72, 1.38],
                "marker": "check",
            },
        ],
    }
    truth = {
        "schema_version": "1.0",
        "images": truth_images,
    }
    config = {
        "normalization": {"base_width": 1280, "base_height": 800},
        "review": {"confidence_threshold": 0.64, "write_thumbnails": True},
    }
    (output / "classes.json").write_text(json.dumps(classes, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "truth.json").write_text(json.dumps(truth, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "config.json").write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"images": len(truth_images), "controls": sum(len(item["controls"]) for item in truth_images)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", nargs="?", default="samples")
    args = parser.parse_args()
    summary = generate(args.output)
    print(json.dumps({"status": "ok", "output": str(Path(args.output).resolve()), **summary}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
