from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

from .io_utils import read_json


def configure_cjk_font() -> None:
    import matplotlib
    from matplotlib import font_manager

    candidates = [
        Path(__file__).resolve().parent / "assets" / "fonts" / "wqy-zenhei.ttc",
        Path.home() / ".fonts" / "wqy-zenhei.ttc",
        Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    ]
    preferred = ["WenQuanYi Zen Hei", "Noto Sans CJK SC", "Microsoft YaHei", "SimHei", "DejaVu Sans"]
    for font_path in candidates:
        if not font_path.exists():
            continue
        try:
            font_manager.fontManager.addfont(str(font_path))
            family = font_manager.FontProperties(fname=str(font_path)).get_name()
            preferred.insert(0, family)
            break
        except Exception:  # noqa: BLE001
            continue
    matplotlib.rcParams["font.sans-serif"] = preferred
    matplotlib.rcParams["font.family"] = "sans-serif"
    matplotlib.rcParams["axes.unicode_minus"] = False


def load_view_run(run_dir: Path | str) -> Dict[str, Any]:
    run_dir = Path(run_dir)
    arrays = np.load(run_dir / "result.npz")
    mesh = {key: arrays[key] for key in arrays.files if key != "atlas"}
    atlas = arrays["atlas"] if "atlas" in arrays.files else None
    report = read_json(run_dir / "layer_report.json")
    items_path = run_dir / "diagnostic_items.json"
    items = read_json(items_path) if items_path.exists() else []
    return {"run_dir": run_dir, "mesh": mesh, "atlas": atlas, "report": report, "items": items}


