"""FoldBench Tkinter desktop workbench main window."""
from __future__ import annotations

import os
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Any, Dict, Optional

from ..config import load_config, resolve_path
from ..generator import render_flat_image
from ..pipeline import Workbench
from ..views import render_board_view, render_contact_sheet, render_flat_view
from .image_view import ImageView, hit_rect


class FoldBenchApp(tk.Tk):
    def __init__(self, cfg: Optional[Dict[str, Any]] = None, auto_generate: bool = True):
        super().__init__()
        self.cfg = cfg or load_config()
        self.wb = Workbench(self.cfg)
        self.selected_panel: Optional[str] = None
        self.selected_reg: Optional[str] = None
        self.history_vid: Optional[int] = None
        self._defect_by_id: Dict[str, Dict[str, Any]] = {}
        self._current_defects: list = []
        self._last_located_iid: Optional[str] = None

        self.title("FoldBench · 彩盒展开稿折痕形变诊断工作台")
        w, h = self.cfg.get("ui", {}).get("window_size", [1720, 980])
        self.geometry(f"{w}x{h}")
        self.minsize(1400, 860)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self._build_style()
        self._build_toolbar()
        self._build_body()
        self._build_statusbar()

        if auto_generate:
            self.after(80, self.bootstrap)

    # ------------------------------------------------------------------ UI
    def _build_style(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Header.TLabel", font=("Noto Sans SC", 13, "bold"), foreground="#0f172a")
        style.configure("Tool.TButton", padding=4)
        style.configure("Treeview", rowheight=24, font=("Noto Sans SC", 11))
        style.configure("Treeview.Heading", font=("Noto Sans SC", 11, "bold"))
        self.option_add("*Font", ("Noto Sans SC", 11))

    def _build_toolbar(self) -> None:
        bar = ttk.Frame(self, padding=(8, 6))
        bar.pack(side=tk.TOP, fill=tk.X)

        actions = ttk.Frame(bar)
        actions.pack(fill=tk.X)
        ttk.Button(actions, text="① 生成样本稿", style="Tool.TButton",
                   command=self.act_generate).pack(side=tk.LEFT, padx=3)
        ttk.Button(actions, text="加载展开稿…", style="Tool.TButton",
                   command=self.act_load).pack(side=tk.LEFT, padx=3)
        ttk.Button(actions, text="验收自检", style="Tool.TButton",
                   command=self.act_verify).pack(side=tk.LEFT, padx=3)
        ttk.Button(actions, text="局部/全量比对", style="Tool.TButton",
                   command=self.act_full_compare).pack(side=tk.LEFT, padx=3)
        ttk.Button(actions, text="版本历史", style="Tool.TButton",
                   command=self.act_refresh_versions).pack(side=tk.LEFT, padx=3)
        ttk.Button(actions, text="版本对比", style="Tool.TButton",
                   command=self.act_diff_dialog).pack(side=tk.LEFT, padx=3)

        params = ttk.LabelFrame(bar, text="参数调整（修改后自动增量重算并保存新版本）", padding=6)
        params.pack(fill=tk.X, pady=(6, 0))

        ttk.Label(params, text="折痕:").grid(row=0, column=0, padx=4, sticky="e")
        self.crease_combo = ttk.Combobox(params, width=8, state="readonly")
        self.crease_combo.grid(row=0, column=1, padx=4)
        self.crease_combo.bind("<<ComboboxSelected>>", self._on_crease_pick)
        ttk.Label(params, text="坐标:").grid(row=0, column=2, padx=4, sticky="e")
        self.coord_var = tk.StringVar(value="")
        ttk.Spinbox(params, from_=0, to=2000, increment=1, width=8,
                    textvariable=self.coord_var).grid(row=0, column=3, padx=4)
        ttk.Label(params, text="折角°:").grid(row=0, column=4, padx=4, sticky="e")
        self.angle_var = tk.StringVar(value="90")
        ttk.Spinbox(params, from_=10, to=180, increment=1, width=6,
                    textvariable=self.angle_var).grid(row=0, column=5, padx=4)
        ttk.Button(params, text="应用折痕修改", command=self.act_apply_crease).grid(
            row=0, column=6, padx=8)

        ttk.Label(params, text="图案:").grid(row=0, column=7, padx=(18, 4), sticky="e")
        self.region_combo = ttk.Combobox(params, width=13, state="readonly")
        self.region_combo.grid(row=0, column=8, padx=4)
        ttk.Label(params, text="dx:").grid(row=0, column=9, padx=2)
        self.art_dx_var = tk.StringVar(value="0")
        ttk.Spinbox(params, from_=-120, to=120, increment=2, width=6,
                    textvariable=self.art_dx_var).grid(row=0, column=10, padx=2)
        ttk.Label(params, text="dy:").grid(row=0, column=11, padx=2)
        self.art_dy_var = tk.StringVar(value="0")
        ttk.Spinbox(params, from_=-120, to=120, increment=2, width=6,
                    textvariable=self.art_dy_var).grid(row=0, column=12, padx=2)
        ttk.Button(params, text="移动图案", command=self.act_shift_art).grid(
            row=0, column=13, padx=8)

        ttk.Separator(params, orient=tk.VERTICAL).grid(row=0, column=14, sticky="ns", padx=10)
        ttk.Label(params, text="容差 偏移px:").grid(row=0, column=15, padx=2)
        self.tol_off_var = tk.DoubleVar(value=10.0)
        ttk.Spinbox(params, from_=0.5, to=200, increment=1, width=6,
                    textvariable=self.tol_off_var).grid(row=0, column=16, padx=2)
        ttk.Label(params, text="拉伸:").grid(row=0, column=17, padx=2)
        self.tol_str_var = tk.DoubleVar(value=0.05)
        ttk.Spinbox(params, from_=0.005, to=1, increment=0.01, width=6,
                    textvariable=self.tol_str_var).grid(row=0, column=18, padx=2)
        ttk.Label(params, text="残差px:").grid(row=0, column=19, padx=2)
        self.tol_mark_var = tk.DoubleVar(value=6.0)
        ttk.Spinbox(params, from_=0.5, to=200, increment=1, width=6,
                    textvariable=self.tol_mark_var).grid(row=0, column=20, padx=2)
        ttk.Button(params, text="应用容差", command=self.act_apply_tolerances).grid(
            row=0, column=21, padx=8)

    def _build_body(self) -> None:
        panes = ttk.PanedWindow(self, orient=tk.HORIZONTAL)
        self.panes = panes
        panes.pack(fill=tk.BOTH, expand=True, padx=8, pady=4)

        # Left: flat dieline
        left = ttk.Frame(panes)
        ttk.Label(left, text="① 平面展开稿 · 面板划分 / 折痕拓扑", style="Header.TLabel").pack(
            anchor="w", pady=(2, 2))
        self.flat_view = ImageView(left, on_click=self._on_flat_click)
        self.flat_view.pack(fill=tk.BOTH, expand=True)
        self.panel_info = ttk.Label(left, text="点击面板或右侧错位项查看定位信息",
                                    wraplength=620, justify=tk.LEFT, padding=4,
                                    background="#f8fafc", relief="solid", borderwidth=1)
        self.panel_info.pack(fill=tk.X, pady=(4, 0))
        panes.add(left, weight=3)

        # Center: folded preview
        center = ttk.Frame(panes)
        header = ttk.Frame(center)
        header.pack(fill=tk.X)
        ttk.Label(header, text="② 折叠后图案形变预览（折痕基准坐标系）",
                  style="Header.TLabel").pack(side=tk.LEFT)
        self.single_mode_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(header, text="选中面板大图", variable=self.single_mode_var,
                        command=self.refresh_views).pack(side=tk.RIGHT)
        self.folded_view = ImageView(center, on_click=self._on_folded_click)
        self.folded_view.pack(fill=tk.BOTH, expand=True, pady=(2, 0))
        ttk.Label(center, text="瓦片顶边=折痕基准边；横轴 U 沿折边，纵轴 V 垂直折边入板。"
                               "点击瓦片可定位面板。",
                  foreground="#475569").pack(anchor="w")
        panes.add(center, weight=3)

        # Right: diagnosis board + tables
        right = ttk.Frame(panes)
        ttk.Label(right, text="③ 错位诊断视图（红=偏移超差  橙=拉伸超差  紫=定位残差超差）",
                  style="Header.TLabel").pack(anchor="w")
        self.board_view = ImageView(right, on_click=self._on_board_click, background="#f8fafc")
        self.board_view.pack(fill=tk.BOTH, expand=True)
        notebook = ttk.Notebook(right)
        notebook.pack(fill=tk.BOTH, expand=True, pady=(4, 0))

        defect_tab = ttk.Frame(notebook)
        notebook.add(defect_tab, text="错位清单")
        columns = ("seq", "cls", "panel", "region", "dir", "value", "limit", "excess")
        self.defect_tree = ttk.Treeview(defect_tab, columns=columns, show="headings", selectmode="browse")
        headings = {"seq": ("#", 36), "cls": ("类别", 90), "panel": ("面板", 56),
                    "region": ("区域/标记", 150), "dir": ("方向", 150),
                    "value": ("实测", 70), "limit": ("容差", 60), "excess": ("超差量", 70)}
        for key, (text, width) in headings.items():
            self.defect_tree.heading(key, text=text)
            self.defect_tree.column(key, width=width, anchor=tk.W, stretch=True)
        self.defect_tree.tag_configure("offset", foreground="#dc2626")
        self.defect_tree.tag_configure("stretch", foreground="#b45309")
        self.defect_tree.tag_configure("residual", foreground="#7c3aed")
        vsb = ttk.Scrollbar(defect_tab, orient=tk.VERTICAL, command=self.defect_tree.yview)
        self.defect_tree.configure(yscrollcommand=vsb.set)
        self.defect_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.defect_tree.bind("<<TreeviewSelect>>", self._on_defect_select)

        metric_tab = ttk.Frame(notebook)
        notebook.add(metric_tab, text="逐面板数值")
        mcols = ("panel", "reg", "crease", "ou", "ov", "su", "sv", "n")
        self.metric_tree = ttk.Treeview(metric_tab, columns=mcols, show="headings")
        mheads = {"panel": ("面板", 56), "reg": ("登记 (区域@面板/折痕)", 260),
                  "crease": ("基准折痕", 70), "ou": ("偏移U px", 80), "ov": ("偏移V px", 80),
                  "su": ("拉伸U", 70), "sv": ("拉伸V", 70), "n": ("采样", 60)}
        for key, (text, width) in mheads.items():
            self.metric_tree.heading(key, text=text)
            self.metric_tree.column(key, width=width, anchor=tk.W)
        mvsb = ttk.Scrollbar(metric_tab, orient=tk.VERTICAL, command=self.metric_tree.yview)
        self.metric_tree.configure(yscrollcommand=mvsb.set)
        self.metric_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        mvsb.pack(side=tk.RIGHT, fill=tk.Y)

        version_tab = ttk.Frame(notebook)
        notebook.add(version_tab, text="版本历史")
        vbar = ttk.Frame(version_tab)
        vbar.pack(fill=tk.X, pady=2)
        ttk.Button(vbar, text="回看选中版本", command=self.act_view_history).pack(side=tk.LEFT, padx=3)
        ttk.Button(vbar, text="返回当前工作稿", command=self.act_back_live).pack(side=tk.LEFT, padx=3)
        self.version_tree = ttk.Treeview(version_tab, columns=("id", "label", "time", "defs", "cons"),
                                         show="headings", height=8)
        for key, text, width in (("id", "v", 40), ("label", "版本说明", 220),
                                 ("time", "保存时间", 150), ("defs", "缺陷数", 60),
                                 ("cons", "局部/全量", 110)):
            self.version_tree.heading(key, text=text)
            self.version_tree.column(key, width=width, anchor=tk.W)
        self.version_tree.pack(fill=tk.BOTH, expand=True)
        self.version_tree.bind("<Double-1>", lambda _e: self.act_view_history())
        panes.add(right, weight=4)

    def _build_statusbar(self) -> None:
        bar = ttk.Frame(self, relief=tk.SUNKEN, padding=(8, 3))
        bar.pack(side=tk.BOTTOM, fill=tk.X)
        self.status_var = tk.StringVar(value="就绪：正在准备样本…")
        ttk.Label(bar, textvariable=self.status_var).pack(side=tk.LEFT)
        self.consistency_var = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.consistency_var, foreground="#1d4ed8").pack(side=tk.RIGHT)

    # ------------------------------------------------------------- bootstrap
    def bootstrap(self) -> None:
        try:
            if self.wb.spec is None:
                vid = self.wb.generate_new()
                self.status_var.set(f"已生成确定性样本并保存为版本 v{vid}（数据库 {self.wb.store.db_path}）")
            self.refresh_all()
            self.update_idletasks()
            self.after(250, self._layout_sashes)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("启动失败", f"{type(exc).__name__}: {exc}")
            raise

    def _layout_sashes(self) -> None:
        """Give the flat-dieline pane enough width for a readable fit."""
        try:
            width = self.winfo_width()
            self.panes.sashpos(0, max(560, int(width * 0.31)))
            self.panes.sashpos(1, max(1180, int(width * 0.63)))
        except tk.TclError:
            pass

    # ------------------------------------------------------------- data api
    def _current_data(self):
        if self.history_vid is not None and self.wb.history is not None:
            h = self.wb.history
            return (h["version"]["spec"], h["panels"], h["defects"],
                    h["version"].get("tolerances", self.wb.tolerances), True)
        return self.wb.spec, self.wb.fold, self.wb.defects, self.wb.tolerances, False

    def refresh_all(self, focus_defect_id: Optional[str] = None) -> None:
        spec, panels, defects, tolerances, historical = self._current_data()
        if spec is None or panels is None:
            return
        self._current_defects = defects
        self._defect_by_id = {d["defect_id"]: d for d in defects}

        flat_image = self.wb.image if (not historical and self.wb.image is not None) \
            else render_flat_image(spec, self.cfg)
        flat_pil, flat_meta = render_flat_view(
            spec, flat_image, self.cfg, defects,
            selected_panel=self.selected_panel, selected_reg=self.selected_reg)
        self.flat_view.set_image(flat_pil, flat_meta)

        if self.single_mode_var.get() and self.selected_panel and \
                panels.get(self.selected_panel, {}).get("preview_image") is not None:
            tile = panels[self.selected_panel]["preview_image"]
            self.folded_view.set_image(tile, {"panel_id": self.selected_panel})
        else:
            sheet, sheet_meta = render_contact_sheet(
                panels, spec, self.cfg, selected_panel=self.selected_panel)
            self.folded_view.set_image(sheet, sheet_meta)

        board_pil, board_meta = render_board_view(
            spec, self.cfg, defects,
            selected_panel=self.selected_panel, selected_reg=self.selected_reg)
        self.board_view.set_image(board_pil, board_meta)

        self._populate_defect_tree(defects, focus_defect_id)
        self._populate_metric_tree(panels)
        self._populate_version_tree()
        self._populate_param_combos(spec)
        self._update_panel_info(spec, panels, defects)
        self._update_status(spec, defects, tolerances, historical)

    def refresh_views(self) -> None:
        self.refresh_all()

    def _populate_defect_tree(self, defects, focus_defect_id=None) -> None:
        self.defect_tree.delete(*self.defect_tree.get_children())
        for d in defects:
            iid = d["defect_id"]
            value = f"{d['value']:g}" if d["unit"] == "ratio" else f"{d['value']:.2f}"
            limit = f"{d['limit']:g}"
            excess = f"{d['excess']:g}"
            self.defect_tree.insert(
                "", tk.END, iid=iid, tags=(d["class"],),
                values=(d.get("seq", ""), d["class_label"], d["panel_id"],
                        d.get("region_label", ""), d.get("direction_label", ""),
                        value, limit, excess))
        if focus_defect_id and self.defect_tree.exists(focus_defect_id):
            self.defect_tree.selection_set(focus_defect_id)
            self.defect_tree.see(focus_defect_id)

    def _populate_metric_tree(self, panels) -> None:
        self.metric_tree.delete(*self.metric_tree.get_children())
        for pid, panel in panels.items():
            for m in panel.get("registrations", []):
                self.metric_tree.insert(
                    "", tk.END, values=(pid, m["reg_id"], m["crease_id"],
                                        f"{m['offset_u_px']:.2f}", f"{m['offset_v_px']:.2f}",
                                        f"{m['stretch_u']:.4f}", f"{m['stretch_v']:.4f}",
                                        m.get("sample_count", "")))

    def _populate_version_tree(self) -> None:
        self.version_tree.delete(*self.version_tree.get_children())
        for v in self.wb.list_versions():
            cons = v.get("consistency")
            cons_txt = "—" if not cons else ("一致" if cons.get("consistent")
                                              else f"不一致:{cons.get('first_mismatch_panel')}")
            self.version_tree.insert(
                "", tk.END, iid=str(v["id"]),
                values=(v["id"], v.get("version_label", ""), v.get("created_at", ""),
                        v.get("defect_count", 0), cons_txt))

    def _populate_param_combos(self, spec) -> None:
        crease_ids = [c["id"] for c in spec.get("creases", [])]
        self.crease_combo["values"] = crease_ids
        if not self.crease_combo.get() and crease_ids:
            self.crease_combo.set(crease_ids[0])
            self._on_crease_pick()
        region_ids = [r["id"] for r in spec.get("art_regions", [])]
        self.region_combo["values"] = region_ids
        if not self.region_combo.get() and region_ids:
            self.region_combo.set(region_ids[0])
        self.tol_off_var.set(self.wb.tolerances["offset_px"])
        self.tol_str_var.set(self.wb.tolerances["stretch_ratio"])
        self.tol_mark_var.set(self.wb.tolerances["mark_residual_px"])

    def _update_panel_info(self, spec, panels, defects) -> None:
        pid = self.selected_panel
        if not pid or pid not in panels:
            self.panel_info.configure(text="点击面板或右侧错位项查看定位信息。")
            return
        panel = panels[pid]
        spec_panel = next((p for p in spec["panels"] if p["id"] == pid), {})
        crease = next((c for c in spec["creases"] if c["id"] == panel.get("base_crease_id")), {})
        adj = spec_panel.get("edges", {})
        edge_txt = ", ".join(f"{k}:{v or '裁切线'}" for k, v in adj.items())
        p_defects = [d for d in defects if d["panel_id"] == pid]
        lines = [
            f"面板 {pid}（{panel.get('panel_name', '')}） 角色={panel.get('role')}  "
            f"包围盒={[round(v,1) for v in panel.get('bbox', [])]}",
            f"基准折痕 {panel.get('base_crease_id')}（{crease.get('label', '')}，"
            f"折角 {crease.get('fold_angle_deg', '?')}°，长 {crease.get('length_px', '?')}px）",
            f"折痕边：{edge_txt}；相邻面板：{', '.join(spec_panel.get('adjacent_panels', [])) or '—'}",
            f"指标：最大偏移 {panel['summary']['max_abs_offset_px']}px，"
            f"最大拉伸偏差 {panel['summary']['max_stretch_deviation']}，"
            f"最大标记残差 {panel['summary']['max_mark_residual_px']}px；"
            f"本面板错位项 {len(p_defects)} 条。",
        ]
        if self.selected_reg:
            metric = next((m for m in panel.get("registrations", []) if m["reg_id"] == self.selected_reg), None)
            if metric:
                lines.append(
                    f"选中登记 {metric['reg_id']}：偏移 U={metric['offset_u_px']} / V={metric['offset_v_px']}px，"
                    f"拉伸 U={metric['stretch_u']}（{metric['stretch_u_pct']}%）/ "
                    f"V={metric['stretch_v']}（{metric['stretch_v_pct']}%）")
                lines.append(f"归属说明：{metric.get('attribution', '')}")
        self.panel_info.configure(text="\n".join(lines))

    def _update_status(self, spec, defects, tolerances, historical) -> None:
        if historical:
            self.status_var.set(f"正在回看历史版本 v{self.history_vid}（只读）；"
                                f"错位 {len(defects)} 项。点击“返回当前工作稿”继续编辑。")
            self.consistency_var.set("历史快照")
            return
        vid = self.wb.current_version_id
        self.status_var.set(
            f"当前版本 v{vid}｜面板 {len(spec['panels'])}｜折痕 {len(spec['creases'])}｜"
            f"图案区 {len(spec['art_regions'])}｜标记 {len(spec['marks'])}｜错位 {len(defects)} 项｜"
            f"容差 偏移≤{tolerances['offset_px']}px 拉伸≤{tolerances['stretch_ratio']} "
            f"残差≤{tolerances['mark_residual_px']}px")
        comp = self.wb.consistency
        if comp is None:
            self.consistency_var.set("初始全量折叠")
        elif comp.get("consistent"):
            self.consistency_var.set(f"局部重算=全量 ✅（{comp['checked_panels']} 面板逐像素/偏移一致）")
        else:
            self.consistency_var.set(f"局部/全量不一致 ❌ 首个不一致面板 {comp.get('first_mismatch_panel')}")

    # ------------------------------------------------------------- selection
    def select_panel(self, pid: str, reg_id: Optional[str] = None,
                     focus_defect_id: Optional[str] = None) -> None:
        self.selected_panel = pid
        if reg_id is not None:
            self.selected_reg = reg_id
        self.refresh_all(focus_defect_id=focus_defect_id)

    def _on_defect_select(self, _event=None) -> None:
        iid = self.defect_tree.focus()
        if not iid and self.defect_tree.selection():
            iid = self.defect_tree.selection()[0]
        defect = self._defect_by_id.get(iid)
        if defect:
            # The refresh below rebuilds the tree and restores the selection,
            # which re-fires <<TreeviewSelect>>; ignore that echo so a click
            # cannot trigger an infinite refresh cascade.
            if _event is not None and iid == self._last_located_iid:
                return
            self._last_located_iid = iid
            self.selected_panel = defect["panel_id"]
            self.selected_reg = defect.get("reg_id")
            self.refresh_all(focus_defect_id=iid)

    def _on_flat_click(self, x: float, y: float, meta: Dict[str, Any]) -> None:
        pid = hit_rect(meta, "panel_rects", x, y)
        if pid:
            self.select_panel(pid)

    def _on_folded_click(self, x: float, y: float, meta: Dict[str, Any]) -> None:
        pid = hit_rect(meta, "tile_rects", x, y)
        if pid:
            self.single_mode_var.set(True)
            self.select_panel(pid)

    def _on_board_click(self, x: float, y: float, meta: Dict[str, Any]) -> None:
        pid = hit_rect(meta, "panel_rects", x, y)
        if pid:
            self.select_panel(pid)

    def _on_crease_pick(self, _event=None) -> None:
        cid = self.crease_combo.get()
        spec = self.wb.spec
        if not spec:
            return
        crease = next((c for c in spec["creases"] if c["id"] == cid), None)
        if crease:
            self.coord_var.set(str(crease["p0"][0] if crease["kind"] == "vertical" else crease["p0"][1]))
            self.angle_var.set(str(crease.get("fold_angle_deg", 90.0)))

    # --------------------------------------------------------------- actions
    def act_generate(self) -> None:
        try:
            vid = self.wb.generate_new()
            self.history_vid = None
            self.selected_panel = None
            self.selected_reg = None
            self.refresh_all()
            messagebox.showinfo("生成样本", f"已按固定种子重新生成确定性样本并保存为版本 v{vid}。")
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("生成失败", f"{type(exc).__name__}: {exc}")

    def act_load(self) -> None:
        path = filedialog.askdirectory(title="选择包含 dieline.json 与 dieline.png 的展开稿目录")
        if not path:
            return
        try:
            vid = self.wb.load_project(path)
            self.history_vid = None
            self.refresh_all()
            messagebox.showinfo("加载完成", f"已加载 {path}\n并完成折叠诊断，保存为版本 v{vid}。")
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("加载失败", f"{type(exc).__name__}: {exc}")

    def act_apply_crease(self) -> None:
        cid = self.crease_combo.get()
        if not cid:
            return
        try:
            coord = float(self.coord_var.get())
            angle = float(self.angle_var.get())
            self.config(cursor="watch")
            self.update_idletasks()
            self.wb.edit_crease(cid, coord=coord, angle=angle)
            self.history_vid = None
            self.refresh_all()
            self._on_crease_pick()
        except (ValueError, KeyError) as exc:
            messagebox.showerror("参数无效", str(exc))
        finally:
            self.config(cursor="")

    def act_shift_art(self) -> None:
        rid = self.region_combo.get()
        if not rid:
            return
        try:
            dx = float(self.art_dx_var.get())
            dy = float(self.art_dy_var.get())
            self.wb.edit_art_shift(rid, dx, dy)
            self.history_vid = None
            self.art_dx_var.set("0")
            self.art_dy_var.set("0")
            self.refresh_all()
            messagebox.showinfo("图案已移动", f"{rid} 平移 ({dx}, {dy})，已增量重算并保存新版本。")
        except ValueError as exc:
            messagebox.showerror("参数无效", str(exc))

    def act_apply_tolerances(self) -> None:
        try:
            self.wb.edit_tolerances(
                offset_px=float(self.tol_off_var.get()),
                stretch_ratio=float(self.tol_str_var.get()),
                mark_residual_px=float(self.tol_mark_var.get()))
            self.history_vid = None
            self.refresh_all()
        except ValueError as exc:
            messagebox.showerror("容差无效", str(exc))

    def act_full_compare(self) -> None:
        if self.wb.fold is None or self.wb.spec is None:
            messagebox.showinfo("比对", "请先生成或加载展开稿。")
            return
        try:
            self.config(cursor="watch")
            self.update_idletasks()
            engine = __import__("foldbench.incremental", fromlist=["IncrementalRecomputer"]).IncrementalRecomputer(
                self.wb.cfg, self.wb.spec, self.wb.image, cache=self.wb.fold)
            result = engine.recompute([])
            comp = result["comparison"]
            self.wb.consistency = comp
            self.refresh_all()
            if comp["consistent"]:
                messagebox.showinfo(
                    "局部/全量比对",
                    f"一致 ✅\n{comp['checked_panels']} 个面板的预览像素哈希与偏移量全部相同。")
            else:
                messagebox.showwarning(
                    "局部/全量比对",
                    f"不一致 ❌\n首个不一致面板：{comp['first_mismatch_panel']}\n"
                    f"像素不一致：{comp['pixel_mismatches']}\n指标不一致：{comp['metric_mismatches']}")
        finally:
            self.config(cursor="")

    def act_refresh_versions(self) -> None:
        self._populate_version_tree()

    def act_view_history(self) -> None:
        iid = self.version_tree.focus()
        if not iid:
            messagebox.showinfo("版本历史", "请先在版本列表中选择一个版本。")
            return
        vid = int(iid)
        self.wb.load_history(vid)
        self.history_vid = vid
        self.selected_panel = None
        self.selected_reg = None
        self.single_mode_var.set(False)
        self.refresh_all()

    def act_back_live(self) -> None:
        self.history_vid = None
        self.wb.history = None
        self.refresh_all()

    def act_verify(self) -> None:
        try:
            self.config(cursor="watch")
            self.update_idletasks()
            from ..verify import format_report, run_acceptance
            report = run_acceptance(self.cfg)
            win = tk.Toplevel(self)
            win.title("验收自检报告")
            win.geometry("980x720")
            text = tk.Text(win, wrap=tk.NONE, font=("Noto Sans Mono CJK SC", 12))
            text.pack(fill=tk.BOTH, expand=True)
            text.insert("1.0", format_report(report))
            text.configure(state=tk.DISABLED)
            status = "全部通过 ✅" if report["passed"] else "存在失败 ❌"
            ttk.Label(win, text=f"{status}  报告已写入 output/acceptance_report.txt",
                      padding=6, foreground="#15803d" if report["passed"] else "#b91c1c").pack()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("验收运行失败", f"{type(exc).__name__}: {exc}")
        finally:
            self.config(cursor="")

    def act_diff_dialog(self) -> None:
        versions = self.wb.list_versions()
        if len(versions) < 2:
            messagebox.showinfo("版本对比", "至少需要两个版本（每次修改都会自动保存一个版本）。")
            return
        win = tk.Toplevel(self)
        win.title("版本差异对比")
        win.geometry("1000x700")
        top = ttk.Frame(win, padding=8)
        top.pack(fill=tk.X)
        ids = [str(v["id"]) for v in versions]
        ttk.Label(top, text="版本 A:").pack(side=tk.LEFT)
        va = ttk.Combobox(top, values=ids, width=6, state="readonly")
        va.set(ids[-1]); va.pack(side=tk.LEFT, padx=4)
        ttk.Label(top, text="版本 B:").pack(side=tk.LEFT)
        vb = ttk.Combobox(top, values=ids, width=6, state="readonly")
        vb.set(ids[0]); vb.pack(side=tk.LEFT, padx=4)
        body = tk.Text(win, wrap=tk.NONE, font=("Noto Sans Mono CJK SC", 11))
        body.pack(fill=tk.BOTH, expand=True, padx=8, pady=4)

        def run_diff() -> None:
            try:
                diff = self.wb.diff_versions(int(va.get()), int(vb.get()))
            except Exception as exc:  # noqa: BLE001
                body.delete("1.0", tk.END)
                body.insert(tk.END, f"差异计算失败: {exc}")
                return
            lines = [f"版本 v{diff['version_a']}（{diff.get('label_a')}） → "
                     f"v{diff['version_b']}（{diff.get('label_b')}）", "=" * 70]
            lines.append(f"缺陷类别计数 A: {diff['class_counts_a']}")
            lines.append(f"缺陷类别计数 B: {diff['class_counts_b']}")
            lines.append(f"超差面板集合 A: {diff['defect_panel_set_a']}")
            lines.append(f"超差面板集合 B: {diff['defect_panel_set_b']}")
            lines.append(f"新增超差面板: {diff['defect_panels_added']}")
            lines.append(f"消除超差面板: {diff['defect_panels_removed']}")
            lines.append(f"新增缺陷项: {diff['defect_ids_added']}")
            lines.append(f"消除缺陷项: {diff['defect_ids_removed']}")
            lines.append(f"整体是否改善（缺陷项减少）: {'是' if diff['improved'] else '否/持平'}")
            lines.append("-" * 70)
            for pd in diff["panel_deltas"]:
                if pd["affine_changed"]:
                    lines.append(f"[面板 {pd['panel_id']}] 仿射参数发生变化")
                for rd in pd["registration_deltas"]:
                    lines.append(f"[面板 {pd['panel_id']}] {rd['reg_id']}")
                    for key, ch in rd["fields"].items():
                        lines.append(f"    {key}: {ch['a']} → {ch['b']}  (Δ {ch['delta']:+.5f})")
                for md in pd["mark_deltas"]:
                    lines.append(f"[面板 {pd['panel_id']}] 标记 {md['mark_id']} 残差: "
                                 f"{md['a']} → {md['b']}  (Δ {md['delta']:+.4f})")
            body.delete("1.0", tk.END)
            body.insert("1.0", "\n".join(lines))

        ttk.Button(top, text="计算差异", command=run_diff).pack(side=tk.LEFT, padx=12)
        run_diff()

    def _on_close(self) -> None:
        try:
            self.wb.close()
        except Exception:
            pass
        self.destroy()


