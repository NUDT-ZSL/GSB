#!/usr/bin/env python3
"""本地图像与报告展示界面（要求 8）。

用法：
  source env.sh
  python3 viewer.py --sample output/sample_a --result output/result_a
无显示时脚本会给出提示并退出，可用 generate_samples.py / run_pipeline.py 仅产出文件。
"""
from __future__ import annotations

import argparse
import os
import sys

import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageTk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jw.utils import load_json


VIEW_SPECS = [
    ("原始图", "raw", "focus_{idx:02d}.png"),
    ("平场校正图", "flatfield", "flat_{idx:02d}.png"),
    ("焦点度量图(r=1)", "focus_measure", "measure_r1_focus_{idx:02d}.png"),
    ("焦点度量图(r=3)", "focus_measure", "measure_r3_focus_{idx:02d}.png"),
    ("焦点度量图(r=5)", "focus_measure", "measure_r5_focus_{idx:02d}.png"),
    ("离焦叠加图", "focus_measure", "defocus_overlay_focus_{idx:02d}.png"),
    ("估计增益场", "gain_estimate", "gain_est_{idx:02d}.png"),
    ("增益真值", "../sample/gain_truth", "gain_{idx:02d}.png"),
]


class WorkstationViewer(tk.Tk):
    def __init__(self, sample_dir: str, result_dir: str) -> None:
        super().__init__()
        self.title("珠宝多焦面处理台 - 图像与报告查看器")
        self.sample_dir = os.path.abspath(sample_dir)
        self.result_dir = os.path.abspath(result_dir)
        self.meta = load_json(os.path.join(sample_dir, "sample_meta.json"))
        self.report = load_json(os.path.join(result_dir, "quality_report.json"))
        self.n_focus = self.meta["n_focus"]
        self.focus_index = tk.IntVar(value=0)
        self.view_name = tk.StringVar(value=VIEW_SPECS[0][0])
        self._photo = None
        self._build_layout()
        self._refresh_image()
        self._refresh_report()

    def _build_layout(self) -> None:
        top = ttk.Frame(self, padding=8)
        top.pack(side=tk.TOP, fill=tk.X)
        ttk.Label(top, text="视图:").pack(side=tk.LEFT)
        view_box = ttk.Combobox(
            top, textvariable=self.view_name, state="readonly", width=18,
            values=[spec[0] for spec in VIEW_SPECS],
        )
        view_box.pack(side=tk.LEFT, padx=4)
        view_box.bind("<<ComboboxSelected>>", lambda _e: self._refresh_image())
        ttk.Button(top, text="上一焦面", command=self._prev_focus).pack(side=tk.LEFT, padx=6)
        ttk.Button(top, text="下一焦面", command=self._next_focus).pack(side=tk.LEFT)
        self.focus_label = ttk.Label(top, text="")
        self.focus_label.pack(side=tk.LEFT, padx=10)

        body = ttk.Panedwindow(self, orient=tk.HORIZONTAL)
        body.pack(fill=tk.BOTH, expand=True, padx=8, pady=4)
        self.image_label = ttk.Label(body, anchor="center")
        body.add(self.image_label, weight=3)
        side = ttk.Frame(body)
        body.add(side, weight=2)

        ttk.Label(side, text="质量报告与可疑像素清单", font=("Sans", 11, "bold")).pack(anchor="w")
        self.report_text = tk.Text(side, wrap=tk.WORD, width=58, height=30)
        scroll = ttk.Scrollbar(side, command=self.report_text.yview)
        self.report_text.configure(yscrollcommand=scroll.set)
        self.report_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)

        bottom = ttk.Frame(self, padding=6)
        bottom.pack(side=tk.BOTTOM, fill=tk.X)
        for name, rel in [
            ("融合图", "fused.png"),
            ("硬择取对照", "fused_hard.png"),
            ("焦面索引图", "focus_index_map.png"),
            ("置信度图", "focus_confidence.png"),
            ("可疑像素叠加", "suspicious_overlay.png"),
            ("清晰参考图", None),
        ]:
            ttk.Button(bottom, text=name, command=lambda r=rel: self._show_static(r)).pack(side=tk.LEFT, padx=3)

    def _prev_focus(self) -> None:
        self.focus_index.set((self.focus_index.get() - 1) % self.n_focus)
        self._refresh_image()

    def _next_focus(self) -> None:
        self.focus_index.set((self.focus_index.get() + 1) % self.n_focus)
        self._refresh_image()

    def _resolve_path(self, spec: tuple[str, str, str]) -> str:
        name, subdir, pattern = spec
        idx = self.focus_index.get()
        if subdir == "raw":
            base = self.sample_dir
            rel = f"raw/{pattern.format(idx=idx)}"
        elif subdir.startswith("../sample"):
            base = self.sample_dir
            rel = f"gain_truth/gain_{idx:02d}.png"
        else:
            base = self.result_dir
            rel = f"{subdir}/{pattern.format(idx=idx)}"
        return os.path.join(base, rel)

    def _refresh_image(self) -> None:
        spec = next(s for s in VIEW_SPECS if s[0] == self.view_name.get())
        path = self._resolve_path(spec)
        self.focus_label.configure(text=f"焦面 {self.focus_index.get()} / {self.n_focus - 1}")
        self._load_photo(path)

    def _show_static(self, rel: str | None) -> None:
        path = (
            os.path.join(self.sample_dir, "reference.png")
            if rel is None
            else os.path.join(self.result_dir, rel)
        )
        self._load_photo(path)

    def _load_photo(self, path: str) -> None:
        if not os.path.exists(path):
            self.image_label.configure(image="", text=f"缺少文件：{path}")
            return
        image = Image.open(path)
        image.thumbnail((720, 720))
        self._photo = ImageTk.PhotoImage(image)
        self.image_label.configure(image=self._photo, text="")

    def _refresh_report(self) -> None:
        lines = []
        lines.append(f"种子: {self.report['sample']['seed']}  焦面数: {self.report['sample']['n_focus']}")
        lines.append(f"暗角真值峰值: {self.report['sample']['true_peak']:.4f}\n")
        lines.append("逐焦面平场：")
        for row in self.report["per_focus"]:
            tag = " 【校正不足】" if row["under_corrected"] else ""
            lines.append(
                f"  焦面{row['focus_index']}: 标准差降幅 {row['std_drop_pct']}%，"
                f"极差降幅 {row['range_drop_pct']}%，"
                f"增益RMSE {row['gain_field_error']['rmse']:.4f}{tag}"
            )
        ov = self.report["overall"]
        lines.append("\n融合整体：")
        lines.append(f"  离焦区占比: {ov['detected_defocus_ratio']}")
        lines.append(f"  边缘清晰度保持率: {ov['sharpness_retention']}")
        lines.append(f"  离焦标注 IoU: {self.report['defocus_check']['mask_iou']}，"
                     f"召回: {self.report['defocus_check']['truth_recall']}")
        sus = self.report["suspicious"]
        lines.append("\n可疑像素：")
        lines.append(f"  越界: {sus['out_of_range_pixels']} 个")
        lines.append(f"  暗角残余: {sus['vignette_residual_pixels']} 个")
        lines.append(f"  角落不达标: {len(sus['substandard_corners'])} 处")
        lines.append(f"  注入残余覆盖率: {sus['injection_coverage']['coverage_ratio']}")
        lines.append("\n复核建议：")
        for note in self.report["recommendation"]["notes"]:
            lines.append(f"  - {note}")
        lines.append(f"\n清单文件: {os.path.join(self.result_dir, 'suspicious_pixels.csv')}")
        self.report_text.insert("1.0", "\n".join(lines))
        self.report_text.configure(state=tk.DISABLED)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="珠宝处理台 Tkinter 查看器")
    parser.add_argument("--sample", default="output/sample_a")
    parser.add_argument("--result", default="output/result_a")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if not os.environ.get("DISPLAY"):
        print("未检测到 DISPLAY，无法启动 Tkinter 界面。")
        print("可在无显示环境运行：python3 generate_samples.py && python3 run_pipeline.py")
        return 1
    app = WorkstationViewer(args.sample, args.result)
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
