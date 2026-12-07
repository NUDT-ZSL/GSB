from __future__ import annotations

import json
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any

from .config import load_config
from .jsonutils import read_json
from .persistence import list_runs, load_latest_run, save_diagnosis, verify_relational_roundtrip
from .reporting import render_console_summary


class DiagnosisApp:
    def __init__(
        self,
        root: tk.Tk,
        result: dict[str, Any],
        db_path: str,
        stream_path: str,
        config_path: str,
        roundtrip: dict[str, Any] | None = None,
    ) -> None:
        self.root = root
        self.result = result
        self.db_path = db_path
        self.stream_path = stream_path
        self.config_path = config_path
        self.roundtrip = roundtrip
        self.read_ids: list[str] = []

        root.title("样本交接高峰诊断内核")
        root.geometry("1480x940")
        root.minsize(1180, 760)
        self.font_family = self._choose_font_family(root)
        try:
            style = ttk.Style(root)
            style.theme_use("clam")
            style.configure("Treeview", rowheight=26, font=(self.font_family, 10))
            style.configure("Treeview.Heading", font=(self.font_family, 10, "bold"))
            style.configure("TLabel", font=(self.font_family, 10))
            style.configure("TButton", font=(self.font_family, 10))
        except tk.TclError:
            pass

        self._build_toolbar()
        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill="both", expand=True, padx=8, pady=(4, 4))
        self._build_overview_tab()
        self._build_timeline_tab()
        self._build_reads_tab()
        self._build_locks_tab()
        self._build_persistence_tab()

        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(root, textvariable=self.status_var, relief="sunken", anchor="w").pack(
            fill="x", side="bottom"
        )
        self.populate(result)

    @staticmethod
    def _choose_font_family(root: tk.Tk) -> str:
        try:
            families = set(root.tk.call("font", "families"))
        except tk.TclError:
            return "TkDefaultFont"
        candidates = [
            "Noto Sans CJK SC",
            "WenQuanYi Micro Hei",
            "WenQuanYi Zen Hei",
            "Microsoft YaHei",
            "PingFang SC",
            "SimHei",
            "Ubuntu Sans",
            "DejaVu Sans",
        ]
        return next((family for family in candidates if family in families), "TkDefaultFont")

    def font(self, size: int = 10, bold: bool = False) -> tuple[str, int, str]:
        return (self.font_family, size, "bold" if bold else "normal")

    def _build_toolbar(self) -> None:
        toolbar = ttk.Frame(self.root, padding=(8, 6))
        toolbar.pack(fill="x", side="top")
        ttk.Button(toolbar, text="重新分析并写入 SQLite", command=self.reanalyze).pack(side="left", padx=3)
        ttk.Button(toolbar, text="从 SQLite 回读最新运行", command=self.reload_from_db).pack(side="left", padx=3)
        ttk.Button(toolbar, text="刷新回读校验", command=self.refresh_persistence).pack(side="left", padx=3)
        ttk.Button(toolbar, text="退出", command=self.root.destroy).pack(side="right", padx=3)
        ttk.Label(
            toolbar,
            text="逻辑时刻为事件序号，不使用挂钟时间；颜色区分不可见原因与锁裁决",
        ).pack(side="right", padx=12)

    def _make_tree(
        self, parent: tk.Misc, columns: list[str], widths: list[int], height: int = 12
    ) -> tuple[ttk.Frame, ttk.Treeview]:
        frame = ttk.Frame(parent)
        tree = ttk.Treeview(frame, columns=columns, show="headings", height=height)
        scroll_y = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        scroll_x = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=scroll_y.set, xscrollcommand=scroll_x.set)
        tree.grid(row=0, column=0, sticky="nsew")
        scroll_y.grid(row=0, column=1, sticky="ns")
        scroll_x.grid(row=1, column=0, sticky="ew")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        for column, width in zip(columns, widths):
            tree.heading(column, text=column)
            tree.column(column, width=width, anchor="w", stretch=False)
        return frame, tree

    def _build_overview_tab(self) -> None:
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="总览")
        self.overview_text = tk.Text(tab, wrap="word", height=18, font=self.font(11))
        overview_scroll = ttk.Scrollbar(tab, orient="vertical", command=self.overview_text.yview)
        self.overview_text.configure(yscrollcommand=overview_scroll.set)
        overview_scroll.pack(side="right", fill="y")
        self.overview_text.pack(side="top", fill="x", padx=6, pady=6)

        ttk.Label(tab, text="内置验收检查").pack(anchor="w", padx=8)
        acceptance_frame, self.acceptance_tree = self._make_tree(
            tab, ["check_id", "name", "passed", "detail"], [190, 360, 80, 760], height=10
        )
        acceptance_frame.pack(fill="both", expand=True, padx=6, pady=6)
        self.acceptance_tree.tag_configure("pass", background="#e8f5e9")
        self.acceptance_tree.tag_configure("fail", background="#ffcdd2")

    def _build_timeline_tab(self) -> None:
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="事务时间线")
        paned = ttk.Panedwindow(tab, orient="vertical")
        paned.pack(fill="both", expand=True, padx=6, pady=6)

        txn_frame = ttk.Frame(paned)
        ttk.Label(txn_frame, text="事务开始序 / 提交序 / 快照版本对照").pack(anchor="w")
        txn_tree_frame, self.txn_tree = self._make_tree(
            txn_frame,
            ["txn_id", "begin_rank", "begin_seq", "begin_snapshot", "isolation", "priority",
             "outcome", "commit_order", "commit_seq", "commit_snapshot", "rollback_seq"],
            [150, 70, 70, 90, 110, 70, 90, 80, 80, 90, 80],
            height=12,
        )
        txn_tree_frame.pack(fill="both", expand=True)
        paned.add(txn_frame, weight=1)

        event_frame = ttk.Frame(paned)
        ttk.Label(event_frame, text="按逻辑时刻排列的完整事件流").pack(anchor="w")
        event_tree_frame, self.event_tree = self._make_tree(
            event_frame,
            ["logical_seq", "event_label", "actor", "barcode", "snapshot", "detail"],
            [80, 120, 260, 150, 90, 220],
            height=18,
        )
        event_tree_frame.pack(fill="both", expand=True)
        paned.add(event_frame, weight=2)

    def _build_reads_tab(self) -> None:
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="读请求可见性")
        paned = ttk.Panedwindow(tab, orient="horizontal")
        paned.pack(fill="both", expand=True, padx=6, pady=6)

        left = ttk.Frame(paned)
        ttk.Label(left, text="读请求（点击切换）").pack(anchor="w")
        list_frame = ttk.Frame(left)
        self.read_listbox = tk.Listbox(list_frame, font=self.font(10), width=34, height=24)
        read_scroll = ttk.Scrollbar(list_frame, orient="vertical", command=self.read_listbox.yview)
        self.read_listbox.configure(yscrollcommand=read_scroll.set)
        self.read_listbox.pack(side="left", fill="both", expand=True)
        read_scroll.pack(side="right", fill="y")
        list_frame.pack(fill="both", expand=True)
        self.read_listbox.bind("<<ListboxSelect>>", self.show_selected_read)
        paned.add(left, weight=1)

        right = ttk.Frame(paned)
        self.read_summary_var = tk.StringVar()
        ttk.Label(right, textvariable=self.read_summary_var, justify="left", wraplength=1050).pack(
            anchor="w", pady=(0, 6)
        )
        read_notebook = ttk.Notebook(right)
        read_notebook.pack(fill="both", expand=True)

        check_tab = ttk.Frame(read_notebook)
        read_notebook.add(check_tab, text="逐行判定与不可见原因")
        check_frame, self.check_tree = self._make_tree(
            check_tab,
            ["barcode", "candidate", "candidate_status", "reason", "explanation"],
            [130, 250, 130, 120, 760],
            height=18,
        )
        check_frame.pack(fill="both", expand=True)
        self.check_tree.tag_configure("uncommitted_write", background="#ffe0e0")
        self.check_tree.tag_configure("rolled_back_write", background="#fff0d6")
        self.check_tree.tag_configure("snapshot_too_old", background="#e6f0ff")
        self.check_tree.tag_configure("visible", background="#e8f5e9")

        visible_tab = ttk.Frame(read_notebook)
        read_notebook.add(visible_tab, text="快照可见行集合")
        visible_frame, self.visible_tree = self._make_tree(
            visible_tab,
            ["barcode", "sample_name", "handover_status", "qc_result", "receiver", "batch_slot", "qc_reviewer", "review_note"],
            [140, 170, 150, 90, 120, 110, 120, 180],
            height=18,
        )
        visible_frame.pack(fill="both", expand=True)
        paned.add(right, weight=4)

    def _build_locks_tab(self) -> None:
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="锁等待图与裁决")
        self.lock_canvas = tk.Canvas(tab, bg="#fafafa", height=390, highlightthickness=1, highlightbackground="#cccccc")
        self.lock_canvas.pack(fill="x", padx=6, pady=6)

        lock_notebook = ttk.Notebook(tab)
        lock_notebook.pack(fill="both", expand=True, padx=6, pady=(0, 6))

        cycle_tab = ttk.Frame(lock_notebook)
        lock_notebook.add(cycle_tab, text="等待环")
        cycle_frame, self.cycle_tree = self._make_tree(
            cycle_tab, ["cycle_id", "path", "barcodes", "victim", "score"],
            [110, 520, 300, 150, 100], height=6,
        )
        cycle_frame.pack(fill="both", expand=True)

        chain_tab = ttk.Frame(lock_notebook)
        lock_notebook.add(chain_tab, text="等待链")
        chain_frame, self.chain_tree = self._make_tree(
            chain_tab,
            ["chain_id", "blocked", "path", "first_holder", "root_holder", "cycle", "wait", "chain_text"],
            [190, 150, 300, 150, 150, 100, 70, 620],
            height=8,
        )
        chain_frame.pack(fill="both", expand=True)

        decision_tab = ttk.Frame(lock_notebook)
        lock_notebook.add(decision_tab, text="裁决依据")
        decision_frame, self.decision_tree = self._make_tree(
            decision_tab,
            ["txn_id", "action", "max_wait", "timeout", "priority", "affected", "reason"],
            [150, 170, 80, 80, 90, 260, 760],
            height=7,
        )
        decision_frame.pack(fill="both", expand=True)
        self.decision_tree.bind("<<TreeviewSelect>>", self.show_decision_detail)
        self.decision_text = tk.Text(decision_tab, height=7, wrap="word", font=self.font(10))
        self.decision_text.pack(fill="x", pady=(4, 0))
        self.decision_tree.tag_configure("rollback_transaction", background="#ffcdd2")
        self.decision_tree.tag_configure("abort_statement", background="#fff59d")
        self.decision_tree.tag_configure("continue_wait", background="#e8f5e9")

    def _build_persistence_tab(self) -> None:
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="SQLite 回读")
        top = ttk.Frame(tab)
        top.pack(fill="x", padx=6, pady=6)
        ttk.Label(top, text=f"数据库：{self.db_path}").pack(side="left")
        ttk.Button(top, text="刷新", command=self.refresh_persistence).pack(side="right")
        run_frame, self.run_tree = self._make_tree(
            tab, ["run_id", "seed", "batch_id", "analysis_seq", "reads", "decisions", "passed"],
            [260, 110, 220, 100, 80, 100, 80], height=8,
        )
        run_frame.pack(fill="x", padx=6)
        ttk.Label(tab, text="逐项回读校验").pack(anchor="w", padx=8, pady=(8, 2))
        self.persistence_text = tk.Text(tab, wrap="word", font=self.font(10))
        self.persistence_text.pack(fill="both", expand=True, padx=6, pady=6)

    def populate(self, result: dict[str, Any]) -> None:
        self.result = result
        self.status_var.set(
            f"Run {result['meta']['run_id']} · 验收 "
            f"{sum(check['passed'] for check in result['acceptance_checks'])}/{len(result['acceptance_checks'])}"
        )

        self.overview_text.configure(state="normal")
        self.overview_text.delete("1.0", "end")
        self.overview_text.insert("1.0", render_console_summary(result, self.roundtrip))
        investigation = result.get("duplicate_investigation", {})
        if investigation.get("available"):
            self.overview_text.insert("end", "\n\n" + investigation["conclusion"])
        self.overview_text.configure(state="disabled")

        self.acceptance_tree.delete(*self.acceptance_tree.get_children())
        for check in result["acceptance_checks"]:
            self.acceptance_tree.insert(
                "", "end", values=[check["id"], check["name"], "通过" if check["passed"] else "失败", check["detail"]],
                tags=("pass" if check["passed"] else "fail",),
            )

        self.txn_tree.delete(*self.txn_tree.get_children())
        for txn in result["transaction_snapshot_table"]:
            self.txn_tree.insert("", "end", values=[
                txn["txn_id"], txn["begin_rank"], txn["begin_seq"], f"SV{txn['begin_snapshot_version']}",
                txn["isolation"], txn["priority"], txn["outcome"], txn["commit_order"] or "—",
                txn["commit_seq"] or "—",
                f"SV{txn['commit_snapshot_version']}" if txn["commit_snapshot_version"] is not None else "—",
                txn["rollback_seq"] or "—",
            ])

        self.event_tree.delete(*self.event_tree.get_children())
        for event in result["timeline"]["events"]:
            self.event_tree.insert("", "end", values=[
                event["logical_seq"], event["event_label"], event["actor"], event.get("barcode") or "—",
                f"SV{event['snapshot_version']}" if event.get("snapshot_version") is not None else "—",
                event.get("detail") or "—",
            ])

        self.read_ids = [read["request_id"] for read in result["read_results"]]
        self.read_listbox.delete(0, "end")
        for read in result["read_results"]:
            self.read_listbox.insert(
                "end",
                f"{read['request_id']}  SV{read['declared_snapshot_version']}  "
                f"汇总={read['summary']['summary_value']}",
            )
        if self.read_ids:
            self.read_listbox.selection_set(0)
            self.show_selected_read()

        self.cycle_tree.delete(*self.cycle_tree.get_children())
        for cycle in result["lock_graph"]["cycles"]:
            self.cycle_tree.insert("", "end", values=[
                cycle["cycle_id"], " → ".join(cycle["path"]), ", ".join(cycle["barcodes"]),
                cycle.get("victim_txn_id") or "—", cycle.get("victim_score") or "—",
            ])

        self.chain_tree.delete(*self.chain_tree.get_children())
        for chain in result["lock_graph"]["wait_chains"]:
            self.chain_tree.insert("", "end", values=[
                chain["chain_id"], chain["blocked_txn_id"], " → ".join(chain["path"]),
                chain.get("first_holder_id") or "—", chain.get("root_holder_id") or "—",
                chain.get("cycle_id") or "—", chain["blocked_wait_duration"], chain["chain_text"],
            ])

        self.decision_tree.delete(*self.decision_tree.get_children())
        self.decision_text.delete("1.0", "end")
        for decision in result["lock_graph"]["decisions"]:
            basis = decision["basis"]
            self.decision_tree.insert(
                "", "end", iid=decision["txn_id"],
                values=[
                    decision["txn_id"], decision["action_label"], basis["max_wait_duration"],
                    basis["wait_timeout_ticks"], basis["priority"],
                    ", ".join(decision["affected_barcodes"]), decision["reason"],
                ],
                tags=(decision["action"],),
            )
        self.draw_lock_graph()
        self.refresh_persistence()

    def show_selected_read(self, _event: Any = None) -> None:
        selection = self.read_listbox.curselection()
        if not selection:
            return
        index = selection[0]
        request_id = self.read_ids[index]
        read = next(item for item in self.result["read_results"] if item["request_id"] == request_id)
        summary = read["summary"]
        self.read_summary_var.set(
            f"{read['request_id']}｜{read['isolation_label']}｜声明 SV{read['declared_snapshot_version']} "
            f"（边界 seq={read['bound_snapshot_seq']}，当前水位 SV{read['current_commit_watermark_at_request']}，"
            f"绑定={'OK' if read['snapshot_binding_ok'] else 'WARN'}）｜"
            f"{summary['metric']}={summary['summary_value']}，状态分布={json.dumps(summary['status_counts'], ensure_ascii=False)}"
        )
        self.check_tree.delete(*self.check_tree.get_children())
        for check in read["row_checks"]:
            self.check_tree.insert(
                "", "end",
                values=[
                    check["barcode"],
                    f"{check['candidate_version_id']} {check['candidate_txn_id']}",
                    check.get("candidate_handover_status") or check["candidate_change_type"],
                    check["reason_label"], check["explanation"],
                ],
                tags=(check["reason_code"],),
            )
        self.visible_tree.delete(*self.visible_tree.get_children())
        for row in read["visible_rows"]:
            self.visible_tree.insert("", "end", values=[
                row.get("barcode"), row.get("sample_name"), row.get("handover_status"),
                row.get("qc_result"), row.get("receiver"), row.get("batch_slot"),
                row.get("qc_reviewer"), row.get("review_note"),
            ])

    def show_decision_detail(self, _event: Any = None) -> None:
        selection = self.decision_tree.selection()
        if not selection:
            return
        decision = next(item for item in self.result["lock_graph"]["decisions"] if item["txn_id"] == selection[0])
        self.decision_text.delete("1.0", "end")
        self.decision_text.insert("1.0", decision["reason"] + "\n\n裁决依据 JSON：\n" + json.dumps(decision["basis"], ensure_ascii=False, indent=2))

    def _edge_color(self, edge: dict[str, Any]) -> str:
        cycle_ids = {edge_id for cycle in self.result["lock_graph"]["cycles"] for edge_id in cycle["edge_ids"]}
        if edge["conflict_id"] in cycle_ids:
            return "#d32f2f"
        if edge["barcode"].startswith("BC-LK"):
            return "#1565c0"
        return "#616161"

    def _node_fill(self, txn_id: str) -> str:
        decision = next((item for item in self.result["lock_graph"]["decisions"] if item["txn_id"] == txn_id), None)
        if decision is None:
            return "#bbdefb"
        return {
            "rollback_transaction": "#ef9a9a" if txn_id != "T-CYC-B" else "#ff8a65",
            "abort_statement": "#fff59d",
            "continue_wait": "#c8e6c9",
        }.get(decision["action"], "#e0e0e0")

    def draw_lock_graph(self) -> None:
        canvas = self.lock_canvas
        canvas.delete("all")
        positions: dict[str, tuple[float, float]] = {}
        cycle = next((item for item in self.result["lock_graph"]["cycles"] if item["member_ids"]), None)
        if cycle:
            ordered = [node for node in cycle["path"] if node != cycle["path"][-1]] or cycle["member_ids"]
            center_x, center_y, radius = 230, 205, 125
            for index, txn_id in enumerate(ordered[:3]):
                import math
                angle = -math.pi / 2 + index * 2 * math.pi / 3
                positions[txn_id] = (center_x + radius * math.cos(angle), center_y + radius * math.sin(angle))

        chain = next((item for item in self.result["lock_graph"]["wait_chains"] if item["blocked_txn_id"] == "T-CHAIN-LEAF"), None)
        if chain:
            chain_positions = {"T-CHAIN-LEAF": (610, 320), "T-CHAIN-MID": (610, 190), "T-CHAIN-ROOT": (610, 70)}
            positions.update(chain_positions)
        short_chain = next((item for item in self.result["lock_graph"]["wait_chains"] if item["blocked_txn_id"] == "T-SHORT-WAITER"), None)
        if short_chain:
            positions.update({"T-SHORT-WAITER": (900, 285), "T-SHORT-HOLDER": (900, 145)})

        for edge in self.result["lock_graph"]["edges"]:
            start = positions.get(edge["waiting_txn_id"])
            end = positions.get(edge["holder_txn_id"])
            if not start or not end:
                continue
            sx, sy = start
            ex, ey = end
            dx, dy = ex - sx, ey - sy
            distance = max(1.0, (dx * dx + dy * dy) ** 0.5)
            shorten = 58
            x1 = sx + dx / distance * 48
            y1 = sy + dy / distance * 26
            x2 = ex - dx / distance * shorten
            y2 = ey - dy / distance * shorten
            color = self._edge_color(edge)
            canvas.create_line(x1, y1, x2, y2, arrow=tk.LAST, width=3 if color == "#d32f2f" else 2, fill=color)
            mx, my = (x1 + x2) / 2, (y1 + y2) / 2
            canvas.create_text(
                mx, my - 8, text=f"{edge['barcode']} +{edge['wait_duration']}拍",
                fill=color, font=self.font(8, bold=True),
            )

        for txn_id, (x, y) in positions.items():
            canvas.create_rectangle(x - 68, y - 25, x + 68, y + 25, fill=self._node_fill(txn_id), outline="#37474f", width=1.5)
            canvas.create_text(x, y - 4, text=txn_id, fill="#212121", font=self.font(9, bold=True))
            hold = next((item for item in self.result["lock_graph"]["long_holders"] if item["txn_id"] == txn_id), None)
            sub = f"持锁 {hold['hold_duration']} 拍" if hold else "等待/参与"
            canvas.create_text(x, y + 13, text=sub, fill="#424242", font=self.font(8))

        canvas.create_text(
            12, 12, anchor="nw",
            text="红箭头=等待环；蓝箭头=无环长链；灰箭头=短等待。节点颜色对应裁决：红=回滚，黄=中止语句，绿=继续等待，蓝=持有者。",
            fill="#263238", font=self.font(10),
        )

    def refresh_persistence(self) -> None:
        self.run_tree.delete(*self.run_tree.get_children())
        for run in list_runs(self.db_path):
            self.run_tree.insert("", "end", values=[
                run["run_id"], run["seed"], run["batch_id"], run["analysis_seq"],
                run["read_request_count"], run["decision_count"],
                "通过" if run["acceptance_passed"] else "失败",
            ])
        rt = verify_relational_roundtrip(self.db_path, self.result) if self.result is not None else None
        self.roundtrip = rt
        self.persistence_text.delete("1.0", "end")
        self.persistence_text.insert(
            "1.0",
            f"数据库路径：{self.db_path}\n当前 Run：{self.result['meta']['run_id'] if self.result else '—'}\n\n"
            + json.dumps(rt, ensure_ascii=False, indent=2) if rt else "暂无结果可校验。",
        )

    def reanalyze(self) -> None:
        try:
            config = load_config(self.config_path)
            stream = read_json(self.stream_path)
            result = run_diagnosis_safe(stream, config)
            roundtrip = save_and_verify(self.db_path, result)
            self.populate(result)
            self.roundtrip = roundtrip
            self.status_var.set("重新分析、写入 SQLite 并完成回读校验")
            messagebox.showinfo("完成", f"诊断完成并写入 {self.db_path}\n{result['meta']['run_id']}")
        except Exception as exc:  # noqa: BLE001 - GUI must surface operational errors
            messagebox.showerror("重新分析失败", repr(exc))

    def reload_from_db(self) -> None:
        try:
            result = load_latest_run(self.db_path)
            if result is None:
                messagebox.showwarning("无记录", "SQLite 中暂无诊断运行记录。")
                return
            self.result = result
            self.roundtrip = verify_relational_roundtrip(self.db_path, result)
            self.populate(result)
            self.status_var.set(f"已从 SQLite 回读 {result['meta']['run_id']}")
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("回读失败", repr(exc))


