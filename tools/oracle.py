#!/usr/bin/env python3
"""Independent Python reference for the query semantics used by reachctl."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable


def normalize(value: str) -> str:
    return "".join(ch.lower() for ch in value.strip()
                   if ch not in " \t_-:.")


def truthy(value: str) -> bool:
    text = value.strip().lower()
    if text in {"1", "y", "yes", "true", "t", "missing", "是", "缺测", "有", "真"}:
        return True
    if text in {"", "0", "n", "no", "false", "f", "否", "完整", "无", "0.0"}:
        return False
    try:
        return float(text) != 0.0
    except ValueError:
        return False


def positive_weight(value: str) -> bool:
    if not value.strip():
        return True
    try:
        return float(value) > 0.0
    except ValueError:
        return False


def find_column(header: list[str], aliases: Iterable[str]) -> int | None:
    normalized = [normalize(item) for item in header]
    for alias in aliases:
        try:
            return normalized.index(normalize(alias))
        except ValueError:
            continue
    return None


def split_refs(value: str) -> list[str]:
    result: list[str] = []
    token = []
    for ch in value:
        if ch in ",;|[]{}'\"，、 \t":
            if token:
                text = "".join(token).strip()
                if text and text not in {"-", "none", "null", "NULL", "无"}:
                    result.append(text)
                token.clear()
        else:
            token.append(ch)
    if token:
        text = "".join(token).strip()
        if text and text not in {"-", "none", "null", "NULL", "无"}:
            result.append(text)
    return result


@dataclass
class Graph:
    ids: dict[str, int] = field(default_factory=dict)
    names: list[str] = field(default_factory=list)
    declared: list[bool] = field(default_factory=list)
    blocked: list[bool] = field(default_factory=list)
    cyclic: list[bool] = field(default_factory=list)
    edges: list[list[int]] = field(default_factory=list)
    lines: list[int] = field(default_factory=list)

    def intern(self, name: str) -> int:
        found = self.ids.get(name)
        if found is not None:
            return found
        index = len(self.names)
        self.ids[name] = index
        self.names.append(name)
        self.declared.append(False)
        self.blocked.append(False)
        self.cyclic.append(False)
        self.edges.append([])
        self.lines.append(0)
        return index

    def compute_cycles(self) -> None:
        n = len(self.names)
        reverse = [[] for _ in range(n)]
        for u, outgoing in enumerate(self.edges):
            for v in outgoing:
                reverse[v].append(u)
        seen = [False] * n
        finish: list[int] = []
        for root in range(n):
            if seen[root]:
                continue
            seen[root] = True
            stack = [(root, 0)]
            while stack:
                u, cursor = stack[-1]
                if cursor < len(self.edges[u]):
                    v = self.edges[u][cursor]
                    stack[-1] = (u, cursor + 1)
                    if not seen[v]:
                        seen[v] = True
                        stack.append((v, 0))
                else:
                    finish.append(u)
                    stack.pop()
        component = [-1] * n
        component_count = 0
        for root in reversed(finish):
            if component[root] != -1:
                continue
            component[root] = component_count
            stack = [root]
            members = []
            while stack:
                u = stack.pop()
                members.append(u)
                for v in reverse[u]:
                    if component[v] == -1:
                        component[v] = component_count
                        stack.append(v)
            if len(members) > 1 or root in self.edges[root]:
                for member in members:
                    self.cyclic[member] = True
            component_count += 1


def parse_graph(segment_path: Path) -> Graph:
    graph = Graph()
    with segment_path.open(encoding="utf-8", newline="") as source:
        rows = list(csv.reader(source, delimiter="\t"))
    if not rows:
        return graph
    header = [normalize(item) for item in rows[0]]
    id_col = find_column(rows[0], ["segment_id", "segment", "segid", "id",
                                   "segment_code", "区段编号", "区段ID",
                                   "段编号", "区段码"])
    up_col = find_column(rows[0], ["upstream_refs", "upstream",
                                   "upstream_ids", "上游区段引用", "上游引用",
                                   "上游区段"])
    down_col = find_column(rows[0], ["downstream_refs", "downstream",
                                     "downstream_ids", "下游区段引用",
                                     "下游引用", "下游区段"])
    has_header = id_col is not None and up_col is not None and down_col is not None
    if has_header:
        weight_col = find_column(rows[0], ["valid_weight", "valid_sample_weight",
                                           "effective_weight", "weight",
                                           "有效样本权重", "样本权重", "权重"])
        missing_col = find_column(rows[0], ["missing_flag", "missing", "is_missing",
                                            "缺测标记", "缺测"])
        data = rows[1:]
    else:
        id_col, up_col, down_col = 0, 1, 2
        weight_col, missing_col = 3, 4
        data = rows
    edges: set[tuple[int, int]] = set()
    for line_number, row in enumerate(data, start=2 if has_header else 1):
        if id_col >= len(row):
            continue
        name = row[id_col].strip()
        if not name:
            continue
        node = graph.intern(name)
        graph.declared[node] = True
        if not graph.lines[node]:
            graph.lines[node] = line_number
        if weight_col is not None and weight_col < len(row):
            if not positive_weight(row[weight_col]):
                graph.blocked[node] = True
        if missing_col is not None and missing_col < len(row):
            if truthy(row[missing_col]):
                graph.blocked[node] = True
        if up_col < len(row):
            for ref in split_refs(row[up_col]):
                edges.add((graph.intern(ref), node))
        if down_col < len(row):
            for ref in split_refs(row[down_col]):
                edges.add((node, graph.intern(ref)))
    for u, v in sorted(edges):
        graph.edges[u].append(v)
    graph.compute_cycles()
    return graph


def query(graph: Graph, source_name: str, target_name: str) -> tuple[str, str]:
    source = graph.ids.get(source_name)
    target = graph.ids.get(target_name)
    if source is None or not graph.declared[source]:
        return "invalid", "unknown_source"
    if target is None or not graph.declared[target]:
        return "invalid", "unknown_target"
    if graph.cyclic[source]:
        return "invalid", "source_on_cycle"
    if graph.cyclic[target]:
        return "invalid", "target_on_cycle"
    if graph.blocked[source]:
        return "unreachable", "source_blocked"
    if graph.blocked[target]:
        return "unreachable", "target_blocked"
    if source == target:
        return "reachable", "same_usable_segment"
    seen = {source}
    queue = deque([source])
    while queue:
        current = queue.popleft()
        for neighbor in graph.edges[current]:
            if graph.blocked[neighbor] or graph.cyclic[neighbor]:
                continue
            if neighbor == target:
                return "reachable", "active_path"
            if neighbor not in seen:
                seen.add(neighbor)
                queue.append(neighbor)
    return "unreachable", "no_active_path"


def iter_query_files(inputs: list[Path]) -> Iterable[Path]:
    for item in inputs:
        if item.is_dir():
            yield from sorted(path for path in item.iterdir() if path.is_file())
        else:
            yield item


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--segments", type=Path, required=True)
    parser.add_argument("--query", type=Path, action="append", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--summary", type=Path)
    args = parser.parse_args()

    graph = parse_graph(args.segments)
    counts = {"queries": 0, "reachable": 0, "unreachable": 0, "invalid": 0}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output, delimiter="\t", lineterminator="\n")
        writer.writerow(["batch", "query_line", "source", "target",
                         "verdict", "reason"])
        for path in iter_query_files(args.query):
            with path.open(encoding="utf-8", newline="") as source:
                for line_number, raw in enumerate(source, start=1):
                    text = raw.rstrip("\r\n")
                    fields = text.split("\t")
                    if line_number == 1 and len(fields) >= 2:
                        first = normalize(fields[0])
                        second = normalize(fields[1])
                        if first in {"source", "start", "from", "起点", "起始区段",
                                     "源区段", "上游区段"} and second in {
                                         "target", "end", "to", "终点",
                                         "结束区段", "目标区段", "下游区段"}:
                            continue
                    counts["queries"] += 1
                    if len(fields) != 2 or not fields[0].strip() or not fields[1].strip():
                        verdict, reason = "invalid", "malformed_query"
                        source_name = fields[0].strip() if fields else ""
                        target_name = fields[1].strip() if len(fields) > 1 else ""
                    else:
                        source_name = fields[0].strip()
                        target_name = fields[1].strip()
                        verdict, reason = query(graph, source_name, target_name)
                    counts[verdict] += 1
                    writer.writerow([path.name, line_number, source_name,
                                     target_name, verdict, reason])
    summary = {
        **counts,
        "graph_nodes": len(graph.names),
        "cyclic_nodes": sum(graph.cyclic),
    }
    if args.summary:
        args.summary.write_text(json.dumps(summary, ensure_ascii=False) + "\n",
                                encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
