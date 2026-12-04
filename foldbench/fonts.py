"""Font resolution for PIL drawing; prefers a CJK font and falls back."""
from __future__ import annotations

import os
from functools import lru_cache

from PIL import ImageFont

CANDIDATE_FONTS = [
    os.path.expanduser("~/.local/share/fonts/Noto Sans SC (TrueType).otf"),
    "/mnt/c/Windows/Fonts/Noto Sans SC (TrueType).otf",
    "/mnt/c/Windows/Fonts/Noto Sans SC Bold (TrueType).otf",
    "/mnt/c/Windows/Fonts/msyh.ttc",
    "/mnt/c/Windows/Fonts/simhei.ttf",
    "/mnt/c/Windows/Fonts/Deng.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]

CANDIDATE_BOLD = [
    "/mnt/c/Windows/Fonts/Noto Sans SC Bold (TrueType).otf",
    os.path.expanduser("~/.local/share/fonts/Noto Sans SC Bold (TrueType).otf"),
    "/mnt/c/Windows/Fonts/msyhbd.ttc",
    "/mnt/c/Windows/Fonts/simhei.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]


@lru_cache(maxsize=1)
def cjk_font_path():
    for path in CANDIDATE_FONTS:
        if os.path.isfile(path):
            return path
    return None


@lru_cache(maxsize=1)
def bold_font_path():
    for path in CANDIDATE_BOLD:
        if os.path.isfile(path):
            return path
    return cjk_font_path()


@lru_cache(maxsize=128)
def load_font(size, bold=False):
    """Load (and cache) a TrueType font at ``size``; fall back to default."""
    path = bold_font_path() if bold else cjk_font_path()
    if path:
        try:
            return ImageFont.truetype(path, size=size)
        except Exception:
            pass
    return ImageFont.load_default()


def has_cjk_font():
    return cjk_font_path() is not None
