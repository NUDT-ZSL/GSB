"""依赖拓扑：四类业务服务与共享底座，边方向为“调用方 -> 被依赖方（上游）”。"""

from collections import deque


# 服务声明：service_id -> 名称 / 接口 / 归属业务域（多域即冲突素材）。
SERVICES = {
    "exam-api": {"name": "考试网关", "interfaces": ["/submit", "/status", "/authproxy"],
                 "domains": ["exam"]},
    "exam-engine": {"name": "考试判分引擎", "interfaces": ["/grade", "/rules"],
                    "domains": ["exam"]},
    "live-gw": {"name": "直播网关", "interfaces": ["/push", "/rtc"], "domains": ["live"]},
    "live-media": {"name": "直播媒体服务", "interfaces": ["/stream", "/transcode"],
                   "domains": ["live"]},
    "hw-api": {"name": "作业网关", "interfaces": ["/upload", "/list"],
               "domains": ["homework"]},
    "hw-store": {"name": "作业存储服务", "interfaces": ["/write", "/object"],
                 "domains": ["homework"]},
    "vod-api": {"name": "回放网关", "interfaces": ["/play", "/list"], "domains": ["vod"]},
    "vod-cdn": {"name": "回放CDN", "interfaces": ["/edge", "/cache"], "domains": ["vod"]},
    "auth": {"name": "认证服务", "interfaces": ["/login", "/token"], "domains": []},
    "cache": {"name": "缓存服务", "interfaces": ["/get", "/set"], "domains": []},
    "mq": {"name": "消息队列", "interfaces": ["/publish", "/consume"], "domains": []},
    "db": {"name": "数据库", "interfaces": ["/query", "/tx"], "domains": []},
    "cfg": {"name": "配置中心", "interfaces": ["/get", "/watch"], "domains": []},
    # 同时被多个业务域声明，归一化阶段必须报“多业务域冲突”。
    "shared-bus": {"name": "共享总线", "interfaces": ["/route", "/fanout"],
                   "domains": ["shared", "exam", "vod"]},
    # 拓扑中不存在归属信息，归一化阶段必须报“归属缺失”。
    "unknown-svc": {"name": "未注册服务", "interfaces": ["/mystery"], "domains": [],
                    "shared_base": False},
}

# 无业务域声明但属于平台共享基础设施的服务。
SHARED_BASE_SERVICES = {"auth", "cache", "mq", "db", "cfg"}

# 有向依赖边：调用方 -> 被依赖方（上游方向）。
EDGES = [
    ("exam-api", "exam-engine"),
    ("exam-engine", "auth"),
    ("exam-engine", "mq"),
    ("exam-engine", "db"),
    ("exam-engine", "cfg"),
    ("live-gw", "live-media"),
    ("live-media", "auth"),
    ("live-media", "cache"),
    ("live-media", "mq"),
    ("hw-api", "hw-store"),
    ("hw-api", "auth"),
    ("hw-store", "db"),
    ("hw-store", "auth"),
    ("vod-api", "vod-cdn"),
    ("vod-cdn", "auth"),
    ("vod-cdn", "cache"),
    ("auth", "db"),
    ("cache", "db"),
    ("mq", "db"),
    ("cfg", "db"),
    ("shared-bus", "mq"),
    ("shared-bus", "db"),
]


def build_topology():
    """构造拓扑并预计算邻接、上下游闭包与有向最短路径表。"""
    adjacency = {svc: [] for svc in SERVICES}
    reverse = {svc: [] for svc in SERVICES}
    for caller, callee in EDGES:
        adjacency[caller].append(callee)
        reverse[callee].append(caller)
    for neighbors in adjacency.values():
        neighbors.sort()
    for neighbors in reverse.values():
        neighbors.sort()

    shortest = {}
    paths = {}
    for source in SERVICES:
        dist, parent = _bfs(source, adjacency)
        shortest[source] = dist
        for target, distance in dist.items():
            paths[(source, target)] = _reconstruct(parent, source, target)

    upstream = {svc: sorted(_closure(svc, adjacency)) for svc in SERVICES}
    downstream = {svc: sorted(_closure(svc, reverse)) for svc in SERVICES}

    return {
        "services": SERVICES,
        "edges": [list(edge) for edge in EDGES],
        "adjacency": adjacency,
        "reverse": reverse,
        "shortest": shortest,
        "paths": paths,
        "upstream": upstream,
        "downstream": downstream,
    }


def _bfs(source, adjacency):
    dist = {source: 0}
    parent = {source: None}
    queue = deque([source])
    while queue:
        node = queue.popleft()
        for nxt in adjacency[node]:
            if nxt not in dist:
                dist[nxt] = dist[node] + 1
                parent[nxt] = node
                queue.append(nxt)
    return dist, parent


def _reconstruct(parent, source, target):
    chain = [target]
    node = target
    while node != source:
        node = parent[node]
        chain.append(node)
    chain.reverse()
    return chain


def _closure(source, adjacency):
    seen = {source}
    queue = deque([source])
    while queue:
        node = queue.popleft()
        for nxt in adjacency[node]:
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return seen


def directed_path(topo, source, target):
    """返回 source->target 的有向最短路径（含两端），不可达返回 None。"""
    return topo["paths"].get((source, target))


def topology_distance(topo, service_a, service_b):
    """有向可达距离：任一方向可达即返回最短跳数，互不可达返回 None。"""
    if service_a not in SERVICES or service_b not in SERVICES:
        return None
    if service_a == service_b:
        return 0
    d_ab = topo["shortest"][service_a].get(service_b)
    d_ba = topo["shortest"][service_b].get(service_a)
    candidates = [d for d in (d_ab, d_ba) if d is not None]
    return min(candidates) if candidates else None
