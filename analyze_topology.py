#!/usr/bin/env python3
"""入口 2：解析拓扑声明并执行全量割点/带宽/路由/加固/事件分析。"""

import argparse
import json
import os
import sys

from ferrynet.parser import parse_declaration, DeclarationError
from ferrynet.analysis import full_evaluation, verify_truth
from ferrynet.hardening import hardening_plan
from ferrynet.events import replay_events
from ferrynet.diagnose import build_view
from ferrynet import report


def main(argv=None):
    parser = argparse.ArgumentParser(description="渡轮回传拓扑离线分析组件")
    parser.add_argument(
        "--input",
        default=os.path.join("samples", "topology.seed.decl"),
        help="拓扑声明文件",
    )
    parser.add_argument(
        "--report-out",
        default=os.path.join("reports", "analysis_report.txt"),
        help="人读报告输出路径",
    )
    parser.add_argument(
        "--json-out",
        default=os.path.join("reports", "analysis_report.json"),
        help="结构化 JSON 输出路径",
    )
    parser.add_argument(
        "--view-node",
        default=None,
        help="可选：同时输出指定节点的移除影响诊断视图",
    )
    parser.add_argument(
        "--view-out",
        default=os.path.join("reports", "diagnostic_view.txt"),
        help="可选诊断视图文本输出路径",
    )
    args = parser.parse_args(argv)

    with open(args.input, encoding="utf-8") as handle:
        text = handle.read()
    try:
        topo = parse_declaration(text, source_path=args.input)
    except DeclarationError as exc:
        print(f"解析失败：{exc}", file=sys.stderr)
        return 2

    evaluation = full_evaluation(topo)
    truth_check = verify_truth(topo, evaluation)
    plan = hardening_plan(topo, evaluation)
    event_records = replay_events(topo)

    lines = []
    lines.extend(report.render_parser_section(topo))
    lines.extend(report.render_cut_section(topo, evaluation, truth_check))
    lines.extend(report.render_bandwidth_section(topo, evaluation))
    lines.extend(report.render_routes_section(topo, evaluation))
    lines.extend(report.render_hardening_section(topo, plan))
    lines.extend(report.render_event_section(event_records))

    view = None
    if args.view_node:
        view = build_view(topo, args.view_node)
        lines.extend(report.render_view(view))

    os.makedirs(os.path.dirname(args.report_out) or ".", exist_ok=True)
    with open(args.report_out, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")

    payload = {
        "declaration": {
            "version": topo.decl_version,
            "seed": topo.seed,
            "source": topo.source_path,
            "node_count": len(topo.nodes),
            "edge_count": len(topo.edges),
            "warnings": topo.warnings,
        },
        "evaluation": _jsonable(evaluation),
        "truth_check": truth_check,
        "hardening": _jsonable(plan),
        "event_replay": _jsonable(event_records),
    }
    if view is not None:
        payload["diagnostic_view"] = _jsonable(view)
    os.makedirs(os.path.dirname(args.json_out) or ".", exist_ok=True)
    with open(args.json_out, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)

    print(f"人读报告：{args.report_out}")
    print(f"结构化报告：{args.json_out}")
    if not truth_check["all_pass"] or evaluation["cross_check_mismatches"]:
        print("校验存在失败项，请检查报告。", file=sys.stderr)
        return 1
    inconsistent = [r for r in event_records if not r["reconciliation"]["consistent"]]
    if inconsistent:
        print("增量/全量对账存在分歧。", file=sys.stderr)
        return 1
    print("割点真值核对、DSU/BFS 交叉比对、增量/全量对账全部通过。")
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
