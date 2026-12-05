from __future__ import annotations

import json
import os
import subprocess
import threading
import tkinter as tk
from pathlib import Path
from tkinter import font as tkfont
from tkinter import messagebox, ttk
from typing import Any

from PIL import Image, ImageDraw, ImageTk

from .config import KernelConfig
from .diagnostics import ISSUE_COLORS, ISSUE_LABELS_ZH


class PackagingStudioGUI:
    def __init__(self, root: tk.Tk, config: KernelConfig,
                 initial_case: str | None = None) -> None:
        self.root = root
        self.config = config
        self.initial_case = initial_case
        self.report: dict[str, Any] = {}
        self.current_case_id = ""
        self.current_diagnostics: dict[str, Any] = {}
        self.current_mapping: dict[str, Any] = {}
        self.current_issues: list[dict[str, Any]] = []
        self.unfolded_photo: ImageTk.PhotoImage | None = None
        self.map_photo: ImageTk.PhotoImage | None = None
        self.screen_width = root.winfo_screenwidth()
        self.screen_height = root.winfo_screenheight()
        self._build_style()
        self._build_ui()
        if not self.load_artifacts():
            self.root.after(120, self.run_pipeline_async)

    def _build_style(self) -> None:
        self.root.title("包装刀模接缝 · 折叠映射 · 对位核验工作台")
        width = min(self.config.gui_window[0], self.screen_width - 40)
        height = min(self.config.gui_window[1], self.screen_height - 80)
        self.root.geometry(f"{max(1280, width)}x{max(820, height)}+20+20")
        self.root.minsize(1180, 760)
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        families = set(tkfont.families(self.root))
        chinese_font = next((name for name in (
            "Noto Sans CJK SC", "Noto Sans CJK JP", "Microsoft YaHei",
            "PingFang SC", "WenQuanYi Micro Hei", "SimHei", "TkDefaultFont",
        ) if name in families), "TkDefaultFont")
        style.configure(".", font=(chinese_font, 10))
        style.configure("Treeview", rowheight=26, font=(chinese_font, 10))
        style.configure("Treeview.Heading", font=(chinese_font, 11, "bold"))
        style.configure("Title.TLabel", font=(chinese_font, 14, "bold"))
        style.configure("Status.TLabel", foreground="#334155")

    def _build_ui(self) -> None:
        toolbar = ttk.Frame(self.root, padding=(10, 8))
        toolbar.pack(side=tk.TOP, fill=tk.X)
        ttk.Label(toolbar, text="包装刀模对位内核", style="Title.TLabel").pack(side=tk.LEFT, padx=(0, 18))
        ttk.Label(toolbar, text="样本：").pack(side=tk.LEFT)
        self.case_var = tk.StringVar()
        self.case_combo = ttk.Combobox(toolbar, textvariable=self.case_var,
                                       state="readonly", width=34)
        self.case_combo.pack(side=tk.LEFT, padx=(0, 12))
        self.case_combo.bind("<<ComboboxSelected>>", self._on_case_selected)

        self.face_var = tk.StringVar()
        ttk.Label(toolbar, text="折面：").pack(side=tk.LEFT, padx=(12, 0))
        self.face_combo = ttk.Combobox(toolbar, textvariable=self.face_var,
                                       state="readonly", width=20)
        self.face_combo.pack(side=tk.LEFT, padx=(0, 12))
        self.face_combo.bind("<<ComboboxSelected>>", lambda _event: self._show_selected_face())

        self.run_button = ttk.Button(toolbar, text="重新运行内核", command=self.run_pipeline_async)
        self.run_button.pack(side=tk.LEFT, padx=4)
        ttk.Button(toolbar, text="打开输出目录", command=self.open_output_directory).pack(side=tk.LEFT, padx=4)
        self.status_var = tk.StringVar(value="正在加载本地产物…")
        ttk.Label(toolbar, textvariable=self.status_var, style="Status.TLabel").pack(side=tk.LEFT, padx=16)

        paned = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 8))

        left = ttk.Frame(paned, padding=6)
        paned.add(left, weight=3)
        ttk.Label(left, text="展开图：折线、DP 接缝与问题定位", font=("", 12, "bold")).pack(anchor=tk.W)
        self.unfolded_label = ttk.Label(left, anchor=tk.CENTER, relief=tk.GROOVE, background="#eef2f7")
        self.unfolded_label.pack(fill=tk.BOTH, expand=True, pady=6)
        self.location_var = tk.StringVar(value="点击右侧问题项可定位到折面与坐标。")
        ttk.Label(left, textvariable=self.location_var, wraplength=520,
                  foreground="#0f172a").pack(anchor=tk.W, fill=tk.X)

        center = ttk.Frame(paned, padding=6)
        paned.add(center, weight=2)
        ttk.Label(center, text="折叠后逐折面图案稿", font=("", 12, "bold")).pack(anchor=tk.W)
        self.map_label = ttk.Label(center, anchor=tk.CENTER, relief=tk.GROOVE, background="#eef2f7")
        self.map_label.pack(fill=tk.BOTH, expand=True, pady=6)
        self.face_detail_var = tk.StringVar(value="选择折面查看保护区中心向量。")
        ttk.Label(center, textvariable=self.face_detail_var, wraplength=420,
                  foreground="#0f172a").pack(anchor=tk.W, fill=tk.X)

        right = ttk.Frame(paned, padding=6)
        paned.add(right, weight=2)
        ttk.Label(right, text="对位诊断问题（颜色分类）", font=("", 12, "bold")).pack(anchor=tk.W)
        tree_frame = ttk.Frame(right)
        tree_frame.pack(fill=tk.BOTH, expand=True, pady=6)
        self.issue_tree = ttk.Treeview(
            tree_frame, columns=("category", "location", "message"),
            show="tree headings", selectmode="browse",
        )
        self.issue_tree.heading("#0", text="ID")
        self.issue_tree.heading("category", text="类型")
        self.issue_tree.heading("location", text="坐标/折面")
        self.issue_tree.heading("message", text="诊断")
        self.issue_tree.column("#0", width=105, anchor=tk.W)
        self.issue_tree.column("category", width=92, anchor=tk.W)
        self.issue_tree.column("location", width=120, anchor=tk.W)
        self.issue_tree.column("message", width=260, anchor=tk.W)
        scrollbar = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL, command=self.issue_tree.yview)
        self.issue_tree.configure(yscrollcommand=scrollbar.set)
        self.issue_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        for category, color in ISSUE_COLORS.items():
            if category == "ok":
                continue
            self.issue_tree.tag_configure(category, foreground=color,
                                          font=("", 10, "bold"))
        self.issue_tree.bind("<<TreeviewSelect>>", self._on_issue_selected)

        detail_frame = ttk.LabelFrame(right, text="问题详情与调整建议", padding=6)
        detail_frame.pack(fill=tk.BOTH, expand=False, pady=(4, 0))
        self.detail_text = tk.Text(detail_frame, height=13, wrap=tk.WORD,
                                   font=("TkFixedFont", 9), relief=tk.FLAT,
                                   background="#f8fafc", padx=6, pady=4)
        self.detail_text.pack(fill=tk.BOTH, expand=True)
        self.detail_text.insert("1.0", "当前样本的问题、容差、坐标和三类处置建议将显示在这里。")
        self.detail_text.configure(state=tk.DISABLED)

        legend = ttk.Frame(right)
        legend.pack(fill=tk.X, pady=(8, 0))
        for category in ("protection_crossing", "phase_excess", "displacement_excess"):
            color = ISSUE_COLORS[category]
            canvas = tk.Canvas(legend, width=14, height=14, highlightthickness=0)
            canvas.create_rectangle(1, 1, 13, 13, fill=color, outline="white")
            canvas.pack(side=tk.LEFT, padx=(8, 3))
            ttk.Label(legend, text=ISSUE_LABELS_ZH[category]).pack(side=tk.LEFT)

    def load_artifacts(self) -> bool:
        report_path = self.config.output_dir / "verification_report.json"
        if not report_path.exists():
            self.status_var.set("未找到产物，将先生成固定种子样本并运行内核。")
            return False
        self.report = json.loads(report_path.read_text(encoding="utf-8"))
        cases = self.report.get("cases", [])
        labels = [f"{item['case_id']} — {item.get('title_zh', item['case_id'])}" for item in cases]
        self.case_combo["values"] = labels
        selected = self.initial_case or (cases[0]["case_id"] if cases else "")
        if selected:
            match = next((label for label in labels if label.startswith(f"{selected} —")), labels[0] if labels else "")
            self.case_var.set(match)
            self._load_selected_case()
        acceptance = "PASS" if self.report.get("overall_acceptance") else "FAIL"
        self.status_var.set(f"已加载本地产物 · 总体验收 {acceptance} · 种子 {self.report.get('seed')}")
        return True

    def _selected_case_id(self) -> str:
        value = self.case_var.get()
        return value.split(" — ", 1)[0].strip()

    def _case_directory(self, case_id: str | None = None) -> Path:
        case_id = case_id or self._selected_case_id()
        return self.config.output_dir / "cases" / case_id

    def _on_case_selected(self, _event: Any = None) -> None:
        self._load_selected_case()

    def _load_selected_case(self) -> None:
        case_id = self._selected_case_id()
        if not case_id:
            return
        self.current_case_id = case_id
        directory = self._case_directory(case_id)
        diagnostics_path = directory / "diagnostics.json"
        mapping_path = directory / "mapping.json"
        if diagnostics_path.exists():
            self.current_diagnostics = json.loads(diagnostics_path.read_text(encoding="utf-8"))
            self.current_issues = self.current_diagnostics.get("issues", [])
        else:
            self.current_diagnostics = {}
            self.current_issues = []
        if mapping_path.exists():
            self.current_mapping = json.loads(mapping_path.read_text(encoding="utf-8"))
        else:
            self.current_mapping = {"panels": []}

        panel_ids = [panel["panel_id"] for panel in self.current_mapping.get("panels", [])]
        face_values = ["__all__", *panel_ids]
        self.face_combo["values"] = face_values
        self.face_var.set("__all__")
        self._populate_issues()
        self._show_unfolded()
        self._show_selected_face()
        counts = self.current_diagnostics.get("category_counts", {})
        count_text = "，".join(f"{ISSUE_LABELS_ZH.get(key, key)} {value}"
                               for key, value in counts.items() if value) or "无问题"
        self.location_var.set(f"当前样本 `{case_id}`：{count_text}。点击右侧问题定位。")

    def _populate_issues(self) -> None:
        self.issue_tree.delete(*self.issue_tree.get_children())
        for issue in self.current_issues:
            category = issue.get("category", "seam_failure")
            xy = issue.get("source_xy")
            location = ""
            if xy:
                location = f"({xy[0]:.0f},{xy[1]:.0f})"
            elif issue.get("panel_id"):
                location = issue["panel_id"]
            self.issue_tree.insert(
                "", tk.END, iid=issue["id"],
                text=issue["id"].replace("ISS-", ""),
                values=(ISSUE_LABELS_ZH.get(category, category), location, issue.get("message", "")),
                tags=(category,),
            )

    def _fit_photo(self, image: Image.Image, max_width: int, max_height: int) -> ImageTk.PhotoImage:
        fitted = image.copy()
        fitted.thumbnail((max_width, max_height), Image.Resampling.LANCZOS)
        return ImageTk.PhotoImage(fitted)

    def _show_unfolded(self, highlight_issue: dict[str, Any] | None = None) -> None:
        path = self._case_directory() / "unfolded_overlay.png"
        if not path.exists():
            self.unfolded_label.configure(image="", text="缺少 unfolded_overlay.png，请先运行 analyze。")
            self.unfolded_photo = None
            return
        image = Image.open(path).convert("RGB")
        if highlight_issue and highlight_issue.get("source_xy"):
            x, y = (float(v) for v in highlight_issue["source_xy"])
            color = ISSUE_COLORS.get(highlight_issue.get("category"), "#ffffff")
            rgb = tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))
            draw = ImageDraw.Draw(image)
            radius = 20
            draw.ellipse([x - radius, y - radius, x + radius, y + radius],
                         outline=rgb, width=6)
            draw.line([(x - 34, y), (x + 34, y)], fill=rgb, width=4)
            draw.line([(x, y - 34), (x, y + 34)], fill=rgb, width=4)
        max_width = min(760, max(420, self.screen_width // 3 - 70))
        max_height = min(760, max(460, self.screen_height - 230))
        self.unfolded_photo = self._fit_photo(image, max_width, max_height)
        self.unfolded_label.configure(image=self.unfolded_photo, text="")

    def _show_selected_face(self) -> None:
        pid = self.face_var.get()
        if not pid:
            return
        directory = self._case_directory() / "face_drafts"
        if pid == "__all__":
            path = self._case_directory() / "mapping_sheet.png"
            if not path.exists():
                self.map_label.configure(image="", text="缺少 mapping_sheet.png")
                self.map_photo = None
                return
            image = Image.open(path).convert("RGB")
            max_width = min(760, max(420, self.screen_width // 3 - 40))
            max_height = min(760, max(460, self.screen_height - 250))
            self.map_photo = self._fit_photo(image, max_width, max_height)
            self.map_label.configure(image=self.map_photo, text="")
            self.face_detail_var.set("全部折面图案稿总览；使用顶部“折面”下拉可查看单折面标注与中心向量。")
            return
        annotated = directory / f"{pid}_annotated.png"
        raw = directory / f"{pid}_pattern.png"
        path = annotated if annotated.exists() else raw
        if not path.exists():
            self.map_label.configure(image="", text=f"缺少 {pid} 图案稿")
            self.map_photo = None
            return
        image = Image.open(path).convert("RGB")
        max_width = min(620, max(360, self.screen_width // 4 - 40))
        max_height = min(720, max(420, self.screen_height - 250))
        self.map_photo = self._fit_photo(image, max_width, max_height)
        self.map_label.configure(image=self.map_photo, text="")
        panel = next((item for item in self.current_mapping.get("panels", [])
                      if item["panel_id"] == pid), None)
        if panel:
            centers = panel.get("protection_centers", [])
            lines = [f"目标尺寸 {panel['target_width']}x{panel['target_height']}；"
                     f"折边补偿角 {panel['frame']['direction_compensation_rotation_deg']:.1f}°"]
            for center in centers:
                lines.append(
                    f"{center['zone_id']}: 位移误差 "
                    f"{center['center_displacement_norm_px']:.3f}px "
                    f"（容差 {center['tolerance_px']}，"
                    f"{'通过' if center['within_tolerance'] else '超差'}）"
                )
            self.face_detail_var.set("\n".join(lines))

    def _on_issue_selected(self, _event: Any = None) -> None:
        selection = self.issue_tree.selection()
        if not selection:
            return
        issue_id = selection[0]
        issue = next((item for item in self.current_issues if item["id"] == issue_id), None)
        if issue is None:
            return
        category = issue.get("category", "seam_failure")
        label = ISSUE_LABELS_ZH.get(category, category)
        xy = issue.get("source_xy")
        location_parts = [f"样本 {self.current_case_id}"]
        if issue.get("fold_id"):
            location_parts.append(f"折线 {issue['fold_id']}")
        if issue.get("panel_id"):
            location_parts.append(f"折面 {issue['panel_id']}")
            if issue["panel_id"] in self.face_combo["values"]:
                self.face_var.set(issue["panel_id"])
                self._show_selected_face()
        if xy:
            location_parts.append(f"展开坐标 ({xy[0]}, {xy[1]})")
        if issue.get("target_xy"):
            for pid, target in issue["target_xy"].items():
                location_parts.append(f"目标稿 {pid} ({target[0]}, {target[1]})")
        self.location_var.set("定位：" + "；".join(location_parts))
        self._show_unfolded(issue)

        metric = issue.get("metric", {})
        detail = [
            f"问题编号：{issue['id']}",
            f"类型：{label}（{category}）",
            f"等级：{issue.get('severity', '-')}",
            f"描述：{issue.get('message', '')}",
            f"定位：{'；'.join(location_parts)}",
            f"阈值：{issue.get('threshold', '-')}",
            "",
            "关键度量：",
            json.dumps(metric, ensure_ascii=False, indent=2)[:2600],
            "",
            f"建议处置（{issue.get('recommended_action', '-')}）：{issue.get('recommendation', '')}",
        ]
        self.detail_text.configure(state=tk.NORMAL)
        self.detail_text.delete("1.0", tk.END)
        self.detail_text.insert("1.0", "\n".join(detail))
        self.detail_text.configure(state=tk.DISABLED)

    def run_pipeline_async(self) -> None:
        self.run_button.configure(state=tk.DISABLED)
        self.status_var.set("正在后台运行固定种子生成、DP 接缝、映射与增量核验…")

        def worker() -> None:
            try:
                result = run_all(self.config)
                self.root.after(0, lambda: self._run_finished(result, None))
            except Exception as exc:  # pragma: no cover - GUI error path
                self.root.after(0, lambda: self._run_finished(None, exc))

        threading.Thread(target=worker, daemon=True).start()

    def _run_finished(self, result: Any, error: Exception | None) -> None:
        self.run_button.configure(state=tk.NORMAL)
        if error is not None:
            self.status_var.set("内核运行失败")
            messagebox.showerror("运行失败", repr(error))
            return
        self.load_artifacts()
        aggregate = result["aggregate"] if result else self.report
        accepted = bool(aggregate.get("overall_acceptance"))
        self.status_var.set(f"重算完成 · 总体验收 {'PASS' if accepted else 'FAIL'}")
        messagebox.showinfo("内核完成", f"全部样本与增量核验：{'PASS' if accepted else 'FAIL'}")

    def open_output_directory(self) -> None:
        path = self.config.output_dir.resolve()
        path.mkdir(parents=True, exist_ok=True)
        try:
            subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        except Exception:
            messagebox.showinfo("输出目录", str(path))


def launch_gui(config: KernelConfig | None = None, initial_case: str | None = None) -> None:
    config = config or KernelConfig.load()
    root = tk.Tk()
    app = PackagingStudioGUI(root, config, initial_case=initial_case)
    if os.environ.get("PACKAGING_GUI_SMOKE") == "1":
        root.update_idletasks()
        root.update()
        if app.current_issues:
            app.issue_tree.selection_set(app.issue_tree.get_children()[0])
            root.update()
        root.after(300, root.destroy)
        root.mainloop()
        return
    root.mainloop()
