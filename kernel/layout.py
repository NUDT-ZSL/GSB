"""路径连通约束下的分区布局生成。

分区 = 可通行带的四邻域连通分量，分区边界天然落在可通行带上。
每个景点须与至少一个入口同区，否则抛 E_LAYOUT 并列出隔离它的全部禁建区块。
"""

from .errors import KernelError
from .rules import is_forbidden, is_passable


class _UnionFind:
    def __init__(self):
        self.parent = {}

    def find(self, item):
        parent = self.parent
        root = item
        while parent[root] != root:
            root = parent[root]
        while parent[item] != root:
            parent[item], item = root, parent[item]
        return root

    def add(self, item):
        if item not in self.parent:
            self.parent[item] = item

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            if rb < ra:
                ra, rb = rb, ra
            self.parent[rb] = ra


def _passable_components(scene):
    """返回 (zone_of_block, zones)，zones 为 {zone_id: [block_id, ...]}（排序、确定性）。"""
    uf = _UnionFind()
    for bid in sorted(scene.blocks):
        block = scene.blocks[bid]
        if is_passable(block, scene.rules):
            uf.add(bid)
    for bid in sorted(scene.blocks):
        block = scene.blocks[bid]
        if not is_passable(block, scene.rules):
            continue
        for nb in scene.neighbors4(block):
            if is_passable(nb, scene.rules):
                uf.union(bid, nb.block_id)
    groups = {}
    for bid in sorted(uf.parent):
        groups.setdefault(uf.find(bid), []).append(bid)
    ordered = sorted(groups.values(), key=lambda members: members[0])
    zones = {}
    zone_of = {}
    for idx, members in enumerate(ordered, start=1):
        zid = "Z%d" % idx
        zones[zid] = members
        for bid in members:
            zone_of[bid] = zid
    return zone_of, zones


def _forbidden_ring(scene, member_ids):
    """与给定区块集合四邻接的全部禁建区块编号（排序去重）。"""
    members = set(member_ids)
    ring = set()
    for bid in member_ids:
        block = scene.blocks[bid]
        for nb in scene.neighbors4(block):
            if nb.block_id not in members and is_forbidden(nb, scene.rules):
                ring.add(nb.block_id)
    return sorted(ring)


def generate_layout(scene):
    """生成分区布局；任一景点被所有入口隔离时抛 E_LAYOUT。"""
    zone_of, zones = _passable_components(scene)
    entrance_zone = {eid: zone_of.get(bid) for eid, bid in sorted(scene.entrances.items())}
    zones_with_entrance = {z for z in entrance_zone.values() if z is not None}

    spot_zone = {}
    isolated = []
    for sid in sorted(scene.spots):
        bid = scene.spots[sid]
        block = scene.blocks[bid]
        if not is_passable(block, scene.rules):
            blockers = _forbidden_ring(scene, [bid])
            if is_forbidden(block, scene.rules):
                blockers = sorted(set(blockers) | {bid})
            isolated.append((sid, blockers))
            continue
        zid = zone_of[bid]
        spot_zone[sid] = zid
        if zid not in zones_with_entrance:
            isolated.append((sid, _forbidden_ring(scene, zones[zid])))

    if isolated:
        details = {}
        names = []
        for sid, blockers in isolated:
            names.append(sid)
            details["spot %s 的隔离禁建区块" % sid] = ",".join(blockers) or "(无)"
        raise KernelError(
            "E_LAYOUT",
            "景点被禁建带与坡向规则隔离，无法与任何入口连通: %s" % ",".join(names),
            details,
        )

    return {
        "zones": zones,
        "spot_zone": spot_zone,
        "entrance_zone": entrance_zone,
    }
