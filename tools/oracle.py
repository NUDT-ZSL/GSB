#!/usr/bin/env python3
"""人工标注参考实现：独立于 C++ 内核，按 DESIGN.md 的同一规则求值。

输入语料行格式：
  P|pid|difficulty=..|width=..|depth=..|horizon=n
  N|id|enc|depth|side|normal
  N|id|enc|depth|side|terminal|win|loss|draw
  N|id|enc|depth|side|cutoff|win|loss|draw
  M|pid|san|child
  END

输出标注行格式见 DESIGN.md 第 6 节。
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from typing import Optional

LOSS, DRAW, WIN = 0, 1, 2
VALUE_NAME = {LOSS: "loss", DRAW: "draw", WIN: "win"}


@dataclass
class Move:
    san: str
    child: str
    cycle: bool = False
    cval: int = DRAW
    cdist: int = 0
    ccut: int = 0
    reason: str = "best_kept"
    incalc: int = 0


@dataclass
class Node:
    nid: str
    enc: str
    depth: int
    side: int
    kind: str
    fixed: int = DRAW
    moves: list[Move] = field(default_factory=list)


@dataclass
class Problem:
    pid: str
    difficulty: str
    width: str
    depth_tier: str
    horizon: int
    nodes: dict[str, Node] = field(default_factory=dict)
    order: list[str] = field(default_factory=list)


def parse_corpus(path: str):
    problems: list[Problem] = []
    cur: Optional[Problem] = None
    with open(path, "r", encoding="utf-8") as fh:
        for raw in fh:
            t = raw.rstrip("\n").split("|")
            if t[0] == "P":
                kv = dict(x.split("=", 1) for x in t[2:])
                cur = Problem(
                    pid=t[1],
                    difficulty=kv["difficulty"],
                    width=kv["width"],
                    depth_tier=kv["depth"],
                    horizon=int(kv["horizon"]),
                )
                problems.append(cur)
            elif t[0] == "N":
                assert cur is not None
                kind = t[5]
                fixed = {"win": WIN, "loss": LOSS, "draw": DRAW}[t[6]] if kind != "normal" else DRAW
                node = Node(t[1], t[2], int(t[3]), int(t[4]), kind, fixed)
                cur.nodes[node.nid] = node
                cur.order.append(node.nid)
            elif t[0] == "M":
                assert cur is not None
                cur.nodes[t[1]].moves.append(Move(t[2], t[3]))
            elif t[0] == "END":
                continue
    return problems


def evaluate(problem: Problem):
    color = {nid: 0 for nid in problem.order}  # 0 白 1 灰 2 黑
    result: dict[str, tuple[int, int, int]] = {}

    def best(side: int, acc: int, child: int) -> int:
        return max(acc, child) if side == 0 else min(acc, child)

    def neutral(side: int) -> int:
        return LOSS if side == 0 else WIN

    for root in problem.order:
        if color[root] != 0:
            continue
        stack = [root]
        color[root] = 1
        edge = {root: 0}
        while stack:
            u = stack[-1]
            node = problem.nodes[u]
            if node.kind != "normal":
                result[u] = (node.fixed, 0, 1 if node.kind == "cutoff" else 0)
                color[u] = 2
                stack.pop()
                continue
            if edge[u] < len(node.moves):
                mv = node.moves[edge[u]]
                v = mv.child
                if color[v] == 0:
                    color[v] = 1
                    edge[v] = 0
                    stack.append(v)
                elif color[v] == 1:
                    mv.cycle = True
                    mv.cval, mv.cdist, mv.ccut = DRAW, 0, 0
                    edge[u] += 1
                else:
                    mv.cval, mv.cdist, mv.ccut = result[v]
                    edge[u] += 1
                continue

            if not node.moves:
                val, dist, cut = DRAW, 0, 0
            else:
                val = neutral(node.side)
                for mv in node.moves:
                    val = best(node.side, val, mv.cval)
                forcing = (node.side == 0 and val == WIN) or (
                    node.side == 1 and val == LOSS
                )
                best_dists = [mv.cdist for mv in node.moves if mv.cval == val]
                dist = 1 + (min(best_dists) if forcing else max(best_dists))
                cut = 0
                for mv in node.moves:
                    if mv.cval == val:
                        cut |= mv.ccut

                for i, mv in enumerate(node.moves):
                    child_node = problem.nodes[mv.child]
                    if mv.cycle:
                        mv.reason = "cycle"
                    elif child_node.kind == "cutoff":
                        mv.reason = "cutoff_stop"
                    else:
                        duplicate = any(
                            earlier.child == mv.child for earlier in node.moves[:i]
                        )
                        if duplicate:
                            mv.reason = "duplicate"
                        elif mv.cval != val:
                            mv.reason = "inferior"
                        else:
                            mv.reason = "best_kept"
                    mv.incalc = 1 if mv.reason == "best_kept" else 0
            result[u] = (val, dist, cut)
            color[u] = 2
            stack.pop()

    # 终局/截止挂载着法：不展开理由优先。
    for nid in problem.order:
        node = problem.nodes[nid]
        if node.kind == "normal":
            continue
        reason = (
            "not_expanded_terminal"
            if node.kind == "terminal"
            else "not_expanded_cutoff"
        )
        for mv in node.moves:
            mv.reason = reason
            mv.incalc = 0
    return result


def render(problem: Problem, result) -> str:
    lines = [
        f"#meta|{problem.pid}|difficulty={problem.difficulty}|width={problem.width}"
        f"|depth={problem.depth_tier}|horizon={problem.horizon}"
        f"|size={len(problem.nodes)}"
    ]
    for nid in problem.order:
        node = problem.nodes[nid]
        val, dist, cut = result[nid]
        lines.append(
            f"{node.nid}|{node.enc}|node|verdict={VALUE_NAME[val]}"
            f"|dist={dist}|cutoff={cut}"
        )
        for mv in node.moves:
            child = problem.nodes[mv.child]
            first = child.nid if mv.reason != "best_kept" else ""
            lines.append(
                f"{node.nid}|{node.enc}|{mv.san}|move|reason={mv.reason}"
                f"|first={first}|incalc={mv.incalc}|child={child.enc}"
                f"|cverdict={VALUE_NAME[mv.cval]}|cdist={mv.cdist}"
                f"|ccutoff={mv.ccut}"
            )
    lines.append("END")
    return "\n".join(lines) + "\n"


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: oracle.py corpus.txt annotations.txt", file=sys.stderr)
        return 2
    problems = parse_corpus(sys.argv[1])
    with open(sys.argv[2], "w", encoding="utf-8") as out:
        for problem in problems:
            result = evaluate(problem)
            out.write(render(problem, result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