class DiagnosticViewer:
    def __init__(self, data: Dict[str, Any], initial_layer: Optional[int] = None,
                 initial_segment: Optional[str] = None):
        import matplotlib.pyplot as plt
        from matplotlib.colors import Normalize
        from mpl_toolkits.mplot3d.art3d import Poly3DCollection
        from matplotlib.widgets import Button, TextBox

        configure_cjk_font()
        self.plt = plt
        self.Poly3DCollection = Poly3DCollection
        self.Button = Button
        self.TextBox = TextBox
        self.data = data
        self.mesh = data["mesh"]
        self.report = data["report"]
        self.items: List[Dict[str, Any]] = data.get("items", [])
        self.cfg = data["report"].get("config", {})
        self.n_layers = int(self.cfg.get("layer_count", max(1, int(np.max(self.mesh["vertex_layer"])) + 1)))
        self.highlight_artist = None
        self.selected_index: Optional[int] = None
        self.overlay_artists: Dict[str, Any] = {}
        self.page_size = 12
        self.page = 0
        self.list_rows = []

        self.fig = plt.figure(figsize=(16, 9), facecolor="white")
        gs = self.fig.add_gridspec(2, 2, height_ratios=[1.0, 0.055], width_ratios=[3.1, 1.0],
                                    hspace=0.08, wspace=0.04, left=0.04, right=0.98, top=0.94, bottom=0.10)
        self.ax3d = self.fig.add_subplot(gs[0, 0], projection="3d")
        self.ax_list = self.fig.add_subplot(gs[0, 1])
        self.ax_list.axis("off")

        self._plot_mesh()
        self._plot_overlays()
        self._build_list()
        self._build_controls()

        self.fig.canvas.mpl_connect("button_press_event", self._on_list_click)
        self.fig.canvas.mpl_connect("scroll_event", self._on_scroll)
        if initial_layer is not None:
            self.highlight_layer(int(initial_layer))
        if initial_segment:
            self.highlight_segment(str(initial_segment))

    def _plot_mesh(self) -> None:
        plt = self.plt
        mesh = self.mesh
        vertices = mesh["vertices"]
        faces = mesh["faces"]
        layer = mesh["vertex_layer"]
        cmap = plt.colormaps.get_cmap("turbo")
        norm = plt.Normalize(0, max(1, self.n_layers - 1))
        face_layers = np.mean(layer[faces], axis=1) if len(faces) else np.zeros(0)
        face_colors = cmap(norm(face_layers)) if len(faces) else np.zeros((0, 4))
        if len(face_colors):
            face_colors[:, 3] = 0.78
            polygons = vertices[faces]
            collection = self.Poly3DCollection(polygons, facecolors=face_colors, edgecolors="none", alpha=0.82)
            self.ax3d.add_collection3d(collection)

        mins = np.min(vertices, axis=0)
        maxs = np.max(vertices, axis=0)
        center = (mins + maxs) / 2.0
        half = (maxs - mins) / 2.0 + 0.35
        self.ax3d.set_xlim(center[0] - half[0], center[0] + half[0])
        self.ax3d.set_ylim(center[1] - half[1], center[1] + half[1])
        self.ax3d.set_zlim(center[2] - half[2], center[2] + half[2])
        try:
            self.ax3d.set_box_aspect((float(maxs[0] - mins[0] + 0.7), float(maxs[1] - mins[1] + 0.7), float(maxs[2] - mins[2] + 0.7)))
        except Exception:
            pass
        self.ax3d.set_xlabel("X / mm")
        self.ax3d.set_ylabel("Y / mm")
        self.ax3d.set_zlabel("Z / mm")
        self.ax3d.set_title("层间结构重建网格与诊断区域", fontsize=14, pad=12)
        sm = plt.cm.ScalarMappable(cmap=cmap, norm=norm)
        sm.set_array([])
        colorbar = self.fig.colorbar(sm, ax=self.ax3d, shrink=0.58, pad=0.025)
        colorbar.set_label("层号")

    def _plot_overlays(self) -> None:
        mesh = self.mesh
        vertices = mesh["vertices"]
        report = self.report
        tolerance = float(report.get("deviation", {}).get("tolerance", self.cfg.get("tolerance", 0.10)))
        if "abs_distance" in mesh:
            over_mask = mesh["abs_distance"] > tolerance
            if np.any(over_mask):
                artist = self.ax3d.scatter(vertices[over_mask, 0], vertices[over_mask, 1], vertices[over_mask, 2],
                                           color="#ff2d2d", s=10, alpha=0.85, label="超差层顶点", depthshade=False)
                self.overlay_artists["deviation"] = artist
        sparse_layers = report.get("sparse_layers", [])
        if sparse_layers:
            sparse_mask = np.isin(mesh["vertex_layer"], np.asarray(sparse_layers, dtype=int))
            if np.any(sparse_mask):
                artist = self.ax3d.scatter(vertices[sparse_mask, 0], vertices[sparse_mask, 1], vertices[sparse_mask, 2],
                                           color="#00e5ff", s=12, alpha=0.75, label="稀疏层", depthshade=False)
                self.overlay_artists["sparse"] = artist
        flip_centers = [item["centroid"] for item in self.items if item["kind"] == "flip"]
        if flip_centers:
            centers = np.asarray(flip_centers)
            artist = self.ax3d.scatter(centers[:, 0], centers[:, 1], centers[:, 2], marker="X", color="#ff00e6",
                                       s=150, edgecolors="black", linewidths=0.6, label="法线翻转", depthshade=False)
            self.overlay_artists["flip"] = artist
        action_centers = [item["centroid"] for item in self.items if item["kind"] == "action"]
        if action_centers:
            centers = np.asarray(action_centers)
            artist = self.ax3d.scatter(centers[:, 0], centers[:, 1], centers[:, 2], marker="D", color="#ff9100",
                                       s=120, edgecolors="black", linewidths=0.6, label="结构动作", depthshade=False)
            self.overlay_artists["action"] = artist
        if self.overlay_artists:
            self.ax3d.legend(loc="upper left", fontsize=9, markerscale=1.4)

    def _build_list(self) -> None:
        self._draw_list()

    def _draw_list(self) -> None:
        ax = self.ax_list
        ax.clear()
        ax.axis("off")
        page_count = max(1, (len(self.items) + self.page_size - 1) // self.page_size)
        self.page = min(max(self.page, 0), page_count - 1)
        ax.set_xlim(0, 1)
        ax.set_ylim(0, self.page_size + 1.2)
        ax.text(0.02, self.page_size + 0.72, "诊断清单（点击高亮）", fontsize=12, fontweight="bold", va="center")
        ax.text(0.98, self.page_size + 0.72, f"{self.page + 1}/{page_count}", fontsize=9, ha="right", va="center", color="#555555")
        colors = {"sparse": "#00e5ff", "flip": "#ff00e6", "deviation": "#ff2d2d", "action": "#ff9100"}
        self.list_rows = []
        start = self.page * self.page_size
        visible_items = self.items[start : start + self.page_size]
        for row_in_page, item in enumerate(visible_items):
            global_index = start + row_in_page
            y = self.page_size - row_in_page - 0.45
            self.ax_list.scatter([0.035], [y], s=90, color=colors.get(item["kind"], "#888888"),
                                 edgecolors="black", linewidths=0.4, zorder=3)
            label = item["label"]
            if len(label) > 25:
                label = label[:24] + "…"
            text = self.ax_list.text(0.09, y, label, fontsize=9.2, va="center", ha="left", wrap=True)
            self.list_rows.append((row_in_page, global_index, float(y)))
        if not self.items:
            ax.text(0.05, 0.5, "无诊断项", fontsize=11)
        ax.text(0.5, 0.18, "滚轮或底部按钮翻页", ha="center", fontsize=8, color="#777777")
        self.fig.canvas.draw_idle()

    def change_page(self, delta: int) -> None:
        page_count = max(1, (len(self.items) + self.page_size - 1) // self.page_size)
        new_page = self.page + delta
        if 0 <= new_page < page_count:
            self.page = new_page
            self._draw_list()

    def _on_scroll(self, event: Any) -> None:
        if event.inaxes != self.ax_list:
            return
        self.change_page(1 if event.button == "down" else -1)

    def _build_controls(self) -> None:
        plt = self.plt
        self.ax_layer_box = self.fig.add_axes([0.055, 0.025, 0.105, 0.040])
        self.layer_box = self.TextBox(self.ax_layer_box, "层号", initial="", textalignment="center")
        self.layer_box.on_submit(self._on_layer_submit)
        self.ax_segment_box = self.fig.add_axes([0.185, 0.025, 0.145, 0.040])
        self.segment_box = self.TextBox(self.ax_segment_box, "支撑段", initial="", textalignment="center")
        self.segment_box.on_submit(self._on_segment_submit)
        self.ax_prev_button = self.fig.add_axes([0.355, 0.025, 0.075, 0.040])
        self.prev_button = self.Button(self.ax_prev_button, "上一项")
        self.prev_button.on_clicked(lambda _event: self.select_offset(-1))
        self.ax_next_button = self.fig.add_axes([0.445, 0.025, 0.075, 0.040])
        self.next_button = self.Button(self.ax_next_button, "下一项")
        self.next_button.on_clicked(lambda _event: self.select_offset(1))
        self.ax_clear_button = self.fig.add_axes([0.535, 0.025, 0.080, 0.040])
        self.clear_button = self.Button(self.ax_clear_button, "清除高亮")
        self.clear_button.on_clicked(lambda _event: self.clear_highlight())
        self.ax_prev_page = self.fig.add_axes([0.635, 0.025, 0.060, 0.040])
        self.prev_page_button = self.Button(self.ax_prev_page, "上一页")
        self.prev_page_button.on_clicked(lambda _event: self.change_page(-1))
        self.ax_next_page = self.fig.add_axes([0.705, 0.025, 0.060, 0.040])
        self.next_page_button = self.Button(self.ax_next_page, "下一页")
        self.next_page_button.on_clicked(lambda _event: self.change_page(1))

    def _on_layer_submit(self, text: str) -> None:
        try:
            layer = int(float(text.strip()))
        except ValueError:
            return
        self.highlight_layer(layer)

    def _on_segment_submit(self, text: str) -> None:
        segment = text.strip()
        if segment:
            self.highlight_segment(segment)

    def select_offset(self, offset: int) -> None:
        if not self.items:
            return
        current = self.selected_index if self.selected_index is not None else (-offset if offset > 0 else 0)
        index = (current + offset) % len(self.items)
        self.select_item(index)

    def _on_list_click(self, event: Any) -> None:
        if event.inaxes != self.ax_list or event.ydata is None or not self.items:
            return
        if not self.list_rows:
            return
        nearest = min(self.list_rows, key=lambda row: abs(float(event.ydata) - row[2]))
        if abs(float(event.ydata) - nearest[2]) < 0.55:
            self.select_item(int(nearest[1]))

    def clear_highlight(self) -> None:
        if self.highlight_artist is not None:
            try:
                self.highlight_artist.remove()
            except Exception:
                pass
            self.highlight_artist = None
        self.selected_index = None
        self.ax3d.set_title("层间结构重建网格与诊断区域", fontsize=14, pad=12)
        self.fig.canvas.draw_idle()

    def _show_mask(self, mask: np.ndarray, title: str) -> None:
        self.clear_highlight()
        vertices = self.mesh["vertices"]
        if not np.any(mask):
            self.ax3d.set_title(f"{title}：无对应顶点", fontsize=13, pad=12, color="#b00020")
        else:
            self.highlight_artist = self.ax3d.scatter(
                vertices[mask, 0], vertices[mask, 1], vertices[mask, 2],
                color="#fff176", s=55, marker="o", edgecolors="black", linewidths=0.6,
                depthshade=False, zorder=20, label="高亮区域",
            )
            self.ax3d.set_title(f"{title}（{int(np.sum(mask))} 个顶点）", fontsize=13, pad=12, color="#4a3200")
        self.fig.canvas.draw_idle()

    def highlight_layer(self, layer: int) -> None:
        mask = self.mesh["vertex_layer"] == layer
        self._show_mask(mask, f"按层号切换 L{layer}")

    def highlight_segment(self, segment: str) -> None:
        segment_array = self.mesh.get("vertex_segment")
        if segment_array is None:
            return
        mask = np.asarray([str(value) == segment for value in segment_array])
        self._show_mask(mask, f"按支撑段切换 {segment}")

    def select_item(self, index: int) -> None:
        if not (0 <= index < len(self.items)):
            return
        item = self.items[index]
        self.selected_index = index
        self.page = index // self.page_size
        self._draw_list()
        mesh = self.mesh
        kind = item["kind"]
        detail = item.get("detail", {})
        mask = np.zeros(len(mesh["vertices"]), dtype=bool)
        if kind == "deviation":
            mask = (mesh["vertex_layer"] == int(item["layer"])) & (mesh["vertex_component"] == detail.get("component_id"))
            if detail.get("component_id") is None and "abs_distance" in mesh:
                tolerance = float(detail.get("tolerance", self.cfg.get("tolerance", 0.10)))
                mask = (mesh["vertex_layer"] == int(item["layer"])) & (mesh["abs_distance"] > tolerance)
        elif kind == "sparse":
            mask = mesh["vertex_layer"] == int(item["layer"])
        elif kind == "action":
            segment = item.get("segment_id")
            if detail.get("judgement_type") == "unsupported_overhang":
                center = np.asarray(item["centroid"])
                mask = np.linalg.norm(mesh["vertices"] - center, axis=1) < 1.25
            elif segment and "vertex_segment" in mesh:
                layer_mask = (mesh["vertex_layer"] >= int(detail.get("start_layer", item["layer"]))) & (
                    mesh["vertex_layer"] <= int(detail.get("end_layer", item["layer"]))
                )
                mask = (mesh["vertex_segment"] == segment) & layer_mask
            else:
                center = np.asarray(item["centroid"])
                mask = np.linalg.norm(mesh["vertices"] - center, axis=1) < float(item.get("radius", 0.7)) * 2.0
        else:
            center = np.asarray(item["centroid"])
            mask = np.linalg.norm(mesh["vertices"] - center, axis=1) < float(item.get("radius", 0.6)) * 2.2
        self._show_mask(mask, f"清单联动：{item['label']}")

    def save(self, path: Path | str) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.fig.savefig(path, dpi=160, bbox_inches="tight")
        return path

    def show(self) -> None:
        self.plt.show()

    def close(self) -> None:
        self.plt.close(self.fig)


def render_run_to_png(run_dir: Path | str, output_png: Path | str,
                      initial_layer: Optional[int] = None, initial_segment: Optional[str] = None) -> Path:
    import matplotlib

    matplotlib.use("Agg", force=True)
    data = load_view_run(run_dir)
    viewer = DiagnosticViewer(data, initial_layer=initial_layer, initial_segment=initial_segment)
    try:
        return viewer.save(output_png)
    finally:
        viewer.close()


def show_run_interactive(run_dir: Path | str, initial_layer: Optional[int] = None,
                         initial_segment: Optional[str] = None) -> None:
    data = load_view_run(run_dir)
    viewer = DiagnosticViewer(data, initial_layer=initial_layer, initial_segment=initial_segment)
    viewer.show()
    viewer.close()
