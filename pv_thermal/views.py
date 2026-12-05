from __future__ import annotations

import os
from typing import Any

import numpy as np

from .types import ComponentResult, FrameResult


ASCII_RAMP = " .:-=+*#%@"


def _block_average(array: np.ndarray, width: int, height: int) -> np.ndarray:
    values = np.asarray(array, dtype=np.float64)
    source_h, source_w = values.shape
    ys = np.linspace(0, source_h, height + 1).astype(int)
    xs = np.linspace(0, source_w, width + 1).astype(int)
    output = np.zeros((height, width), dtype=np.float64)
    for row in range(height):
        for col in range(width):
            block = values[ys[row] : max(ys[row] + 1, ys[row + 1]), xs[col] : max(xs[col] + 1, xs[col + 1])]
            output[row, col] = float(block.mean()) if block.size else 0.0
    return output


def _block_fraction(mask: np.ndarray, width: int, height: int) -> np.ndarray:
    return _block_average(mask.astype(np.float64), width, height)


def _ascii_heatmap(array: np.ndarray, width: int = 56, height: int = 18) -> str:
    small = _block_average(array, width, height)
    low = float(np.percentile(small, 2.0))
    high = float(np.percentile(small, 98.0))
    if high <= low:
        indices = np.zeros_like(small, dtype=np.int32)
    else:
        indices = np.rint((small - low) / (high - low) * (len(ASCII_RAMP) - 1))
        indices = np.clip(indices, 0, len(ASCII_RAMP) - 1).astype(np.int32)
    return "\n".join("".join(ASCII_RAMP[index] for index in row) for row in indices)


def _ascii_mask(estimated: np.ndarray, annotation: np.ndarray, width: int = 56, height: int = 18) -> str:
    est_fraction = _block_fraction(estimated, width, height)
    ann_fraction = _block_fraction(annotation, width, height)
    mismatch = estimated != annotation
    mismatch_fraction = _block_fraction(mismatch, width, height)
    lines = []
    for row in range(height):
        chars = []
        for col in range(width):
            if mismatch_fraction[row, col] > 0.02:
                chars.append("!")
            elif est_fraction[row, col] > 0.45 and ann_fraction[row, col] > 0.45:
                chars.append("#")
            elif est_fraction[row, col] > 0.45:
                chars.append("E")
            elif ann_fraction[row, col] > 0.45:
                chars.append("A")
            else:
                chars.append(" ")
        lines.append("".join(chars))
    return "\n".join(lines)


def _mismatch_points(estimated: np.ndarray, annotation: np.ndarray, limit: int = 30) -> list[dict[str, Any]]:
    ys, xs = np.nonzero(estimated != annotation)
    points = []
    for y, x in zip(ys[:limit], xs[:limit]):
        points.append(
            {
                "x": int(x),
                "y": int(y),
                "estimated": int(estimated[y, x]),
                "annotation": int(annotation[y, x]),
            }
        )
    return points


def print_ascii_view(result: FrameResult, *, width: int = 56, height: int = 18) -> str:
    frame = result.truth
    raw_c = frame.raw_mk.astype(np.float64) / 1000.0
    mask_mismatch_count = int(np.count_nonzero(result.shadow_mask != frame.shadow_annotation))
    sections = [
        f"=== RAW TEMPERATURE [{frame.component_id} frame {frame.frame_index}] ===",
        _ascii_heatmap(raw_c, width, height),
        "=== GAIN FIELD ===",
        _ascii_heatmap(result.gain_field, width, height),
        "=== SHADOW MASK (E=estimated-only A=annotation-only !=inconsistent) ===",
        _ascii_mask(result.shadow_mask, frame.shadow_annotation, width, height),
        "=== DE-SHADOWED TEMPERATURE ===",
        _ascii_heatmap(result.deshadowed_mk.astype(np.float64) / 1000.0, width, height),
        f"SHADOW DEVIATION PIXELS: {mask_mismatch_count}",
    ]
    points = _mismatch_points(result.shadow_mask, frame.shadow_annotation)
    for point in points:
        sections.append(
            f"  ({point['x']},{point['y']}) estimated={point['estimated']} annotation={point['annotation']}"
        )
    if mask_mismatch_count > len(points):
        sections.append(f"  ... {mask_mismatch_count - len(points)} more")
    text = "\n".join(sections)
    print(text)
    return text


