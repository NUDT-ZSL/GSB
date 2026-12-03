"""前向局部敏感度传播的反向模式自动微分内核。

计算图以 :class:`Node` 记录每一步中间量（关键帧时间、片段模板偏移、
最近节拍选择结果等），前向保存局部敏感度所需的输入引用与形状，
:meth:`Tape.backward` 按节点创建顺序的反向拓扑序传播伴随变量。

最近节拍选择 ``argmin`` 在切换边界处不可导，次梯度规则固定为：

1. 等距候选取节拍表中索引最小者（``lowest_index``）；
2. 选择器视为局部常量，其对查询时间的局部敏感度取 0，
   伴随值仅经残差 ``t - b_selected`` 回传到查询时间。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import numpy as np


@dataclass
class Node:
    node_id: int
    op: str
    value: np.ndarray
    inputs: list[int]
    name: str = ""
    backward: Callable[[np.ndarray], dict[int, np.ndarray]] | None = None
    meta: dict = field(default_factory=dict)


class Tape:
    """顺序建图的反向模式自动微分磁带。"""

    def __init__(self) -> None:
        self.nodes: list[Node] = []
        self.params: dict[str, str | int] = {}

    def _register(
        self,
        op: str,
        value: np.ndarray,
        inputs: list[int],
        backward: Callable[[np.ndarray], dict[int, np.ndarray]] | None,
        name: str = "",
        meta: dict | None = None,
    ) -> Node:
        node = Node(
            node_id=len(self.nodes),
            op=op,
            value=np.asarray(value, dtype=np.float64),
            inputs=inputs,
            name=name,
            backward=backward,
            meta=meta or {},
        )
        self.nodes.append(node)
        return node

    def parameter(self, init: np.ndarray | float, name: str) -> Node:
        value = np.atleast_1d(np.asarray(init, dtype=np.float64))
        node = self._register("parameter", value, [], None, name=name)
        if name in self.params:
            raise ValueError(f"参数名重复: {name}")
        self.params[name] = node.node_id
        return node

    def constant(self, value: np.ndarray, name: str = "") -> Node:
        return self._register(
            "constant",
            np.asarray(value, dtype=np.float64),
            [],
            None,
            name=name,
        )

    def gather(self, x: Node, indices: np.ndarray, name: str = "") -> Node:
        idx = np.asarray(indices).astype(int)
        out = x.value[idx]

        def backward(adj: np.ndarray) -> dict[int, np.ndarray]:
            grad = np.zeros_like(x.value)
            np.add.at(grad, idx, adj)
            return {x.node_id: grad}

        return self._register(
            "gather", out, [x.node_id], backward, name=name
        )

    def add(self, a: Node, b: Node, name: str = "") -> Node:
        out = a.value + b.value

        def _match(adj: np.ndarray, ref: np.ndarray) -> np.ndarray:
            grad = adj
            while grad.ndim > ref.ndim:
                grad = grad.sum(axis=0)
            if grad.shape == ref.shape:
                return grad
            return np.broadcast_to(grad, ref.shape).copy()

        def backward(adj: np.ndarray) -> dict[int, np.ndarray]:
            return {
                a.node_id: _match(adj, a.value),
                b.node_id: _match(adj, b.value),
            }

        return self._register(
            "add", out, [a.node_id, b.node_id], backward, name=name
        )

    def sub(self, a: Node, b: Node, name: str = "") -> Node:
        out = a.value - b.value

        def backward(adj: np.ndarray) -> dict[int, np.ndarray]:
            ga = adj
            gb = -adj
            if ga.shape != a.value.shape:
                ga = np.broadcast_to(ga, a.value.shape).copy()
            if gb.shape != b.value.shape:
                gb = np.broadcast_to(gb, b.value.shape).copy()
            return {a.node_id: ga, b.node_id: gb}

        return self._register(
            "sub", out, [a.node_id, b.node_id], backward, name=name
        )

    def mul(self, a: Node, b: Node, name: str = "") -> Node:
        out = a.value * b.value

        def backward(adj: np.ndarray) -> dict[int, np.ndarray]:
            ga = adj * b.value
            gb = adj * a.value
            if ga.shape != a.value.shape:
                ga = np.broadcast_to(ga, a.value.shape).copy()
            if gb.shape != b.value.shape:
                gb = np.broadcast_to(gb, b.value.shape).copy()
            return {a.node_id: ga, b.node_id: gb}

        return self._register(
            "mul", out, [a.node_id, b.node_id], backward, name=name
        )

    def square(self, x: Node, name: str = "") -> Node:
        out = x.value**2

        def backward(adj: np.ndarray) -> dict[int, np.ndarray]:
            return {x.node_id: adj * 2.0 * x.value}

        return self._register(
            "square", out, [x.node_id], backward, name=name
        )

    def weighted_sum(
        self, x: Node, weights: np.ndarray, name: str = ""
    ) -> Node:
        w = np.asarray(weights, dtype=np.float64)
        out = np.asarray(np.sum(w * x.value), dtype=np.float64)

        def backward(adj: np.ndarray) -> dict[int, np.ndarray]:
            return {
                x.node_id: np.full_like(x.value, float(np.asarray(adj).reshape(-1)[0]) * w)
            }

        return self._register(
            "weighted_sum",
            out.reshape(1),
            [x.node_id],
            backward,
            name=name,
        )

    def nearest_time(
        self,
        query: Node,
        beat_times: np.ndarray,
        beat_intensities: np.ndarray,
        tie_break: str = "lowest_index",
        name: str = "",
    ) -> Node:
        """按加权距离 I_j*(t-b_j)^2 选最近节拍，返回选中节拍时间。

        强度为 0 的节拍不参与选择。等距时按 ``tie_break`` 处理。
        """
        times = np.asarray(beat_times, dtype=np.float64)
        intensity = np.asarray(beat_intensities, dtype=np.float64)
        valid_idx = np.flatnonzero(intensity > 0.0)
        valid_times = times[valid_idx]
        valid_w = intensity[valid_idx]

        dist = valid_w * (query.value[:, None] - valid_times[None, :]) ** 2
        if tie_break != "lowest_index":
            raise ValueError(f"未支持的 tie_break: {tie_break}")
        # argmin 在等距时保留最小列索引，即 lowest_index 规则
        local_sel = np.argmin(dist, axis=1)
        selected_global = valid_idx[local_sel]
        out = times[selected_global]

        sorted_dist = np.sort(dist, axis=1)
        tied = bool(
            sorted_dist.shape[1] > 1
            and np.any(np.isclose(sorted_dist[:, 0], sorted_dist[:, 1]))
        )

        def backward(adj: np.ndarray) -> dict[int, np.ndarray]:
            # 次梯度：选择器局部敏感度为 0，本节点对 query 无回传。
            return {query.node_id: np.zeros_like(query.value)}

        return self._register(
            "nearest_time",
            out,
            [query.node_id],
            backward,
            name=name,
            meta={
                "selected_beat_index": selected_global,
                "tied_at_boundary": tied,
                "subgradient_rule": (
                    "active_argmin_lowest_index; selector local "
                    "sensitivity zero"
                ),
            },
        )

    def backward(self, loss: Node) -> dict[str, np.ndarray]:
        """反向拓扑序传播伴随变量，返回命名参数梯度。"""
        adjoints: dict[int, np.ndarray] = {
            loss.node_id: np.ones_like(loss.value)
        }
        for node in reversed(self.nodes):
            adj = adjoints.get(node.node_id)
            if adj is None or node.backward is None:
                continue
            for nid, grad in node.backward(adj).items():
                if nid in adjoints:
                    adjoints[nid] = adjoints[nid] + grad
                else:
                    adjoints[nid] = grad

        return {
            name: adjoints[nid].copy()
            for name, nid in self.params.items()
            if nid in adjoints
        }

    def graph_summary(self) -> list[dict]:
        """输出计算图节点清单，便于审计前向记录了哪些中间量。"""
        return [
            {
                "node_id": n.node_id,
                "op": n.op,
                "name": n.name,
                "inputs": n.inputs,
                "shape": list(n.value.shape),
                "meta_keys": sorted(n.meta.keys()),
            }
            for n in self.nodes
        ]
