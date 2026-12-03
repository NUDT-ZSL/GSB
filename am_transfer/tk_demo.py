"""Tkinter 可交互质检员复核台。

读取 artifacts/ 下持久化的权重表、指标、诊断与回看数据包，支持：
- 按批次查看迁移前后漏检/误判与归因（重加权 vs 阈值）；
- 查看偏移排序、工艺因素反查与补采样组合；
- 按批次回看源训练样本权重、裁剪改动与逐维密度比贡献（加高权重原因）；
- 逐件查看当前批次打分与放行/复检处置；
- 查看验收报告与历史运行记录，并可在界面内触发本机重新分析。

无显示环境下使用 ``python -m am_transfer.cli demo --selftest`` 做构建自检。
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import traceback
from pathlib import Path

from . import config as C
from .io_csv import read_csv_dicts, read_json
from .tk_bootstrap import bootstrap_tk

ROLE_CN = {
    "current_single_shift": "单一偏移批次",
    "current_no_shift": "无偏移对照批次",
    "current_main_release": "主炉放行批次",
}

POINT_ORDER = [
    ("base_default_0.5", "旧模型 @0.5 默认阈值"),
    ("before_unweighted_source_threshold", "迁移前·旧阈值(源校准)"),
    ("threshold_only_unweighted_target_cal", "仅阈值调整(目标校准)"),
    ("reweight_only_weighted_source_threshold", "仅重加权(旧阈值)"),
    ("weighted_default_0.5", "加权重模型 @0.5"),
    ("after_transfer_weighted_target_cal", "迁移后·重加权+目标校准"),
]

DRIVER_CN = {
    "reweighting": "主要来自重加权",
    "threshold_adjustment": "主要来自阈值调整",
    "combined_reweight_and_threshold": "重加权与阈值共同作用",
    "no_material_change": "无实质变化（权重退化）",
}

VERDICT_CN = {
    "RELEASE_WITH_SCREENING": ("同意放行（高风险层转人工复检）", "#2e7d32"),
    "CONDITIONAL_RESAMPLE": ("条件放行（按补采样组合复核）", "#ef6c00"),
    "HOLD_FULL_INSPECTION": ("暂缓放行（整炉隔离全检）", "#c62828"),
}


def _num(value, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


class ReviewApp:
    def __init__(self, root):
        self.root = root
        self.review: dict = {}
        self.weight_rows: list[dict] = []
        self.reason_rows: list[dict] = []
        self.acceptance: dict | None = None
        self.history: list[dict] = []
        self.current_batch = C.MAIN_BATCH_ID
        self.weight_sort_col = "weight_used_for_training"
        self.weight_sort_reverse = True
        self.sample_filter = "全部"
        self._worker_running = False

        self.font_family = self._pick_font()
        self.font_normal = (self.font_family, 10)
        self.font_small = (self.font_family, 9)
        self.font_bold = (self.font_family, 11, "bold")
        self.font_title = (self.font_family, 15, "bold")

        root.title("金属增材制造 · 跨批次缺陷迁移复核台")
        root.geometry("1320x860")
        root.minsize(1180, 760)
        self._setup_style()
        self._build_toolbar()
        self._build_summary()
        self._build_notebook()
        self._build_statusbar()
        self.reload_data()

    # ------------------------------------------------------------------ setup
    def _pick_font(self) -> str:
        try:
            import tkinter.font as tkfont

            families = set(tkfont.families())
            for candidate in ("WenQuanYi Micro Hei", "WenQuanYi Zen Hei",
                             "Noto Sans CJK SC", "Microsoft YaHei", "SimHei",
                             "PingFang SC", "DejaVu Sans"):
                if candidate in families:
                    return candidate
        except Exception:
            pass
        return "TkDefaultFont"

    def _setup_style(self) -> None:
        import tkinter.ttk as ttk

        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("Treeview", font=self.font_small, rowheight=24)
        style.configure("Treeview.Heading", font=self.font_bold)
        style.configure("TLabel", font=self.font_normal)
        style.configure("TButton", font=self.font_normal, padding=4)
        style.configure("TNotebook.Tab", font=self.font_bold, padding=(14, 6))

    def _build_toolbar(self) -> None:
        import tkinter as tk
        import tkinter.ttk as ttk

        bar = ttk.Frame(self.root, padding=(12, 8, 12, 4))
        bar.pack(fill="x")
        ttk.Label(bar, text="金属增材制造 · 层间缺陷跨批次迁移复核",
                  font=self.font_title).pack(side="left")
        right = ttk.Frame(bar)
        right.pack(side="right")
        ttk.Button(right, text="刷新数据", command=self.reload_data).pack(side="left", padx=3)
        self.rerun_btn = ttk.Button(right, text="重新运行分析", command=self.run_pipeline_thread)
        self.rerun_btn.pack(side="left", padx=3)
        ttk.Button(right, text="查看验收报告", command=self.show_acceptance).pack(side="left", padx=3)
        ttk.Button(right, text="打开产物目录", command=self.open_artifacts).pack(side="left", padx=3)

        batch_bar = ttk.Frame(self.root, padding=(12, 2, 12, 6))
        batch_bar.pack(fill="x")
        ttk.Label(batch_bar, text="选择当前批次：", font=self.font_bold).pack(side="left")
        self.batch_var = tk.StringVar()
        self.batch_combo = ttk.Combobox(batch_bar, textvariable=self.batch_var,
                                        state="readonly", width=52, font=self.font_normal)
        self.batch_combo.pack(side="left", padx=6)
        self.batch_combo.bind("<<ComboboxSelected>>", lambda _evt: self.on_batch_change())
        self.role_label = ttk.Label(batch_bar, text="", font=self.font_bold,
                                    foreground="#1565c0")
        self.role_label.pack(side="left", padx=10)

    def _build_summary(self) -> None:
        import tkinter as tk
        import tkinter.ttk as ttk

        box = ttk.LabelFrame(self.root, text="批次结论与迁移概览", padding=10)
        box.pack(fill="x", padx=12, pady=(0, 6))
        self.cards: dict[str, tk.Label] = {}
        card_defs = [
            ("branch", "诊断分支"),
            ("shift", "显著偏移特征"),
            ("miss", "漏检率 前→后"),
            ("delta", "漏检变化 Δ"),
            ("driver", "提升归因"),
            ("verdict", "放行结论"),
        ]
        grid = ttk.Frame(box)
        grid.pack(fill="x")
        for i, (key, title) in enumerate(card_defs):
            cell = ttk.Frame(grid, padding=6)
            cell.grid(row=0, column=i, sticky="nsew", padx=4)
            grid.columnconfigure(i, weight=1)
            ttk.Label(cell, text=title, font=self.font_small,
                      foreground="#666").pack(anchor="w")
            value = tk.Label(cell, text="—", font=self.font_bold, fg="#222",
                             wraplength=210, justify="left")
            value.pack(anchor="w", pady=(2, 0))
            self.cards[key] = value

    def _build_notebook(self) -> None:
        import tkinter.ttk as ttk

        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True, padx=12, pady=4)
        self.tab_perf = ttk.Frame(self.notebook)
        self.tab_diag = ttk.Frame(self.notebook)
        self.tab_weight = ttk.Frame(self.notebook)
        self.tab_parts = ttk.Frame(self.notebook)
        self.tab_log = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_perf, text="① 迁移绩效")
        self.notebook.add(self.tab_diag, text="② 偏移诊断与补采样")
        self.notebook.add(self.tab_weight, text="③ 权重回看(加权重原因)")
        self.notebook.add(self.tab_parts, text="④ 逐件放行")
        self.notebook.add(self.tab_log, text="⑤ 验收与运行记录")
        self._build_perf_tab()
        self._build_diag_tab()
        self._build_weight_tab()
        self._build_parts_tab()
        self._build_log_tab()

    def _build_statusbar(self) -> None:
        import tkinter.ttk as ttk

        self.status_var = tk_string_var()
        bar = ttk.Frame(self.root, relief="sunken")
        bar.pack(fill="x", side="bottom")
        ttk.Label(bar, textvariable=self.status_var, font=self.font_small,
                  foreground="#555", padding=(8, 3)).pack(side="left")

    # ------------------------------------------------------------- tab: perf
    def _build_perf_tab(self) -> None:
        import tkinter as tk
        import tkinter.ttk as ttk

        top = ttk.Frame(self.tab_perf)
        top.pack(fill="x", padx=8, pady=6)
        cols = ("stage", "threshold", "accuracy", "recall", "miss", "fpr", "f1")
        self.perf_tree = ttk.Treeview(top, columns=cols, show="headings", height=8)
        headers = {"stage": "判定操作点", "threshold": "阈值", "accuracy": "准确率",
                   "recall": "召回", "miss": "漏检率", "fpr": "误判率", "f1": "F1"}
        widths = {"stage": 300, "threshold": 90, "accuracy": 90, "recall": 80,
                  "miss": 80, "fpr": 80, "f1": 80}
        for col in cols:
            self.perf_tree.heading(col, text=headers[col])
            self.perf_tree.column(col, width=widths[col], anchor="center" if col != "stage" else "w")
        self.perf_tree.tag_configure("before", background="#ffe3e3")
        self.perf_tree.tag_configure("after", background="#dcf5e3")
        self.perf_tree.pack(side="left", fill="x", expand=True)
        scroll = ttk.Scrollbar(top, orient="vertical", command=self.perf_tree.yview)
        scroll.pack(side="right", fill="y")
        self.perf_tree.configure(yscrollcommand=scroll.set)

        self.attribution_label = tk.Label(self.tab_perf, text="", font=self.font_normal,
                                           justify="left", anchor="w", wraplength=1240,
                                           bg="#f5f7fa", padx=10, pady=8)
        self.attribution_label.pack(fill="x", padx=8, pady=4)

        chart_frame = ttk.LabelFrame(self.tab_perf, text="关键操作点漏检率对比（红=迁移前，绿=迁移后）")
        chart_frame.pack(fill="both", expand=True, padx=8, pady=6)
        self.miss_canvas = tk.Canvas(chart_frame, width=1240, height=300, bg="white",
                                    highlightthickness=0)
        self.miss_canvas.pack(fill="both", expand=True)

    # ------------------------------------------------------------- tab: diag
    def _build_diag_tab(self) -> None:
        import tkinter as tk
        import tkinter.ttk as ttk

        ranking_frame = ttk.LabelFrame(self.tab_diag, text="偏移特征排序（密度比 / PSI / 标准化均值差）")
        ranking_frame.pack(fill="x", padx=8, pady=6)
        cols = ("rank", "feature", "cn", "factor", "psi", "tv", "diff", "dir",
                "corr", "imp", "sev", "flag")
        self.diag_tree = ttk.Treeview(ranking_frame, columns=cols, show="headings", height=8)
        headers = {"rank": "#", "feature": "特征列", "cn": "中文名", "factor": "反查工艺因素",
                   "psi": "PSI", "tv": "TV", "diff": "均值差(σ)", "dir": "方向",
                   "corr": "源缺陷相关", "imp": "模型重要性", "sev": "严重度", "flag": "偏移"}
        widths = {"rank": 36, "feature": 210, "cn": 150, "factor": 240, "psi": 70,
                  "tv": 70, "diff": 90, "dir": 60, "corr": 90, "imp": 90, "sev": 80, "flag": 60}
        for col in cols:
            self.diag_tree.heading(col, text=headers[col])
            self.diag_tree.column(col, width=widths[col],
                                  anchor="center" if col not in ("feature", "cn", "factor") else "w")
        self.diag_tree.tag_configure("shifted", background="#fff3cd")
        self.diag_tree.pack(fill="x")

        narrative_frame = ttk.LabelFrame(self.tab_diag, text="偏移诊断结论（数据驱动）")
        narrative_frame.pack(fill="x", padx=8, pady=4)
        self.diag_text = tk.Text(narrative_frame, height=7, wrap="word", font=self.font_normal,
                                 relief="flat", background="#fbfcfe")
        self.diag_text.pack(fill="x", padx=6, pady=4)

        plan_frame = ttk.LabelFrame(self.tab_diag, text="建议补采样的 特征 × 设备状态 组合")
        plan_frame.pack(fill="both", expand=True, padx=8, pady=6)
        cols = ("combo", "equip", "feature", "factor", "direction", "rng", "n", "prio", "action")
        self.plan_tree = ttk.Treeview(plan_frame, columns=cols, show="headings", height=6)
        headers = {"combo": "组合ID", "equip": "设备状态", "feature": "特征", "factor": "工艺因素",
                   "direction": "偏移方向", "rng": "建议覆盖区间", "n": "建议新增标注",
                   "prio": "优先级", "action": "采样动作"}
        widths = {"combo": 200, "equip": 110, "feature": 200, "factor": 220, "direction": 70,
                  "rng": 180, "n": 90, "prio": 80, "action": 320}
        for col in cols:
            self.plan_tree.heading(col, text=headers[col])
            self.plan_tree.column(col, width=widths[col],
                                  anchor="center" if col in ("direction", "n", "prio") else "w")
        self.plan_tree.tag_configure("high", background="#ffe3e3")
        self.plan_tree.tag_configure("monitor", background="#eef3f8")
        self.plan_tree.pack(fill="both", expand=True)

    # ------------------------------------------------------------ tab: weight
    def _build_weight_tab(self) -> None:
        import tkinter as tk
        import tkinter.ttk as ttk

        summary = ttk.Frame(self.tab_weight, padding=4)
        summary.pack(fill="x", padx=8)
        self.weight_summary_var = tk.StringVar(value="")
        ttk.Label(summary, textvariable=self.weight_summary_var, font=self.font_bold,
                  foreground="#333").pack(anchor="w")

        body = ttk.Panedwindow(self.tab_weight, orient="vertical")
        body.pack(fill="both", expand=True, padx=8, pady=4)
        table_frame = ttk.Frame(body)
        cols = ("row", "src_batch", "sample", "raw", "clipped", "weight", "clipped_flag",
                "rule", "top_feature", "top_factor", "contrib")
        self.weight_tree = ttk.Treeview(table_frame, columns=cols, show="headings", height=10)
        headers = {"row": "表行", "src_batch": "源批次", "sample": "源样本ID", "raw": "原始权重",
                   "clipped": "裁剪后", "weight": "训练权重(均值1)", "clipped_flag": "被改动",
                   "rule": "裁剪规则", "top_feature": "加高主因特征", "top_factor": "对应工艺因素",
                   "contrib": "主因对数贡献"}
        widths = {"row": 50, "src_batch": 90, "sample": 170, "raw": 90, "clipped": 90,
                  "weight": 120, "clipped_flag": 70, "rule": 170, "top_feature": 200,
                  "top_factor": 220, "contrib": 110}
        for col in cols:
            self.weight_tree.heading(col, text=headers[col],
                                     command=lambda c=col: self._sort_weight(c))
            self.weight_tree.column(col, width=widths[col],
                                    anchor="center" if col in ("row", "raw", "clipped", "weight",
                                                               "clipped_flag", "contrib") else "w")
        self.weight_tree.tag_configure("clipped", background="#fff3cd")
        self.weight_tree.pack(side="left", fill="both", expand=True)
        wscroll = ttk.Scrollbar(table_frame, orient="vertical", command=self.weight_tree.yview)
        wscroll.pack(side="right", fill="y")
        self.weight_tree.configure(yscrollcommand=wscroll.set)
        self.weight_tree.bind("<<TreeviewSelect>>", lambda _e: self.show_weight_detail())
        body.add(table_frame, weight=3)

        detail_frame = ttk.LabelFrame(body, text="选中样本的权重归因：各维密度比对数贡献（绿=推高权重，红=压低权重）")
        body.add(detail_frame, weight=2)
        self.weight_detail_var = tk.StringVar(value="在上方选择一个源样本查看加高权重的具体原因。")
        ttk.Label(detail_frame, textvariable=self.weight_detail_var, font=self.font_normal,
                  justify="left", wraplength=1200).pack(anchor="w", padx=8, pady=(4, 0))
        self.contrib_canvas = tk.Canvas(detail_frame, width=1240, height=300, bg="white",
                                        highlightthickness=0)
        self.contrib_canvas.pack(fill="both", expand=True, padx=6, pady=4)

    # ------------------------------------------------------------- tab: parts
    def _build_parts_tab(self) -> None:
        import tkinter as tk
        import tkinter.ttk as ttk

        bar = ttk.Frame(self.tab_parts, padding=4)
        bar.pack(fill="x", padx=8)
        ttk.Label(bar, text="筛选：", font=self.font_bold).pack(side="left")
        self.filter_var = tk.StringVar(value=self.sample_filter)
        filter_combo = ttk.Combobox(bar, textvariable=self.filter_var, state="readonly", width=22,
                                    values=["全部", "迁移判定高风险", "迁移判定放行",
                                            "标注缺陷", "迁移漏检(标注1判0)"])
        filter_combo.pack(side="left", padx=6)
        filter_combo.bind("<<ComboboxSelected>>", lambda _e: self.populate_parts())
        self.parts_summary_var = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.parts_summary_var, font=self.font_bold,
                  foreground="#333").pack(side="left", padx=16)

        table_frame = ttk.Frame(self.tab_parts)
        table_frame.pack(fill="both", expand=True, padx=8, pady=4)
        cols = ("sample", "layer", "split", "y", "sbase", "strans", "pbase", "pafter", "dispo")
        self.parts_tree = ttk.Treeview(table_frame, columns=cols, show="headings", height=16)
        headers = {"sample": "当前批次样本", "layer": "层号", "split": "划分", "y": "标注缺陷",
                   "sbase": "旧模型分数", "strans": "迁移分数", "pbase": "旧判定",
                   "pafter": "迁移判定", "dispo": "层处置建议"}
        widths = {"sample": 190, "layer": 80, "split": 110, "y": 80, "sbase": 100,
                  "strans": 100, "pbase": 80, "pafter": 90, "dispo": 220}
        for col in cols:
            self.parts_tree.heading(col, text=headers[col])
            self.parts_tree.column(col, width=widths[col], anchor="center")
        self.parts_tree.tag_configure("missed", background="#ffcdd2")
        self.parts_tree.tag_configure("hold", background="#ffe0b2")
        self.parts_tree.tag_configure("pos_ok", background="#c8e6c9")
        self.parts_tree.tag_configure("neg_ok", background="#e8f5e9")
        self.parts_tree.pack(side="left", fill="both", expand=True)
        pscroll = ttk.Scrollbar(table_frame, orient="vertical", command=self.parts_tree.yview)
        pscroll.pack(side="right", fill="y")
        self.parts_tree.configure(yscrollcommand=pscroll.set)

        verdict_frame = ttk.LabelFrame(self.tab_parts, text="批次放行结论（依据留出评估漏检与诊断分支）")
        verdict_frame.pack(fill="x", padx=8, pady=6)
        self.verdict_text = tk.Text(verdict_frame, height=5, wrap="word", font=self.font_normal,
                                    relief="flat", background="#fbfcfe")
        self.verdict_text.pack(fill="x", padx=6, pady=4)

    # -------------------------------------------------------------- tab: log
    def _build_log_tab(self) -> None:
        import tkinter as tk
        import tkinter.ttk as ttk

        top = ttk.Frame(self.tab_log, padding=4)
        top.pack(fill="x", padx=8)
        ttk.Button(top, text="刷新记录", command=self.load_logs).pack(side="left")
        ttk.Button(top, text="打开 artifacts 目录", command=self.open_artifacts).pack(side="left", padx=6)
        self.acceptance_var = tk.StringVar(value="验收报告尚未加载。")
        ttk.Label(top, textvariable=self.acceptance_var, font=self.font_bold,
                  foreground="#2e7d32").pack(side="left", padx=12)
        self.log_text = tk.Text(self.tab_log, wrap="word", font=("DejaVu Sans Mono", 10),
                                background="#1e1e1e", foreground="#e6e6e6", relief="flat")
        self.log_text.pack(fill="both", expand=True, padx=8, pady=6)

    # ------------------------------------------------------------------ data
    def reload_data(self) -> None:
        try:
            self.review = read_json(C.REVIEW_DIR / "batch_review.json")
            self.weight_rows = read_csv_dicts(C.TABLES_DIR / "weight_table.csv")
            self.reason_rows = read_csv_dicts(C.TABLES_DIR / "weight_reasons.csv")
            if (C.ARTIFACT_DIR / "acceptance_report.json").exists():
                self.acceptance = read_json(C.ARTIFACT_DIR / "acceptance_report.json")
            self.load_logs()
            batches = self.review.get("batches", {})
            labels = [f"{bid} · {ROLE_CN.get(info['meta']['role'], info['meta']['role'])}"
                      for bid, info in batches.items()]
            self._batch_labels = labels
            self._label_to_bid = {label: bid for label, bid in zip(labels, batches.keys())}
            self.batch_combo["values"] = labels
            if self.current_batch not in batches:
                self.current_batch = C.MAIN_BATCH_ID if C.MAIN_BATCH_ID in batches else next(iter(batches))
            current_label = next((lab for lab, bid in self._label_to_bid.items()
                                  if bid == self.current_batch), labels[0] if labels else "")
            self.batch_var.set(current_label)
            self.on_batch_change()
            self.set_status(f"数据已加载：{C.ARTIFACT_DIR}")
        except Exception as exc:  # noqa: BLE001
            self.set_status(f"数据加载失败：{exc}")
            traceback.print_exc()

    def load_logs(self) -> None:
        self.history = []
        history_path = C.ARTIFACT_DIR / "run_history.jsonl"
        if history_path.exists():
            for line in history_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line:
                    try:
                        self.history.append(json.loads(line))
                    except json.JSONDecodeError:
                        pass
        if self.acceptance is not None:
            self.acceptance_var.set(
                f"验收：{'通过' if self.acceptance.get('accepted') else '未通过'} "
                f"{self.acceptance.get('n_passed')}/{self.acceptance.get('n_checks')}")
        if hasattr(self, "log_text"):
            self.log_text.configure(state="normal")
            self.log_text.delete("1.0", "end")
            self.log_text.insert("end", "===== 历史运行记录（最近在前）=====\n")
            for entry in reversed(self.history[-12:]):
                self.log_text.insert("end", f"\n[{entry.get('run_at_utc', '')}] seed={entry.get('seed')} "
                                            f"独立对照稳健={entry.get('independent_all_robust')}\n")
                for bid, info in entry.get("batches", {}).items():
                    self.log_text.insert(
                        "end",
                        f"  - {bid:8s} {info.get('branch'):14s} 漏检 "
                        f"{info.get('before_miss')}→{info.get('after_miss')} "
                        f"(Δ={info.get('delta_miss'):+.3f}) 归因={info.get('driver')} "
                        f"结论={info.get('release_verdict')}\n")
            report_md = C.ARTIFACT_DIR / "acceptance_report.md"
            if report_md.exists():
                self.log_text.insert("end", f"\n===== 验收报告原文：{report_md} =====\n")
                self.log_text.insert("end", report_md.read_text(encoding="utf-8")[:6000])
            self.log_text.configure(state="disabled")

    def on_batch_change(self) -> None:
        label = self.batch_var.get()
        bid = self._label_to_bid.get(label)
        if bid is None:
            return
        self.current_batch = bid
        info = self.review["batches"][bid]
        self.role_label.config(text=f"设备 {info['meta']['equipment_state']} / 粉末 {info['meta']['powder_lot']}")
        self._populate_summary(info)
        self._populate_perf(info)
        self._populate_diag(info)
        self._populate_weight()
        self._populate_parts()

    # ------------------------------------------------------------- populate
    def _populate_summary(self, info: dict) -> None:
        diag = info["diagnosis"]
        attr = info["attribution"]
        release = info["release"]
        dist = info["weight_distribution"]
        self.cards["branch"].config(text=f"{diag['branch_cn']}\n({diag['n_shifted']} 个显著偏移)")
        shifted = [f["feature"] for f in diag["findings"] if f["shifted"]]
        self.cards["shift"].config(text="\n".join(f"· {f}" for f in shifted) or "无达标偏移特征")
        self.cards["miss"].config(
            text=f"{attr['before_miss_rate']:.3f} → {attr['after_miss_rate']:.3f}",
            fg="#c62828" if attr["miss_delta_after_minus_before"] >= 0 else "#2e7d32")
        delta = attr["miss_delta_after_minus_before"]
        self.cards["delta"].config(text=f"{delta:+.3f}（漏检率绝对变化）")
        self.cards["driver"].config(text=DRIVER_CN.get(attr["improvement_driver"],
                                                       attr["improvement_driver"]))
        verdict_text, color = VERDICT_CN.get(release["verdict"], (release["verdict_label"], "#333"))
        self.cards["verdict"].config(text=verdict_text, fg=color)
        self.cards["branch"].config(fg="#1565c0")
        self._weight_dist = dist

    def _populate_perf(self, info: dict) -> None:
        for item in self.perf_tree.get_children():
            self.perf_tree.delete(item)
        metrics = info["metrics_by_point"]
        chart_items = []
        for stage, cn in POINT_ORDER:
            m = metrics.get(stage)
            if m is None:
                continue
            tag = "before" if stage.startswith("before_") else "after" if stage.startswith("after_") else ""
            self.perf_tree.insert(
                "", "end", tags=(tag,) if tag else (),
                values=(cn, f"{m['threshold']:.3f}", f"{m['accuracy']:.3f}", f"{m['recall']:.3f}",
                        f"{m['miss_rate']:.3f}", f"{m['false_alarm_rate']:.3f}", f"{m['f1']:.3f}"))
            color = "#c62828" if stage.startswith("before_") else "#2e7d32" if stage.startswith("after_") else "#90a4ae"
            short = {"base_default_0.5": "旧@0.5",
                     "before_unweighted_source_threshold": "迁移前",
                     "threshold_only_unweighted_target_cal": "仅阈值",
                     "reweight_only_weighted_source_threshold": "仅重加权",
                     "weighted_default_0.5": "加权@0.5",
                     "after_transfer_weighted_target_cal": "迁移后"}[stage]
            chart_items.append((short, m["miss_rate"], color))
        attr = info["attribution"]
        self.attribution_label.config(
            text=(f"2×2 归因（留出评估集，漏检率口径）：迁移前 {attr['before_miss_rate']:.3f} → "
                  f"迁移后 {attr['after_miss_rate']:.3f}（Δ={attr['miss_delta_after_minus_before']:+.3f}）。"
                  f"重加权主效应 {attr['reweight_main_effect_on_miss']:+.3f}，"
                  f"阈值调整主效应 {attr['threshold_main_effect_on_miss']:+.3f}；"
                  f"结论：{DRIVER_CN.get(attr['improvement_driver'], attr['improvement_driver'])}。"
                  f"召回 {attr['before_recall']:.3f}→{attr['after_recall']:.3f}，"
                  f"误判率 {attr['before_false_alarm_rate']:.3f}→{attr['after_false_alarm_rate']:.3f}。"))
        self._draw_miss_chart(chart_items)

    def _draw_miss_chart(self, items: list[tuple[str, float, str]]) -> None:
        canvas = self.miss_canvas
        canvas.delete("all")
        width = int(canvas["width"])
        height = int(canvas["height"])
        left, right, top, bottom = 64, 24, 28, 58
        plot_w = width - left - right
        plot_h = height - top - bottom
        ymax = max(0.2, max((v for _, v, _ in items), default=0.1) * 1.15)
        for i in range(5):
            val = ymax * i / 4
            y = top + plot_h * (1 - val / ymax)
            canvas.create_line(left, y, width - right, y, fill="#e3e7ee")
            canvas.create_text(left - 8, y, text=f"{val:.2f}", anchor="e",
                               font=self.font_small, fill="#666")
        canvas.create_line(left, top, left, top + plot_h, fill="#999")
        canvas.create_line(left, top + plot_h, width - right, top + plot_h, fill="#999")
        slot = plot_w / max(len(items), 1)
        bar_w = min(58, slot * 0.58)
        for i, (label, value, color) in enumerate(items):
            x0 = left + slot * i + (slot - bar_w) / 2
            x1 = x0 + bar_w
            bh = plot_h * min(value / ymax, 1.0)
            y0 = top + plot_h - bh
            canvas.create_rectangle(x0, y0, x1, top + plot_h, fill=color, outline="")
            canvas.create_text((x0 + x1) / 2, y0 - 9, text=f"{value:.3f}",
                               font=self.font_small, fill="#222")
            canvas.create_text((x0 + x1) / 2, top + plot_h + 18, text=label,
                               font=self.font_small, fill="#333", width=slot - 6)

    def _populate_diag(self, info: dict) -> None:
        for tree in (self.diag_tree, self.plan_tree):
            for item in tree.get_children():
                tree.delete(item)
        diag = info["diagnosis"]
        direction_cn = {1: "升高↑", -1: "降低↓", 0: "持平"}
        for f in diag["findings"]:
            self.diag_tree.insert(
                "", "end", tags=("shifted",) if f["shifted"] else (),
                values=(f["rank"], f["feature"], f["feature_cn"], f["process_factor"],
                        f"{f['psi']:.4f}", f"{f['tv_distance']:.4f}", f"{f['mean_diff_std']:+.2f}",
                        direction_cn.get(f["inferred_direction"], "—"),
                        f"{f['source_defect_corr']:+.3f}", f"{f['model_importance']:.4f}",
                        f["severity"], "是" if f["shifted"] else ""))
        lines = [f"分支判定：{diag['branch_cn']}；MMD(RBF)={diag['mmd_rbf']}，"
                 f"平均 PSI={diag['mean_psi']}，最大 PSI={diag['max_psi']}。"]
        if diag["n_shifted"] == 0:
            top = diag["findings"][0]
            lines.append(f"未发现达标偏移维度；最接近的 {top['feature']}（{top['process_factor']}）"
                         f"PSI={top['psi']:.4f}、均值差 {top['mean_diff_std']:+.2f}σ 属抽样波动。"
                         "密度比权重退化为近似均匀，迁移收益应主要来自阈值校准而非重加权。")
        else:
            for f in diag["findings"]:
                if not f["shifted"]:
                    continue
                lines.append(
                    f"· {f['feature']}（{f['process_factor']}）{direction_cn.get(f['inferred_direction'])} "
                    f"{abs(f['mean_diff_std']):.2f}σ，PSI={f['psi']:.3f}；"
                    f"源批次该特征与缺陷标注相关 {f['source_defect_corr']:+.3f}，"
                    f"模型重要性 {f['model_importance']:.3f}。")
        self.diag_text.configure(state="normal")
        self.diag_text.delete("1.0", "end")
        self.diag_text.insert("1.0", "\n".join(lines))
        self.diag_text.configure(state="disabled")
        for row in diag["resampling_plan"]:
            tag = "high" if row["priority"] == "high" else "monitor"
            self.plan_tree.insert(
                "", "end", tags=(tag,),
                values=(row["combo_id"], row["equipment_state"], row["feature"],
                        row["process_factor"], direction_cn.get(row["shift_direction"], "—"),
                        row["recommended_range"], row["suggested_new_labels"], row["priority"],
                        row["sampling_action"]))

    # -------------------------------------------------------------- weight tab
    def _populate_weight(self) -> None:
        dist = getattr(self, "_weight_dist", None) or self.review["batches"][self.current_batch]["weight_distribution"]
        self.weight_summary_var.set(
            f"批次 {self.current_batch}（设备 {self.review['batches'][self.current_batch]['meta']['equipment_state']}）"
            f"：源训练样本 {dist['n_source_samples']}；裁剪改动 {dist['clip_changed_count']} "
            f"({dist['clip_changed_fraction'] * 100:.1f}%，要求≥15%)；上界命中 {dist['cap_hit_count']}；"
            f"ESS/N={dist['ess_ratio_clipped']:.3f}；原始权重 max={dist['raw_max']:.2f}；"
            f"训练权重 std={dist['final_weight_std']:.3f}。点击列头可排序，选中行查看逐维原因。")
        self._weight_filtered = [r for r in self.weight_rows if r["target_batch"] == self.current_batch]
        self._render_weight_tree()
        for item in self.contrib_canvas.find_all():
            self.contrib_canvas.delete(item)
        self.weight_detail_var.set("在上方选择一个源样本查看加高权重的具体原因。")

    def _sort_weight(self, col: str) -> None:
        if self.weight_sort_col == col:
            self.weight_sort_reverse = not self.weight_sort_reverse
        else:
            self.weight_sort_col = col
            self.weight_sort_reverse = col not in ("sample_id", "source_batch", "clip_rule",
                                                   "top_reason_feature", "top_reason_factor")
        self._render_weight_tree()

    def _render_weight_tree(self) -> None:
        for item in self.weight_tree.get_children():
            self.weight_tree.delete(item)
        col_map = {"row": "table_row", "src_batch": "source_batch", "sample": "sample_id",
                   "raw": "raw_weight", "clipped": "clipped_weight",
                   "weight": "weight_used_for_training", "clipped_flag": "was_clipped",
                   "rule": "clip_rule", "top_feature": "top_reason_feature",
                   "top_factor": "top_reason_factor", "contrib": "top_log_ratio_contrib"}
        key = col_map.get(self.weight_sort_col, "weight_used_for_training")
        rows = list(self._weight_filtered)
        if key in ("table_row",):
            rows.sort(key=lambda r: int(r[key]), reverse=self.weight_sort_reverse)
        elif key in ("raw_weight", "clipped_weight", "weight_used_for_training",
                     "top_log_ratio_contrib", "was_clipped"):
            rows.sort(key=lambda r: _num(r[key]), reverse=self.weight_sort_reverse)
        else:
            rows.sort(key=lambda r: r.get(key, ""), reverse=self.weight_sort_reverse)
        for r in rows:
            self.weight_tree.insert(
                "", "end",
                tags=("clipped",) if r["was_clipped"] == "1" else (),
                values=(r["table_row"], r["source_batch"], r["sample_id"],
                        f"{_num(r['raw_weight']):.4f}", f"{_num(r['clipped_weight']):.4f}",
                        f"{_num(r['weight_used_for_training']):.4f}",
                        "是" if r["was_clipped"] == "1" else "否", r["clip_rule"],
                        r["top_reason_feature"], r["top_reason_factor"],
                        f"{_num(r['top_log_ratio_contrib']):+.3f}"))

    def show_weight_detail(self) -> None:
        selected = self.weight_tree.selection()
        if not selected:
            return
        values = self.weight_tree.item(selected[0], "values")
        sample_id = values[2]
        rows = [r for r in self.reason_rows
                if r["target_batch"] == self.current_batch and r["sample_id"] == sample_id]
        rows.sort(key=lambda r: _num(r["log_ratio_contribution"]))
        rule = values[7]
        self.weight_detail_var.set(
            f"样本 {sample_id}（来自 {values[1]}）：原始权重 {values[3]} → 裁剪后 {values[4]} "
            f"→ 训练权重 {values[5]}；裁剪状态：{values[6]}（{rule}）。"
            f"最大正向贡献特征：{values[8]}（{values[9]}），对数密度比贡献 {values[10]}。"
            "下图为 13 个规范特征各自的对数密度比贡献，正值表示该维取值更贴近当前批次分布、推高权重。")
        items = [(f"{r['feature_cn']} [{r['feature']}]", _num(r["log_ratio_contribution"]))
                 for r in rows]
        self._draw_contrib_chart(items)

    def _draw_contrib_chart(self, items: list[tuple[str, float]]) -> None:
        canvas = self.contrib_canvas
        canvas.delete("all")
        width = int(canvas["width"])
        height = int(canvas["height"])
        label_w = 330
        mid_x = label_w + 260
        row_h = height / max(len(items), 1)
        max_abs = max((abs(v) for _, v in items), default=1.0) or 1.0
        scale = 250 / max_abs
        canvas.create_line(mid_x, 4, mid_x, height - 4, fill="#999")
        for i, (label, value) in enumerate(items):
            y = i * row_h + row_h / 2
            x = mid_x + value * scale
            color = "#2e7d32" if value >= 0 else "#c62828"
            if value >= 0:
                canvas.create_rectangle(mid_x, y - 7, x, y + 7, fill=color, outline="")
                txt_x = x + 6
                anchor = "w"
            else:
                canvas.create_rectangle(x, y - 7, mid_x, y + 7, fill=color, outline="")
                txt_x = x - 6
                anchor = "e"
            canvas.create_text(8, y, text=label[:42], anchor="w", font=self.font_small, fill="#222")
            canvas.create_text(txt_x, y, text=f"{value:+.2f}", anchor=anchor,
                               font=self.font_small, fill=color)

    # -------------------------------------------------------------- parts tab
    def _populate_parts(self) -> None:
        self.filter_var.set(self.sample_filter)
        self.populate_parts()
        info = self.review["batches"][self.current_batch]
        release = info["release"]
        self.verdict_text.configure(state="normal")
        self.verdict_text.delete("1.0", "end")
        self.verdict_text.insert("1.0", release["verdict_label"] + "\n")
        for reason in release["reasons"]:
            self.verdict_text.insert("end", "· " + reason + "\n")
        plan = info["diagnosis"]["resampling_plan"]
        if info["diagnosis"]["branch"] != "no_shift":
            self.verdict_text.insert(
                "end", "· 建议补采样组合：" + "；".join(
                    f"{r['equipment_state']}/{r['process_factor']}({r['priority']})" for r in plan
                    if r["feature"] != "(none)") + "\n")
        self.verdict_text.configure(state="disabled")

    def populate_parts(self) -> None:
        self.sample_filter = self.filter_var.get() if hasattr(self, "filter_var") else "全部"
        for item in self.parts_tree.get_children():
            self.parts_tree.delete(item)
        info = self.review["batches"][self.current_batch]
        reviews = info["sample_reviews"]
        counts = {"total": len(reviews), "y1": 0, "pafter1": 0, "missed_eval": 0,
                  "pos_eval": 0, "hold": 0}
        for r in reviews:
            if r["y_true"] == 1:
                counts["y1"] += 1
            if r["pred_after"] == 1:
                counts["pafter1"] += 1
                counts["hold"] += 1
            if r["split"] == "eval":
                if r["y_true"] == 1:
                    counts["pos_eval"] += 1
                    if r["pred_after"] == 0:
                        counts["missed_eval"] += 1
            show = True
            if self.sample_filter == "迁移判定高风险":
                show = r["pred_after"] == 1
            elif self.sample_filter == "迁移判定放行":
                show = r["pred_after"] == 0
            elif self.sample_filter == "标注缺陷":
                show = r["y_true"] == 1
            elif self.sample_filter == "迁移漏检(标注1判0)":
                show = r["y_true"] == 1 and r["pred_after"] == 0
            if not show:
                continue
            if r["y_true"] == 1 and r["pred_after"] == 0:
                tag = "missed"
                dispo = "漏检！需人工复核"
            elif r["y_true"] == 1 and r["pred_after"] == 1:
                tag = "pos_ok"
                dispo = "预警·转人工复检"
            elif r["y_true"] == 0 and r["pred_after"] == 1:
                tag = "hold"
                dispo = "误报预警·复核"
            else:
                tag = "neg_ok"
                dispo = "放行该层"
            self.parts_tree.insert(
                "", "end", tags=(tag,),
                values=(r["sample_id"], r["layer_id"], r["split"], r["y_true"],
                        f"{r['score_baseline']:.3f}", f"{r['score_transfer']:.3f}",
                        r["pred_before"], r["pred_after"], dispo))
        self.parts_summary_var.set(
            f"整批 {counts['total']} 层；标注缺陷 {counts['y1']}；迁移预警 {counts['pafter1']}；"
            f"留出评估集缺陷 {counts['pos_eval']}，迁移漏检 {counts['missed_eval']}")

    # ---------------------------------------------------------------- actions
    def run_pipeline_thread(self) -> None:
        if self._worker_running:
            return
        self._worker_running = True
        self.rerun_btn.config(state="disabled", text="正在运行…")
        self.set_status("后台重新运行分析管线（确定性，约数秒）…")

        def worker() -> None:
            try:
                from .acceptance import run_acceptance
                from .pipeline import run_pipeline

                run_pipeline(regenerate_data=False, run_independent_compare=True)
                ok, _checks = run_acceptance()
                self.root.after(0, lambda: self._on_worker_done(ok, None))
            except Exception as exc:  # noqa: BLE001
                err = traceback.format_exc()
                self.root.after(0, lambda: self._on_worker_done(False, f"{exc}\n{err}"))

        threading.Thread(target=worker, daemon=True).start()

    def _on_worker_done(self, ok: bool, error: str | None) -> None:
        self._worker_running = False
        self.rerun_btn.config(state="normal", text="重新运行分析")
        if error:
            self.set_status(f"运行失败：{error.splitlines()[-1]}")
            print(error, file=sys.stderr)
        else:
            self.set_status("重新分析完成，验收 " + ("全部通过" if ok else "存在失败项") + "，正在刷新…")
            self.reload_data()

    def show_acceptance(self) -> None:
        path = C.ARTIFACT_DIR / "acceptance_report.md"
        if path.exists():
            self.notebook.select(self.tab_log)
            self.load_logs()
        else:
            self.set_status("尚未找到 acceptance_report.md，请先运行 python -m am_transfer.cli all")

    def open_artifacts(self) -> None:
        try:
            subprocess.Popen(["xdg-open", str(C.ARTIFACT_DIR)],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.set_status(f"已请求打开 {C.ARTIFACT_DIR}")
        except Exception as exc:  # noqa: BLE001
            self.set_status(f"无法自动打开目录：{exc}；路径：{C.ARTIFACT_DIR}")

    def set_status(self, text: str) -> None:
        self.status_var.set(text)

    def selftest_interact(self) -> None:
        """构建后切换批次/页签并触发关键渲染，供无交互自检。"""
        for bid in C.CURRENT_BATCH_IDS:
            label = next(lab for lab, target in self._label_to_bid.items() if target == bid)
            self.batch_var.set(label)
            self.on_batch_change()
            self.root.update_idletasks()
        for tab in (self.tab_perf, self.tab_diag, self.tab_weight, self.tab_parts, self.tab_log):
            self.notebook.select(tab)
            self.root.update_idletasks()
        self.notebook.select(self.tab_weight)
        if self.weight_tree.get_children():
            first = self.weight_tree.get_children()[0]
            self.weight_tree.selection_set(first)
            self.weight_tree.focus(first)
            self.show_weight_detail()
        self.notebook.select(self.tab_parts)
        self.filter_var.set("迁移漏检(标注1判0)")
        self.populate_parts()
        self.root.update_idletasks()
        self.root.update()


def tk_string_var():
    import tkinter as tk

    return tk.StringVar(value="就绪。")


def launch() -> int:
    if not bootstrap_tk():
        print("Tkinter 不可用，请先运行 bash scripts/setup_env.sh")
        return 2
    import tkinter as tk

    root = tk.Tk()
    app = ReviewApp(root)  # noqa: F841
    root.mainloop()
    return 0


def run_selftest() -> int:
    if not bootstrap_tk():
        print("TK_BOOTSTRAP_FAILED")
        return 2
    try:
        import tkinter as tk

        root = tk.Tk()
        root.withdraw()
        app = ReviewApp(root)
        app.selftest_interact()
        root.destroy()
        print("TK_DEMO_SELFTEST_OK")
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"TK_DEMO_SELFTEST_FAIL: {type(exc).__name__}: {exc}")
        traceback.print_exc()
        return 1
