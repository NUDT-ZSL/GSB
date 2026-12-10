#!/usr/bin/env python3
"""生成残局着法树语料。每题标注难度档、宽度档与深度档（需求 7）。

宽度档：narrow(2 叉) / wide(64 叉)
深度档：shallow(4 层) / deep(64 层)
难度档：A(基础) / B(截止边缘) / C(重复与环)
"""

from __future__ import annotations

import argparse
import random
from dataclasses import dataclass


@dataclass
class GenNode:
    nid: str
    enc: str
    depth: int
    side: int
    kind: str = "normal"
    fixed: str = "draw"


class ProblemBuilder:
    def __init__(self, pid: str, difficulty: str, width: str, depth_tier: str,
                 horizon: int):
        self.pid = pid
        self.difficulty = difficulty
        self.width = width
        self.depth_tier = depth_tier
        self.horizon = horizon
        self.nodes: list[GenNode] = []
        self.edges: list[tuple[str, str, str]] = []
        self._seq = 0

    def add(self, depth: int, side: int, kind: str = "normal",
            fixed: str = "draw") -> GenNode:
        self._seq += 1
        nid = f"{self.pid}_n{self._seq:05d}"
        node = GenNode(nid, f"enc:{nid}", depth, side, kind, fixed)
        self.nodes.append(node)
        return node

    def edge(self, parent: GenNode, san: str, child: GenNode) -> None:
        self.edges.append((parent.nid, san, child.nid))

    def header(self) -> str:
        return (
            f"P|{self.pid}|difficulty={self.difficulty}|width={self.width}"
            f"|depth={self.depth_tier}|horizon={self.horizon}"
        )

    def lines(self) -> list[str]:
        out = [self.header()]
        for n in self.nodes:
            if n.kind == "normal":
                out.append(
                    f"N|{n.nid}|{n.enc}|{n.depth}|{n.side}|normal"
                )
            else:
                out.append(
                    f"N|{n.nid}|{n.enc}|{n.depth}|{n.side}|{n.kind}|{n.fixed}"
                )
        for pid, san, child in self.edges:
            out.append(f"M|{pid}|{san}|{child}")
        out.append("END")
        return out


WIDTH_BRANCHES = {"narrow": 2, "wide": 64}
DEPTH_LAYERS = {"shallow": 4, "deep": 64}


# 每层节点池容量保持小而共享，避免指数爆炸；极宽由节点出边数体现，
# 边在层内节点间回链，天然产生重复局面回传。
LAYER_POOL = {"narrow": 2, "wide": 8}


def build_tree(b: ProblemBuilder, rng: random.Random, branch: int,
               layers: int, edge_cutoff: bool) -> None:
    """分层 DAG：每层一个有限节点池，父节点向整层出边，层间共享子局面。"""
    pool_size = LAYER_POOL[b.width]
    root = b.add(0, 0)
    prev_layer = [root]
    for layer in range(1, layers + 1):
        side = layer % 2
        is_leaf = layer == layers
        current: list[GenNode] = []
        for slot in range(pool_size):
            if is_leaf:
                # 叶子层即截止边缘（depth==horizon）。难度 B 混合 cutoff 与
                # terminal，使部分节点的最佳结论依赖前端截止评估，
                # 真正考验“裁剪不得翻转胜负判定”。
                if edge_cutoff and slot % 2 == 0:
                    kind, fixed = "terminal", rng.choice(
                        ["win", "loss", "draw"])
                else:
                    kind, fixed = "cutoff", rng.choice(
                        ["win", "loss", "draw"])
            else:
                kind, fixed = "terminal", rng.choice(["win", "loss", "draw"])
            if not is_leaf:
                kind, fixed = "normal", "draw"
            current.append(b.add(layer, side, kind, fixed))

        # 每个上层节点出 branch 条边，子节点在本层池中按确定性轮转选取，
        # 极宽题目由此出现大量重复局面回传。
        for pi, parent in enumerate(prev_layer):
            # 根层保留完整极宽出边；后续层限制出边数以控制语料总量，
            # 同时通过取模回链保持重复局面形态。
            fanout = branch if layer == 1 else min(branch, pool_size * 2)
            for k in range(fanout):
                child = current[(pi * fanout + k) % pool_size]
                b.edge(parent, f"m{k:02d}", child)
        prev_layer = [n for n in current if n.kind == "normal"]
        if not prev_layer:
            break


