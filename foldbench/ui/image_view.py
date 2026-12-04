"""A Canvas that displays a PIL image fitted to the widget and maps clicks."""
from __future__ import annotations

from typing import Any, Callable, Dict, Optional

import tkinter as tk

from PIL import Image, ImageTk


class ImageView(tk.Canvas):
    def __init__(self, master, on_click: Optional[Callable[[float, float, Dict[str, Any]], None]] = None,
                 background: str = "#e2e8f0", **kwargs):
        super().__init__(master, bg=background, highlightthickness=0, **kwargs)
        self._pil: Optional[Image.Image] = None
        self._photo: Optional[ImageTk.PhotoImage] = None
        self._meta: Dict[str, Any] = {}
        self._on_click = on_click
        self._offset = (0, 0)
        self._scale = 1.0
        self.bind("<Configure>", self._redraw)
        self.bind("<Button-1>", self._handle_click)

    def set_image(self, pil: Image.Image, meta: Optional[Dict[str, Any]] = None) -> None:
        self._pil = pil
        self._meta = meta or {}
        self._redraw()

    def clear(self) -> None:
        self._pil = None
        self._photo = None
        self.delete("all")

    def _fit_dimensions(self):
        cw = max(120, self.winfo_width())
        ch = max(120, self.winfo_height())
        iw, ih = self._pil.size
        scale = min(cw / iw, ch / ih)
        return max(1, int(iw * scale)), max(1, int(ih * scale)), scale

    def _redraw(self, event=None) -> None:
        if self._pil is None:
            return
        self.delete("all")
        dw, dh, scale = self._fit_dimensions()
        if (dw, dh) != self._pil.size:
            displayed = self._pil.resize((dw, dh), Image.LANCZOS)
        else:
            displayed = self._pil
        self._photo = ImageTk.PhotoImage(displayed)
        ox = (self.winfo_width() - dw) // 2
        oy = (self.winfo_height() - dh) // 2
        self._offset = (max(0, ox), max(0, oy))
        self._scale = scale
        self.create_image(self._offset[0], self._offset[1], anchor="nw", image=self._photo)

    def source_coords(self, event) -> tuple[float, float]:
        x = (event.x - self._offset[0]) / self._scale
        y = (event.y - self._offset[1]) / self._scale
        return x, y

    def _handle_click(self, event) -> None:
        if self._on_click is None or self._pil is None:
            return
        x, y = self.source_coords(event)
        self._on_click(x, y, self._meta)


def hit_rect(meta: Dict[str, Any], key: str, x: float, y: float) -> Optional[str]:
    """Return the dict key whose rect (source coords) contains (x, y)."""
    rects = meta.get(key) or {}
    for item_id, box in rects.items():
        x0, y0, x1, y1 = box
        if x0 <= x <= x1 and y0 <= y <= y1:
            return str(item_id)
    return None
