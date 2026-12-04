#!/usr/bin/env python3
"""入口 1：固定种子生成码头回传拓扑声明（本机离线运行）。"""

import argparse
import os
import sys

from ferrynet.generator import DEFAULT_SEED, render_declaration


def main(argv=None):
    parser = argparse.ArgumentParser(description="固定种子生成渡轮回传拓扑声明")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="固定随机种子")
    parser.add_argument(
        "--out",
        default=os.path.join("samples", "topology.seed.decl"),
        help="声明输出路径",
    )
    args = parser.parse_args(argv)

    text, meta = render_declaration(args.seed)
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as handle:
        handle.write(text)

    print(f"已生成拓扑声明：{args.out}")
    print(
        "节点 {node_count} 个，无向链路 {undirected_edge_count} 条"
        "（有向声明 {edge_decl_count} 行），流量 {flow_count} 条，事件 {event_count} 条".format(
            **meta
        )
    )
    print("内嵌割点真值：" + ", ".join(meta["cut_truth"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
