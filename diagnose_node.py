#!/usr/bin/env python3
"""入口 3：输出指定节点的移除影响诊断视图（支持按事件前缀回溯版本）。"""

import argparse
import json
import os
import sys

from ferrynet.parser import parse_declaration, DeclarationError
from ferrynet.diagnose import build_view
from ferrynet.report import render_view


def main(argv=None):
    parser = argparse.ArgumentParser(description="指定节点移除影响诊断视图")
    parser.add_argument("node", help="要诊断的节点标识，例如 R1")
    parser.add_argument(
        "--input",
        default=os.path.join("samples", "topology.seed.decl"),
        help="拓扑声明文件",
    )
    parser.add_argument(
        "--events",
        type=int,
        default=None,
        help="只应用前 N 条事件，用于版本回溯，默认全部应用",
    )
    parser.add_argument(
        "--out",
        default=os.path.join("reports", "diagnostic_view.txt"),
        help="文本视图输出路径",
    )
    parser.add_argument(
        "--json-out",
        default=os.path.join("reports", "diagnostic_view.json"),
        help="JSON 视图输出路径",
    )
    args = parser.parse_args(argv)

    with open(args.input, encoding="utf-8") as handle:
        text = handle.read()
    try:
        topo = parse_declaration(text, source_path=args.input)
    except DeclarationError as exc:
        print(f"解析失败：{exc}", file=sys.stderr)
        return 2

    prefix = len(topo.events) if args.events is None else args.events
    try:
        view = build_view(topo, args.node, event_prefix=prefix)
    except (KeyError, ValueError) as exc:
        print(f"诊断失败：{exc}", file=sys.stderr)
        return 2

    lines = render_view(view)
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    os.makedirs(os.path.dirname(args.json_out) or ".", exist_ok=True)
    with open(args.json_out, "w", encoding="utf-8") as handle:
        json.dump(_jsonable(view), handle, ensure_ascii=False, indent=2)

    print(f"诊断视图（{args.node}，数据版本 {view['data_version']}）：{args.out}")
    print(f"结构化视图：{args.json_out}")
    return 0


def _jsonable(obj):
    if isinstance(obj, tuple):
        return [_jsonable(x) for x in obj]
    if isinstance(obj, list):
        return [_jsonable(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _jsonable(v) for k, v in obj.items()}
    return obj


if __name__ == "__main__":
    sys.exit(main())
