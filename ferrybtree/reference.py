"""独立参考 B+Tree 实现。

本模块与 ``ferrybtree.btree`` 没有代码复用：使用独立的 ``RefNode``、页号前缀
``R`` 与各自的分裂/再平衡流程；仅共享 ``BTreeConfig`` 的结构策略参数
（容量、填充因子、分裂落点、借用/合并优先级），从而作为逐操作结构对账的
独立基线。查询结果与叶链顺序同样由本实现自行计算。
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from typing import Any

from .btree import BTreeConfig, Key


class RefNode:
    __slots__ = (
        "rid",
        "is_leaf",
        "keys",
        "serials",
        "children",
        "parent",
        "prev",
        "next",
        "dead",
    )

    def __init__(self, rid: str, is_leaf: bool) -> None:
        self.rid = rid
        self.is_leaf = is_leaf
        self.keys: list[Key] = []
        self.serials: list[str] = []
        self.children: list[str] = []
        self.parent: str | None = None
        self.prev: str | None = None
        self.next: str | None = None
        self.dead = False


class ReferenceBTree:
    def __init__(self, config: BTreeConfig | None = None) -> None:
        self.cfg = config or BTreeConfig(id_prefix="R")
        if self.cfg.id_prefix == "P":
            self.cfg = BTreeConfig(
                leaf_capacity=self.cfg.leaf_capacity,
                internal_capacity=self.cfg.internal_capacity,
                fill_factor=self.cfg.fill_factor,
                id_prefix="R",
            )
        self.nodes: dict[str, RefNode] = {}
        self._seq = 0
        first = self._make_node(True)
        self.root = first.rid
        self.head = first.rid
        self.tail = first.rid
        self.key_count = 0

    def _make_node(self, is_leaf: bool) -> RefNode:
        self._seq += 1
        node = RefNode(f"R{self._seq:04d}", is_leaf)
        self.nodes[node.rid] = node
        return node

    def _get(self, rid: str) -> RefNode:
        return self.nodes[rid]

    def height(self) -> int:
        cur = self._get(self.root)
        level = 1
        while not cur.is_leaf:
            cur = self._get(cur.children[0])
            level += 1
        return level

    def _bounds(self, node: RefNode) -> tuple[Key | None, Key | None]:
        if node.parent is None:
            return None, None
        par = self._get(node.parent)
        pos = par.children.index(node.rid)
        low = par.keys[pos - 1] if pos > 0 else None
        high = par.keys[pos] if pos < len(par.keys) else None
        return low, high

    def chain_leaves(self) -> list[RefNode]:
        out: list[RefNode] = []
        rid: str | None = self.head
        while rid is not None:
            node = self._get(rid)
            out.append(node)
            rid = node.next
        return out

    # -------------------------------------------------------------- 插入

    def insert(self, key: Key, serial: str) -> list[dict[str, Any]]:
        trace: list[dict[str, Any]] = []
        route: list[tuple[RefNode, int]] = []
        cur = self._get(self.root)
        while not cur.is_leaf:
            pos = bisect_right(cur.keys, key)
            route.append((cur, pos))
            cur = self._get(cur.children[pos])

        leaf = cur
        at = bisect_left(leaf.keys, key)
        leaf.keys.insert(at, key)
        leaf.serials.insert(at, serial)
        self.key_count += 1

        victim = leaf
        while True:
            overflow = (
                len(victim.keys) > self.cfg.leaf_capacity
                if victim.is_leaf
                else len(victim.keys) > self.cfg.internal_capacity
            )
            if not overflow:
                break

            if victim.is_leaf:
                promo, right = self._do_leaf_split(victim, trace)
            else:
                promo, right = self._do_internal_split(victim, trace)

            if not route:
                new_root = self._make_node(False)
                new_root.keys = [promo]
                new_root.children = [victim.rid, right.rid]
                victim.parent = new_root.rid
                right.parent = new_root.rid
                self.root = new_root.rid
                trace.append({"kind": "ref_root_split", "root": new_root.rid, "promo": promo})
                break

            par, pos = route.pop()
            par.keys.insert(pos, promo)
            par.children.insert(pos + 1, right.rid)
            right.parent = par.rid
            trace.append({"kind": "ref_promote", "parent": par.rid, "pos": pos, "promo": promo})
            victim = par
        return trace

    def _do_leaf_split(self, leaf: RefNode, trace: list[dict[str, Any]]) -> tuple[Key, RefNode]:
        total = len(leaf.keys)
        cut = self.cfg.split_left_count(total)
        right = self._make_node(True)
        right.keys = leaf.keys[cut:]
        right.serials = leaf.serials[cut:]
        right.parent = leaf.parent
        right.prev = leaf.rid
        right.next = leaf.next

        old_next = leaf.next
        leaf.keys = leaf.keys[:cut]
        leaf.serials = leaf.serials[:cut]
        leaf.next = right.rid
        if old_next is not None:
            self._get(old_next).prev = right.rid
        else:
            self.tail = right.rid

        trace.append(
            {
                "kind": "ref_leaf_split",
                "left": leaf.rid,
                "right": right.rid,
                "left_keys": list(leaf.keys),
                "right_keys": list(right.keys),
                "promo": right.keys[0],
            }
        )
        return right.keys[0], right

    def _do_internal_split(self, node: RefNode, trace: list[dict[str, Any]]) -> tuple[Key, RefNode]:
        total = len(node.keys)
        cut = self.cfg.split_left_count(total)
        promo = node.keys[cut]
        right = self._make_node(False)
        right.keys = node.keys[cut + 1 :]
        right.children = node.children[cut + 1 :]
        right.parent = node.parent
        for child in right.children:
            self._get(child).parent = right.rid

        node.keys = node.keys[:cut]
        node.children = node.children[: cut + 1]
        trace.append(
            {
                "kind": "ref_internal_split",
                "left": node.rid,
                "right": right.rid,
                "promo": promo,
                "left_keys": list(node.keys),
                "right_keys": list(right.keys),
            }
        )
        return promo, right

    # -------------------------------------------------------------- 删除

    def delete(self, key: Key) -> bool:
        cur = self._get(self.root)
        while not cur.is_leaf:
            pos = bisect_right(cur.keys, key)
            cur = self._get(cur.children[pos])
        at = bisect_left(cur.keys, key)
        if at >= len(cur.keys) or cur.keys[at] != key:
            return False
        cur.keys.pop(at)
        cur.serials.pop(at)
        self.key_count -= 1
        self._fix_leaf(cur)
        return True

    def _siblings(self, node: RefNode) -> tuple[RefNode | None, RefNode | None, RefNode | None, int]:
        par = self._get(node.parent) if node.parent else None
        if par is None:
            return None, None, None, -1
        pos = par.children.index(node.rid)
        left = self._get(par.children[pos - 1]) if pos > 0 else None
        right = self._get(par.children[pos + 1]) if pos + 1 < len(par.children) else None
        return par, left, right, pos

    def _fix_leaf(self, leaf: RefNode) -> None:
        if leaf.parent is None or len(leaf.keys) >= self.cfg.leaf_min_keys:
            return
        par, left, right, pos = self._siblings(leaf)
        assert par is not None
        threshold = self.cfg.leaf_min_keys

        if left is not None and len(left.keys) > threshold:
            moved_key = left.keys.pop()
            moved_serial = left.serials.pop()
            leaf.keys.insert(0, moved_key)
            leaf.serials.insert(0, moved_serial)
            par.keys[pos - 1] = leaf.keys[0]
            return

        if right is not None and len(right.keys) > threshold:
            moved_key = right.keys.pop(0)
            moved_serial = right.serials.pop(0)
            leaf.keys.append(moved_key)
            leaf.serials.append(moved_serial)
            par.keys[pos] = right.keys[0]
            return

        if left is not None:
            left.keys.extend(leaf.keys)
            left.serials.extend(leaf.serials)
            nxt = leaf.next
            left.next = nxt
            if nxt is not None:
                self._get(nxt).prev = left.rid
            else:
                self.tail = left.rid
            par.keys.pop(pos - 1)
            par.children.pop(pos)
            leaf.dead = True
        elif right is not None:
            leaf.keys.extend(right.keys)
            leaf.serials.extend(right.serials)
            nxt = right.next
            leaf.next = nxt
            if nxt is not None:
                self._get(nxt).prev = leaf.rid
            else:
                self.tail = leaf.rid
            par.keys.pop(pos)
            par.children.pop(pos + 1)
            right.dead = True
        else:
            return

        self._fix_internal_chain(par)

    def _fix_internal_chain(self, node: RefNode) -> None:
        cur = node
        while (
            not cur.is_leaf
            and cur.parent is not None
            and len(cur.keys) < self.cfg.internal_min_keys
        ):
            par, left, right, pos = self._siblings(cur)
            assert par is not None
            threshold = self.cfg.internal_min_keys

            if left is not None and len(left.keys) > threshold:
                separator = par.keys[pos - 1]
                up_key = left.keys.pop()
                moved_child = left.children.pop()
                par.keys[pos - 1] = up_key
                cur.keys.insert(0, separator)
                cur.children.insert(0, moved_child)
                self._get(moved_child).parent = cur.rid
                return

            if right is not None and len(right.keys) > threshold:
                separator = par.keys[pos]
                up_key = right.keys.pop(0)
                moved_child = right.children.pop(0)
                par.keys[pos] = up_key
                cur.keys.append(separator)
                cur.children.append(moved_child)
                self._get(moved_child).parent = cur.rid
                return

            if left is not None:
                separator = par.keys[pos - 1]
                left.keys = left.keys + [separator] + cur.keys
                left.children = left.children + cur.children
                for child in cur.children:
                    self._get(child).parent = left.rid
                par.keys.pop(pos - 1)
                par.children.pop(pos)
                cur.dead = True
            elif right is not None:
                separator = par.keys[pos]
                cur.keys = cur.keys + [separator] + right.keys
                cur.children = cur.children + right.children
                for child in right.children:
                    self._get(child).parent = cur.rid
                par.keys.pop(pos)
                par.children.pop(pos + 1)
                right.dead = True
            else:
                break
            cur = par

        root = self._get(self.root)
        if not root.is_leaf and len(root.keys) == 0 and len(root.children) == 1:
            child = self._get(root.children[0])
            child.parent = None
            root.dead = True
            self.root = child.rid

    # -------------------------------------------------------------- 查询

    def range_query(self, voyage: str, time_from: int, time_to: int) -> dict[str, Any]:
        start = (voyage, time_from)
        end = (voyage, time_to)
        cur = self._get(self.root)
        descent: list[str] = []
        while not cur.is_leaf:
            descent.append(cur.rid)
            pos = bisect_right(cur.keys, start)
            cur = self._get(cur.children[pos])

        visits: list[str] = []
        hit_keys: list[Key] = []
        hit_serials: list[str] = []
        node: RefNode | None = cur
        while node is not None:
            visits.append(node.rid)
            begin = bisect_left(node.keys, start) if node.rid == cur.rid else 0
            for index in range(begin, len(node.keys)):
                key = node.keys[index]
                if key > end:
                    return {
                        "start_leaf": cur.rid,
                        "end_leaf": node.rid,
                        "visit_sequence": visits,
                        "hit_keys": hit_keys,
                        "hit_serials": hit_serials,
                        "stop_reason": "boundary",
                        "descent": descent,
                    }
                hit_keys.append(key)
                hit_serials.append(node.serials[index])
            node = self._get(node.next) if node.next is not None else None

        return {
            "start_leaf": cur.rid,
            "end_leaf": visits[-1],
            "visit_sequence": visits,
            "hit_keys": hit_keys,
            "hit_serials": hit_serials,
            "stop_reason": "chain_end",
            "descent": descent,
        }

    # -------------------------------------------------------------- 指纹

    def fingerprint(self) -> dict[str, Any]:
        leaves = self.chain_leaves()
        leaf_pages = [[list(key) for key in leaf.keys] for leaf in leaves]

        internal_by_depth: list[list[list[list[Any]]]] = []
        ranges: list[tuple[Any, ...]] = []
        queue: list[tuple[str, int]] = [(self.root, 0)]
        max_depth = 0
        while queue:
            rid, depth = queue.pop(0)
            node = self._get(rid)
            max_depth = max(max_depth, depth)
            while len(internal_by_depth) <= depth:
                internal_by_depth.append([])
            if not node.is_leaf:
                internal_by_depth[depth].append([list(key) for key in node.keys])
                for child in node.children:
                    queue.append((child, depth + 1))
            low, high = self._bounds(node)
            ranges.append(
                (
                    tuple(list(key) for key in node.keys),
                    list(low) if low is not None else None,
                    list(high) if high is not None else None,
                )
            )

        return {
            "height": self.height(),
            "key_count": self.key_count,
            "leaf_count": len(leaves),
            "leaf_pages": leaf_pages,
            "leaf_chain_keys": [list(key) for leaf in leaves for key in leaf.keys],
            "internal_by_depth": internal_by_depth,
            "ranges": sorted(ranges, key=lambda item: repr(item)),
        }