def run_diagnosis_safe(stream: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    from .engine import run_diagnosis
    return run_diagnosis(stream, config)


def save_and_verify(db_path: str, result: dict[str, Any]) -> dict[str, Any]:
    from .persistence import save_diagnosis

    save_diagnosis(db_path, result)
    return verify_relational_roundtrip(db_path, result)


def launch_gui(
    result: dict[str, Any] | None = None,
    db_path: str | None = None,
    stream_path: str | None = None,
    config_path: str | None = None,
) -> None:
    from .config import load_config
    from .engine import run_diagnosis
    from .paths import DEFAULT_CONFIG_PATH, DEFAULT_DB_PATH, DEFAULT_STREAM_PATH
    from .tk_bootstrap import bootstrap_tkinter

    tk_module = bootstrap_tkinter()
    db = str(db_path or DEFAULT_DB_PATH)
    stream_file = str(stream_path or DEFAULT_STREAM_PATH)
    config_file = str(config_path or DEFAULT_CONFIG_PATH)

    roundtrip = None
    if result is None:
        result = load_latest_run(db)
        if result is None:
            config = load_config(config_file)
            stream = read_json(stream_file)
            result = run_diagnosis(stream, config)
            save_diagnosis(db, result)
        roundtrip = verify_relational_roundtrip(db, result)

    root = tk_module.Tk()
    DiagnosisApp(root, result, db, stream_file, config_file, roundtrip=roundtrip)
    root.mainloop()
