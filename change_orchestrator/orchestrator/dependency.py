"""服务依赖登记表：服务目录、有向依赖、传递闭包与环检测。

登记表约定（samples 与生成器均按此写出）：

.. code-block:: json
    {
      "services": [{"service_id": "svc_order", "name": "订单服务", "owner_team": "team-order"}],
      "dependencies": [
        {"downstream": "svc_trade", "upstream": "svc_order", "relation": "depends_on"}
      ]
    }

方向语义：``downstream`` 服务运行时依赖 ``upstream`` 服务
（边 downstream -> upstream）。因此同一窗口内，影响 upstream 服务的变更
必须先于影响 downstream 服务的变更执行。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ServiceInfo:
    service_id: str
    name: str = ""
    owner_team: str = ""
    source: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"service_id": self.service_id, "name": self.name,
                "owner_team": self.owner_team, "source": self.source}


@dataclass
class DependencyEdge:
    downstream: str
    upstream: str
    relation: str = "depends_on"
    source: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"downstream": self.downstream, "upstream": self.upstream,
                "relation": self.relation, "source": self.source}


class ServiceDependencyGraph:
    """服务依赖图（边指向被依赖的上游服务）。"""

    def __init__(self, doc: dict[str, Any], source_file: str = "dependencies.json"):
        self.source_file = source_file
        self.services: dict[str, ServiceInfo] = {}
        self.edges: list[DependencyEdge] = []
        # adjacency[downstream] = 直接上游集合
        self.adj: dict[str, set[str]] = {}
        self.missing_endpoints: list[dict[str, Any]] = []
        self._parse(doc)
        self.closure: dict[str, set[str]] = {sid: set() for sid in self.services}
        self.cycles: list[list[str]] = []
        self._build_closure_and_cycles()

    def _parse(self, doc: dict[str, Any]) -> None:
        services = doc.get("services", []) or []
        for idx, svc in enumerate(services):
            if isinstance(svc, str):
                sid = svc
                info = ServiceInfo(sid, source=f"{self.source_file}:services[{idx}]")
            else:
                sid = str(svc.get("service_id") or svc.get("id") or "").strip()
                if not sid:
                    continue
                info = ServiceInfo(
                    service_id=sid,
                    name=str(svc.get("name", "")),
                    owner_team=str(svc.get("owner_team", svc.get("team", ""))),
                    source=f"{self.source_file}:services[{idx}].service_id",
                )
            self.services[sid] = info
            self.adj.setdefault(sid, set())

        deps = doc.get("dependencies", []) or []
        for idx, dep in enumerate(deps):
            if not isinstance(dep, dict):
                continue
            downstream = str(
                dep.get("downstream") or dep.get("dependent") or dep.get("from") or ""
            ).strip()
            upstream = str(
                dep.get("upstream") or dep.get("dependency") or dep.get("to") or ""
            ).strip()
            relation = str(dep.get("relation", "depends_on"))
            source = f"{self.source_file}:dependencies[{idx}]"
            if not downstream or not upstream:
                self.missing_endpoints.append(
                    {"index": idx, "source": source, "raw": dep,
                     "error": "dependency_edge_missing_endpoint"}
                )
                continue
            edge = DependencyEdge(downstream, upstream, relation, source)
            self.edges.append(edge)
            self.adj.setdefault(downstream, set()).add(upstream)
            # 边端点即使未登记到 services 目录也保留，便于引用核对
            self.services.setdefault(
                downstream, ServiceInfo(downstream, source=source)
            )
            self.services.setdefault(
                upstream, ServiceInfo(upstream, source=source)
            )

    def _build_closure_and_cycles(self) -> None:
        # 传递闭包：对每个节点做 DFS，收集全部可达上游
        for start in self.adj:
            seen: set[str] = set()
            stack = list(self.adj.get(start, ()))
            while stack:
                node = stack.pop()
                if node in seen:
                    continue
                seen.add(node)
                stack.extend(self.adj.get(node, ()))
            self.closure[start] = seen

        # 环检测（Kahn 分层，输出一个环上节点序列）
        # 图方向 down -> up；计算入度（指向该节点的边数）用于 Kahn
        indegree = {sid: 0 for sid in self.adj}
        for down, ups in self.adj.items():
            indegree.setdefault(down, indegree.get(down, 0))
            for up in ups:
                indegree[up] = indegree.get(up, 0) + 1
        queue = deque(sorted(sid for sid, deg in indegree.items() if deg == 0))
        removed: set[str] = set()
        while queue:
            node = queue.popleft()
            removed.add(node)
            for up in self.adj.get(node, ()):
                indegree[up] -= 1
                if indegree[up] == 0:
                    queue.append(up)
        cyclic_nodes = [sid for sid in self.adj if sid not in removed]
        if cyclic_nodes:
            self.cycles.append(sorted(cyclic_nodes))

    def is_known_service(self, service_id: str) -> bool:
        return service_id in self.services

    def upstream_closure(self, service_id: str) -> set[str]:
        return self.closure.get(service_id, set())

    def relation(self, service_a: str, service_b: str) -> dict[str, Any] | None:
        """返回两个服务间的依赖关系证据。

        若 b 是 a 的（传递）上游，返回 {"upstream": b, "downstream": a,
        "path": [a, ..., b], "indirect": bool}；反向同理。
        同一服务返回 None（由同服务冲突规则处理）。
        """
        if service_a == service_b:
            return None
        if service_b in self.closure.get(service_a, set()):
            path = self.shortest_path(service_a, service_b)
            return {
                "downstream": service_a,
                "upstream": service_b,
                "direction": "b_upstream_of_a",
                "path": path,
                "indirect": len(path) > 2,
                "basis_sources": [
                    e.source for e in self.edges
                    if e.downstream == path[0] and e.upstream == path[1]
                ] or [self.source_file],
            }
        if service_a in self.closure.get(service_b, set()):
            path = self.shortest_path(service_b, service_a)
            return {
                "downstream": service_b,
                "upstream": service_a,
                "direction": "a_upstream_of_b",
                "path": path,
                "indirect": len(path) > 2,
                "basis_sources": [self.source_file],
            }
        return None

    def shortest_path(self, downstream: str, upstream: str) -> list[str]:
        """BFS 求 downstream -> upstream 的最短依赖路径（含两端）。"""
        if downstream == upstream:
            return [downstream]
        prev: dict[str, str | None] = {downstream: None}
        queue = deque([downstream])
        while queue:
            node = queue.popleft()
            for nxt in sorted(self.adj.get(node, ())):
                if nxt in prev:
                    continue
                prev[nxt] = node
                if nxt == upstream:
                    path = [nxt]
                    cur = node
                    while cur is not None:
                        path.append(cur)
                        cur = prev[cur]
                    return list(reversed(path))
                queue.append(nxt)
        return [downstream, upstream]

    def to_dict(self) -> dict[str, Any]:
        return {
            "services": [s.to_dict() for s in self.services.values()],
            "dependencies": [e.to_dict() for e in self.edges],
            "dependency_cycles": self.cycles,
            "missing_endpoints": self.missing_endpoints,
        }
