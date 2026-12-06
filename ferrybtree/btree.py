"""带页号、填充因子分裂/借用/合并与叶链表的 B+Tree 内核。

设计约定（主内核与独立参考实现共用同一套结构策略，便于逐操作比对）：

- 键为 ``(船次编号, 验票逻辑时刻)``，Python 元组按字典序比较。
- 内部节点 ``keys`` 长度为 m，``children`` 长度为 m+1；``keys[j]`` 是
  ``children[j+1]`` 子树的最小键（路由分隔键），子树 ``children[j]`` 的键
  落在 ``[keys[j-1], keys[j])``（边界为 None 表示无穷）。
- 叶页 ``keys`` 与 ``serials`` 对齐，``serials`` 是验票流水号（回表指针）。
- 叶页之间用 ``prev_leaf/next_leaf`` 组成双向链表。
- 叶页键数超过 ``leaf_capacity`` 时分裂；分裂左页分得
  ``round_half_up(n * fill_factor)`` 个键，提升右页首键。
- 删除后叶页键数低于 ``floor(capacity * fill_factor)`` 即下溢：
  先向左兄弟借，再向右兄弟借；都不可借时优先与左兄弟合并，否则与右兄弟合并。
- 内部节点下溢时执行对称的分隔键旋转借用或合并，并沿父链递归；
  根内部节点塌缩为唯一子节点，树高下降。
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from typing import Any, Iterator


Key = tuple[str, int]


@dataclass(frozen=True)
class BTreeConfig:
    leaf_capacity: int = 6
    internal_capacity: int = 4
    fill_factor: float = 0.5
    id_prefix: str = "P"

    def __post_init__(self) -> None:
        if self.leaf_capacity < 2:
            raise ValueError("leaf_capacity 至少为 2")
        if self.internal_capacity < 2:
            raise ValueError("internal_capacity 至少为 2")
        if not 0.25 <= self.fill_factor <= 0.75:
            raise ValueError("fill_factor 应在 [0.25, 0.75] 之间")

    @property
    def leaf_min_keys(self) -> int:
        return max(1, int(math.floor(self.leaf_capacity * self.fill_factor)))

    @property
    def internal_min_keys(self) -> int:
        return max(1, int(math.floor(self.internal_capacity * self.fill_factor)))

    def split_left_count(self, total_keys: int) -> int:
        """按填充因子决定分裂后左页键数（四舍五入，半值向上）。"""

        count = int(math.floor(total_keys * self.fill_factor + 0.5))
        return max(1, min(total_keys - 1, count))

    def to_dict(self) -> dict[str, Any]:
        return {
            "leaf_capacity": self.leaf_capacity,
            "internal_capacity": self.internal_capacity,
            "fill_factor": self.fill_factor,
            "leaf_min_keys": self.leaf_min_keys,
            "internal_min_keys": self.internal_min_keys,
            "id_prefix": self.id_prefix,
        }


@dataclass
class Page:
    pid: str
    kind: str  # "leaf" | "internal"
    keys: list[Key] = field(default_factory=list)
    serials: list[str] = field(default_factory=list)
    children: list[str] = field(default_factory=list)
    parent: str | None = None
    prev_leaf: str | None = None
    next_leaf: str | None = None
    removed: bool = False

    def key_json(self) -> list[list[Any]]:
        return [[voyage, time] for voyage, time in self.keys]


class BPlusTree:
    """仪器化的 B+Tree 内核，所有结构变更都产出可持久化事件。"""

    def __init__(self, config: BTreeConfig | None = None) -> None:
        self.config = config or BTreeConfig()
        self.pages: dict[str, Page] = {}
        self._id_counter = 0
        root = self._new_page("leaf")
        self.root = root.pid
        self.leaf_head = root.pid
        self.leaf_tail = root.pid
        self.total_keys = 0
        self.split_count = 0
        self.borrow_count = 0
        self.merge_count = 0
        self.root_collapse_count = 0

    # ------------------------------------------------------------------ 基础

    def _new_page(self, kind: str) -> Page:
        self._id_counter += 1
        pid = f"{self.config.id_prefix}{self._id_counter:04d}"
        page = Page(pid=pid, kind=kind)
        self.pages[pid] = page
        return page

    def page(self, pid: str) -> Page:
        return self.pages[pid]

    def height(self) -> int:
        node = self.pages[self.root]
        depth = 1
        while node.kind == "internal":
            node = self.pages[node.children[0]]
            depth += 1
        return depth

    def _range_bounds(self, page: Page) -> tuple[Key | None, Key | None]:
        """返回父节点给定的键范围 ``[lower, upper)``。"""

        if page.parent is None:
            return None, None
        parent = self.pages[page.parent]
        index = parent.children.index(page.pid)
        lower = parent.keys[index - 1] if index > 0 else None
        upper = parent.keys[index] if index < len(parent.keys) else None
        return lower, upper

    def tree_path_to_leaf(self, leaf_pid: str) -> list[str]:
        path: list[str] = []
        current: Page | None = self.pages[leaf_pid]
        while current is not None:
            path.append(current.pid)
            current = self.pages[current.parent] if current.parent else None
        path.reverse()
        return path

    def iter_leaf_chain(self) -> Iterator[Page]:
        pid: str | None = self.leaf_head
        while pid is not None:
            page = self.pages[pid]
            yield page
            pid = page.next_leaf

    def leaf_key_sequence(self) -> list[Key]:
        result: list[Key] = []
        for leaf in self.iter_leaf_chain():
            result.extend(leaf.keys)
        return result

    def brute_force_query(self, voyage: str, time_from: int, time_to: int) -> list[tuple[Key, str]]:
        """以叶链表全扫描作为内核自带的朴素对照。"""

        start = (voyage, time_from)
        end = (voyage, time_to)
        hits: list[tuple[Key, str]] = []
        for leaf in self.iter_leaf_chain():
            for key, serial in zip(leaf.keys, leaf.serials):
                if start <= key <= end:
                    hits.append((key, serial))
        return hits

    def contains(self, key: Key) -> bool:
        leaf = self._descend_search(key)
        position = bisect_left(leaf.keys, key)
        return position < len(leaf.keys) and leaf.keys[position] == key

    def _descend_search(self, key: Key) -> Page:
        """查找既有键的下行：分隔键是右子树的包含下界，等值时进入右子页。"""

        node = self.pages[self.root]
        while node.kind == "internal":
            index = bisect_right(node.keys, key)
            node = self.pages[node.children[index]]
        return node

    # ------------------------------------------------------------------ 插入

    def _descend_for_insert(self, key: Key) -> Page:
        node = self.pages[self.root]
        while node.kind == "internal":
            index = bisect_right(node.keys, key)
            node = self.pages[node.children[index]]
        return node

    def insert(self, key: Key, serial: str) -> list[dict[str, Any]]:
        """插入一个键值（叶项），返回本次插入触发的全部结构事件。"""

        events: list[dict[str, Any]] = []
        ancestors: list[tuple[Page, int]] = []
        node = self.pages[self.root]
        while node.kind == "internal":
            index = bisect_right(node.keys, key)
            ancestors.append((node, index))
            node = self.pages[node.children[index]]

        leaf = node
        position = bisect_left(leaf.keys, key)
        if position < len(leaf.keys) and leaf.keys[position] == key:
            raise ValueError(f"键已存在，拒绝重复插入：{key!r}")
        leaf.keys.insert(position, key)
        leaf.serials.insert(position, serial)
        self.total_keys += 1

        overflow: Page = leaf
        while True:
            if overflow.kind == "leaf":
                if len(overflow.keys) <= self.config.leaf_capacity:
                    break
                promoted, right_page = self._split_leaf(overflow, events)
            else:
                if len(overflow.keys) <= self.config.internal_capacity:
                    break
                promoted, right_page = self._split_internal(overflow, events)

            if not ancestors:
                new_root = self._new_page("internal")
                new_root.keys = [promoted]
                new_root.children = [overflow.pid, right_page.pid]
                overflow.parent = new_root.pid
                right_page.parent = new_root.pid
                self.root = new_root.pid
                events.append(
                    {
                        "event": "root_split",
                        "op": "insert",
                        "new_root_page": new_root.pid,
                        "old_root_page": overflow.pid,
                        "promoted_key": _key_json(promoted),
                        "height_after": self.height(),
                        "trigger": "根节点溢出分裂后新建根并升高树高度",
                    }
                )
                break

            parent, child_index = ancestors.pop()
            self._attach_promotion(parent, child_index, promoted, right_page, events)
            overflow = parent

        return events

    def _attach_promotion(
        self,
        parent: Page,
        child_index: int,
        promoted: Key,
        right_page: Page,
        events: list[dict[str, Any]],
    ) -> None:
        """把分裂提升键与新右页挂到父节点的 ``child_index`` 位置。"""

        old_keys = [_key_json(k) for k in parent.keys]
        old_children = list(parent.children)
        parent.keys.insert(child_index, promoted)
        parent.children.insert(child_index + 1, right_page.pid)
        right_page.parent = parent.pid
        events.append(
            {
                "event": "promotion_attach",
                "parent_page": parent.pid,
                "inserted_key": _key_json(promoted),
                "inserted_child_page": right_page.pid,
                "child_index": child_index,
                "parent_keys_before": old_keys,
                "parent_keys_after": [_key_json(k) for k in parent.keys],
                "parent_children_before": old_children,
                "parent_children_after": list(parent.children),
            }
        )

    def _split_leaf(self, leaf: Page, events: list[dict[str, Any]]) -> tuple[Key, Page]:
        total = len(leaf.keys)
        split_at = self.config.split_left_count(total)
        left_keys = leaf.keys[:split_at]
        left_serials = leaf.serials[:split_at]
        right_keys = leaf.keys[split_at:]
        right_serials = leaf.serials[split_at:]

        right = self._new_page("leaf")
        right.keys = list(right_keys)
        right.serials = list(right_serials)
        right.parent = leaf.parent
        right.prev_leaf = leaf.pid
        right.next_leaf = leaf.next_leaf

        old_next = leaf.next_leaf
        leaf.keys = list(left_keys)
        leaf.serials = list(left_serials)
        leaf.next_leaf = right.pid
        if old_next is not None:
            self.pages[old_next].prev_leaf = right.pid
        else:
            self.leaf_tail = right.pid

        promoted = right.keys[0]
        self.split_count += 1
        events.append(
            {
                "event": "leaf_split",
                "op": "insert",
                "page_id": leaf.pid,
                "right_page_id": right.pid,
                "parent_page": leaf.parent,
                "is_root": leaf.parent is None,
                "capacity": self.config.leaf_capacity,
                "fill_factor": self.config.fill_factor,
                "trigger": (
                    f"叶页 {leaf.pid} 插入后键数 {total} 超过页容量上限 "
                    f"{self.config.leaf_capacity}"
                ),
                "split_index": split_at,
                "split_key_sets": {
                    "left_page": leaf.pid,
                    "left_keys": _keys_json(left_keys),
                    "right_page": right.pid,
                    "right_keys": _keys_json(right_keys),
                },
                "page_key_sets_after": {
                    leaf.pid: _keys_json(left_keys),
                    right.pid: _keys_json(right_keys),
                },
                "promoted_key": _key_json(promoted),
                "chain_change": {
                    "old_next_page": old_next,
                    "chain_after": [leaf.pid, right.pid]
                    + ([] if old_next is None else [old_next]),
                },
            }
        )
        return promoted, right

    def _split_internal(self, node: Page, events: list[dict[str, Any]]) -> tuple[Key, Page]:
        total = len(node.keys)
        split_at = self.config.split_left_count(total)
        left_keys = node.keys[:split_at]
        promoted = node.keys[split_at]
        right_keys = node.keys[split_at + 1 :]
        left_children = node.children[: split_at + 1]
        right_children = node.children[split_at + 1 :]

        right = self._new_page("internal")
        right.keys = list(right_keys)
        right.children = list(right_children)
        right.parent = node.parent
        for child_pid in right_children:
            self.pages[child_pid].parent = right.pid

        node.keys = list(left_keys)
        node.children = list(left_children)

        self.split_count += 1
        events.append(
            {
                "event": "internal_split",
                "op": "insert",
                "page_id": node.pid,
                "right_page_id": right.pid,
                "parent_page": node.parent,
                "is_root": node.parent is None,
                "capacity": self.config.internal_capacity,
                "fill_factor": self.config.fill_factor,
                "trigger": (
                    f"内部页 {node.pid} 提升键插入后分隔键数 {total} 超过容量 "
                    f"{self.config.internal_capacity}"
                ),
                "split_index": split_at,
                "split_key_sets": {
                    "left_page": node.pid,
                    "left_keys": _keys_json(left_keys),
                    "right_page": right.pid,
                    "right_keys": _keys_json(right_keys),
                    "promoted_key": _key_json(promoted),
                },
                "promoted_key": _key_json(promoted),
                "child_partition": {
                    node.pid: list(left_children),
                    right.pid: list(right_children),
                },
            }
        )
        return promoted, right

    # ------------------------------------------------------------------ 删除

    def delete(self, key: Key) -> dict[str, Any]:
        """删除键；返回删除定位信息与再平衡事件。"""

        events: list[dict[str, Any]] = []
        node = self.pages[self.root]
        path: list[str] = []
        while node.kind == "internal":
            path.append(node.pid)
            index = bisect_right(node.keys, key)
            node = self.pages[node.children[index]]
        leaf = node
        position = bisect_left(leaf.keys, key)
        if position >= len(leaf.keys) or leaf.keys[position] != key:
            return {"found": False, "key": _key_json(key), "events": events, "path": path}

        removed_serial = leaf.serials.pop(position)
        removed_key = leaf.keys.pop(position)
        self.total_keys -= 1

        rebalance_events = self._rebalance_leaf(leaf, events)
        return {
            "found": True,
            "key": _key_json(removed_key),
            "removed_serial": removed_serial,
            "leaf_page": leaf.pid,
            "tree_path": self.tree_path_to_leaf(leaf.pid),
            "events": events,
            "rebalance_events": rebalance_events,
        }

    def _rebalance_leaf(self, leaf: Page, events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if leaf.parent is None:
            return events
        if len(leaf.keys) >= self.config.leaf_min_keys:
            return events

        parent = self.pages[leaf.parent]
        index = parent.children.index(leaf.pid)
        left_pid = parent.children[index - 1] if index > 0 else None
        right_pid = parent.children[index + 1] if index + 1 < len(parent.children) else None
        left = self.pages[left_pid] if left_pid else None
        right = self.pages[right_pid] if right_pid else None
        threshold = self.config.leaf_min_keys

        if left is not None and len(left.keys) > threshold:
            moved_key = left.keys.pop()
            moved_serial = left.serials.pop()
            leaf.keys.insert(0, moved_key)
            leaf.serials.insert(0, moved_serial)
            old_separator = parent.keys[index - 1]
            new_separator = leaf.keys[0]
            parent.keys[index - 1] = new_separator
            self.borrow_count += 1
            events.append(
                {
                    "event": "leaf_borrow",
                    "op": "delete",
                    "action": "borrow",
                    "direction": "left_sibling",
                    "page_id": leaf.pid,
                    "donor_page": left.pid,
                    "parent_page": parent.pid,
                    "trigger": f"叶页 {leaf.pid} 删除后键数 {len(leaf.keys)} 低于填充阈值 {threshold}",
                    "moved_key": _key_json(moved_key),
                    "moved_serial": moved_serial,
                    "donor_keys_after": _keys_json(left.keys),
                    "borrower_keys_after": _keys_json(leaf.keys),
                    "parent_separator_change": {
                        "index": index - 1,
                        "before": _key_json(old_separator),
                        "after": _key_json(new_separator),
                    },
                }
            )
            return events

        if right is not None and len(right.keys) > threshold:
            moved_key = right.keys.pop(0)
            moved_serial = right.serials.pop(0)
            leaf.keys.append(moved_key)
            leaf.serials.append(moved_serial)
            old_separator = parent.keys[index]
            new_separator = right.keys[0]
            parent.keys[index] = new_separator
            self.borrow_count += 1
            events.append(
                {
                    "event": "leaf_borrow",
                    "op": "delete",
                    "action": "borrow",
                    "direction": "right_sibling",
                    "page_id": leaf.pid,
                    "donor_page": right.pid,
                    "parent_page": parent.pid,
                    "trigger": f"叶页 {leaf.pid} 删除后键数 {len(leaf.keys)} 低于填充阈值 {threshold}",
                    "moved_key": _key_json(moved_key),
                    "moved_serial": moved_serial,
                    "donor_keys_after": _keys_json(right.keys),
                    "borrower_keys_after": _keys_json(leaf.keys),
                    "parent_separator_change": {
                        "index": index,
                        "before": _key_json(old_separator),
                        "after": _key_json(new_separator),
                    },
                }
            )
            return events

        if left is not None:
            self._merge_leaf_into_left(leaf, left, parent, index, events)
        elif right is not None:
            self._merge_leaf_into_right(leaf, right, parent, index, events)
        else:
            return events

        self._rebalance_internal_chain(parent, events)
        return events

    def _merge_leaf_into_left(
        self, leaf: Page, left: Page, parent: Page, index: int, events: list[dict[str, Any]]
    ) -> None:
        absorbed_keys = _keys_json(leaf.keys)
        absorbed_serials = list(leaf.serials)
        removed_separator = parent.keys[index - 1]
        merged_keys = left.keys + leaf.keys

        left.keys.extend(leaf.keys)
        left.serials.extend(leaf.serials)
        next_leaf_pid = leaf.next_leaf
        left.next_leaf = next_leaf_pid
        if next_leaf_pid is not None:
            self.pages[next_leaf_pid].prev_leaf = left.pid
        else:
            self.leaf_tail = left.pid

        parent.keys.pop(index - 1)
        parent.children.pop(index)
        leaf.removed = True

        self.merge_count += 1
        events.append(
            {
                "event": "leaf_merge",
                "op": "delete",
                "action": "merge",
                "direction": "merge_current_into_left",
                "survivor_page": left.pid,
                "removed_page": leaf.pid,
                "parent_page": parent.pid,
                "trigger": (
                    f"叶页 {leaf.pid} 与左右兄弟均无可借键"
                    f"（阈值 {self.config.leaf_min_keys}），与左兄弟 {left.pid} 合并"
                ),
                "absorbed_key_set": absorbed_keys,
                "absorbed_serials": absorbed_serials,
                "merged_key_set": _keys_json(merged_keys),
                "removed_parent_separator": _key_json(removed_separator),
                "parent_keys_after": _keys_json(parent.keys),
                "parent_children_after": list(parent.children),
                "leaf_chain_after": [p.pid for p in self.iter_leaf_chain()],
            }
        )

    def _merge_leaf_into_right(
        self, leaf: Page, right: Page, parent: Page, index: int, events: list[dict[str, Any]]
    ) -> None:
        absorbed_keys = _keys_json(right.keys)
        absorbed_serials = list(right.serials)
        removed_separator = parent.keys[index]
        merged_keys = leaf.keys + right.keys

        leaf.keys.extend(right.keys)
        leaf.serials.extend(right.serials)
        next_leaf_pid = right.next_leaf
        leaf.next_leaf = next_leaf_pid
        if next_leaf_pid is not None:
            self.pages[next_leaf_pid].prev_leaf = leaf.pid
        else:
            self.leaf_tail = leaf.pid

        parent.keys.pop(index)
        parent.children.pop(index + 1)
        right.removed = True

        self.merge_count += 1
        events.append(
            {
                "event": "leaf_merge",
                "op": "delete",
                "action": "merge",
                "direction": "merge_right_into_current",
                "survivor_page": leaf.pid,
                "removed_page": right.pid,
                "parent_page": parent.pid,
                "trigger": f"叶页 {leaf.pid} 无左兄弟或左兄弟无可借键，与右兄弟 {right.pid} 合并",
                "absorbed_key_set": absorbed_keys,
                "absorbed_serials": absorbed_serials,
                "merged_key_set": _keys_json(merged_keys),
                "removed_parent_separator": _key_json(removed_separator),
                "parent_keys_after": _keys_json(parent.keys),
                "parent_children_after": list(parent.children),
                "leaf_chain_after": [p.pid for p in self.iter_leaf_chain()],
            }
        )

    def _rebalance_internal_chain(self, node: Page, events: list[dict[str, Any]]) -> None:
        current = node
        while (
            current.kind == "internal"
            and current.parent is not None
            and len(current.keys) < self.config.internal_min_keys
        ):
            parent = self.pages[current.parent]
            index = parent.children.index(current.pid)
            left_pid = parent.children[index - 1] if index > 0 else None
            right_pid = parent.children[index + 1] if index + 1 < len(parent.children) else None
            left = self.pages[left_pid] if left_pid else None
            right = self.pages[right_pid] if right_pid else None
            threshold = self.config.internal_min_keys

            if left is not None and len(left.keys) > threshold:
                separator = parent.keys[index - 1]
                up_key = left.keys.pop()
                moved_child = left.children.pop()
                parent.keys[index - 1] = up_key
                current.keys.insert(0, separator)
                current.children.insert(0, moved_child)
                self.pages[moved_child].parent = current.pid
                self.borrow_count += 1
                events.append(
                    {
                        "event": "internal_borrow",
                        "op": "delete",
                        "action": "borrow",
                        "direction": "left_sibling_rotation",
                        "page_id": current.pid,
                        "donor_page": left.pid,
                        "parent_page": parent.pid,
                        "trigger": (
                            f"内部页 {current.pid} 合并后分隔键数 {len(current.keys)} "
                            f"低于阈值 {threshold}，向左兄弟旋转借用"
                        ),
                        "parent_separator_before": _key_json(separator),
                        "parent_separator_after": _key_json(up_key),
                        "rotated_down_key": _key_json(separator),
                        "rotated_up_key": _key_json(up_key),
                        "moved_child_page": moved_child,
                        "page_keys_after": _keys_json(current.keys),
                    }
                )
                return

            if right is not None and len(right.keys) > threshold:
                separator = parent.keys[index]
                up_key = right.keys.pop(0)
                moved_child = right.children.pop(0)
                parent.keys[index] = up_key
                current.keys.append(separator)
                current.children.append(moved_child)
                self.pages[moved_child].parent = current.pid
                self.borrow_count += 1
                events.append(
                    {
                        "event": "internal_borrow",
                        "op": "delete",
                        "action": "borrow",
                        "direction": "right_sibling_rotation",
                        "page_id": current.pid,
                        "donor_page": right.pid,
                        "parent_page": parent.pid,
                        "trigger": (
                            f"内部页 {current.pid} 合并后分隔键数 {len(current.keys)} "
                            f"低于阈值 {threshold}，向右兄弟旋转借用"
                        ),
                        "parent_separator_before": _key_json(separator),
                        "parent_separator_after": _key_json(up_key),
                        "rotated_down_key": _key_json(separator),
                        "rotated_up_key": _key_json(up_key),
                        "moved_child_page": moved_child,
                        "page_keys_after": _keys_json(current.keys),
                    }
                )
                return

            if left is not None:
                self._merge_internal_into_left(current, left, parent, index, events)
            elif right is not None:
                self._merge_internal_into_right(current, right, parent, index, events)
            else:
                break

            current = parent

        self._maybe_collapse_root(events)

    def _merge_internal_into_left(
        self, node: Page, left: Page, parent: Page, index: int, events: list[dict[str, Any]]
    ) -> None:
        separator = parent.keys[index - 1]
        merged_keys = left.keys + [separator] + node.keys
        merged_children = left.children + node.children
        left.keys = list(merged_keys)
        left.children = list(merged_children)
        for child_pid in node.children:
            self.pages[child_pid].parent = left.pid

        parent.keys.pop(index - 1)
        parent.children.pop(index)
        node.removed = True
        self.merge_count += 1
        events.append(
            {
                "event": "internal_merge",
                "op": "delete",
                "action": "merge",
                "direction": "merge_current_internal_into_left",
                "survivor_page": left.pid,
                "removed_page": node.pid,
                "parent_page": parent.pid,
                "removed_parent_separator": _key_json(separator),
                "merged_key_set": _keys_json(merged_keys),
                "merged_children": list(merged_children),
                "parent_keys_after": _keys_json(parent.keys),
                "parent_children_after": list(parent.children),
                "trigger": f"内部页 {node.pid} 低于阈值且兄弟无可借，与左内部页 {left.pid} 合并",
            }
        )

    def _merge_internal_into_right(
        self, node: Page, right: Page, parent: Page, index: int, events: list[dict[str, Any]]
    ) -> None:
        separator = parent.keys[index]
        merged_keys = node.keys + [separator] + right.keys
        merged_children = node.children + right.children
        node.keys = list(merged_keys)
        node.children = list(merged_children)
        for child_pid in right.children:
            self.pages[child_pid].parent = node.pid

        parent.keys.pop(index)
        parent.children.pop(index + 1)
        right.removed = True
        self.merge_count += 1
        events.append(
            {
                "event": "internal_merge",
                "op": "delete",
                "action": "merge",
                "direction": "merge_right_internal_into_current",
                "survivor_page": node.pid,
                "removed_page": right.pid,
                "parent_page": parent.pid,
                "removed_parent_separator": _key_json(separator),
                "merged_key_set": _keys_json(merged_keys),
                "merged_children": list(merged_children),
                "parent_keys_after": _keys_json(parent.keys),
                "parent_children_after": list(parent.children),
                "trigger": f"内部页 {node.pid} 无左兄弟或左兄弟无可借，与右内部页 {right.pid} 合并",
            }
        )

    def _maybe_collapse_root(self, events: list[dict[str, Any]]) -> None:
        root = self.pages[self.root]
        if root.kind != "internal" or len(root.keys) != 0 or len(root.children) != 1:
            return
        child_pid = root.children[0]
        child = self.pages[child_pid]
        child.parent = None
        old_root = root.pid
        root.removed = True
        self.root = child_pid
        self.root_collapse_count += 1
        events.append(
            {
                "event": "root_collapse",
                "op": "delete",
                "old_root_page": old_root,
                "new_root_page": child_pid,
                "height_before": self.height() + 1,
                "height_after": self.height(),
                "trigger": "根内部页合并后只剩一个子页，塌缩根以回收页面并降低树高",
            }
        )

    # ------------------------------------------------------------------ 查询

    def range_query(
        self, voyage: str, time_from: int, time_to: int
    ) -> dict[str, Any]:
        """按 ``(船次, 时刻)`` 复合键做范围查询，记录完整路径。"""

        start_key: Key = (voyage, int(time_from))
        end_key: Key = (voyage, int(time_to))
        if time_from > time_to:
            raise ValueError("时间范围起点不能晚于终点")

        descent_path: list[dict[str, Any]] = []
        node = self.pages[self.root]
        while node.kind == "internal":
            chosen = bisect_right(node.keys, start_key)
            descent_path.append(
                {
                    "page": node.pid,
                    "kind": "internal",
                    "separators": node.key_json(),
                    "start_key": _key_json(start_key),
                    "comparison_rule": "bisect_right(父分隔键, 起始键) 选择子页",
                    "chosen_child_index": chosen,
                    "chosen_child_page": node.children[chosen],
                }
            )
            node = self.pages[node.children[chosen]]

        start_leaf = node
        visit_sequence: list[str] = []
        pages_scanned: list[dict[str, Any]] = []
        hits: list[dict[str, Any]] = []
        stop_reason = "chain_end"
        end_leaf = start_leaf.pid
        current: Page | None = start_leaf

        while current is not None:
            visit_sequence.append(current.pid)
            begin = bisect_left(current.keys, start_key) if current.pid == start_leaf.pid else 0
            page_hit_positions: list[int] = []
            stopped_in_page = False
            for position in range(begin, len(current.keys)):
                key = current.keys[position]
                if key > end_key:
                    stop_reason = "key_gt_end_boundary"
                    end_leaf = current.pid
                    stopped_in_page = True
                    break
                page_hit_positions.append(position)
                hits.append(
                    {
                        "key": _key_json(key),
                        "serial": current.serials[position],
                        "leaf_page": current.pid,
                        "leaf_position": position,
                        "tree_path": self.tree_path_to_leaf(current.pid),
                    }
                )
            pages_scanned.append(
                {
                    "page": current.pid,
                    "kind": "leaf",
                    "scan_begin_position": begin,
                    "scan_end_position": (
                        position if stopped_in_page else len(current.keys) - 1
                    ),
                    "key_count": len(current.keys),
                    "hit_positions": page_hit_positions,
                    "hit_count": len(page_hit_positions),
                }
            )
            if stopped_in_page:
                break
            if current.next_leaf is None:
                stop_reason = "leaf_chain_end"
                end_leaf = current.pid
                break
            current = self.pages[current.next_leaf]
            end_leaf = current.pid

        return {
            "spec": {
                "voyage": voyage,
                "time_from": time_from,
                "time_to": time_to,
                "start_key": _key_json(start_key),
                "end_key": _key_json(end_key),
                "inclusive": True,
            },
            "descent_path": descent_path,
            "start_leaf": start_leaf.pid,
            "end_leaf": end_leaf,
            "visit_sequence": visit_sequence,
            "pages_scanned": pages_scanned,
            "stop_reason": stop_reason,
            "hit_count": len(hits),
            "hits": hits,
        }

    # ------------------------------------------------------------------ 校验

    def validate(self) -> dict[str, Any]:
        """执行需求 5 的全部结构校验，返回结构化报告。"""

        violations: list[dict[str, Any]] = []
        reachable: set[str] = set()
        leaf_depths: dict[str, int] = {}
        queue: list[tuple[str, int]] = [(self.root, 0)]
        dfs_leaf_order: list[str] = []
        all_leaf_keys: dict[Key, list[str]] = {}

        while queue:
            pid, depth = queue.pop(0)
            if pid in reachable:
                violations.append(
                    {
                        "node_page": pid,
                        "violation_type": "CYCLE_OR_DUPLICATE_REACH",
                        "message": f"页 {pid} 被多次可达，树中存在环或重复挂载",
                        "expected_range": None,
                    }
                )
                continue
            page = self.pages.get(pid)
            if page is None or page.removed:
                violations.append(
                    {
                        "node_page": pid,
                        "violation_type": "MISSING_PAGE",
                        "message": f"遍历到达不存在或已删除的页 {pid}",
                        "expected_range": None,
                    }
                )
                continue
            reachable.add(pid)

            if page.kind == "leaf":
                leaf_depths[pid] = depth
                dfs_leaf_order.append(pid)
                self._check_page_order(page, violations)
                self._check_parent_range(page, violations)
                for key in page.keys:
                    all_leaf_keys.setdefault(key, []).append(pid)
            else:
                if len(page.keys) + 1 != len(page.children):
                    violations.append(
                        {
                            "node_page": pid,
                            "violation_type": "NODE_ARITY_MISMATCH",
                            "message": (
                                f"内部页 {pid} 有 {len(page.keys)} 个分隔键但有 "
                                f"{len(page.children)} 个子页，应为 keys+1"
                            ),
                            "expected_range": {"expected_child_count": len(page.keys) + 1},
                        }
                    )
                self._check_page_order(page, violations)
                self._check_parent_range(page, violations)
                for child_pid in page.children:
                    child = self.pages.get(child_pid)
                    if child is None:
                        violations.append(
                            {
                                "node_page": pid,
                                "violation_type": "MISSING_CHILD",
                                "message": f"内部页 {pid} 引用了不存在的子页 {child_pid}",
                                "expected_range": None,
                            }
                        )
                        continue
                    if child.parent != pid:
                        violations.append(
                            {
                                "node_page": child_pid,
                                "violation_type": "PARENT_POINTER_MISMATCH",
                                "message": (
                                    f"子页 {child_pid} 的 parent 指向 {child.parent}，"
                                    f"但父页 {pid} 的 children 包含它"
                                ),
                                "expected_range": {"expected_parent": pid},
                            }
                        )
                    queue.append((child_pid, depth + 1))

        expected_leaf_depth = None
        for pid, depth in leaf_depths.items():
            if expected_leaf_depth is None:
                expected_leaf_depth = depth
            elif depth != expected_leaf_depth:
                violations.append(
                    {
                        "node_page": pid,
                        "violation_type": "LEAF_DEPTH_MISMATCH",
                        "message": f"叶页 {pid} 深度为 {depth}，其余叶页深度为 {expected_leaf_depth}",
                        "expected_range": {"expected_depth": expected_leaf_depth, "actual_depth": depth},
                    }
                )

        chain_order = [page.pid for page in self.iter_leaf_chain()]
        if chain_order != dfs_leaf_order:
            violations.append(
                {
                    "node_page": self.leaf_head,
                    "violation_type": "LEAF_CHAIN_MISMATCH",
                    "message": "叶双向链表顺序与树遍历（DFS）叶页顺序不一致",
                    "expected_range": {
                        "expected_chain_order": dfs_leaf_order,
                        "actual_chain_order": chain_order,
                    },
                }
            )

        chain_ids = set(chain_order)
        for pid in dfs_leaf_order:
            if pid not in chain_ids:
                violations.append(
                    {
                        "node_page": pid,
                        "violation_type": "LEAF_CHAIN_MISSING",
                        "message": f"树遍历中的叶页 {pid} 不在叶链表中",
                        "expected_range": {"leaf_chain": chain_order},
                    }
                )

        for pid in chain_order:
            page = self.pages[pid]
            expected_prev = chain_order[chain_order.index(pid) - 1] if chain_order.index(pid) > 0 else None
            expected_next = (
                chain_order[chain_order.index(pid) + 1]
                if chain_order.index(pid) + 1 < len(chain_order)
                else None
            )
            if page.prev_leaf != expected_prev or page.next_leaf != expected_next:
                violations.append(
                    {
                        "node_page": pid,
                        "violation_type": "LEAF_LINK_POINTER_MISMATCH",
                        "message": (
                            f"叶页 {pid} 链表指针 prev={page.prev_leaf} next={page.next_leaf}；"
                            f"期望 prev={expected_prev} next={expected_next}"
                        ),
                        "expected_range": {"expected_prev": expected_prev, "expected_next": expected_next},
                    }
                )

        for key, pids in all_leaf_keys.items():
            if len(pids) > 1:
                violations.append(
                    {
                        "node_page": pids[0],
                        "violation_type": "DUPLICATE_KEY_GLOBAL",
                        "message": f"键 {_key_json(key)} 在多个叶页重复：{pids}",
                        "expected_range": {"key": _key_json(key), "pages": pids},
                    }
                )

        abnormal_nodes = sorted({v["node_page"] for v in violations if v.get("node_page")})
        return {
            "ok": not violations,
            "violation_count": len(violations),
            "violations": violations,
            "abnormal_nodes": abnormal_nodes,
            "height": self.height(),
            "leaf_depth": expected_leaf_depth,
            "page_count": len(reachable),
            "leaf_count": len(leaf_depths),
            "key_count": self.total_keys,
            "leaf_chain": chain_order,
            "dfs_leaf_order": dfs_leaf_order,
        }

    def _check_page_order(self, page: Page, violations: list[dict[str, Any]]) -> None:
        for index in range(1, len(page.keys)):
            if page.keys[index - 1] >= page.keys[index]:
                violation_type = "DUPLICATE_KEY" if page.keys[index - 1] == page.keys[index] else "KEY_ORDER_VIOLATION"
                violations.append(
                    {
                        "node_page": page.pid,
                        "violation_type": violation_type,
                        "message": (
                            f"页 {page.pid} 键序列在位置 {index - 1}/{index} 不满足严格递增："
                            f"{_key_json(page.keys[index - 1])} -> {_key_json(page.keys[index])}"
                        ),
                        "expected_range": {
                            "requirement": "keys 严格有序且页内无重复键",
                            "actual_keys": page.key_json(),
                        },
                    }
                )

    def _check_parent_range(self, page: Page, violations: list[dict[str, Any]]) -> None:
        lower, upper = self._range_bounds(page)
        for key in page.keys:
            if lower is not None and key < lower:
                violations.append(
                    {
                        "node_page": page.pid,
                        "violation_type": "PARENT_RANGE_VIOLATION",
                        "message": (
                            f"页 {page.pid} 的键 {_key_json(key)} 小于父节点下界 "
                            f"{_key_json(lower)}"
                        ),
                        "expected_range": {
                            "lower_inclusive": _key_json(lower),
                            "upper_exclusive": _key_json(upper),
                            "actual_key": _key_json(key),
                        },
                    }
                )
            if upper is not None and key >= upper:
                violations.append(
                    {
                        "node_page": page.pid,
                        "violation_type": "PARENT_RANGE_VIOLATION",
                        "message": (
                            f"页 {page.pid} 的键 {_key_json(key)} 达到或超过父节点上界 "
                            f"{_key_json(upper)}"
                        ),
                        "expected_range": {
                            "lower_inclusive": _key_json(lower),
                            "upper_exclusive": _key_json(upper),
                            "actual_key": _key_json(key),
                        },
                    }
                )

    # ------------------------------------------------------------------ 快照

    def snapshot(self) -> dict[str, Any]:
        pages_json: dict[str, Any] = {}
        for pid in self._reachable_pages():
            page = self.pages[pid]
            lower, upper = self._range_bounds(page)
            item: dict[str, Any] = {
                "page_id": pid,
                "kind": page.kind,
                "parent": page.parent,
                "keys": page.key_json(),
                "key_count": len(page.keys),
                "key_range": {
                    "lower_inclusive": _key_json(lower) if lower is not None else None,
                    "upper_exclusive": _key_json(upper) if upper is not None else None,
                },
            }
            if page.kind == "leaf":
                item["serials"] = list(page.serials)
                item["prev_leaf"] = page.prev_leaf
                item["next_leaf"] = page.next_leaf
            else:
                item["children"] = list(page.children)
            pages_json[pid] = item

        chain = [p.pid for p in self.iter_leaf_chain()]
        return {
            "root": self.root,
            "height": self.height(),
            "leaf_head": self.leaf_head,
            "leaf_tail": self.leaf_tail,
            "leaf_chain": chain,
            "page_count": len(pages_json),
            "leaf_count": len(chain),
            "key_count": self.total_keys,
            "config": self.config.to_dict(),
            "pages": pages_json,
        }

    def _reachable_pages(self) -> list[str]:
        seen: list[str] = []
        queue = [self.root]
        while queue:
            pid = queue.pop(0)
            if pid in seen:
                continue
            seen.append(pid)
            page = self.pages[pid]
            if page.kind == "internal":
                queue.extend(page.children)
        return seen

    def ascii_tree(self) -> str:
        lines: list[str] = []
        root = self.pages[self.root]

        def render(pid: str, prefix: str, is_last: bool) -> None:
            page = self.pages[pid]
            connector = "└─ " if is_last else "├─ "
            if page.kind == "leaf":
                keys = ", ".join(f"{v}/{t}" for v, t in page.keys)
                links = f" [prev={page.prev_leaf} next={page.next_leaf}]"
                lines.append(f"{prefix}{connector}LEAF {pid} n={len(page.keys)} [{keys}]{links}")
            else:
                keys = ", ".join(f"{v}/{t}" for v, t in page.keys)
                lines.append(
                    f"{prefix}{connector}INTERNAL {pid} keys=[{keys}] children={page.children}"
                )
                child_prefix = prefix + ("   " if is_last else "│  ")
                for index, child in enumerate(page.children):
                    render(child, child_prefix, index == len(page.children) - 1)

        lines.append(
            f"B+Tree root={self.root} height={self.height()} "
            f"leaves={sum(1 for _ in self.iter_leaf_chain())} keys={self.total_keys}"
        )
        render(self.root, "", True)
        lines.append("叶链顺序: " + " <-> ".join(p.pid for p in self.iter_leaf_chain()))
        return "\n".join(lines)


def _key_json(key: Key | None) -> list[Any] | None:
    if key is None:
        return None
    return [key[0], key[1]]


def _keys_json(keys: list[Key]) -> list[list[Any]]:
    return [[voyage, time] for voyage, time in keys]
