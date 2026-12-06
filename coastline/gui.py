from __future__ import annotations

import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any

from PIL import Image, ImageTk

from .analysis import apply_observation_overrides, parse_observations
from .constants import DEFAULT_SEED
from .generator import generate_samples
from .io_utils import read_json
from .pipeline import build_round_bundle
from .storage import (
    compare_rounds,
    list_rounds,
    load_round,
    save_round,
)


class MonitorWindow:
    def __init__(
        self,
        root: tk.Tk,
        samples_dir: str,
        rounds_dir: str,
    ) -> None:
        self.root = root
        self.samples_dir = Path(samples_dir)
        self.rounds_dir = Path(rounds_dir)
        self.round_paths: list[str] = []
        self.current_round: dict[str, Any] | None = None
        self._photo: dict[str, ImageTk.PhotoImage] = {}

        self.sample_var = tk.StringVar()
        self.seed_var = tk.StringVar(value=str(DEFAULT_SEED))
        self.tide_var = tk.StringVar()
        self.wave_var = tk.StringVar()
        self.energy_var = tk.StringVar()
        self.period_var = tk.StringVar()
        self.round_var = tk.StringVar()
        self.status_var = tk.StringVar(value="就绪")

        self._build_ui()
        self._refresh_samples()
        self._refresh_rounds()
        has_samples = self.samples_dir.exists() and any(
            path.suffix == ".json" and path.name != "manifest.json"
            for path in self.samples_dir.iterdir()
        )
        if not has_samples:
            try:
                generate_samples(self.samples_dir, overwrite=True)
                self._refresh_samples()
            except Exception as exc:
                messagebox.showerror("样本生成失败", str(exc))
        if self.sample_var.get():
            self._load_sample_fields()
        self.root.after(100, self._load_latest_round)

    def _build_ui(self) -> None:
        self.root.title("海岸线演变与地貌复核工具")
        self.root.geometry("1320x900")
        outer = ttk.Frame(self.root, padding=8)
        outer.pack(fill="both", expand=True)

        top = ttk.LabelFrame(outer, text="样本与观测条件", padding=6)
        top.pack(fill="x")
        ttk.Label(top, text="样本").grid(row=0, column=0, sticky="w")
        self.sample_combo = ttk.Combobox(
            top, textvariable=self.sample_var, width=24, state="readonly"
        )
        self.sample_combo.grid(row=0, column=1, padx=(4, 8), sticky="w")
        ttk.Button(top, text="载入字段", command=self._load_sample_fields).grid(
            row=0, column=2, padx=2
        )
        ttk.Button(top, text="重新生成样本", command=self._generate_samples).grid(
            row=0, column=3, padx=2
        )

        labels = [
            ("随机种子", self.seed_var, 10),
            ("潮位(m)", self.tide_var, 8),
            ("浪向(°)", self.wave_var, 8),
            ("浪能", self.energy_var, 6),
            ("周期(s)", self.period_var, 6),
        ]
        column = 4
        for text, variable, width in labels:
            ttk.Label(top, text=text).grid(row=0, column=column, padx=(10, 2), sticky="w")
            ttk.Entry(top, textvariable=variable, width=width).grid(
                row=0, column=column + 1, sticky="w"
            )
            column += 2
        ttk.Button(top, text="运行并落盘", command=self._run_round).grid(
            row=0, column=column, padx=(12, 2)
        )

        nav = ttk.Frame(outer, padding=(0, 6))
        nav.pack(fill="x")
        ttk.Label(nav, text="轮次").pack(side="left")
        self.round_combo = ttk.Combobox(
            nav, textvariable=self.round_var, width=24, state="readonly"
        )
        self.round_combo.pack(side="left", padx=4)
        self.round_combo.bind("<<ComboboxSelected>>", lambda _event: self._display_selected())
        ttk.Button(nav, text="上一轮", command=self._previous_round).pack(
            side="left", padx=2
        )
        ttk.Button(nav, text="下一轮", command=self._next_round).pack(
            side="left", padx=2
        )
        ttk.Button(nav, text="对比上一轮", command=self._compare_previous).pack(
            side="left", padx=8
        )
        ttk.Button(nav, text="刷新", command=self._refresh_rounds).pack(
            side="left", padx=2
        )
        ttk.Label(nav, textvariable=self.status_var, foreground="#355c7d").pack(
            side="right", padx=6
        )

        images = ttk.PanedWindow(outer, orient="horizontal")
        images.pack(fill="both", expand=True, pady=4)
        left = ttk.LabelFrame(images, text="岸线演变图", padding=4)
        right = ttk.LabelFrame(images, text="地貌变化图", padding=4)
        images.add(left, weight=1)
        images.add(right, weight=1)
        self.evolution_label = ttk.Label(left, anchor="center")
        self.evolution_label.pack(fill="both", expand=True)
        self.change_label = ttk.Label(right, anchor="center")
        self.change_label.pack(fill="both", expand=True)

        lower = ttk.PanedWindow(outer, orient="vertical")
        lower.pack(fill="both", expand=True, pady=(4, 0))
        text_frame = ttk.LabelFrame(lower, text="逐岸段偏移 / 分级 / 复核", padding=4)
        lower.add(text_frame, weight=1)
        self.text = tk.Text(
            text_frame,
            wrap="word",
            height=14,
            font=("TkFixedFont", 10),
            background="#fbfbf7",
            foreground="#1f2933",
        )
        scrollbar = ttk.Scrollbar(text_frame, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=scrollbar.set)
        self.text.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

    def _refresh_samples(self) -> None:
        names: list[str] = []
        if self.samples_dir.exists():
            names = sorted(
                path.name
                for path in self.samples_dir.iterdir()
                if path.suffix == ".json" and path.name != "manifest.json"
            )
        self.sample_combo["values"] = names
        if names and self.sample_var.get() not in names:
            self.sample_var.set(names[0])

    def _generate_samples(self) -> None:
        try:
            generate_samples(self.samples_dir, overwrite=True)
            self._refresh_samples()
            self._load_sample_fields()
            self.status_var.set("样本已重新生成")
        except Exception as exc:
            messagebox.showerror("样本生成失败", str(exc))

    def _sample_path(self) -> Path:
        name = self.sample_var.get()
        if not name:
            raise ValueError("请选择样本")
        return self.samples_dir / name

    def _load_sample_fields(self) -> None:
        try:
            sample = read_json(self._sample_path())
            observations = sample.get("observations", {})
            self.seed_var.set(str(sample.get("seed", DEFAULT_SEED)))
            self.tide_var.set(str(observations.get("tide_level_m", "")))
            self.wave_var.set(str(observations.get("wave_direction_deg", "")))
            self.energy_var.set(str(observations.get("wave_energy", "")))
            self.period_var.set(str(observations.get("wave_period_s", "")))
            self.status_var.set(f"已载入样本: {sample.get('name', self.sample_var.get())}")
        except Exception as exc:
            messagebox.showerror("样本读取失败", str(exc))

    def _run_round(self) -> None:
        try:
            sample_path = self._sample_path()
            original = read_json(sample_path)
            overrides = {
                "tide_level_m": float(self.tide_var.get()),
                "wave_direction_deg": float(self.wave_var.get()),
                "wave_energy": float(self.energy_var.get()),
                "wave_period_s": float(self.period_var.get()),
            }
            seed = int(self.seed_var.get())
            updated = apply_observation_overrides(original, **overrides)
            truth = original.get("truth")
            truth_observations = (
                truth.get("observations") if isinstance(truth, dict) else None
            )
            base_observations = (
                None
                if truth_observations is not None
                else parse_observations(original["observations"])
            )
            bundle = build_round_bundle(
                updated,
                seed=seed,
                base_observations=base_observations,
                observation_overrides=overrides,
            )
            path = save_round(bundle, self.rounds_dir, sample_path=str(sample_path))
            self._refresh_rounds(select=path.name)
            self._display_round(path)
            self.status_var.set(f"已生成 {path.name}")
        except Exception as exc:
            messagebox.showerror("运行失败", str(exc))

    def _refresh_rounds(self, *, select: str | None = None) -> None:
        rounds = list_rounds(self.rounds_dir)
        self.round_paths = [item["path"] for item in rounds if item.get("integral")]
        names = [Path(path).name for path in self.round_paths]
        self.round_combo["values"] = names
        if select and select in names:
            self.round_var.set(select)
        elif names and self.round_var.get() not in names:
            self.round_var.set(names[-1])

    def _load_latest_round(self) -> None:
        if self.round_paths and self.current_round is None:
            self.round_var.set(Path(self.round_paths[-1]).name)
            self._display_selected()

    def _selected_index(self) -> int:
        name = self.round_var.get()
        names = [Path(path).name for path in self.round_paths]
        if name not in names:
            return -1
        return names.index(name)

    def _display_selected(self) -> None:
        index = self._selected_index()
        if index < 0:
            return
        try:
            self._display_round(Path(self.round_paths[index]))
        except Exception as exc:
            messagebox.showerror("轮次回读失败", str(exc))

    def _display_round(self, path: Path) -> None:
        data = load_round(path)
        self.current_round = data
        width = 620
        height = 388
        evolution = data["evolution_image"].convert("RGB").resize(
            (width, height), Image.Resampling.LANCZOS
        )
        change = data["change_image"].convert("RGB").resize(
            (width, height), Image.Resampling.LANCZOS
        )
        self._photo["evolution"] = ImageTk.PhotoImage(evolution)
        self._photo["change"] = ImageTk.PhotoImage(change)
        self.evolution_label.configure(image=self._photo["evolution"])
        self.change_label.configure(image=self._photo["change"])
        self._update_text(data)
        self.round_var.set(path.name)
        self.status_var.set(f"{path.name} 已通过完整性校验")

    def _update_text(self, data: dict[str, Any]) -> None:
        meta = data["meta"]
        conditions = data["conditions"]
        segments = data["segments"].get("segments", [])
        conflicts = data["conflicts"].get("conflicts", [])
        reviews = data["review_list"].get("items", [])
        lines = [
            f"轮次 {meta['round_id']} | 样本 {meta.get('sample_name') or meta.get('sample_id')} | 种子 {meta.get('seed')}",
            f"潮位 {conditions['observations']['tide_level_m']}m | "
            f"浪向 {conditions['observations']['wave_direction_deg']}° | "
            f"浪能 {conditions['observations']['wave_energy']} | "
            f"变化通道 {', '.join(conditions.get('changed_channels', [])) or '无'}",
            "",
            "岸段偏移与分级:",
        ]
        for item in segments:
            if item.get("generated"):
                lines.append(
                    f"  {item['segment_id']} {item['start_vertex']}->{item['end_vertex']} "
                    f"{item['morphology_label']}: {item['class_label']} "
                    f"偏移 {item['offset_px']:+.2f}px ({item['offset_direction']})"
                )
            else:
                lines.append(
                    f"  {item['segment_id']} {item['start_vertex']}->{item['end_vertex']} "
                    f"未生成: {', '.join(item.get('invalid_reasons', []))}"
                )
        lines.append("")
        lines.append("冲突记录与低置信复核:")
        if not reviews:
            lines.append("  无")
        for review in reviews:
            lines.append(
                f"  {review['review_id']} <- {review['conflict_id']} | "
                f"{review['segment_id']} | {review['cause_label']} | "
                f"折点 {', '.join(review['key_vertex_ids'])} | "
                f"影响长度 {review['affected_length_px']:.2f}px"
            )
            lines.append(f"    建议: {review['suggested_action']}")
        lines.append("")
        lines.append("数据缺口登记:")
        issues = data["segments"].get("data_issues", [])
        if not issues:
            lines.append("  无")
        for issue in issues:
            lines.append(
                f"  {issue.get('code')}: {issue.get('message')} "
                f"({', '.join(issue.get('segment_ids', []) or issue.get('point_ids', []))})"
            )
        self.text.delete("1.0", "end")
        self.text.insert("1.0", "\n".join(lines))

    def _previous_round(self) -> None:
        index = self._selected_index()
        if index <= 0:
            self.status_var.set("已是第一轮")
            return
        self.round_var.set(Path(self.round_paths[index - 1]).name)
        self._display_selected()

    def _next_round(self) -> None:
        index = self._selected_index()
        if index < 0 or index >= len(self.round_paths) - 1:
            self.status_var.set("已是最后一轮")
            return
        self.round_var.set(Path(self.round_paths[index + 1]).name)
        self._display_selected()

    def _compare_previous(self) -> None:
        index = self._selected_index()
        if index <= 0:
            self.status_var.set("没有可比较的上一轮")
            return
        try:
            comparison = compare_rounds(
                self.round_paths[index - 1], self.round_paths[index]
            )
        except Exception as exc:
            messagebox.showerror("轮次比较失败", str(exc))
            return
        lines = [
            f"比较 {comparison['earlier_round']} -> {comparison['later_round']}",
            f"变化通道: {', '.join(comparison['changed_channels']) or '无'} | "
            f"受影响岸段: {', '.join(comparison['affected_segment_ids']) or '无'}",
            "",
        ]
        for item in comparison["segments"]:
            if not item["before_present"] or not item["after_present"]:
                continue
            marker = " *" if item["class_changed"] else ""
            lines.append(
                f"{item['segment_id']}: {item['before_class']} -> {item['after_class']}{marker} | "
                f"偏移 {item['before_offset_px']:+.2f} -> {item['after_offset_px']:+.2f}px "
                f"(Δ {item['offset_delta_px']:+.2f})"
            )
        self.text.delete("1.0", "end")
        self.text.insert("1.0", "\n".join(lines))
        self.status_var.set("已显示与上一轮比较")


def launch_gui(samples_dir: str = "samples", rounds_dir: str = "rounds") -> int:
    try:
        root = tk.Tk()
    except Exception as exc:
        print(
            f"无法启动 Tkinter 窗口: {exc}。请确认已安装 python3-tk 并设置可用的 DISPLAY。",
            file=sys.stderr,
        )
        return 1
    app = MonitorWindow(root, samples_dir, rounds_dir)
    root.mainloop()
    _ = app
    return 0
