"""Small Pillow/NumPy image helpers."""
from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw


def read_gray(path):
    return np.asarray(Image.open(path).convert("L"), dtype=np.uint8)


def read_rgb(path):
    return np.asarray(Image.open(path).convert("RGB"), dtype=np.uint8)


def save_gray(path, array):
    Image.fromarray(np.asarray(array, dtype=np.uint8), mode="L").save(path)


def rasterize_polygon_mask(shape, points):
    """Boolean mask of a polygon (list of [x,y]) on a canvas of ``shape``."""
    height, width = shape[:2]
    image = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(image)
    poly = [(float(x), float(y)) for x, y in points]
    draw.polygon(poly, fill=255)
    return np.asarray(image) > 0


def quad_mask(shape, quad):
    return rasterize_polygon_mask(shape, quad)
