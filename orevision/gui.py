"""本机 Tkinter 交互界面。

逐帧显示原始图 / 中间校正帧 / 最终校正图 / 径向增益场伪彩色，
右侧展示本帧指标、分区边缘残差柱状图与判定原因；顶部可切换帧号、
打开不合格清单（双击跳转）、查看验收报告与叠加核对图。

``python -m orevision.cli gui [--smoke] [--dataset sample|faulty]``
"""
from __future__ import annotations

import csv
import json
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any, Dict, List, Optional

from PIL import Image, ImageTk

from .config import Config

IMAGE_PANEL_W = 470
IMAGE_PANEL_H = 352


class OreVisionGUI(tk.Tk):
    def __init__(self, cfg: Config, dataset: str = "sample", smoke: bool = False):
        super().__init__()
        self.cfg = cfg
        self.dataset = dataset
        key_data = "sample_data" if dataset == "sample" else "faulty_data"
        key_out = "sample_out" if dataset == "sample" else "faulty_out"
        self.data_dir = cfg.resolve_path(key_data)
        self.out_dir = cfg.resolve_path(key_out)
        self.reports_dir = self.out_dir / "reports"
        self.metrics_dir = self.out_dir / "metrics"

        self.title(f"矿石分选视觉校正分析 — {dataset} ({self.data_dir})")
        self.geometry("1560x940")
        self.minsize(1280, 800)

        self.frame_rows: List[Dict[str, str]] = []
        self.frame_ids: List[str] = []
        self.idx = 0
        self._photo_refs: List[ImageTk.PhotoImage] = []
        self._worker: Optional[threading.Thread] = None

        self._build_toolbar()
        self._build_body()
        self._load_frame_index()

        if not self.frame_ids:
            self.status_var.set("未发现批处理结果，点击“运行批处理”生成。")
        else:
            self.show_frame(0)

        if smoke:
            self.after(1200, self._smoke_finish)

    # ------------------------------------------------------------------ UI
    def _build_toolbar(self) -> None:
        bar = ttk.Frame(self, padding=(8, 6))
        bar.pack(side=tk.TOP, fill=tk.X)

        ttk.Button(bar, text="◀ 上一帧", command=self.prev_frame).pack(side=tk.LEFT)
        ttk.Button(bar, text="下一帧 ▶", command=self.next_frame).pack(side=tk.LEFT, padx=(4, 10))

        ttk.Label(bar, text="帧号:").pack(side=tk.LEFT)
        self.frame_var = tk.StringVar()
        self.frame_combo = ttk.Combobox(bar, textvariable=self.frame_var, width=14,
                                        state="readonly", values=[])
        self.frame_combo.pack(side=tk.LEFT, padx=(4, 6))
        self.frame_combo.bind("<<ComboboxSelected>>", self._on_combo_select)

        self.pos_var = tk.StringVar(value="0 / 0")
        ttk.Label(bar, textvariable=self.pos_var, width=10).pack(side=tk.LEFT)

        ttk.Button(bar, text="不合格清单", command=self.open_failure_list).pack(side=tk.LEFT, padx=10)
        ttk.Button(bar, text="验收报告", command=self.open_acceptance).pack(side=tk.LEFT)
        ttk.Button(bar, text="叠加核对图", command=self.open_overlay).pack(side=tk.LEFT, padx=10)
        ttk.Button(bar, text="运行/刷新批处理", command=self.run_batch_async).pack(side=tk.LEFT)

        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(bar, textvariable=self.status_var, foreground="#555").pack(side=tk.RIGHT)

    def _build_body(self) -> None:
        body = ttk.PanedWindow(self, orient=tk.HORIZONTAL)
        body.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))

        left = ttk.Frame(body)
        body.add(left, weight=4)
        grid = ttk.Frame(left)
        grid.pack(fill=tk.BOTH, expand=True)
        self.image_labels: Dict[str, ttk.Label] = {}
        panels = [
            ("raw", "① 原始灰度帧（含偏心暗角 + 远端照度衰减）"),
            ("mid", "② 中间校正帧（径向暗角平场除法）"),
            ("final", "③ 最终校正图像（多项式照度补偿）"),
            ("gain", "④ 径向增益场（伪彩色，色标为增益倍数）"),
        ]
        for i, (key, title) in enumerate(panels):
            frame = ttk.LabelFrame(grid, text=title, padding=4)
            frame.grid(row=i // 2, column=i % 2, padx=6, pady=6, sticky="nsew")
            grid.rowconfigure(i // 2, weight=1)
            grid.columnconfigure(i % 2, weight=1)
            label = ttk.Label(frame, background="#202020", anchor="center")
            label.pack(fill=tk.BOTH, expand=True)
            self.image_labels[key] = label

        right = ttk.Frame(body, width=520)
        body.add(right, weight=2)

        self.reason_var = tk.StringVar(value="")
        self.reason_label = tk.Label(right, textvariable=self.reason_var, justify=tk.LEFT,
                                    wraplength=500, fg="#1a1a1a", bg="#e8f5e9",
                                    font=("Sans", 10, "bold"), padx=8, pady=6, anchor="w")
        self.reason_label.pack(fill=tk.X, pady=(0, 6))

        metrics_frame = ttk.LabelFrame(right, text="本帧关键指标", padding=4)
        metrics_frame.pack(fill=tk.X)
        self.metrics_tree = ttk.Treeview(metrics_frame, columns=("value",), show="tree headings",
                                         height=10)
        self.metrics_tree.heading("#0", text="指标")
        self.metrics_tree.heading("value", text="数值")
        self.metrics_tree.column("#0", width=230, anchor="w")
        self.metrics_tree.column("value", width=250, anchor="e")
        self.metrics_tree.pack(fill=tk.X)

        chart_frame = ttk.LabelFrame(right, text="分区边缘定位残差（RMS, px）校正前 vs 校正后", padding=4)
        chart_frame.pack(fill=tk.X, pady=6)
        self.chart_canvas = tk.Canvas(chart_frame, width=500, height=230, bg="white",
                                       highlightthickness=0)
        self.chart_canvas.pack(fill=tk.X)

        region_frame = ttk.LabelFrame(right, text="分区统计", padding=4)
        region_frame.pack(fill=tk.BOTH, expand=True)
        cols = ("region", "n", "raw", "final", "drop", "ratio_fin", "flags")
        self.region_tree = ttk.Treeview(region_frame, columns=cols, show="headings", height=6)
        headers = {"region": ("区域", 70), "n": ("颗粒数", 60), "raw": ("校正前RMS", 90),
                   "final": ("校正后RMS", 90), "drop": ("下降率", 80),
                   "ratio_fin": ("角/中心亮度比", 110), "flags": ("标记", 160)}
        for col, (text, width) in headers.items():
            self.region_tree.heading(col, text=text)
            self.region_tree.column(col, width=width, anchor="center")
        self.region_tree.pack(fill=tk.BOTH, expand=True)

    # ------------------------------------------------------------- data load
    def _load_frame_index(self) -> None:
        csv_path = self.reports_dir / "frame_residual_stats.csv"
        if csv_path.exists():
            with open(csv_path, "r", encoding="utf-8-sig", newline="") as handle:
                self.frame_rows = list(csv.DictReader(handle))
            self.frame_ids = [r["frame_id"] for r in self.frame_rows]
        else:
            self.frame_ids = sorted(p.stem for p in self.metrics_dir.glob("frame_*.json"))
            self.frame_rows = [{"frame_id": fid} for fid in self.frame_ids]
        self.frame_combo["values"] = [
            f"{fid} ({r.get('camera_id', '')})" for fid, r in zip(self.frame_ids, self.frame_rows)
        ]

    def _row_for_current(self) -> Dict[str, str]:
        if 0 <= self.idx < len(self.frame_rows):
            return self.frame_rows[self.idx]
        return {"frame_id": self.frame_ids[self.idx]}

    def _load_metrics(self, fid: str) -> Dict[str, Any]:
        path = self.metrics_dir / f"{fid}.json"
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        return {}

    # ----------------------------------------------------------- frame show
    def show_frame(self, idx: int) -> None:
        if not self.frame_ids:
            return
        self.idx = max(0, min(idx, len(self.frame_ids) - 1))
        fid = self.frame_ids[self.idx]
        row = self._row_for_current()
        self.frame_var.set(f"{fid} ({row.get('camera_id', '')})")
        self.pos_var.set(f"{self.idx + 1} / {len(self.frame_ids)}")

        self._show_image("raw", self.data_dir / "frames" / f"{fid}.png")
        self._show_image("mid", self.out_dir / "mid" / f"{fid}_mid.png")
        self._show_image("final", self.out_dir / "final" / f"{fid}_final.png")
        self._show_image("gain", self.out_dir / "gain" / f"{fid}_gain.png")

        metrics = self._load_metrics(fid)
        self._populate_metrics(row, metrics)
        self._populate_regions(metrics, row)
        self._draw_chart(metrics)
        self._update_reason(row)
        self.status_var.set(f"已显示 {fid}")

    def _show_image(self, key: str, path: Path) -> None:
        label = self.image_labels[key]
        if not path.exists():
            label.configure(image="", text=f"缺少图像:\n{path.name}")
            return
        try:
            img = Image.open(path).convert("RGB")
            img.thumbnail((IMAGE_PANEL_W, IMAGE_PANEL_H), Image.Resampling.LANCZOS)
            photo = ImageTk.PhotoImage(img)
        except Exception as exc:  # noqa: BLE001
            label.configure(image="", text=f"图像加载失败: {exc}")
            return
        label.configure(image=photo, text="")
        label.image = photo  # type: ignore[attr-defined]
        self._photo_refs.append(photo)
        if len(self._photo_refs) > 16:
            self._photo_refs = self._photo_refs[-16:]

    def _populate_metrics(self, row: Dict[str, str], metrics: Dict[str, Any]) -> None:
        tree = self.metrics_tree
        tree.delete(*tree.get_children())
        flat = metrics.get("flat", {})
        illum = metrics.get("illumination", {})
        stats = metrics.get("edge_frame_stats", {})
        final_stats = stats.get("final", {})
        raw_stats = stats.get("raw", {})
        pairs = [
            ("相机", row.get("camera_id", metrics.get("camera_id", "-"))),
            ("帧号", row.get("frame_no", metrics.get("frame_no", "-"))),
            ("颗粒数 / 匹配", f"{row.get('n_truth_particles', '?')} / {row.get('n_matched', '?')}"),
            ("平场残余 max", f"{row.get('flat_residual_max', flat.get('corner_center_dev_max', '-'))}"),
            ("增益峰值(估计/真值)", f"{flat.get('gain_peak_estimated', '-')} / {flat.get('gain_peak_truth', '-')}"),
            ("增益上限钳制像素", flat.get("capped_pixels", "-")),
            ("照度拟合状态", illum.get("status", row.get("fit_status", "-"))),
            ("照度拟合相对RMSE", f"{illum.get('rmse_rel', row.get('fit_rmse_rel', '-')):.5f}"
             if isinstance(illum.get("rmse_rel"), (int, float)) else row.get("fit_rmse_rel", "-")),
            ("边缘残差 RMS 校正前", f"{raw_stats.get('rms', row.get('edge_raw_rms', '-')):.3f} px"
             if isinstance(raw_stats.get("rms"), (int, float)) else row.get("edge_raw_rms", "-")),
            ("边缘残差 RMS 校正后", f"{final_stats.get('rms', row.get('edge_final_rms', '-')):.3f} px"
             if isinstance(final_stats.get("rms"), (int, float)) else row.get("edge_final_rms", "-")),
            ("校正后 P95 残差", f"{final_stats.get('p95', row.get('edge_final_p95', '-')):.3f} px"
             if isinstance(final_stats.get("p95"), (int, float)) else row.get("edge_final_p95", "-")),
            ("四角/中心亮度比(最终)", row.get("corner_ratio_final_mean", "-")),
            ("判定", row.get("reasons", "") or "通过"),
        ]
        for name, value in pairs:
            tree.insert("", tk.END, text=name, values=(str(value),))

    def _populate_regions(self, metrics: Dict[str, Any], row: Dict[str, str]) -> None:
        tree = self.region_tree
        tree.delete(*tree.get_children())
        region_rows = metrics.get("region_rows", [])
        if not region_rows and self.reports_dir.exists():
            csv_path = self.reports_dir / "region_stats.csv"
            fid = row.get("frame_id", "")
            if csv_path.exists():
                with open(csv_path, "r", encoding="utf-8-sig", newline="") as handle:
                    region_rows = [r for r in csv.DictReader(handle) if r["frame_id"] == fid]
        for r in region_rows:
            flags = r.get("flags", "")
            tree.insert("", tk.END, values=(
                r.get("region", ""), r.get("n_particles", ""),
                r.get("res_raw_rms", ""), r.get("res_final_rms", ""),
                r.get("drop_ratio", ""), r.get("ratio_final", ""), flags))
            if flags:
                tree.item(tree.get_children()[-1], tags=("flag",))
        tree.tag_configure("flag", foreground="#c62828")

    def _draw_chart(self, metrics: Dict[str, Any]) -> None:
        canvas = self.chart_canvas
        canvas.delete("all")
        region_rows = metrics.get("region_rows", [])
        names = ["TL", "TR", "BL", "BR", "C"]
        raw_vals, fin_vals = [], []
        by_name = {r.get("region"): r for r in region_rows}
        for name in names:
            r = by_name.get(name, {})
            try:
                raw_vals.append(float(r.get("res_raw_rms", 0) or 0))
            except (TypeError, ValueError):
                raw_vals.append(0.0)
            try:
                fin_vals.append(float(r.get("res_final_rms", 0) or 0))
            except (TypeError, ValueError):
                fin_vals.append(0.0)
        vmax = max([6.0] + raw_vals + fin_vals)
        left, top, right, bottom = 44, 18, 492, 196
        plot_h = bottom - top
        group_w = (right - left) / len(names)
        bar_w = 16
        canvas.create_line(left, bottom, right, bottom, fill="#333")
        for tick in range(0, int(vmax) + 1, max(1, int(vmax / 4))):
            y = bottom - (tick / vmax) * plot_h
            canvas.create_line(left - 4, y, left, y, fill="#333")
            canvas.create_text(left - 8, y, text=f"{tick:g}", anchor="e", font=("Sans", 8))
        for i, name in enumerate(names):
            gx = left + i * group_w + group_w / 2
            for offset, value, color in [(-bar_w / 2 - 1, raw_vals[i], "#9aa0a6"),
                                          (bar_w / 2 + 1, fin_vals[i], "#2e7d32")]:
                h = (value / vmax) * plot_h
                x0 = gx + offset - bar_w / 2
                x1 = gx + offset + bar_w / 2
                y0 = bottom - h
                canvas.create_rectangle(x0, y0, x1, bottom, fill=color, outline="")
                if value > 0.05:
                    canvas.create_text((x0 + x1) / 2, y0 - 7, text=f"{value:.2f}",
                                        font=("Sans", 8), fill="#222")
            flagged = bool(by_name.get(name, {}).get("flags"))
            canvas.create_text(gx, bottom + 12, text=name + (" !" if flagged else ""),
                               font=("Sans", 10, "bold" if flagged else "normal"),
                               fill="#c62828" if flagged else "#222")
        canvas.create_rectangle(right - 150, 2, right - 14, 22, fill="white", outline="")
        canvas.create_rectangle(right - 146, 6, right - 134, 16, fill="#9aa0a6")
        canvas.create_text(right - 128, 11, text="校正前", anchor="w", font=("Sans", 9))
        canvas.create_rectangle(right - 84, 6, right - 72, 16, fill="#2e7d32")
        canvas.create_text(right - 66, 11, text="校正后", anchor="w", font=("Sans", 9))

    def _update_reason(self, row: Dict[str, str]) -> None:
        reasons = row.get("reasons", "")
        if row.get("failed") == "1" or reasons:
            actions = row.get("actions", "")
            rec = row.get("recommendation", "")
            self.reason_var.set(f"⚠ 本帧判定不合格：{reasons}（处置：{actions}）\n{rec}")
            self.reason_label.configure(bg="#ffebee", fg="#b71c1c")
        else:
            self.reason_var.set("✓ 本帧通过平场残余 / 照度拟合 / 暗区边缘残差全部阈值。")
            self.reason_label.configure(bg="#e8f5e9", fg="#1b5e20")

    # ------------------------------------------------------------- navigation
    def prev_frame(self) -> None:
        self.show_frame(self.idx - 1)

    def next_frame(self) -> None:
        self.show_frame(self.idx + 1)

    def _on_combo_select(self, _event: Any) -> None:
        selected = self.frame_combo.current()
        if selected >= 0:
            self.show_frame(selected)

    def jump_to_frame(self, frame_id: str) -> None:
        if frame_id in self.frame_ids:
            self.show_frame(self.frame_ids.index(frame_id))
        else:
            messagebox.showinfo("帧已跳过", f"{frame_id} 因输入校验未进入处理，详见 E_INPUT 清单。")

    # ---------------------------------------------------------------- windows
    def open_failure_list(self) -> None:
        window = tk.Toplevel(self)
        window.title("不合格帧清单 / 处置建议")
        window.geometry("980x520")
        notebook = ttk.Notebook(window)
        notebook.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

        recheck_path = self.reports_dir / "recheck_list.json"
        failed = []
        if recheck_path.exists():
            failed = json.loads(recheck_path.read_text(encoding="utf-8")).get("all_failed_frames", [])
        tab1 = ttk.Frame(notebook)
        notebook.add(tab1, text=f"校正不合格帧 ({len(failed)})")
        cols = ("frame", "no", "camera", "reasons", "actions", "recommendation")
        tree = ttk.Treeview(tab1, columns=cols, show="headings")
        widths = {"frame": 110, "no": 70, "camera": 100, "reasons": 200, "actions": 120,
                  "recommendation": 360}
        for col in cols:
            tree.heading(col, text=col)
            tree.column(col, width=widths[col], anchor="w")
        tree.pack(fill=tk.BOTH, expand=True)
        for item in failed:
            tree.insert("", tk.END, iid=item["frame_id"], values=(
                item["frame_id"], item.get("frame_no", ""), item.get("camera_id", ""),
                item.get("reasons", ""), item.get("actions", ""), item.get("recommendation", "")))
        tree.bind("<Double-1>", lambda _e: (self.jump_to_frame(tree.focus()), window.destroy()))
        ttk.Label(tab1, text="双击行可跳转到对应帧（若该帧已处理）。", foreground="#666").pack(anchor="w")

        err_path = self.reports_dir / "input_errors.json"
        errors = json.loads(err_path.read_text(encoding="utf-8")) if err_path.exists() else []
        tab2 = ttk.Frame(notebook)
        notebook.add(tab2, text=f"E_INPUT 跳过帧/点 ({len(errors)})")
        cols2 = ("code", "kind", "frame", "point", "message")
        tree2 = ttk.Treeview(tab2, columns=cols2, show="headings")
        for col, width in zip(cols2, (90, 170, 120, 110, 560)):
            tree2.heading(col, text=col)
            tree2.column(col, width=width, anchor="w")
        tree2.pack(fill=tk.BOTH, expand=True)
        for err in errors:
            tree2.insert("", tk.END, values=(err.get("code"), err.get("kind"),
                                              err.get("frame_id") or "", err.get("point_id") or "",
                                              err.get("message")))

    def open_acceptance(self) -> None:
        project_acceptance = self.cfg.resolve_path("sample_out") / "reports" / "acceptance_report.json"
        path = project_acceptance if project_acceptance.exists() else (
            self.out_dir / "reports" / "acceptance_report.json")
        window = tk.Toplevel(self)
        window.title("验收核对报告")
        window.geometry("900x600")
        text = tk.Text(window, wrap=tk.WORD, padx=10, pady=10, font=("Sans", 10))
        text.pack(fill=tk.BOTH, expand=True)
        if path.exists():
            report = json.loads(path.read_text(encoding="utf-8"))
            text.insert(tk.END, f"总体结论: {'ACCEPTED' if report.get('acceptance_passed') else 'NOT_ACCEPTED'}\n\n")
            for check in report.get("checks", []):
                text.insert(tk.END, f"[{'PASS' if check['passed'] else 'FAIL'}] {check['name']}\n")
                text.insert(tk.END, json.dumps(check.get("detail", {}), ensure_ascii=False, indent=2) + "\n\n")
        else:
            text.insert(tk.END, "尚未生成验收报告，请运行: python -m orevision.cli verify")
        text.configure(state=tk.DISABLED)

    def open_overlay(self) -> None:
        if not self.frame_ids:
            return
        fid = self.frame_ids[self.idx]
        path = self.out_dir / "overlay" / f"{fid}_overlay.png"
        if not path.exists():
            messagebox.showinfo("叠加图", f"缺少 {path}")
            return
        window = tk.Toplevel(self)
        window.title(f"叠加核对图 {fid}（绿=真值轮廓，黄=检测轮廓，框=分区）")
        img = Image.open(path).convert("RGB")
        img.thumbnail((1100, 800), Image.Resampling.LANCZOS)
        photo = ImageTk.PhotoImage(img)
        label = ttk.Label(window, image=photo)
        label.image = photo  # type: ignore[attr-defined]
        label.pack()

    # --------------------------------------------------------------- batch
    def run_batch_async(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        self.status_var.set("批处理运行中…")

        def work() -> None:
            from .pipeline import run_dataset
            try:
                run_dataset(self.data_dir, self.out_dir, self.cfg)
                self.after(0, self._batch_done)
            except Exception as exc:  # noqa: BLE001
                self.after(0, lambda: messagebox.showerror("批处理失败", str(exc)))
                self.after(0, lambda: self.status_var.set("批处理失败"))

        self._worker = threading.Thread(target=work, daemon=True)
        self._worker.start()

    def _batch_done(self) -> None:
        self._load_frame_index()
        self.show_frame(0)
        self.status_var.set("批处理完成")

    def _smoke_finish(self) -> None:
        print("GUI_SMOKE_OK")
        self.destroy()


def launch_gui(cfg: Config, smoke: bool = False, dataset: str = "sample") -> int:
    app = OreVisionGUI(cfg, dataset=dataset, smoke=smoke)
    if smoke:
        app.mainloop()
        return 0
    app.mainloop()
    return 0
