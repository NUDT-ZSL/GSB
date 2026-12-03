"""把潜变量解码结果渲染为逐帧 PNG 演示序列。"""
from __future__ import annotations

import os
from typing import Sequence

from PIL import Image, ImageDraw

from .config import frame_file_name
from .tool_art import draw_tool_on_image


def render_frame_sequence(
    positions: Sequence[tuple[float, float]],
    thetas: Sequence[float],
    tool_ids: Sequence[str],
    background_image_path: str,
    frames_dir: str,
) -> list[str]:
    """按全局帧序号写出 frame_00000.png ...，返回帧路径列表。

    背景固定为标定用工件轮廓图；每帧在解码端点处绘制对应工具（姿态角来自
    潜变量姿态修正）。渲染过程无随机源、无时间戳，保证同配置逐像素复现。
    """
    os.makedirs(frames_dir, exist_ok=True)
    # 清理上一次运行遗留的同名序列帧，保证目录内容与本次帧数严格一致
    for stale in os.listdir(frames_dir):
        if stale.startswith("frame_") and stale.endswith(".png"):
            os.remove(os.path.join(frames_dir, stale))
    background = Image.open(background_image_path).convert("RGB")
    paths: list[str] = []
    total = len(positions)
    for frame_index in range(total):
        frame = background.copy()
        x, y = positions[frame_index]
        draw_tool_on_image(
            frame,
            tool_ids[frame_index],
            (float(x), float(y)),
            float(thetas[frame_index]),
        )
        name = frame_file_name(frame_index)
        path = os.path.join(frames_dir, name)
        frame.save(path, format="PNG")
        paths.append(path)
    return paths


def write_replay_gif(frame_paths: Sequence[str], gif_path: str, duration_ms: int = 120) -> str:
    """把帧区间重放为 GIF（教师回看某步区间）。"""
    os.makedirs(os.path.dirname(os.path.abspath(gif_path)), exist_ok=True)
    images = [Image.open(p).convert("P", palette=Image.ADAPTIVE) for p in frame_paths]
    if not images:
        raise ValueError("空帧区间，无法生成回放 GIF")
    images[0].save(
        gif_path,
        save_all=True,
        append_images=images[1:],
        duration=duration_ms,
        loop=0,
        optimize=False,
    )
    for image in images:
        image.close()
    return gif_path


def write_contact_sheet(frame_paths: Sequence[str], sheet_path: str, columns: int = 6,
                        thumb_size: tuple[int, int] = (240, 153)) -> str:
    """抽取区间内均匀采样帧生成联系表 PNG，便于课堂快速定位。"""
    os.makedirs(os.path.dirname(os.path.abspath(sheet_path)), exist_ok=True)
    count = len(frame_paths)
    sample_count = min(columns * 2, count)
    indices = [round(i * (count - 1) / max(1, sample_count - 1)) for i in range(sample_count)]
    indices = sorted(set(indices))
    rows = (len(indices) + columns - 1) // columns
    cell_w, cell_h = thumb_size
    sheet = Image.new("RGB", (columns * cell_w, rows * (cell_h + 18)), (255, 255, 255))
    draw = ImageDraw.Draw(sheet)
    for slot, idx in enumerate(indices):
        with Image.open(frame_paths[idx]) as frame:
            thumb = frame.convert("RGB").resize(thumb_size, Image.BILINEAR)
        col, row = slot % columns, slot // columns
        sheet.paste(thumb, (col * cell_w, row * (cell_h + 18) + 16))
        draw.text((col * cell_w + 4, row * (cell_h + 18) + 2), f"frame {idx:05d}", fill=(20, 20, 20))
    sheet.save(sheet_path, format="PNG")
    return sheet_path