def launch(cfg: Optional[Dict[str, Any]] = None) -> int:
    app = FoldBenchApp(cfg=cfg, auto_generate=True)
    app.mainloop()
    return 0


def smoke(cfg: Optional[Dict[str, Any]] = None) -> int:
    """Headless-ish UI smoke: build window and exercise every interaction path."""
    import tkinter.messagebox as mb
    import foldbench.ui.app as app_module

    for module in (mb, app_module.messagebox):
        module.showinfo = lambda *a, **k: "ok"  # type: ignore[assignment]
        module.showwarning = lambda *a, **k: "ok"  # type: ignore[assignment]
        module.showerror = lambda *a, **k: "ok"  # type: ignore[assignment]

    app = FoldBenchApp(cfg=cfg, auto_generate=False)
    app.update_idletasks()
    app.bootstrap()
    app.update_idletasks()
    app.update()

    defect_rows = len(app.defect_tree.get_children())
    metric_rows = len(app.metric_tree.get_children())
    version_rows = len(app.version_tree.get_children())
    assert defect_rows > 0, "defect tree empty"
    assert metric_rows > 0, "metric tree empty"
    assert version_rows >= 1, "version tree empty"
    assert app.flat_view._photo is not None, "flat view missing image"
    assert app.folded_view._photo is not None, "folded view missing image"
    assert app.board_view._photo is not None, "board view missing image"

    # Defect-list click locates the panel/registration in all views.
    first_iid = app.defect_tree.get_children()[0]
    app.defect_tree.selection_set(first_iid)
    app.defect_tree.focus(first_iid)
    app._on_defect_select()
    app.update_idletasks()
    assert app.selected_panel, "defect selection did not locate panel"

    # Crease coordinate + angle edit through the toolbar.
    app.crease_combo.set("CV1")
    app._on_crease_pick()
    app.coord_var.set("586")
    app.angle_var.set("92")
    app.act_apply_crease()
    app.update_idletasks(); app.update()

    # Art position edit.
    app.region_combo.set("ART_NEAR")
    app.art_dx_var.set("3")
    app.art_dy_var.set("-4")
    app.act_shift_art()
    app.update_idletasks(); app.update()

    # Tolerance edit.
    app.tol_off_var.set(12.0)
    app.tol_str_var.set(0.06)
    app.tol_mark_var.set(7.0)
    app.act_apply_tolerances()
    app.update_idletasks(); app.update()

    # Explicit incremental-vs-full comparison action.
    app.act_full_compare()
    app.update_idletasks(); app.update()
    assert app.wb.consistency is not None
    assert app.wb.consistency["consistent"], (
        f"chain incremental mismatch: {app.wb.consistency['pixel_mismatches']} / "
        f"{app.wb.consistency['metric_mismatches']} first={app.wb.consistency['first_mismatch_panel']}")

    # Version history review + return to live.
    version_iids = app.version_tree.get_children()
    app.version_tree.selection_set(version_iids[-1])
    app.version_tree.focus(version_iids[-1])
    app.act_view_history()
    app.update_idletasks(); app.update()
    assert app.history_vid is not None, "history load failed"
    assert app.flat_view._photo is not None
    app.act_back_live()
    app.update_idletasks(); app.update()
    assert app.history_vid is None

    # Version diff dialog builds and computes.
    app.act_diff_dialog()
    app.update_idletasks(); app.update()
    toplevels = [w for w in app.winfo_children() if isinstance(w, tk.Toplevel)]
    assert toplevels, "diff dialog did not open"
    for win in toplevels:
        win.destroy()
    app.update_idletasks()

    final_versions = len(app.version_tree.get_children())
    print(f"UI smoke OK: defects={defect_rows} metrics={metric_rows} "
          f"versions={version_rows}->{final_versions} selected={app.selected_panel} "
          f"consistency={app.wb.consistency['consistent'] if app.wb.consistency else None}")
    app._on_close()
    return 0
