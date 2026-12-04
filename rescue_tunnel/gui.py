"""本机 tkinter 只读诊断视图。"""

from __future__ import annotations

import json
import sqlite3
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any

from .model import DIAGNOSIS_LABELS, ENCAPSULATION_LABELS
from .storage import (
    audit_accounting,
    fetch_request_detail,
    fetch_requests,
    fetch_terminals,
    query_accounting,
)

DIAGNOSIS_FILTER = {
    "全部": None,
    **{label: code for code, label in DIAGNOSIS_LABELS.items()},
}

ENABLE_LABELS = {"全部": None, "是": True, "否": False}


class DiagnosticApp(tk.Tk):
    def __init__(self, db_path: str | Path) -> None:
        super().__init__()
        self.db_path = str(db_path)
        self.connection = sqlite3.connect(self.db_path)
        self.title("山地救援离线回传诊断台（只读）")
        self.geometry("1280x820")
        self.minsize(1040, 680)
        self._build_style()
        self._build_layout()
        self._load_terminals()

    def _build_style(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Treeview", rowheight=25)
        style.configure("Title.TLabel", font=("TkDefaultFont", 14, "bold"))
        style.configure("Muted.TLabel", foreground="#5b6573")
        style.configure("Danger.TLabel", foreground="#a12622")

    def _build_layout(self) -> None:
        top = ttk.Frame(self, padding=(12, 10, 12, 6))
        top.pack(fill="x")
        ttk.Label(top, text="救援隧道逐请求诊断", style="Title.TLabel").pack(
            side="left"
        )
        ttk.Label(
            top,
            text=f"  SQLite: {Path(self.db_path).name}  ·  数据只读展示",
            style="Muted.TLabel",
        ).pack(side="left")

        body = ttk.Panedwindow(self, orient="horizontal")
        body.pack(fill="both", expand=True, padx=12, pady=(0, 8))

        left = ttk.Frame(body, width=380)
        right = ttk.Frame(body)
        body.add(left, weight=1)
        body.add(right, weight=3)

        ttk.Label(left, text="终端列表", style="Title.TLabel").pack(
            anchor="w", pady=(0, 6)
        )
        terminal_frame = ttk.Frame(left)
        terminal_frame.pack(fill="both", expand=True)
        self.terminal_tree = ttk.Treeview(
            terminal_frame,
            columns=("terminal", "team", "requests", "failures", "state"),
            show="headings",
            selectmode="browse",
        )
        headings = {
            "terminal": "终端",
            "team": "救援队",
            "requests": "请求",
            "failures": "失败",
            "state": "状态",
        }
        widths = {
            "terminal": 100,
            "team": 60,
            "requests": 48,
            "failures": 48,
            "state": 62,
        }
        for key, text in headings.items():
            self.terminal_tree.heading(key, text=text)
            self.terminal_tree.column(
                key, width=widths[key], anchor="center" if key != "terminal" else "w"
            )
        terminal_scroll = ttk.Scrollbar(
            terminal_frame, orient="vertical", command=self.terminal_tree.yview
        )
        self.terminal_tree.configure(yscrollcommand=terminal_scroll.set)
        self.terminal_tree.pack(side="left", fill="both", expand=True)
        terminal_scroll.pack(side="right", fill="y")
        self.terminal_tree.bind("<<TreeviewSelect>>", self._on_terminal_select)

        notebook = ttk.Notebook(right)
        notebook.pack(fill="both", expand=True)
        self.detail_tab = ttk.Frame(notebook, padding=8)
        self.accounting_tab = ttk.Frame(notebook, padding=8)
        notebook.add(self.detail_tab, text="逐请求诊断")
        notebook.add(self.accounting_tab, text="账目汇总")
        self._build_detail_tab()
        self._build_accounting_tab()

    def _build_detail_tab(self) -> None:
        filter_bar = ttk.Frame(self.detail_tab)
        filter_bar.pack(fill="x", pady=(0, 6))
        ttk.Label(filter_bar, text="诊断原因").pack(side="left")
        self.diagnosis_filter = ttk.Combobox(
            filter_bar,
            values=list(DIAGNOSIS_FILTER),
            state="readonly",
            width=21,
        )
        self.diagnosis_filter.set("全部")
        self.diagnosis_filter.pack(side="left", padx=(4, 14))
        self.diagnosis_filter.bind("<<ComboboxSelected>>", self._on_filter_change)
        ttk.Label(filter_bar, text="是否超时").pack(side="left")
        self.timeout_filter = ttk.Combobox(
            filter_bar,
            values=list(ENABLE_LABELS),
            state="readonly",
            width=8,
        )
        self.timeout_filter.set("全部")
        self.timeout_filter.pack(side="left", padx=(4, 14))
        self.timeout_filter.bind("<<ComboboxSelected>>", self._on_filter_change)
        self.filter_status = ttk.Label(filter_bar, text="", style="Muted.TLabel")
        self.filter_status.pack(side="left")

        vertical = ttk.Panedwindow(self.detail_tab, orient="vertical")
        vertical.pack(fill="both", expand=True)
        request_frame = ttk.Frame(vertical)
        detail_frame = ttk.Frame(vertical)
        vertical.add(request_frame, weight=1)
        vertical.add(detail_frame, weight=3)
        self.request_tree = ttk.Treeview(
            request_frame,
            columns=("request", "material", "time", "status", "diagnosis", "timeout", "retry", "delay"),
            show="headings",
            selectmode="browse",
        )
        columns = {
            "request": ("请求", 140),
            "material": ("资料类型", 80),
            "time": ("逻辑时刻", 92),
            "status": ("状态", 70),
            "diagnosis": ("诊断", 175),
            "timeout": ("超时", 48),
            "retry": ("重传", 50),
            "delay": ("总时延µs", 84),
        }
        for key, (text, width) in columns.items():
            self.request_tree.heading(key, text=text)
            self.request_tree.column(
                key, width=width, anchor="w" if key in {"request", "diagnosis"} else "center"
            )
        request_scroll = ttk.Scrollbar(
            request_frame, orient="vertical", command=self.request_tree.yview
        )
        self.request_tree.configure(yscrollcommand=request_scroll.set)
        self.request_tree.pack(side="left", fill="both", expand=True)
        request_scroll.pack(side="right", fill="y")
        self.request_tree.bind("<<TreeviewSelect>>", self._on_request_select)

        self.detail_text = tk.Text(
            detail_frame,
            wrap="word",
            borderwidth=0,
            padx=10,
            pady=8,
            state="disabled",
        )
        detail_scroll = ttk.Scrollbar(
            detail_frame, orient="vertical", command=self.detail_text.yview
        )
        self.detail_text.configure(yscrollcommand=detail_scroll.set)
        self.detail_text.pack(side="left", fill="both", expand=True)
        detail_scroll.pack(side="right", fill="y")
        self.detail_text.tag_configure("heading", font=("TkDefaultFont", 11, "bold"))
        self.detail_text.tag_configure("muted", foreground="#5b6573")
        self.detail_text.tag_configure("danger", foreground="#a12622")

    def _build_accounting_tab(self) -> None:
        bar = ttk.Frame(self.accounting_tab)
        bar.pack(fill="x", pady=(0, 8))
        ttk.Label(bar, text="终端").pack(side="left")
        self.account_terminal = ttk.Combobox(bar, state="readonly", width=18)
        self.account_terminal.pack(side="left", padx=(4, 10))
        ttk.Label(bar, text="资料类型").pack(side="left")
        self.account_material = ttk.Combobox(bar, state="readonly", width=14)
        self.account_material.pack(side="left", padx=(4, 10))
        ttk.Label(bar, text="起µs").pack(side="left")
        self.account_from = ttk.Entry(bar, width=11)
        self.account_from.pack(side="left", padx=(4, 10))
        ttk.Label(bar, text="止µs").pack(side="left")
        self.account_to = ttk.Entry(bar, width=11)
        self.account_to.pack(side="left", padx=(4, 10))
        ttk.Button(bar, text="查询", command=self._load_accounting).pack(
            side="left", padx=(2, 10)
        )
        self.account_audit_label = ttk.Label(
            bar, text="", style="Muted.TLabel"
        )
        self.account_audit_label.pack(side="left")

        frame = ttk.Frame(self.accounting_tab)
        frame.pack(fill="both", expand=True)
        self.account_tree = ttk.Treeview(
            frame,
            columns=(
                "terminal", "material", "requests", "failures", "fragments",
                "bytes", "retries", "rate", "avg", "audit",
            ),
            show="headings",
        )
        account_columns = {
            "terminal": ("终端", 100),
            "material": ("资料类型", 90),
            "requests": ("请求数", 64),
            "failures": ("失败数", 64),
            "fragments": ("成功分片", 78),
            "bytes": ("传输字节", 92),
            "retries": ("重传次数", 78),
            "rate": ("失败率", 74),
            "avg": ("平均时延µs", 96),
            "audit": ("勾稽", 60),
        }
        for key, (text, width) in account_columns.items():
            self.account_tree.heading(key, text=text)
            self.account_tree.column(
                key, width=width, anchor="w" if key in {"terminal", "material"} else "center"
            )
        scroll = ttk.Scrollbar(
            frame, orient="vertical", command=self.account_tree.yview
        )
        self.account_tree.configure(yscrollcommand=scroll.set)
        self.account_tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

    def _load_terminals(self) -> None:
        for item in self.terminal_tree.get_children():
            self.terminal_tree.delete(item)
        terminals = fetch_terminals(self.connection)
        for terminal in terminals:
            state = "E_LOAD隔离" if terminal["excluded"] else "参与裁决"
            self.terminal_tree.insert(
                "",
                "end",
                iid=terminal["terminal_id"],
                values=(
                    terminal["terminal_id"],
                    terminal["team"],
                    terminal["request_count"],
                    terminal["failure_count"],
                    state,
                ),
            )
        self.account_terminal["values"] = ["全部"] + [
            terminal["terminal_id"] for terminal in terminals
        ]
        self.account_terminal.set("全部")
        rows = self.connection.execute(
            "SELECT DISTINCT material_type FROM requests ORDER BY material_type"
        ).fetchall()
        self.account_material["values"] = ["全部"] + [row[0] for row in rows]
        self.account_material.set("全部")
        if terminals:
            first = terminals[0]["terminal_id"]
            self.terminal_tree.selection_set(first)
            self.terminal_tree.focus(first)
            self._on_terminal_select()
        self._load_accounting()

    def _selected_terminal(self) -> str | None:
        selection = self.terminal_tree.selection()
        return selection[0] if selection else None

    def _on_terminal_select(self, _event=None) -> None:
        terminal_id = self._selected_terminal()
        if not terminal_id:
            return
        self._load_requests()
        if self.terminal_tree.item(terminal_id, "values")[4] == "E_LOAD隔离":
            self._show_excluded_terminal(terminal_id)

    def _on_filter_change(self, _event=None) -> None:
        self._load_requests()

    def _load_requests(self) -> None:
        terminal_id = self._selected_terminal()
        if not terminal_id:
            return
        for item in self.request_tree.get_children():
            self.request_tree.delete(item)
        diagnosis = DIAGNOSIS_FILTER[self.diagnosis_filter.get()]
        timed_out = ENABLE_LABELS[self.timeout_filter.get()]
        requests = fetch_requests(
            self.connection, terminal_id, diagnosis, timed_out
        )
        for request in requests:
            diagnosis_text = (
                DIAGNOSIS_LABELS.get(request["diagnosis"], request["diagnosis"])
                if request["diagnosis"]
                else "—"
            )
            self.request_tree.insert(
                "",
                "end",
                iid=request["request_id"],
                values=(
                    request["request_id"],
                    request["material_type"],
                    request["requested_at_us"],
                    request["status"],
                    diagnosis_text,
                    "是" if request["timed_out"] else "否",
                    request["retransmissions"],
                    request["total_us"],
                ),
            )
        self.filter_status.configure(
            text=f"{len(requests)} 条请求"
        )
        if requests:
            first = requests[0]["request_id"]
            self.request_tree.selection_set(first)
            self.request_tree.focus(first)
            self._on_request_select()
        else:
            self._set_detail("该终端在当前筛选条件下没有运行期请求。")

    def _on_request_select(self, _event=None) -> None:
        selection = self.request_tree.selection()
        if not selection:
            return
        detail = fetch_request_detail(self.connection, selection[0])
        if detail is None:
            return
        self._render_detail(detail)

    def _set_detail(self, value: str) -> None:
        self.detail_text.configure(state="normal")
        self.detail_text.delete("1.0", "end")
        self.detail_text.insert("end", value)
        self.detail_text.configure(state="disabled")

    def _heading(self, text: str) -> None:
        self.detail_text.insert("end", "\n" + text + "\n", ("heading",))

    def _render_detail(self, detail: dict[str, Any]) -> None:
        self.detail_text.configure(state="normal")
        self.detail_text.delete("1.0", "end")
        diagnosis_label = (
            DIAGNOSIS_LABELS.get(detail["diagnosis"], detail["diagnosis"])
            if detail["diagnosis"]
            else "成功，无运行期诊断"
        )
        self.detail_text.insert(
            "end",
            f"{detail['request_id']}  ·  {detail['terminal_id']}  ·  "
            f"{detail['material_type']}  ·  {detail['status']}\n",
            ("heading",),
        )
        self.detail_text.insert(
            "end",
            f"目的地址原文 {detail['destination_original']}\n"
            f"目的地址展开 {detail['destination_normalized']}\n"
            f"载荷 {detail['payload_bytes']} 字节  ·  逻辑时刻 "
            f"{detail['requested_at_us']} µs  ·  超时 {bool(detail['timed_out'])}\n",
            ("muted",),
        )

        self._heading("前缀匹配与裁定依据")
        candidates = detail["all_candidates_json"]
        if candidates:
            for candidate in candidates:
                markers: list[str] = []
                if candidate["policy_id"] == detail["matched_policy_id"]:
                    markers.append("胜出")
                if any(
                    same["policy_id"] == candidate["policy_id"]
                    for same in detail["same_length_candidates_json"]
                ):
                    markers.append("等长候选")
                marker_text = f" [{'/'.join(markers)}]" if markers else ""
                self.detail_text.insert(
                    "end",
                    f"  {candidate['policy_id']}  {candidate['prefix_original']}  "
                    f"→ {candidate['prefix_normalized']}  "
                    f"len={candidate['prefix_length']}  "
                    f"{candidate['team']}(优先级{candidate['priority']}, "
                    f"序号{candidate['sequence']}){marker_text}\n",
                )
        else:
            self.detail_text.insert("end", "  无候选前缀。\n")
        self.detail_text.insert(
            "end", f"  裁决：{detail['winner_rationale']}\n  下一跳：{detail['next_hop'] or '无'}\n"
        )

        self._heading("封装与分片")
        encapsulation = (
            ENCAPSULATION_LABELS.get(detail["encapsulation"], detail["encapsulation"])
            if detail["encapsulation"]
            else "未进入封装"
        )
        self.detail_text.insert(
            "end",
            f"  封装方式：{encapsulation}  ·  头部开销 {detail['overhead_bytes']} 字节\n"
            f"  隧道 MTU {detail['mtu_bytes']}  ·  最大分片载荷 {detail['max_payload_bytes']} 字节\n"
            f"  需拆分：{'是' if detail['needs_split'] else '否'}  ·  "
            f"分片数 {detail['fragment_count']} / 上限 {detail['max_fragments']}\n"
            f"  各片载荷：{json.dumps(detail['fragment_payloads_json'], ensure_ascii=False)}\n",
        )

        self._heading("策略封装冲突来源")
        if detail["request_conflicts"]:
            for conflict in detail["request_conflicts"]:
                source_a = json.loads(conflict["source_a_json"])
                source_b = json.loads(conflict["source_b_json"])
                self.detail_text.insert(
                    "end",
                    f"  中继 {conflict['relay_id']}：\n"
                    f"    {source_a['policy_id']}（{source_a['team']}，"
                    f"{ENCAPSULATION_LABELS[source_a['encapsulation']]}，"
                    f"范围 {source_a['scope']}，来源前缀 {source_a['prefix_original']}）\n"
                    f"    vs {source_b['policy_id']}（{source_b['team']}，"
                    f"{ENCAPSULATION_LABELS[source_b['encapsulation']]}，"
                    f"范围 {source_b['scope']}，来源前缀 {source_b['prefix_original']}）\n",
                    ("danger",),
                )
        else:
            self.detail_text.insert("end", "  无冲突来源。\n")

        self._heading("四类时延分解（整数微秒）")
        self.detail_text.insert(
            "end",
            f"  排队等待 {detail['queue_us']}  +  封装处理 {detail['encapsulation_us']}  +  "
            f"逐跳传输 {detail['hop_transmission_us']}  +  重传等待 "
            f"{detail['retrans_wait_us']}  =  {detail['total_us']}\n",
        )
        if detail["hops"]:
            for hop in detail["hops"]:
                state = {
                    "outage": "瞬断等待",
                    "degraded": "持续降级",
                    "ok": "正常",
                }.get(hop["status"], hop["status"])
                event = f" 事件={hop['event_id']}" if hop["event_id"] else ""
                self.detail_text.insert(
                    "end",
                    f"  frag#{hop['fragment_index']} hop#{hop['hop_index']} "
                    f"attempt#{hop['attempt']}  {hop['from_node']}→{hop['to_node']} "
                    f"链路 {hop['link_id']}  传输 {hop['latency_us']}µs  "
                    f"等待 {hop['outage_wait_us']}µs  {state}{event}\n",
                )
        else:
            self.detail_text.insert("end", "  无逐跳记录（拒绝/未进入隧道）。\n")

        self._heading("诊断结论与改派建议")
        self.detail_text.insert(
            "end",
            f"  类别：{diagnosis_label}\n  说明：{detail['diagnosis_detail']}\n",
            ("danger",) if detail["diagnosis"] else (),
        )
        if detail["last_failure_hop_json"]:
            self.detail_text.insert(
                "end",
                "  最后失败跳："
                + json.dumps(detail["last_failure_hop_json"], ensure_ascii=False)
                + "\n",
            )
        if detail["suggestion_json"]:
            suggestion = detail["suggestion_json"]
            self.detail_text.insert(
                "end",
                f"  绕行路径：{' → '.join(suggestion['suggested_path'])}\n"
                f"  建议中继：{', '.join(suggestion['suggested_relays']) or '无'}\n"
                f"  依据：{suggestion['basis']}；基础时延 {suggestion['base_latency_us']}µs\n",
            )
        else:
            self.detail_text.insert("end", "  无绕行建议。\n")
        self.detail_text.configure(state="disabled")

    def _show_excluded_terminal(self, terminal_id: str) -> None:
        errors = self.connection.execute(
            """
            SELECT field_path, message FROM load_errors
            WHERE terminal_id = ?
            ORDER BY id
            """,
            (terminal_id,),
        ).fetchall()
        self._set_detail(
            f"{terminal_id} 在装载阶段被 E_LOAD 隔离，不参与后续匹配、"
            "仿真、账目或运行期诊断。\n\n"
            + "\n".join(f"{path}: {message}" for path, message in errors)
        )

    def _load_accounting(self) -> None:
        terminal_value = self.account_terminal.get()
        material_value = self.account_material.get()
        terminal_id = None if terminal_value == "全部" else terminal_value
        material_type = None if material_value == "全部" else material_value
        try:
            from_us = int(self.account_from.get()) if self.account_from.get().strip() else None
            to_us = int(self.account_to.get()) if self.account_to.get().strip() else None
        except ValueError:
            messagebox.showerror("时间格式错误", "时间区间必须为整数微秒。")
            return
        accounting = query_accounting(
            self.connection, terminal_id, material_type, from_us, to_us
        )
        audit = audit_accounting(self.connection)
        for item in self.account_tree.get_children():
            self.account_tree.delete(item)
        for group in accounting["groups"]:
            self.account_tree.insert(
                "",
                "end",
                values=(
                    group["terminal_id"],
                    group["material_type"],
                    group["request_count"],
                    group["failure_count"],
                    group["success_fragments"],
                    group["transferred_bytes"],
                    group["retransmissions"],
                    group["failure_rate_ratio"],
                    group["avg_delay_us"],
                    "通过" if audit["status"] == "ok" else "偏差",
                ),
            )
        if audit["status"] == "ok":
            self.account_audit_label.configure(
                text="全量账目勾稽通过", style="Muted.TLabel"
            )
        else:
            self.account_audit_label.configure(
                text="勾稽偏差请求: " + ", ".join(audit["bad_request_ids"]),
                style="Danger.TLabel",
            )

    def destroy(self) -> None:
        try:
            self.connection.close()
        finally:
            super().destroy()


def launch_diagnostics(db_path: str | Path) -> None:
    app = DiagnosticApp(db_path)
    app.mainloop()
