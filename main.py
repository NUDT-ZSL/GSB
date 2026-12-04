#!/usr/bin/env python3
"""FoldBench 程序入口。

用法：
  python main.py                启动桌面工作台（Tkinter）
  python main.py verify          运行验收自检（真值残差/三类布局/局部全量一致/持久化）
  python main.py generate        用内置确定性生成器产出样本稿到 data/sample_project
  python main.py recompute       生成样本并执行全量折叠、诊断、SQLite 版本化
  python main.py topology        打印面板/折痕/登记拓扑 JSON
  python main.py diff A B        对比两个 SQLite 版本
  python main.py ui-smoke        无交互构建界面并刷新一次后退出（自检用）
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from foldbench.config import load_config, resolve_path
from foldbench.model import load_spec
from foldbench.pipeline import Workbench
from foldbench.topology import topology_report
from foldbench.verify import format_report, run_acceptance


def _cfg(config_path: str | None):
    return load_config(config_path) if config_path else load_config()


def cmd_gui(args) -> int:
    from foldbench.ui.app import launch
    return launch(_cfg(args.config))


def cmd_verify(args) -> int:
    report = run_acceptance(_cfg(args.config))
    print(format_report(report))
    return 0 if report["passed"] else 1


def cmd_generate(args) -> int:
    cfg = _cfg(args.config)
    out_dir = args.out or resolve_path(cfg["storage"]["sample_dir"])
    result = generate_sample_module(cfg, out_dir)
    print(f"已生成确定性样本：\n  规格 {result['spec_path']}\n  稿图 {result['png_path']}")
    print(f"种子 {result['spec']['seed']}；面板 {len(result['spec']['panels'])}，"
          f"折痕 {len(result['spec']['creases'])}，图案区 {len(result['spec']['art_regions'])}，"
          f"定位标记 {len(result['spec']['marks'])}")
    return 0


def generate_sample_module(cfg, out_dir):
    from foldbench.generator import generate_sample
    return generate_sample(cfg, out_dir)


def cmd_recompute(args) -> int:
    cfg = _cfg(args.config)
    wb = Workbench(cfg)
    try:
        vid = wb.generate_new(label="CLI 全量重算样本")
        print(f"已生成样本并完成全量折叠/诊断，持久化版本 v{vid} -> {wb.store.db_path}")
        print(f"错位项 {len(wb.defects)}；联系表与逐面板预览：{wb.export_version_files(vid)}")
        for d in wb.defects:
            print(f"  #{d['seq']:>2} [{d['class_label']}] {d['panel_id']:<3} "
                  f"{d['reg_id']:<36} {d['direction_label']} 值={d['value']} 限={d['limit']}")
    finally:
        wb.close()
    return 0


def cmd_topology(args) -> int:
    cfg = _cfg(args.config)
    spec_path = os.path.join(resolve_path(cfg["storage"]["sample_dir"]), "dieline.json")
    if not os.path.isfile(spec_path):
        generate_sample_module(cfg, resolve_path(cfg["storage"]["sample_dir"]))
    spec = load_spec(spec_path)
    report = topology_report(spec)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def format_diff(diff: dict) -> str:
    lines = [f"版本 v{diff['version_a']}（{diff.get('label_a')}） -> "
             f"v{diff['version_b']}（{diff.get('label_b')}）", "=" * 72]
    lines.append(f"缺陷类别计数 A={diff['class_counts_a']} B={diff['class_counts_b']}")
    lines.append(f"超差面板集合 A={diff['defect_panel_set_a']}")
    lines.append(f"超差面板集合 B={diff['defect_panel_set_b']}")
    lines.append(f"新增超差面板={diff['defect_panels_added']} 消除超差面板={diff['defect_panels_removed']}")
    lines.append(f"新增缺陷={diff['defect_ids_added']}")
    lines.append(f"消除缺陷={diff['defect_ids_removed']}")
    lines.append(f"改善判定（缺陷项减少）：{diff['improved']}")
    for pd in diff["panel_deltas"]:
        if pd["affine_changed"]:
            lines.append(f"[面板 {pd['panel_id']}] 仿射参数变化")
        for rd in pd["registration_deltas"]:
            lines.append(f"[面板 {pd['panel_id']}] {rd['reg_id']}")
            for key, ch in rd["fields"].items():
                lines.append(f"    {key}: {ch['a']} -> {ch['b']} (Δ {ch['delta']:+.5f})")
        for md in pd["mark_deltas"]:
            lines.append(f"[面板 {pd['panel_id']}] 标记 {md['mark_id']} 残差 "
                         f"{md['a']} -> {md['b']} (Δ {md['delta']:+.4f})")
    return "\n".join(lines)


def cmd_diff(args) -> int:
    cfg = _cfg(args.config)
    wb = Workbench(cfg)
    try:
        diff = wb.diff_versions(int(args.v_a), int(args.v_b))
        print(format_diff(diff))
    except KeyError as exc:
        print(f"版本不存在：{exc}", file=sys.stderr)
        return 2
    finally:
        wb.close()
    return 0


def cmd_ui_smoke(args) -> int:
    from foldbench.ui.app import smoke
    return smoke(_cfg(args.config))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="main.py", description="FoldBench 包装彩盒折痕形变桌面工作台")
    parser.add_argument("--config", help="自定义配置 JSON 路径")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("gui", help="启动桌面界面（默认）")
    sub.add_parser("verify", help="运行验收自检")
    p_gen = sub.add_parser("generate", help="生成确定性样本稿")
    p_gen.add_argument("--out", help="输出目录")
    sub.add_parser("recompute", help="生成样本并全量重算、持久化")
    sub.add_parser("topology", help="输出拓扑 JSON")
    p_diff = sub.add_parser("diff", help="对比两个版本")
    p_diff.add_argument("v_a", help="版本 A id")
    p_diff.add_argument("v_b", help="版本 B id")
    sub.add_parser("ui-smoke", help="界面构建冒烟测试")
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        return cmd_gui(args)
    handlers = {
        "gui": cmd_gui, "verify": cmd_verify, "generate": cmd_generate,
        "recompute": cmd_recompute, "topology": cmd_topology, "diff": cmd_diff,
        "ui-smoke": cmd_ui_smoke,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
