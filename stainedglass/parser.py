"""色片输入解析与校验（业务要求 1）。

校验失败的色片写入 :class:`ParseError` 并从后续流水线剔除，绝不做
顶点修补、光谱外推之类的默认修正。
"""

from __future__ import annotations

from typing import Iterable

from .geometry import is_simple_polygon, polygon_area
from .models import (
    ERR_BAD_POLYGON,
    ERR_BAD_SPECTRUM,
    ERR_CONFLICT_ADJ,
    ERR_DUPLICATE_ID,
    ERR_MISSING_NEIGHBOR,
    ERR_SELF_INTERSECT,
    GlassPieceInput,
    ParseError,
)


def _validate_shape(piece: GlassPieceInput) -> list[ParseError]:
    errors: list[ParseError] = []
    polygon = list(piece.polygon)
    if len(polygon) < 3:
        errors.append(ParseError(piece.piece_id, ERR_BAD_POLYGON, "多边形顶点少于 3 个"))
        return errors
    if polygon_area(polygon) <= 1e-12:
        errors.append(ParseError(piece.piece_id, ERR_BAD_POLYGON, "多边形退化，面积为 0"))
    if not is_simple_polygon(polygon):
        errors.append(ParseError(piece.piece_id, ERR_SELF_INTERSECT, "多边形轮廓存在自交或重复顶点"))
    return errors


def _validate_spectrum(piece: GlassPieceInput) -> list[ParseError]:
    errors: list[ParseError] = []
    spectrum = list(piece.spectrum)
    if len(spectrum) < 2:
        errors.append(ParseError(piece.piece_id, ERR_BAD_SPECTRUM, "光谱采样点少于 2 个"))
        return errors
    prev_wl = None
    for wl, tr in spectrum:
        if not (0.0 <= tr <= 1.0):
            errors.append(ParseError(piece.piece_id, ERR_BAD_SPECTRUM, f"透射率越界: {tr}"))
            break
    for wl, _ in spectrum:
        if prev_wl is not None and wl <= prev_wl:
            errors.append(ParseError(piece.piece_id, ERR_BAD_SPECTRUM, "光谱波长必须严格递增"))
            break
        prev_wl = wl
    if piece.thickness_mm <= 0.0:
        errors.append(ParseError(piece.piece_id, ERR_BAD_SPECTRUM, "玻璃厚度必须为正"))
    if piece.refractive_index <= 1.0:
        errors.append(ParseError(piece.piece_id, ERR_BAD_SPECTRUM, "折射率必须大于 1"))
    return errors


def parse_pieces(pieces: Iterable[GlassPieceInput]) -> tuple[dict[str, GlassPieceInput], list[ParseError]]:
    """解析并校验全部色片输入。

    返回 ``(有效色片字典, 错误条目)``；编号重复的后续条目、轮廓/光谱
    非法条目以及邻接声明矛盾条目均被跳过。
    """
    errors: list[ParseError] = []
    valid: dict[str, GlassPieceInput] = {}
    seen: set[str] = set()
    candidates: dict[str, GlassPieceInput] = {}

    for piece in pieces:
        if piece.piece_id in seen:
            errors.append(
                ParseError(piece.piece_id, ERR_DUPLICATE_ID, f"色片编号 {piece.piece_id} 重复，该条目被跳过")
            )
            continue
        seen.add(piece.piece_id)
        piece_errors = _validate_shape(piece) + _validate_spectrum(piece)
        if piece_errors:
            errors.extend(piece_errors)
            continue
        candidates[piece.piece_id] = piece

    # 邻接声明全局互校：指向缺失色片或单向声明均属互相矛盾。
    bad_ids: set[str] = set()
    for piece in candidates.values():
        for neighbor in sorted(piece.neighbors):
            if neighbor not in candidates:
                bad_ids.add(piece.piece_id)
                errors.append(
                    ParseError(
                        piece.piece_id,
                        ERR_MISSING_NEIGHBOR,
                        f"邻接声明指向不存在的色片 {neighbor}",
                    )
                )
                continue
            if piece.piece_id not in candidates[neighbor].neighbors:
                bad_ids.add(piece.piece_id)
                bad_ids.add(neighbor)
                errors.append(
                    ParseError(
                        piece.piece_id,
                        ERR_CONFLICT_ADJ,
                        f"{piece.piece_id} 声明邻接 {neighbor}，但未被对方声明",
                    )
                )
                errors.append(
                    ParseError(
                        neighbor,
                        ERR_CONFLICT_ADJ,
                        f"{neighbor} 与 {piece.piece_id} 的邻接声明互相矛盾",
                    )
                )

    for piece_id in sorted(bad_ids):
        candidates.pop(piece_id, None)
    valid = dict(sorted(candidates.items()))
    errors.sort(key=lambda e: (e.piece_id, e.code, e.detail))
    return valid, errors