def _color_map(array: np.ndarray, *, mode: str = "thermal") -> np.ndarray:
    values = np.asarray(array, dtype=np.float64)
    low = float(np.percentile(values, 1.0))
    high = float(np.percentile(values, 99.0))
    if high <= low:
        normalized = np.zeros_like(values)
    else:
        normalized = np.clip((values - low) / (high - low), 0.0, 1.0)
    if mode == "gray":
        gray = np.rint(normalized * 255.0).astype(np.uint8)
        return np.stack([gray, gray, gray], axis=-1)
    red = np.clip(1.5 - np.abs(4.0 * normalized - 3.0), 0.0, 1.0)
    green = np.clip(1.5 - np.abs(4.0 * normalized - 2.0), 0.0, 1.0)
    blue = np.clip(1.5 - np.abs(4.0 * normalized - 1.0), 0.0, 1.0)
    return np.stack(
        [
            np.rint(red * 255.0).astype(np.uint8),
            np.rint(green * 255.0).astype(np.uint8),
            np.rint(blue * 255.0).astype(np.uint8),
        ],
        axis=-1,
    )


def build_layer_rgb(result: FrameResult, layer: str) -> np.ndarray:
    if layer == "raw":
        rgb = _color_map(result.truth.raw_mk.astype(np.float64) / 1000.0, mode="thermal")
    elif layer == "gain":
        rgb = _color_map(result.gain_field, mode="gray")
    elif layer == "shadow":
        rgb = np.zeros((*result.shadow_mask.shape, 3), dtype=np.uint8)
        rgb[result.shadow_mask] = (25, 210, 90)
        rgb[result.truth.shadow_annotation] = (55, 120, 255)
    elif layer == "deshadowed":
        rgb = _color_map(result.deshadowed_mk.astype(np.float64) / 1000.0, mode="thermal")
    else:
        raise ValueError(f"unknown layer: {layer}")
    mismatch = result.shadow_mask != result.truth.shadow_annotation
    rgb[mismatch] = (255, 0, 255)
    return rgb