def build_edge_corpus() -> list[ProblemBuilder]:
    """手工边界题：空候选、单着法、全同值、重复、回环、截止挂载子树。"""
    problems: list[ProblemBuilder] = []

    b = ProblemBuilder("edge_empty", "A", "narrow", "shallow", 4)
    b.add(0, 0)
    problems.append(b)

    b = ProblemBuilder("edge_single", "A", "narrow", "shallow", 4)
    r = b.add(0, 0)
    t = b.add(1, 1, "terminal", "win")
    b.edge(r, "only", t)
    problems.append(b)

    b = ProblemBuilder("edge_tie", "A", "wide", "shallow", 4)
    r = b.add(0, 0)
    for k in range(8):
        t = b.add(1, 1, "terminal", "draw")
        b.edge(r, f"tie{k}", t)
    problems.append(b)

    b = ProblemBuilder("edge_duplicate", "C", "narrow", "shallow", 4)
    r = b.add(0, 0)
    shared = b.add(1, 1, "terminal", "win")
    b.edge(r, "first", shared)
    b.edge(r, "dup", shared)
    problems.append(b)

    b = ProblemBuilder("edge_cycle", "C", "narrow", "deep", 6)
    a = b.add(0, 0)
    c = b.add(1, 1)
    d = b.add(2, 0, "terminal", "draw")
    b.edge(a, "down", c)
    b.edge(c, "back", a)
    b.edge(c, "exit", d)
    problems.append(b)

    b = ProblemBuilder("edge_cutoff_mounted", "B", "narrow", "shallow", 2)
    r = b.add(0, 0)
    cut = b.add(1, 1, "cutoff", "win")
    mounted = b.add(2, 0, "terminal", "loss")
    b.edge(r, "to_cut", cut)
    b.edge(cut, "mounted_unexpanded", mounted)
    problems.append(b)

    # DAG 共享：同一子树被多个父节点引用。
    b = ProblemBuilder("edge_dag", "C", "narrow", "shallow", 4)
    r = b.add(0, 0)
    x = b.add(1, 1)
    y = b.add(1, 1)
    shared = b.add(2, 0, "terminal", "draw")
    b.edge(r, "lx", x)
    b.edge(r, "ry", y)
    b.edge(x, "sx", shared)
    b.edge(y, "sy", shared)
    problems.append(b)

    return problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--per-cell", type=int, default=200,
                    help="每个 宽度x深度 档位组合的题目数")
    ap.add_argument("--seed", type=int, default=20261210)
    args = ap.parse_args()
    rng = random.Random(args.seed)

    builders = build_edge_corpus()
    pid_seq = 0
    for difficulty, edge_cutoff in (("A", False), ("B", True)):
        for width in ("narrow", "wide"):
            for depth_tier in ("shallow", "deep"):
                branch = WIDTH_BRANCHES[width]
                layers = DEPTH_LAYERS[depth_tier]
                horizon = layers
                for _ in range(args.per_cell):
                    pid_seq += 1
                    pid = f"p{pid_seq:05d}"
                    b = ProblemBuilder(pid, difficulty, width, depth_tier,
                                       horizon)
                    build_tree(b, rng, branch, layers, edge_cutoff)
                    builders.append(b)

    with open(args.out, "w", encoding="utf-8") as fh:
        for b in builders:
            fh.write("\n".join(b.lines()) + "\n")
    total_nodes = sum(len(b.nodes) for b in builders)
    total_edges = sum(len(b.edges) for b in builders)
    print(
        f"generated problems={len(builders)} nodes={total_nodes} "
        f"moves={total_edges} -> {args.out}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
