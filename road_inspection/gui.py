from __future__ import annotations

from pathlib import Path

import numpy as np
import tkinter as tk
from PIL import Image, ImageTk
from tkinter import ttk

from .io import load_sample
from .pipeline import AnalysisResult, InspectionEngine
from .report import ReportWriter
from .types import AnalysisParameters
from .utils import confidence_rgb, orientation_rgb, station_text


class RoadInspectionApp(tk.Tk):
    def __init__(
        self,
        sample_dir: Path,
        output_root: Path,
        project_root: Path,
    ):
        super().__init__()
        self.title("道路连续带修复复核工作台")
        self.geometry("1480x940")
        self.minsize(1180, 760)
        self.configure(bg="#10141b")

        self.sample_dir = Path(sample_dir)
        self.output_root = Path(output_root)
        self.project_root = Path(project_root)
        self.sample = load_sample(self.sample_dir)
        self.engine = InspectionEngine(self.sample, AnalysisParameters())
        self.result: AnalysisResult = self.engine.run_full()
        self._image_refs: dict[str, ImageTk.PhotoImage] = {}
        self._dirty = False
        self._partial_recompute = False
        self._validation_summary = ""
        self._unfolded_mode = tk.StringVar(value="修复标记")
        self._status = tk.StringVar(value="已加载固定种子样本并完成初始分析")

        start = self.result.unfolded.station_start_m
        end = self.result.unfolded.station_end_m
        self.station = tk.DoubleVar(value=(start + end) / 2.0)
        self.confidence_threshold = tk.DoubleVar(
            value=self.engine.parameters.confidence_threshold
        )
        self.edge_tolerance = tk.DoubleVar(
            value=self.engine.parameters.edge_tolerance_deg
        )
        self.diffusion_strength = tk.DoubleVar(
            value=self.engine.parameters.diffusion_strength
        )
        self.seam_threshold = tk.DoubleVar(
            value=self.engine.parameters.seam_ratio_threshold
        )

        self._build_style()
        self._build_layout()
        self._bind_events()
        self.refresh_all(reset_scroll=True)

    def _build_style(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(
            ".",
            background="#10141b",
            foreground="#e7edf6",
            fieldbackground="#1a2130",
            font=("Noto Sans CJK SC", 10),
        )
        style.configure(
            "TFrame",
            background="#10141b",
        )
        style.configure(
            "Panel.TFrame",
            background="#171e2a",
        )
        style.configure(
            "TLabel",
            background="#10141b",
            foreground="#e7edf6",
        )
        style.configure(
            "Muted.TLabel",
            foreground="#8e9aaf",
        )
        style.configure(
            "Title.TLabel",
            font=("Noto Sans CJK SC", 16, "bold"),
            foreground="#f7c96b",
        )
        style.configure(
            "Score.TLabel",
            font=("Noto Sans CJK SC", 25, "bold"),
            foreground="#6fe3c4",
        )
        style.configure(
            "Accent.TButton",
            background="#2c7a6f",
            foreground="#ffffff",
            padding=(12, 7),
        )
        style.map(
            "Accent.TButton",
            background=[("active", "#389b8d")],
        )
        style.configure(
            "TButton",
            background="#233047",
            foreground="#e7edf6",
            padding=(9, 6),
        )
        style.configure(
            "TNotebook",
            background="#10141b",
            borderwidth=0,
        )
        style.configure(
            "TNotebook.Tab",
            background="#1a2130",
            foreground="#b2bdcd",
            padding=(16, 8),
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", "#2b3c55")],
            foreground=[("selected", "#ffffff")],
        )
        style.configure(
            "Treeview",
            background="#151c27",
            fieldbackground="#151c27",
            foreground="#dfe7f3",
            rowheight=24,
        )
        style.configure(
            "Treeview.Heading",
            background="#263247",
            foreground="#ffffff",
        )

    def _build_layout(self) -> None:
        header = ttk.Frame(self, padding=(20, 16, 20, 10))
        header.pack(fill="x")
        ttk.Label(header, text="路面连续带修复复核", style="Title.TLabel").pack(
            side="left"
        )
        ttk.Label(
            header,
            text=f"seed {self.sample.seed} · {len(self.sample.frames)} 帧 · π 周期方向场",
            style="Muted.TLabel",
        ).pack(side="left", padx=(18, 0), pady=(7, 0))
        self.validation_badge = ttk.Label(
            header,
            text="等待报告验收",
            style="Muted.TLabel",
        )
        self.validation_badge.pack(side="right", pady=(7, 0))

        body = ttk.Frame(self, padding=(16, 4, 16, 10))
        body.pack(fill="both", expand=True)
        body.columnconfigure(2, weight=1)
        body.rowconfigure(0, weight=1)

        controls = ttk.Frame(body, style="Panel.TFrame", padding=14, width=310)
        controls.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        controls.grid_propagate(False)
        self._build_controls(controls)

        center = ttk.Notebook(body)
        center.grid(row=0, column=1, sticky="nsew", padx=(0, 10))
        self._build_frame_tab(center)
        self._build_unfolded_tab(center)

        right = ttk.Frame(body, style="Panel.TFrame", padding=14, width=350)
        right.grid(row=0, column=2, sticky="nsew")
        right.grid_propagate(False)
        self._build_metrics(right)

        footer = ttk.Frame(self, padding=(20, 4, 20, 10))
        footer.pack(fill="x")
        ttk.Label(
            footer,
            textvariable=self._status,
            style="Muted.TLabel",
        ).pack(side="left")

    def _build_controls(self, parent: ttk.Frame) -> None:
        ttk.Label(parent, text="桩号浏览", style="Title.TLabel", font=("Noto Sans CJK SC", 13, "bold")).pack(
            anchor="w"
        )
        self.station_caption = ttk.Label(parent, text="", style="Muted.TLabel")
        self.station_caption.pack(anchor="w", pady=(3, 8))
        self.station_scale = tk.Scale(
            parent,
            from_=self.sample.frames[0].station_start,
            to=self.sample.frames[-1].station_end,
            resolution=0.03125,
            orient="horizontal",
            variable=self.station,
            showvalue=False,
            bg="#171e2a",
            fg="#e7edf6",
            troughcolor="#0e131c",
            highlightthickness=0,
            activebackground="#6fe3c4",
        )
        self.station_scale.pack(fill="x")
        station_ends = ttk.Frame(parent, style="Panel.TFrame")
        station_ends.pack(fill="x")
        ttk.Label(
            station_ends,
            text=station_text(self.result.unfolded.station_start_m),
            style="Muted.TLabel",
        ).pack(side="left")
        ttk.Label(
            station_ends,
            text=station_text(self.result.unfolded.station_end_m),
            style="Muted.TLabel",
        ).pack(side="right")

        ttk.Separator(parent).pack(fill="x", pady=16)
        ttk.Label(
            parent,
            text="修复参数",
            style="Title.TLabel",
            font=("Noto Sans CJK SC", 13, "bold"),
        ).pack(anchor="w")
        self._parameter_slider(
            parent,
            "方向置信度阈值",
            self.confidence_threshold,
            0.05,
            0.90,
            0.01,
            "conf_value",
        )
        self._parameter_slider(
            parent,
            "裂缝边缘容差 / °",
            self.edge_tolerance,
            5.0,
            60.0,
            1.0,
            "edge_value",
        )
        self._parameter_slider(
            parent,
            "各向异性扩散强度",
            self.diffusion_strength,
            0.20,
            2.50,
            0.05,
            "strength_value",
        )
        self._parameter_slider(
            parent,
            "接缝跳变比阈值",
            self.seam_threshold,
            0.20,
            0.90,
            0.01,
            "seam_value",
        )

        self.local_button = ttk.Button(
            parent,
            text="仅重算当前区段",
            style="Accent.TButton",
            command=self.recompute_current,
        )
        self.local_button.pack(fill="x", pady=(16, 6))
        self.full_button = ttk.Button(
            parent,
            text="全量重算",
            command=self.recompute_full,
        )
        self.full_button.pack(fill="x", pady=(0, 6))
        self.report_button = ttk.Button(
            parent,
            text="生成结构化报告",
            command=self.generate_report,
        )
        self.report_button.pack(fill="x")
        self.dirty_label = ttk.Label(
            parent,
            text="参数未变更",
            style="Muted.TLabel",
            wraplength=270,
        )
        self.dirty_label.pack(anchor="w", pady=(14, 0))
        ttk.Separator(parent).pack(fill="x", pady=16)
        ttk.Label(
            parent,
            text="局部重算只重新计算与当前桩号窗口相交的帧；\n拼接与评分仍使用统一桩号索引。",
            style="Muted.TLabel",
            wraplength=270,
            justify="left",
        ).pack(anchor="w")

    def _parameter_slider(
        self,
        parent: ttk.Frame,
        label: str,
        variable: tk.DoubleVar,
        from_: float,
        to: float,
        resolution: float,
        value_attribute: str,
    ) -> None:
        row = ttk.Frame(parent, style="Panel.TFrame")
        row.pack(fill="x", pady=(12, 0))
        ttk.Label(row, text=label, background="#171e2a").pack(side="left")
        value_label = ttk.Label(
            row,
            text=f"{variable.get():.2f}",
            style="Muted.TLabel",
        )
        value_label.pack(side="right")
        setattr(self, value_attribute, value_label)
        scale = tk.Scale(
            parent,
            from_=from_,
            to=to,
            resolution=resolution,
            orient="horizontal",
            variable=variable,
            showvalue=False,
            bg="#171e2a",
            fg="#e7edf6",
            troughcolor="#0e131c",
            highlightthickness=0,
            activebackground="#6fe3c4",
            command=lambda _value: self._parameter_changed(value_attribute, variable),
        )
        scale.pack(fill="x", pady=(2, 0))

    def _build_frame_tab(self, notebook: ttk.Notebook) -> None:
        tab = ttk.Frame(notebook, padding=8)
        notebook.add(tab, text="帧诊断")
        tab.columnconfigure(0, weight=1)
        tab.columnconfigure(1, weight=1)
        tab.rowconfigure(0, weight=1)
        tab.rowconfigure(1, weight=1)
        self.frame_canvases = {}
        specifications = [
            ("direction", "方向场 / 修正后", 0, 0),
            ("confidence", "置信度 / 结构张量", 0, 1),
            ("before", "修复前 / 车灯遮挡", 1, 0),
            ("after", "修复后 / 各向异性扩散", 1, 1),
        ]
        for key, caption, row, column in specifications:
            canvas = tk.Canvas(
                tab,
                bg="#0c1016",
                highlightthickness=0,
                bd=0,
            )
            canvas.grid(
                row=row,
                column=column,
                sticky="nsew",
                padx=5,
                pady=5,
            )
            self.frame_canvases[key] = (canvas, caption)

    def _build_unfolded_tab(self, notebook: ttk.Notebook) -> None:
        tab = ttk.Frame(notebook, padding=8)
        notebook.add(tab, text="展开图")
        toolbar = ttk.Frame(tab, style="Panel.TFrame", padding=(10, 8))
        toolbar.pack(fill="x")
        ttk.Label(
            toolbar,
            text="展开图视图",
            background="#171e2a",
        ).pack(side="left", padx=(0, 12))
        mode = ttk.Combobox(
            toolbar,
            textvariable=self._unfolded_mode,
            values=["修复后", "修复标记", "方向场", "置信度", "接缝风险"],
            state="readonly",
            width=12,
        )
        mode.pack(side="left")
        mode.bind("<<ComboboxSelected>>", lambda _event: self.refresh_unfolded())
        ttk.Label(
            toolbar,
            text="滚轮横向浏览",
            style="Muted.TLabel",
        ).pack(side="right")

        viewport = ttk.Frame(tab, style="Panel.TFrame")
        viewport.pack(fill="both", expand=True, pady=(8, 0))
        viewport.rowconfigure(0, weight=1)
        viewport.columnconfigure(0, weight=1)
        self.unfolded_canvas = tk.Canvas(
            viewport,
            bg="#0c1016",
            highlightthickness=0,
            bd=0,
        )
        self.unfolded_canvas.grid(row=0, column=0, sticky="nsew")
        self.unfolded_xscroll = ttk.Scrollbar(
            viewport,
            orient="horizontal",
            command=self.unfolded_canvas.xview,
        )
        self.unfolded_xscroll.grid(row=1, column=0, sticky="ew")
        self.unfolded_yscroll = ttk.Scrollbar(
            viewport,
            orient="vertical",
            command=self.unfolded_canvas.yview,
        )
        self.unfolded_yscroll.grid(row=0, column=1, sticky="ns")
        self.unfolded_canvas.configure(
            xscrollcommand=self.unfolded_xscroll.set,
            yscrollcommand=self.unfolded_yscroll.set,
        )
        self.unfolded_canvas.bind(
            "<MouseWheel>",
            lambda event: self.unfolded_canvas.xview_scroll(
                int(-event.delta / 120) * 4,
                "units",
            ),
        )

    def _build_metrics(self, parent: ttk.Frame) -> None:
        ttk.Label(
            parent,
            text="当前区段",
            style="Title.TLabel",
            font=("Noto Sans CJK SC", 13, "bold"),
        ).pack(anchor="w")
        self.segment_caption = ttk.Label(parent, text="", style="Muted.TLabel")
        self.segment_caption.pack(anchor="w", pady=(3, 10))
        score_row = ttk.Frame(parent, style="Panel.TFrame")
        score_row.pack(fill="x")
        self.score_value = ttk.Label(score_row, text="--", style="Score.TLabel")
        self.score_value.pack(side="left")
        ttk.Label(
            score_row,
            text="/ 100",
            style="Muted.TLabel",
        ).pack(side="left", padx=(6, 0), pady=(14, 0))
        self.score_detail = ttk.Label(
            parent,
            text="",
            style="Muted.TLabel",
            wraplength=318,
            justify="left",
        )
        self.score_detail.pack(anchor="w", pady=(4, 10))

        self.frame_metric = ttk.Label(
            parent,
            text="",
            wraplength=318,
            justify="left",
        )
        self.frame_metric.pack(anchor="w", fill="x")

        ttk.Separator(parent).pack(fill="x", pady=13)
        ttk.Label(
            parent,
            text="超限与复核清单",
            background="#171e2a",
            font=("Noto Sans CJK SC", 11, "bold"),
        ).pack(anchor="w")
        columns = ("type", "station", "score")
        self.exceed_tree = ttk.Treeview(
            parent,
            columns=columns,
            show="headings",
            height=9,
            selectmode="browse",
        )
        self.exceed_tree.heading("type", text="类型")
        self.exceed_tree.heading("station", text="桩号")
        self.exceed_tree.heading("score", text="评分/跳变")
        self.exceed_tree.column("type", width=110, anchor="w")
        self.exceed_tree.column("station", width=128, anchor="w")
        self.exceed_tree.column("score", width=74, anchor="e")
        self.exceed_tree.pack(fill="both", expand=True, pady=(8, 0))
        self.exceed_tree.bind("<Double-1>", self._jump_to_selected)
        ttk.Label(
            parent,
            text="双击条目可跳到对应桩号",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(6, 0))
        self.validation_detail = ttk.Label(
            parent,
            text="",
            style="Muted.TLabel",
            wraplength=318,
            justify="left",
        )
        self.validation_detail.pack(anchor="w", pady=(14, 0))

    def _bind_events(self) -> None:
        self.station.trace_add("write", lambda *_args: self._station_moved())
        self.unfolded_canvas.bind(
            "<Configure>",
            lambda _event: self.refresh_unfolded(),
        )
        for canvas, _caption in self.frame_canvases.values():
            canvas.bind("<Configure>", lambda _event: self.refresh_frame_images())

    def _parameter_changed(self, value_attribute: str, variable: tk.DoubleVar) -> None:
        getattr(self, value_attribute).configure(text=f"{variable.get():.2f}")
        self._dirty = True
        self.dirty_label.configure(text="参数已修改，等待局部或全量重算")
        self.validation_badge.configure(text="参数已修改，待重新验收")
        self._validation_summary = "参数已修改；重新计算并生成报告后更新真值验收。"

    def _parameters(self) -> AnalysisParameters:
        return AnalysisParameters(
            confidence_threshold=float(self.confidence_threshold.get()),
            edge_tolerance_deg=float(self.edge_tolerance.get()),
            diffusion_strength=float(self.diffusion_strength.get()),
            seam_ratio_threshold=float(self.seam_threshold.get()),
            tensor_radius=13,
        )

    def _current_window(self) -> tuple[float, float]:
        center = float(self.station.get())
        return (
            max(self.result.unfolded.station_start_m, center - 0.80),
            min(self.result.unfolded.station_end_m, center + 0.80),
        )

    def _station_moved(self) -> None:
        self.refresh_all(reset_scroll=False)

    def refresh_all(self, reset_scroll: bool = False) -> None:
        if self.result is None:
            return
        station = float(self.station.get())
        station_limit = self.result.unfolded.station_end_m
        station = max(
            self.result.unfolded.station_start_m,
            min(station_limit, station),
        )
        frame = self.engine.select_frame(station)
        self.current_frame = frame
        station_low, station_high = self._current_window()
        self.station_caption.configure(
            text=f"{station_text(station)} · 浏览帧 {frame.frame_id}"
        )
        self.segment_caption.configure(
            text=f"{station_text(station_low)} - {station_text(station_high)}"
        )
        self.refresh_frame_images()
        self.refresh_unfolded(reset_scroll=reset_scroll)
        self.refresh_metrics()

    def _scaled_image(self, array: np.ndarray, width: int, height: int) -> Image.Image:
        image = Image.fromarray(np.clip(array, 0, 255).astype(np.uint8))
        image.thumbnail((max(80, width), max(60, height)), Image.Resampling.LANCZOS)
        return image

    def _put_canvas_image(
        self,
        label: str,
        canvas: tk.Canvas,
        caption: str,
        array: np.ndarray,
    ) -> None:
        width = max(260, canvas.winfo_width())
        height = max(160, canvas.winfo_height())
        image = self._scaled_image(array, width - 16, height - 40)
        photo = ImageTk.PhotoImage(image)
        self._image_refs[label] = photo
        canvas.delete("all")
        canvas.create_text(
            12,
            12,
            text=caption,
            anchor="nw",
            fill="#9eabc0",
            font=("Noto Sans CJK SC", 10, "bold"),
        )
        canvas.create_image(
            width // 2,
            (height + 18) // 2,
            image=photo,
            anchor="center",
        )

    def refresh_frame_images(self) -> None:
        frame = getattr(self, "current_frame", None)
        if frame is None:
            return
        before = np.stack([frame.image] * 3, axis=-1)
        after = np.stack(
            [(frame.repaired * 255.0).astype(np.uint8)] * 3, axis=-1
        )
        direction = orientation_rgb(frame.corrected_direction, frame.confidence)
        direction[frame.direction_replaced] = (255, 72, 206)
        confidence = confidence_rgb(frame.confidence)
        confidence[frame.boundary_mask] = (240, 75, 72)
        arrays = {
            "direction": direction,
            "confidence": confidence,
            "before": before,
            "after": after,
        }
        for key, (canvas, caption) in self.frame_canvases.items():
            self._put_canvas_image(
                f"frame_{key}",
                canvas,
                f"{caption} · {frame.frame_id}",
                arrays[key],
            )

    def _unfolded_array(self) -> np.ndarray:
        unfolded = self.result.unfolded
        base = np.stack(
            [(unfolded.image * 255.0).astype(np.uint8)] * 3, axis=-1
        )
        mode = self._unfolded_mode.get()
        if mode == "修复后":
            return base
        if mode == "方向场":
            safe = np.where(np.isfinite(unfolded.direction), unfolded.direction, 0.0)
            return orientation_rgb(safe, unfolded.confidence)
        if mode == "置信度":
            return confidence_rgb(unfolded.confidence)
        if mode == "接缝风险":
            result = base.copy()
            risk = unfolded.seam_ratio >= self.result.parameters.seam_ratio_threshold
            result[risk] = result[risk] * 0.2 + np.asarray([245, 35, 55]) * 0.8
            return result.astype(np.uint8)
        result = base.copy()
        result[unfolded.repair_mask] = (
            result[unfolded.repair_mask] * 0.45
            + np.asarray([255, 146, 48]) * 0.55
        )
        result[unfolded.boundary_mask] = (
            result[unfolded.boundary_mask] * 0.4
            + np.asarray([62, 214, 255]) * 0.6
        )
        return result.astype(np.uint8)

    def refresh_unfolded(self, reset_scroll: bool = False) -> None:
        if not hasattr(self, "unfolded_canvas"):
            return
        array = self._unfolded_array()
        width = max(700, self.unfolded_canvas.winfo_width())
        height = max(220, self.unfolded_canvas.winfo_height() - 14)
        source = Image.fromarray(array)
        target_width = max(1800, width)
        target_height = max(360, height)
        image = source.resize(
            (target_width, target_height),
            Image.Resampling.LANCZOS,
        )
        photo = ImageTk.PhotoImage(image)
        self._image_refs["unfolded"] = photo
        self.unfolded_canvas.delete("all")
        self.unfolded_canvas.create_image(0, 0, image=photo, anchor="nw")
        self.unfolded_canvas.configure(scrollregion=(0, 0, target_width, target_height))
        if reset_scroll:
            fraction = (
                float(self.station.get()) - self.result.unfolded.station_start_m
            ) / max(
                1.0e-9,
                self.result.unfolded.station_end_m
                - self.result.unfolded.station_start_m,
            )
            self.unfolded_canvas.xview_moveto(max(0.0, min(1.0, fraction * 0.72)))
        else:
            fraction = (
                float(self.station.get()) - self.result.unfolded.station_start_m
            ) / max(
                1.0e-9,
                self.result.unfolded.station_end_m
                - self.result.unfolded.station_start_m,
            )
            self.unfolded_canvas.xview_moveto(max(0.0, min(1.0, fraction * 0.72)))

    def refresh_metrics(self) -> None:
        low, high = self._current_window()
        segment = self.engine.current_segment_score(low, high)
        self.score_value.configure(text=f"{segment['score']:.1f}")
        relevant_seams = [
            seam
            for seam in self.result.seam_segments
            if seam["station_end_m"] >= low and seam["station_start_m"] <= high
        ]
        self.score_detail.configure(
            text=(
                f"修复区域 {segment['region_count']} 个 · 复核项 "
                f"{len(segment['exceed_items'])} 个 · 接缝超限 {len(relevant_seams)} 段"
            )
        )
        frame = self.current_frame
        missing = int(np.count_nonzero(frame.missing_mask))
        replacement = frame.replacement_count
        self.frame_metric.configure(
            text=(
                f"当前帧 {frame.frame_id}：缺损 {missing} 像素，方向替代 "
                f"{replacement}，边界 {int(np.count_nonzero(frame.boundary_mask))}，"
                f"IRI {frame.iri_m_per_km:.2f} m/km\n"
                f"置信度阈值 {self.result.parameters.confidence_threshold:.2f} · "
                f"扩散强度 {self.result.parameters.diffusion_strength:.2f}"
            )
        )
        for row in self.exceed_tree.get_children():
            self.exceed_tree.delete(row)
        for item in segment["exceed_items"]:
            item_type = (
                "方向错乱"
                if item["item_type"] == "texture_direction_conflict"
                else "低置信复核"
            )
            station = (
                f"{station_text(item['station_start_m'])}"
                if item["station_start_m"] == item["station_end_m"]
                else f"{station_text(item['station_start_m'])}-{station_text(item['station_end_m'])}"
            )
            self.exceed_tree.insert(
                "",
                "end",
                values=(item_type, station, f"{item['score']:.1f}"),
                tags=(f"{item['station_start_m']:.6f}",),
            )
        for seam in relevant_seams:
            station = f"{station_text(seam['station_start_m'])}-{station_text(seam['station_end_m'])}"
            self.exceed_tree.insert(
                "",
                "end",
                values=("接缝风险", station, f"{seam['max_jump_ratio']:.3f}"),
                tags=(f"{seam['station_start_m']:.6f}",),
            )
        validation_text = (
            self._validation_summary
            if self._validation_summary
            else "尚未生成报告验收；点击“生成结构化报告”执行真值核对。"
        )
        self.validation_detail.configure(text=validation_text)

    def _jump_to_selected(self, _event: tk.Event) -> None:
        selection = self.exceed_tree.selection()
        if not selection:
            return
        item = self.exceed_tree.item(selection[0])
        tags = item.get("tags", [])
        if not tags:
            return
        try:
            station = float(tags[0])
        except (TypeError, ValueError):
            return
        self.station.set(station)
        self._station_moved()

    def recompute_current(self) -> None:
        low, high = self._current_window()
        result = self.engine.recompute_station_window(
            low,
            high,
            self._parameters(),
        )
        self.result = result
        self._dirty = False
        self._partial_recompute = True
        self.validation_badge.configure(text="局部结果已更新，待报告验收")
        self._validation_summary = "当前区段已局部重算；生成报告时会按同一参数全量重算并验收。"
        self.dirty_label.configure(text="当前区段已按新参数重算")
        self._status.set(
            "局部重算完成："
            + "、".join(result.recomputed_frame_ids)
            + f"，耗时 {result.elapsed_seconds:.2f} s"
        )
        self.refresh_all()

    def recompute_full(self) -> None:
        result = self.engine.run_full(self._parameters())
        self.result = result
        self._dirty = False
        self._partial_recompute = False
        self.validation_badge.configure(text="结果已更新，待报告验收")
        self._validation_summary = "结果已按统一参数全量重算；生成报告后显示真值验收。"
        self.dirty_label.configure(text="全量重算完成")
        self._status.set(
            f"全量重算完成：{len(result.frame_reports)} 帧，"
            f"耗时 {result.elapsed_seconds:.2f} s"
        )
        self.refresh_all()

    def generate_report(self) -> None:
        if self._dirty or self._partial_recompute:
            self.recompute_full()
        self._status.set("正在生成结构化报告与真值验收，请稍候…")
        self.update_idletasks()
        writer = ReportWriter(self.project_root, self.output_root)
        report = writer.write(self.result, verify_recompute=True)
        passed = report["validation"]["passed"]
        self.validation_badge.configure(
            text="真值验收通过" if passed else "真值验收未通过"
        )
        self._validation_summary = (
            f"报告：{self.output_root / 'report.json'}\n"
            f"纹理评分：{report['summary']['texture_continuity_score']:.2f}，"
            f"验收：{'通过' if passed else '未通过'}"
        )
        self.validation_detail.configure(text=self._validation_summary)
        self._status.set(f"报告已写入 {self.output_root / 'report.json'}")


def launch_gui(
    sample_dir: Path,
    output_root: Path,
    project_root: Path,
) -> None:
    app = RoadInspectionApp(sample_dir, output_root, project_root)
    app.mainloop()