def launch_view(
    components: list[ComponentResult],
    *,
    component_id: str | None = None,
    frame_index: int = 0,
    force_ascii: bool = False,
    scale: int = 5,
) -> bool:
    selected_component = None
    for component in components:
        if component.component_id == (component_id or components[0].component_id):
            selected_component = component
            break
    if selected_component is None:
        selected_component = components[0]
    selected_frame = selected_component.frames[min(frame_index, len(selected_component.frames) - 1)]
    use_ascii = force_ascii or not _display_available()
    if use_ascii:
        print_ascii_view(selected_frame)
        return False

    try:
        import tkinter as tk
        from tkinter import ttk
        from PIL import Image, ImageTk
    except Exception:
        print_ascii_view(selected_frame)
        return False

    try:
        root = tk.Tk()
    except Exception:
        print_ascii_view(selected_frame)
        return False

    state: dict[str, Any] = {
        "component": selected_component.component_id,
        "frame": selected_frame.truth.frame_index,
        "layer": "raw",
        "photo": None,
    }
    component_ids = [component.component_id for component in components]
    component_box = ttk.Combobox(root, values=component_ids, state="readonly", width=10)
    frame_box = ttk.Spinbox(root, from_=0, to=len(selected_component.frames) - 1, width=4)
    component_box.set(selected_component.component_id)
    frame_box.delete(0, tk.END)
    frame_box.insert(0, str(selected_frame.truth.frame_index))
    layer_var = tk.StringVar(value="raw")
    canvas = tk.Canvas(root, width=0, height=0, background="#111111", highlightthickness=0)
    info = tk.Label(root, anchor="w", justify="left", font=("TkFixedFont", 10))

    def current_frame() -> FrameResult:
        component = next(item for item in components if item.component_id == state["component"])
        index = min(int(state["frame"]), len(component.frames) - 1)
        return component.frames[index]

    def render() -> None:
        nonlocal_photo = None
        result = current_frame()
        rgb = build_layer_rgb(result, state["layer"])
        image = Image.fromarray(rgb, mode="RGB")
        if scale != 1:
            image = image.resize((image.width * scale, image.height * scale), Image.Resampling.NEAREST)
        nonlocal_photo = ImageTk.PhotoImage(image)
        state["photo"] = nonlocal_photo
        canvas.configure(width=image.width, height=image.height)
        canvas.delete("all")
        canvas.create_image(0, 0, image=nonlocal_photo, anchor="nw")
        info.configure(
            text=(
                f"{result.truth.component_id} frame {result.truth.frame_index} | "
                f"layer={state['layer']} | click a pixel for values"
            )
        )

    def set_layer(layer: str) -> None:
        state["layer"] = layer
        layer_var.set(layer)
        render()

    def update_selection(*_args) -> None:
        state["component"] = component_box.get()
        component = next(item for item in components if item.component_id == state["component"])
        frame_box.configure(to=max(0, len(component.frames) - 1))
        frame = component.frames[min(int(frame_box.get() or 0), len(component.frames) - 1)]
        state["frame"] = frame.truth.frame_index
        render()

    def on_click(event) -> None:
        result = current_frame()
        x = int(event.x // scale)
        y = int(event.y // scale)
        if not (0 <= x < result.truth.raw_mk.shape[1] and 0 <= y < result.truth.raw_mk.shape[0]):
            return
        raw_c = result.truth.raw_mk[y, x] / 1000.0
        deshadowed_c = result.deshadowed_mk[y, x] / 1000.0
        gain = result.gain_field[y, x]
        annotation = bool(result.truth.shadow_annotation[y, x])
        estimated = bool(result.shadow_mask[y, x])
        mismatch = annotation != estimated
        info.configure(
            text=(
                f"({x},{y}) raw={raw_c:.2f} C, de-shadow={deshadowed_c:.2f} C, "
                f"gain={gain:.4f}, shadow annotation={annotation}, estimated={estimated}, "
                f"mismatch={mismatch}"
            )
        )

    controls = tk.Frame(root)
    controls.pack(fill="x", padx=6, pady=4)
    tk.Label(controls, text="组件").pack(side="left")
    component_box.pack(side="left", padx=(2, 10))
    tk.Label(controls, text="帧").pack(side="left")
    frame_box.pack(side="left", padx=(2, 10))
    for text, layer in (("原始", "raw"), ("增益", "gain"), ("阴影", "shadow"), ("去影", "deshadowed")):
        tk.Radiobutton(
            controls,
            text=text,
            value=layer,
            variable=layer_var,
            command=lambda value=layer: set_layer(value),
        ).pack(side="left", padx=2)
    canvas.pack(padx=6, pady=2)
    info.pack(fill="x", padx=6, pady=(0, 4))
    component_box.bind("<<ComboboxSelected>>", update_selection)
    frame_box.bind("<Return>", update_selection)
    frame_box.bind("<FocusOut>", update_selection)
    canvas.bind("<Button-1>", on_click)
    root.bind("1", lambda _event: set_layer("raw"))
    root.bind("2", lambda _event: set_layer("gain"))
    root.bind("3", lambda _event: set_layer("shadow"))
    root.bind("4", lambda _event: set_layer("deshadowed"))
    render()
    root.mainloop()
    return True


def _display_available() -> bool:
    if os.environ.get("PV_THERMAL_FORCE_ASCII", "").lower() in {"1", "true", "yes"}:
        return False
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False
    try:
        import tkinter  # noqa: F401
    except Exception:
        return False
    return True
