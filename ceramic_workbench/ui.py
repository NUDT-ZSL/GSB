"""tkinter 交互工作台。"""

from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path

import numpy as np
from PIL import Image

from .generator import generate_sample, save_generated_sample
from .io import load_generated_workspace, read_rgb_image
from .models import LIGHT_NAMES, SampleInput
from .reporting import build_report, load_report, save_region_csv, save_report
from .workbench import WorkbenchSession


def _preload_local_tk() -> None:
    """允许直接 import ui，而不必依赖 shell 预先设置 LD_LIBRARY_PATH。"""
    prefix = Path("/home/liang/.feedback/tkprefix")
    library_dir = prefix / "usr" / "lib" / "x86_64-linux-gnu"
    if not library_dir.is_dir():
        return
    os.environ.setdefault("TCL_LIBRARY", str(prefix / "usr/share/tcltk/tcl8.6"))
    os.environ.setdefault("TK_LIBRARY", str(prefix / "usr/share/tcltk/tk8.6"))
    fontconfig = Path(__file__).resolve().parent.parent / "fontconfig" / "fonts.conf"
    if fontconfig.exists():
        os.environ.setdefault("FONTCONFIG_FILE", str(fontconfig))
    for library in ("libXft.so.2", "libXss.so.1", "libtcl8.6.so", "libtk8.6.so"):
        try:
            ctypes.CDLL(str(library_dir / library), mode=ctypes.RTLD_GLOBAL)
        except OSError:
            pass


_preload_local_tk()

import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from PIL import ImageTk

VIEW_MODES = [
    ("暖光原始图", "raw_warm"),
    ("冷光原始图", "raw_cool"),
    ("中性光原始图", "raw_neutral"),
    ("暖光校正图", "corrected_warm"),
    ("冷光校正图", "corrected_cool"),
    ("中性光校正图", "corrected_neutral"),
    ("统一取色图", "unified"),
    ("反光检测与残余标记", "reflection"),
    ("釉色分区掩码", "regions"),
]

REGION_COLORS = {
    1: np.array([245, 239, 221], dtype=np.float64),
    2: np.array([104, 156, 160], dtype=np.float64),
    3: np.array([183, 105, 54], dtype=np.float64),
    4: np.array([56, 96, 160], dtype=np.float64),
    5: np.array([194, 73, 82], dtype=np.float64),
    6: np.array([155, 205, 164], dtype=np.float64),
}


class WorkbenchApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("陶瓷釉色融合取色与归因工作台")
        self.root.geometry("1520x920")
        self.root.minsize(1120, 720)
        self._photo: ImageTk.PhotoImage | None = None
        self._canvas_item: int | None = None
        self._draw_scale = 1.0
        self._draw_offset = (0.0, 0.0)
        self._selected_region: int | None = None
        self._refreshing_tree = False
        self._resize_after: str | None = None
        self._seed_widget: ttk.Spinbox | None = None

        self.seed_var = tk.StringVar(value="42")
        self.view_var = tk.StringVar(value="统一取色图")
        self.recipe_l = tk.StringVar()
        self.recipe_a = tk.StringVar()
        self.recipe_b = tk.StringVar()
        self.gain_var = tk.StringVar()
        self.dispersion_var = tk.StringVar()
        self.verification_var = tk.StringVar(value="等待局部重算")
        self.status_var = tk.StringVar(value="就绪")

        self._configure_style()
        self._build_ui()
        try:
            self._load_seed(42, announce=False)
        except Exception as exc:
            self._show_error(f"初始样本生成失败：{exc}")

    def _configure_style(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        available = set(tkfont.families(self.root))
        family = next(
            (
                candidate
                for candidate in ("Microsoft YaHei", "Noto Sans SC", "DengXian", "SimHei", "DejaVu Sans")
                if candidate in available
            ),
            "DejaVu Sans",
        )
        base_font = (family, 10)
        title_font = (family, 11, "bold")
        self.root.option_add("*Font", base_font)
        style.configure("TButton", padding=(8, 4))
        style.configure("TLabel", padding=(2, 1))
        style.configure("Title.TLabel", font=(family, 18, "bold"), padding=(6, 7))
        style.configure("Subtitle.TLabel", foreground="#51606d", padding=(8, 0))
        style.configure("Section.TLabelframe.Label", font=title_font)
        style.configure("Treeview", rowheight=27, font=base_font)
        style.configure("Treeview.Heading", font=title_font)
        style.configure("Status.TLabel", background="#e8edf1", padding=(8, 4))
        style.configure("Good.TLabel", foreground="#1b6d32")
        style.configure("Bad.TLabel", foreground="#a31616")
        style.configure("Warn.TLabel", foreground="#9a5b00")

    def _build_ui(self) -> None:
        header = ttk.Frame(self.root, padding=(10, 7))
        header.pack(side=tk.TOP, fill=tk.X)
        ttk.Label(header, text="陶瓷釉色融合取色与归因工作台", style="Title.TLabel").pack(side=tk.LEFT)
        ttk.Label(
            header,
            text="多光源白平衡 · 反光抑制 · 分区 ΔE · 局部依赖重算",
            style="Subtitle.TLabel",
        ).pack(side=tk.LEFT, padx=(8, 20))

        ttk.Label(header, text="种子").pack(side=tk.LEFT)
        self._seed_widget = ttk.Spinbox(header, from_=0, to=2_000_000_000, width=10, textvariable=self.seed_var)
        self._seed_widget.pack(side=tk.LEFT, padx=(4, 6))
        ttk.Button(header, text="重新生成", command=self._regenerate).pack(side=tk.LEFT, padx=3)
        ttk.Button(header, text="打开工作区", command=self._open_workspace).pack(side=tk.LEFT, padx=3)
        ttk.Button(header, text="导出报告", command=self._export_report).pack(side=tk.LEFT, padx=3)
        ttk.Button(header, text="回读报告", command=self._open_report).pack(side=tk.LEFT, padx=3)
        ttk.Button(header, text="一致性审计", command=self._audit).pack(side=tk.LEFT, padx=3)

        self.paned = ttk.Panedwindow(self.root, orient=tk.HORIZONTAL)
        self.paned.pack(fill=tk.BOTH, expand=True, padx=8, pady=(2, 6))

        left = ttk.Frame(self.paned, width=300)
        center = ttk.Frame(self.paned)
        right = ttk.Frame(self.paned, width=520)
        self.paned.add(left, weight=0)
        self.paned.add(center, weight=1)
        self.paned.add(right, weight=0)

        self._build_left(left)
        self._build_center(center)
        self._build_right(right)

        status = ttk.Frame(self.root)
        status.pack(side=tk.BOTTOM, fill=tk.X)
        ttk.Label(status, textvariable=self.status_var, style="Status.TLabel").pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.verification_label = ttk.Label(status, textvariable=self.verification_var, style="Status.TLabel")
        self.verification_label.pack(side=tk.RIGHT)

    def _build_left(self, parent: ttk.Frame) -> None:
        view_box = ttk.LabelFrame(parent, text="显示与光源", padding=8)
        view_box.pack(fill=tk.X, padx=(0, 6), pady=(0, 6))
        self.view_combo = ttk.Combobox(
            view_box,
            values=[label for label, _ in VIEW_MODES],
            textvariable=self.view_var,
            state="readonly",
        )
        self.view_combo.pack(fill=tk.X)
        self.view_combo.bind("<<ComboboxSelected>>", lambda _event: self._draw_canvas())
        ttk.Label(view_box, textvariable=self.gain_var, wraplength=275, justify=tk.LEFT).pack(
            anchor=tk.W, pady=(8, 2)
        )
        ttk.Label(view_box, textvariable=self.dispersion_var, wraplength=275, justify=tk.LEFT).pack(
            anchor=tk.W
        )

        detail_box = ttk.LabelFrame(parent, text="当前分区", padding=8)
        detail_box.pack(fill=tk.BOTH, expand=False, padx=(0, 6), pady=(0, 6))
        self.detail_text = tk.Text(
            detail_box,
            height=12,
            width=34,
            wrap=tk.WORD,
            relief=tk.FLAT,
            background="#f7f9fa",
            padx=7,
            pady=6,
        )
        detail_scroll = ttk.Scrollbar(detail_box, orient=tk.VERTICAL, command=self.detail_text.yview)
        self.detail_text.configure(yscrollcommand=detail_scroll.set)
        self.detail_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        detail_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.detail_text.configure(state=tk.DISABLED)

        recipe_box = ttk.LabelFrame(parent, text="配方参考色（CIELAB）", padding=8)
        recipe_box.pack(fill=tk.X, padx=(0, 6), pady=(0, 6))
        for row, (label, var) in enumerate(
            (("L*", self.recipe_l), ("a*", self.recipe_a), ("b*", self.recipe_b))
        ):
            ttk.Label(recipe_box, text=label, width=4).grid(row=row, column=0, sticky=tk.W, pady=2)
            ttk.Entry(recipe_box, textvariable=var, width=12).grid(
                row=row, column=1, sticky=tk.EW, padx=4, pady=2
            )
        recipe_box.columnconfigure(1, weight=1)
        ttk.Button(recipe_box, text="应用配方并局部重算", command=self._apply_recipe).grid(
            row=3, column=0, columnspan=2, sticky=tk.EW, pady=(7, 0)
        )

        action_box = ttk.LabelFrame(parent, text="补拍与替换", padding=8)
        action_box.pack(fill=tk.X, padx=(0, 6), pady=(0, 6))
        ttk.Button(
            action_box,
            text="导入选中分区补拍（三光源）",
            command=self._replace_selected_region,
        ).pack(fill=tk.X, pady=2)
        ttk.Button(
            action_box,
            text="替换整试片（三光源）",
            command=self._replace_whole_sample,
        ).pack(fill=tk.X, pady=2)
        ttk.Label(
            action_box,
            text="补拍导入仅采用当前分区掩码内的像素，其余分区结果保持不变。",
            wraplength=268,
            foreground="#5b6770",
        ).pack(anchor=tk.W, pady=(5, 0))

    def _build_center(self, parent: ttk.Frame) -> None:
        frame = ttk.LabelFrame(parent, text="融合取色画布", padding=6)
        frame.pack(fill=tk.BOTH, expand=True, padx=3)
        self.canvas = tk.Canvas(frame, background="#22272d", highlightthickness=0)
        self.canvas.pack(fill=tk.BOTH, expand=True)
        self.canvas.bind("<Configure>", self._on_canvas_resize)
        self.canvas.bind("<Button-1>", self._on_canvas_click)
        self.legend = ttk.Label(
            frame,
            text="提示：点击釉色分区查看 ΔE 与归因依据。",
            foreground="#4f5b66",
        )
        self.legend.pack(fill=tk.X, pady=(5, 0))

    def _build_right(self, parent: ttk.Frame) -> None:
        table_box = ttk.LabelFrame(parent, text="逐分区对比（按 ΔE 降序）", padding=6)
        table_box.pack(fill=tk.BOTH, expand=True, padx=(3, 0), pady=(0, 6))
        columns = ("region", "area", "de", "rank", "coverage", "confidence", "cause", "action")
        self.tree = ttk.Treeview(table_box, columns=columns, show="headings", selectmode="browse")
        headings = {
            "region": "分区",
            "area": "面积px",
            "de": "ΔE00",
            "rank": "排名",
            "coverage": "反光%",
            "confidence": "置信",
            "cause": "归因",
            "action": "处置",
        }
        widths = {
            "region": 78,
            "area": 66,
            "de": 58,
            "rank": 44,
            "coverage": 64,
            "confidence": 54,
            "cause": 124,
            "action": 76,
        }
        for column in columns:
            self.tree.heading(column, text=headings[column])
            self.tree.column(column, width=widths[column], minwidth=40, anchor=tk.CENTER, stretch=False)
        table_scroll = ttk.Scrollbar(table_box, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=table_scroll.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        table_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.tag_configure("over", background="#ffe8e8", foreground="#8a1111")
        self.tree.tag_configure("reshoot", background="#fff4df", foreground="#724500")
        self.tree.tag_configure("normal", background="#edf8ef", foreground="#245c32")
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)

        action_box = ttk.LabelFrame(parent, text="处置与重算日志", padding=6)
        action_box.pack(fill=tk.BOTH, expand=False, padx=(3, 0))
        self.action_summary = ttk.Label(action_box, text="", wraplength=490, justify=tk.LEFT)
        self.action_summary.pack(fill=tk.X, anchor=tk.W, pady=(0, 5))
        self.event_text = tk.Text(
            action_box,
            height=8,
            wrap=tk.WORD,
            relief=tk.FLAT,
            background="#f5f7f8",
            padx=6,
            pady=5,
        )
        event_scroll = ttk.Scrollbar(action_box, orient=tk.VERTICAL, command=self.event_text.yview)
        self.event_text.configure(yscrollcommand=event_scroll.set, state=tk.DISABLED)
        self.event_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        event_scroll.pack(side=tk.RIGHT, fill=tk.Y)

    def _load_seed(self, seed: int, announce: bool = True) -> None:
        generated = generate_sample(seed)
        session = WorkbenchSession.from_generated(generated)
        self._set_session(session, seed=seed)
        if announce:
            self.status_var.set(f"已按 seed={seed} 生成固定种子样本（640×480，6 个釉色分区）。")

    def _set_session(self, session: WorkbenchSession, seed: int | None = None) -> None:
        self.session = session
        self._selected_region = None
        if seed is not None:
            self.seed_var.set(str(seed))
        self._refresh_all()
        first = min(session.region_ids) if session.region_ids else None
        if first is not None:
            self._select_region(first)

    def _refresh_all(self) -> None:
        analysis = self.session.analysis
        gains = "白平衡增益：\n" + "\n".join(
            f"  {label}: [{analysis.gains[name][0]:.3f}, {analysis.gains[name][1]:.3f}, {analysis.gains[name][2]:.3f}]"
            for name, label in (("warm", "暖光"), ("cool", "冷光"), ("neutral", "中性光"))
        )
        self.gain_var.set(gains)
        rows = [
            1.0 - result.dispersion_after / result.dispersion_before
            for result in analysis.region_results.values()
            if result.dispersion_before > 1e-9
        ]
        drop = float(np.mean(rows)) if rows else 0.0
        self.dispersion_var.set(f"三光源校正离散度平均下降：{drop:.1%}")
        self._refresh_tree()
        self._refresh_actions()
        self._refresh_events()
        self._refresh_verification()
        self._draw_canvas()

    def _refresh_tree(self) -> None:
        self._refreshing_tree = True
        for item in self.tree.get_children():
            self.tree.delete(item)
        ranked = {result.region_id: index + 1 for index, result in enumerate(self.session.analysis.sorted_over_limit())}
        results = sorted(
            self.session.analysis.region_results.values(),
            key=lambda result: (-result.delta_e, result.region_id),
        )
        for result in results:
            if result.needs_rework and result.needs_reshoot:
                action = "返工+补拍"
            elif result.needs_rework:
                action = "返工"
            elif result.needs_reshoot:
                action = "补拍"
            else:
                action = "—"
            tag = "over" if result.over_limit else ("reshoot" if result.needs_reshoot else "normal")
            self.tree.insert(
                "",
                tk.END,
                iid=str(result.region_id),
                values=(
                    f"{result.region_id} {result.name}",
                    result.area,
                    f"{result.delta_e:.2f}",
                    ranked.get(result.region_id, "—"),
                    f"{result.coverage:.1%}",
                    f"{result.confidence:.2f}",
                    result.cause,
                    action,
                ),
                tags=(tag,),
            )
        self._refreshing_tree = False
        if self._selected_region is not None and str(self._selected_region) in self.tree.get_children():
            self.tree.selection_set(str(self._selected_region))

    def _refresh_actions(self) -> None:
        rework = self.session.analysis.rework_regions()
        reshoot = self.session.analysis.reshoot_regions()
        self.action_summary.configure(
            text=(
                f"返工清单（配方/厚度色偏）：{', '.join(map(str, rework)) or '无'}\n"
                f"补拍清单（反光覆盖/置信不足）：{', '.join(map(str, reshoot)) or '无'}"
            )
        )

    def _refresh_events(self) -> None:
        self.event_text.configure(state=tk.NORMAL)
        self.event_text.delete("1.0", tk.END)
        for event in self.session.events[-20:]:
            mark = "✓" if event.verification_ok else "…"
            self.event_text.insert(
                tk.END,
                f"[{mark}] {event.action} 分区={list(event.regions)}  {event.detail}\n",
            )
        self.event_text.configure(state=tk.DISABLED)
        self.event_text.see(tk.END)

    def _refresh_verification(self) -> None:
        verification = self.session.last_verification
        if verification is None:
            self.verification_var.set("局部重算审计：尚未执行")
            self.verification_label.configure(style="Status.TLabel")
        elif verification.ok:
            self.verification_var.set("局部重算 = 全量重算 ✓")
            self.verification_label.configure(style="Good.TLabel")
        else:
            self.verification_var.set(
                f"局部/全量不一致：{verification.coordinate_text} 分区 {verification.mismatch_region}"
            )
            self.verification_label.configure(style="Bad.TLabel")

    def _select_region(self, region_id: int | None) -> None:
        if region_id not in self.session.analysis.region_results:
            return
        self._selected_region = region_id
        if str(region_id) in self.tree.get_children():
            self._refreshing_tree = True
            self.tree.selection_set(str(region_id))
            self.tree.see(str(region_id))
            self._refreshing_tree = False
        result = self.session.analysis.region_results[region_id]
        self.recipe_l.set(f"{result.recipe_lab[0]:.3f}")
        self.recipe_a.set(f"{result.recipe_lab[1]:.3f}")
        self.recipe_b.set(f"{result.recipe_lab[2]:.3f}")
        lines = [
            f"{result.region_id} · {result.name}",
            f"面积 {result.area} px（{result.area_weight:.1%}）",
            f"实测 Lab  ({result.measured_lab[0]:.2f}, {result.measured_lab[1]:.2f}, {result.measured_lab[2]:.2f})",
            f"配方 Lab  ({result.recipe_lab[0]:.2f}, {result.recipe_lab[1]:.2f}, {result.recipe_lab[2]:.2f})",
            f"ΔE00 = {result.delta_e:.2f}",
            f"反光覆盖率 {result.coverage:.1%}；残余 {result.residual_score:.2%}",
            f"亮度标准差 {result.l_std_before:.2f} → {result.l_std_after:.2f}",
            f"归因：{result.cause}",
            "",
            "判定依据：",
        ]
        lines.extend(f"• {line}" for line in result.evidence)
        self.detail_text.configure(state=tk.NORMAL)
        self.detail_text.delete("1.0", tk.END)
        self.detail_text.insert(tk.END, "\n".join(lines))
        self.detail_text.configure(state=tk.DISABLED)
        self._draw_canvas()

    def _on_tree_select(self, _event: object) -> None:
        if self._refreshing_tree:
            return
        selection = self.tree.selection()
        if selection:
            region_id = int(selection[0])
            if region_id != self._selected_region:
                self._select_region(region_id)

    def _mode_key(self) -> str:
        label = self.view_var.get()
        return dict(VIEW_MODES).get(label, "unified")

    def _base_image(self, mode: str) -> np.ndarray:
        analysis = self.session.analysis
        if mode.startswith("raw_"):
            name = mode.split("_", 1)[1]
            return self.session.sample.images_srgb[name].astype(np.uint8).copy()
        if mode.startswith("corrected_"):
            name = mode.split("_", 1)[1]
            return analysis.corrected_srgb8[name].copy()
        if mode == "unified":
            return analysis.unified_srgb8.copy()
        if mode == "reflection":
            base = analysis.unified_srgb8.astype(np.float64)
            if np.any(analysis.highlight_mask):
                base[analysis.highlight_mask] = (
                    0.40 * base[analysis.highlight_mask] + 0.60 * np.array([255, 147, 32])
                )
            if np.any(analysis.residual_mask):
                base[analysis.residual_mask] = np.array([244, 36, 52])
            return np.rint(np.clip(base, 0.0, 255.0)).astype(np.uint8)
        if mode == "regions":
            h, w = analysis.shape
            base = np.full((h, w, 3), [35, 40, 46], dtype=np.float64)
            base[analysis.object_mask] = [118, 111, 98]
            for rid, color in REGION_COLORS.items():
                base[analysis.region_mask == rid] = color
            return np.rint(base).astype(np.uint8)
        return analysis.unified_srgb8.copy()

    @staticmethod
    def _boundary(labels: np.ndarray) -> np.ndarray:
        edge = np.zeros(labels.shape, dtype=bool)
        edge[:-1, :] |= labels[:-1, :] != labels[1:, :]
        edge[1:, :] |= labels[:-1, :] != labels[1:, :]
        edge[:, :-1] |= labels[:, :-1] != labels[:, 1:]
        edge[:, 1:] |= labels[:, :-1] != labels[:, 1:]
        return edge

    def _compose_display(self, mode: str) -> np.ndarray:
        image = self._base_image(mode).astype(np.float64)
        analysis = self.session.analysis
        if mode != "regions":
            boundaries = self._boundary(analysis.region_mask) & analysis.object_mask
            image[boundaries] = 0.42 * image[boundaries] + 0.58 * np.array([226, 48, 190])
        if self._selected_region is not None:
            selected = analysis.region_mask == self._selected_region
            selected_edge = selected & self._boundary(selected)
            selected_edge = np.roll(selected_edge, 1, axis=0) | np.roll(selected_edge, 1, axis=1)
            image[selected_edge] = np.array([255, 215, 64])
        return np.rint(np.clip(image, 0.0, 255.0)).astype(np.uint8)

    def _draw_canvas(self) -> None:
        if not hasattr(self, "session"):
            return
        width = max(self.canvas.winfo_width(), 100)
        height = max(self.canvas.winfo_height(), 100)
        mode = self._mode_key()
        display = Image.fromarray(self._compose_display(mode), mode="RGB")
        scale = min((width - 20) / display.width, (height - 20) / display.height)
        scale = max(scale, 0.05)
        new_size = (max(1, int(display.width * scale)), max(1, int(display.height * scale)))
        resized = display.resize(new_size, Image.Resampling.LANCZOS)
        self._photo = ImageTk.PhotoImage(resized)
        self._draw_scale = scale
        offset_x = (width - new_size[0]) / 2.0
        offset_y = (height - new_size[1]) / 2.0
        self._draw_offset = (offset_x, offset_y)
        self.canvas.delete("all")
        self._canvas_item = self.canvas.create_image(offset_x, offset_y, anchor=tk.NW, image=self._photo)
        self._update_legend(mode)

    def _update_legend(self, mode: str) -> None:
        if mode == "reflection":
            self.legend.configure(
                text="橙色=检测到的镜面反光并被解析漫反射重建；红色=抑制后残余反光；洋红线=釉色分区边界。"
            )
        elif mode == "regions":
            self.legend.configure(text="颜色=釉色分区；黄色轮廓=当前选中分区。点击画布或表格切换。")
        elif mode.startswith("raw_") or mode.startswith("corrected_"):
            self.legend.configure(text="洋红线=釉色分区边界；黄色轮廓=当前选中分区。")
        else:
            self.legend.configure(text="统一取色图为三光源白平衡校正后的鲁棒融合与反光重建结果。")

    def _on_canvas_resize(self, _event: object) -> None:
        if self._resize_after is not None:
            self.root.after_cancel(self._resize_after)
        self._resize_after = self.root.after(80, self._draw_canvas)

    def _on_canvas_click(self, event: tk.Event) -> None:
        if not hasattr(self, "session"):
            return
        x = int((event.x - self._draw_offset[0]) / max(self._draw_scale, 1e-9))
        y = int((event.y - self._draw_offset[1]) / max(self._draw_scale, 1e-9))
        h, w = self.session.analysis.shape
        if not (0 <= x < w and 0 <= y < h):
            return
        region_id = int(self.session.analysis.region_mask[y, x])
        if region_id > 0:
            self._select_region(region_id)
            self.status_var.set(f"已选择分区 {region_id}（像素 x={x}, y={y}）。")

    def _regenerate(self) -> None:
        try:
            seed = int(self.seed_var.get())
            if seed < 0:
                raise ValueError("种子必须为非负整数。")
            self._load_seed(seed)
            output = Path("samples") / f"ui-seed-{seed}"
            save_generated_sample(generate_sample(seed), output)
            self.status_var.set(f"已生成并保存固定种子样本：{output}")
        except Exception as exc:
            self._show_error(f"重新生成失败：{exc}，当前分区结果保持不变。")

    def _open_workspace(self) -> None:
        directory = filedialog.askdirectory(title="选择生成样本工作区（含 manifest.json）")
        if not directory:
            return
        try:
            workspace = load_generated_workspace(directory)
            sample = SampleInput(
                sample_id=workspace.sample_id,
                images_srgb=workspace.images,
                object_mask=workspace.object_mask,
                region_mask=workspace.region_mask,
                recipes=workspace.recipes,
                region_names=workspace.region_names,
            )
            session = WorkbenchSession(sample)
        except Exception as exc:
            self._show_error(f"打开工作区失败：{exc}\n当前分区结果未被修改。")
            return
        self._set_session(session, seed=workspace.seed)
        self.status_var.set(f"已载入工作区：{workspace.sample_id}")

    def _apply_recipe(self) -> None:
        if self._selected_region is None:
            self._show_error("请先选择一个釉色分区，再修改配方参考色。")
            return
        try:
            lab = [float(self.recipe_l.get()), float(self.recipe_a.get()), float(self.recipe_b.get())]
            verification = self.session.update_recipe(self._selected_region, lab, verify=True)
        except Exception as exc:
            self._show_error(f"配方更新失败：{exc}\n其他分区结果保持不变。")
            return
        self._refresh_all()
        self._select_region(self._selected_region)
        self.status_var.set(
            f"只重算分区 {self._selected_region}；"
            + (verification.message if verification else "已更新。")
        )

    def _ask_bundle(self, title: str, note: str) -> dict[str, str] | None:
        dialog = tk.Toplevel(self.root)
        dialog.title(title)
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.resizable(False, False)
        frame = ttk.Frame(dialog, padding=14)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(frame, text=note, wraplength=560, justify=tk.LEFT).grid(
            row=0, column=0, columnspan=3, sticky=tk.W, pady=(0, 10)
        )
        variables: dict[str, tk.StringVar] = {}
        result: dict[str, str] | None = None
        for row, (name, label) in enumerate(
            (("warm", "暖光图"), ("cool", "冷光图"), ("neutral", "中性光图")), start=1
        ):
            var = tk.StringVar()
            variables[name] = var
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky=tk.W, pady=3)
            ttk.Entry(frame, textvariable=var, width=58).grid(
                row=row, column=1, sticky=tk.EW, padx=5, pady=3
            )

            def browse(variable: tk.StringVar = var, light_label: str = label) -> None:
                path = filedialog.askopenfilename(
                    parent=dialog,
                    title=f"选择{light_label}",
                    filetypes=[("图像", "*.png *.jpg *.jpeg *.bmp *.tif *.tiff"), ("全部文件", "*.*")],
                )
                if path:
                    variable.set(path)

            ttk.Button(frame, text="浏览…", command=browse).grid(row=row, column=2, pady=3)
        frame.columnconfigure(1, weight=1)

        def accept() -> None:
            nonlocal result
            result = {name: variable.get().strip() for name, variable in variables.items()}
            dialog.destroy()

        buttons = ttk.Frame(frame)
        buttons.grid(row=4, column=0, columnspan=3, sticky=tk.E, pady=(12, 0))
        ttk.Button(buttons, text="取消", command=dialog.destroy).pack(side=tk.RIGHT, padx=4)
        ttk.Button(buttons, text="确认", command=accept).pack(side=tk.RIGHT)
        dialog.wait_window()
        return result

    def _replace_selected_region(self) -> None:
        if self._selected_region is None:
            self._show_error("请先选择需要补拍的釉色分区。")
            return
        paths = self._ask_bundle(
            "导入单分区补拍",
            f"将三光源补拍图中分区 {self._selected_region} 掩码内的像素替换到当前试片；"
            "掩码外像素与其余分区不会被修改。缺失图或尺寸不符会保留原结果。",
        )
        if not paths:
            return
        try:
            images = {name: read_rgb_image(paths[name]) for name in LIGHT_NAMES}
            verification = self.session.replace_region_images(self._selected_region, images, verify=True)
        except Exception as exc:
            self._show_error(f"单分区补拍失败：{exc}\n当前全部分区结果保持不变。")
            return
        region_id = self._selected_region
        self._refresh_all()
        self._select_region(region_id)
        self.status_var.set(
            f"已补拍替换分区 {region_id}；" + (verification.message if verification else "")
        )

    def _replace_whole_sample(self) -> None:
        paths = self._ask_bundle(
            "替换整试片",
            "三光源整图替换后，该试片全部分区重算；其他试片会话不受影响。"
            "缺失图或尺寸不符时不会改动当前结果。",
        )
        if not paths:
            return
        try:
            images = {name: read_rgb_image(paths[name]) for name in LIGHT_NAMES}
            verification = self.session.replace_sample_images(images, verify=True)
        except Exception as exc:
            self._show_error(f"整试片替换失败：{exc}\n当前分区结果保持不变。")
            return
        self._refresh_all()
        self.status_var.set("整试片三光源已替换并全量重算。" + (verification.message if verification else ""))

    def _audit(self) -> None:
        try:
            verification = self.session.verify_current()
        except Exception as exc:
            self._show_error(f"一致性审计失败：{exc}")
            return
        self._refresh_verification()
        if verification.ok:
            messagebox.showinfo("一致性审计", verification.message)
        else:
            messagebox.showerror("一致性审计", verification.message)

    def _export_report(self) -> None:
        try:
            report = build_report(self.session)
        except Exception as exc:
            self._show_error(f"生成报告失败：{exc}")
            return
        path = filedialog.asksaveasfilename(
            title="导出分区对比报告",
            defaultextension=".json",
            initialfile=f"{report['sample_id']}_report.json",
            filetypes=[("JSON 报告", "*.json")],
        )
        if not path:
            return
        try:
            save_report(report, path)
            csv_path = Path(path).with_suffix(".csv")
            save_region_csv(report, csv_path)
        except Exception as exc:
            self._show_error(f"报告导出失败：{exc}")
            return
        self.status_var.set(f"报告已导出：{path}；分区表：{csv_path}")
        messagebox.showinfo("报告导出", f"JSON 报告：{path}\n分区表：{csv_path}")

    def _open_report(self) -> None:
        path = filedialog.askopenfilename(
            title="回读报告",
            filetypes=[("JSON 报告", "*.json"), ("全部文件", "*.*")],
        )
        if not path:
            return
        try:
            report = load_report(path)
        except Exception as exc:
            self._show_error(f"报告回读失败：{exc}")
            return
        dialog = tk.Toplevel(self.root)
        dialog.title(f"报告回读 · {report['sample_id']}")
        dialog.geometry("760x680")
        frame = ttk.Frame(dialog, padding=10)
        frame.pack(fill=tk.BOTH, expand=True)
        summary = (
            f"schema 校验通过，共 {len(report['regions'])} 个分区。\n"
            f"超限排序：{', '.join(str(item['region_id']) for item in report['over_limit_ranking']) or '无'}\n"
            f"返工：{', '.join(str(item['region_id']) for item in report['rework_list']) or '无'}\n"
            f"补拍：{', '.join(str(item['region_id']) for item in report['reshoot_list']) or '无'}"
        )
        ttk.Label(frame, text=summary, justify=tk.LEFT).pack(anchor=tk.W, pady=(0, 7))
        text = ScrolledText(frame, wrap=tk.WORD)
        text.pack(fill=tk.BOTH, expand=True)
        text.insert(tk.END, json.dumps(report, ensure_ascii=False, indent=2))
        text.configure(state=tk.DISABLED)

    def _show_error(self, message: str) -> None:
        self.status_var.set(message.splitlines()[0])
        messagebox.showerror("业务提示", message)


def launch() -> None:
    if "FONTCONFIG_FILE" not in os.environ:
        fontconfig = Path(__file__).resolve().parent.parent / "fontconfig" / "fonts.conf"
        if fontconfig.exists():
            os.environ["FONTCONFIG_FILE"] = str(fontconfig)
    root = tk.Tk()
    WorkbenchApp(root)
    root.mainloop()

