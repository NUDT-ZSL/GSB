"""配准与目标掩码诊断视图。

每个触发事件输出一张确定性联系表：

* 第一行：逐帧对齐叠影（参考帧红、配准帧绿，重合良好时呈黄色）。
* 第二行：背景多帧均值降噪图，以及兽类掩码叠加图与去拖影关键帧。

联系表底部标注建议重拍/重新布点的帧（清晰度或信噪比过低）。
"""

from __future__ import annotations

import io

import numpy as np
from PIL import Image, ImageDraw

from .utils import to_uint8


def _gray_rgb(frame: np.ndarray) -> np.ndarray:
    gray = to_uint8(frame)
    return np.repeat(gray[:, :, None], 3, axis=2)


def overlay_frames(reference: np.ndarray, aligned: np.ndarray) -> np.ndarray:
    rgb = np.zeros((reference.shape[0], reference.shape[1], 3), dtype=np.uint8)
    rgb[:, :, 0] = to_uint8(reference)
    rgb[:, :, 1] = to_uint8(aligned)
    rgb[:, :, 2] = (to_uint8(reference) // 4 + to_uint8(aligned) // 4)
    return rgb


def overlay_mask(frame: np.ndarray, mask: np.ndarray) -> np.ndarray:
    rgb = _gray_rgb(frame)
    rgb[mask, 0] = np.maximum(rgb[mask, 0], 220)
    rgb[mask, 1] = np.minimum(rgb[mask, 1], 90)
    rgb[mask, 2] = np.minimum(rgb[mask, 2], 90)
    return rgb


def _label(image: Image.Image, text: str) -> None:
    draw = ImageDraw.Draw(image)
    draw.rectangle([(0, 0), (image.width, 11)], fill=(0, 0, 0))
    draw.text((2, 1), text, fill=(255, 255, 255))


def render_event_sheet(event_id: str, reference: np.ndarray,
                       registered: list, frame_ids: list,
                       background: np.ndarray, mask: np.ndarray,
                       keyframe: np.ndarray,
                       reshoot_frame_ids: list) -> bytes:
    panels = []
    for index, aligned in enumerate(registered):
        panel = Image.fromarray(overlay_frames(reference, aligned), "RGB")
        _label(panel, f"{frame_ids[index]} overlay")
        panels.append(panel)
    bg_panel = Image.fromarray(_gray_rgb(background), "RGB")
    _label(bg_panel, "background mean")
    mask_panel = Image.fromarray(overlay_mask(keyframe, mask), "RGB")
    _label(mask_panel, "mask overlay")
    key_panel = Image.fromarray(_gray_rgb(keyframe), "RGB")
    _label(key_panel, f"{event_id} keyframe")
    panels.extend([bg_panel, mask_panel, key_panel])

    columns = max(len(registered), 3)
    panel_w, panel_h = panels[0].size
    header = 16
    sheet = Image.new("RGB", (columns * panel_w, 2 * panel_h + header),
                      (32, 32, 32))
    draw = ImageDraw.Draw(sheet)
    note = "reshoot/redeploy: " + (
        ",".join(reshoot_frame_ids) if reshoot_frame_ids else "none"
    )
    draw.text((2, 2), f"{event_id} diagnostic  |  {note}",
              fill=(255, 255, 255))
    for index, panel in enumerate(panels[:len(registered)]):
        sheet.paste(panel, (index * panel_w, header))
    second_row = panels[len(registered):]
    for index, panel in enumerate(second_row):
        sheet.paste(panel, (index * panel_w, header + panel_h))

    buffer = io.BytesIO()
    sheet.save(buffer, format="PNG", optimize=False, compress_level=6)
    return buffer.getvalue()
