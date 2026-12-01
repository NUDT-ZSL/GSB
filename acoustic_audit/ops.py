"""Operator registry for the acoustic compute graph.

Every operator exposes:

* ``forward(node, inputs, ctx)`` -> output ``numpy.ndarray`` (float64);
* ``vjp(node, inputs, output, grad_output)`` -> list of input adjoints
  (reverse-mode local derivatives / chain rule);
* ``local_info(node, inputs, output)`` -> descriptive local derivative data
  recorded in the gradient ledger;
* optional ``domain_log_inputs(node, inputs)`` -> arrays that feed a
  logarithm-style domain (strictly positive for the original semantics).

All gradients are independently cross-checked by the central-difference
reference in :mod:`acoustic_audit.fd_reference`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np

from .errors import GraphDomainError
from .config import ErrorCode


ForwardFn = Callable[[dict, list[np.ndarray], dict], np.ndarray]
VjpFn = Callable[[dict, list[np.ndarray], np.ndarray, np.ndarray],
                 list[np.ndarray]]
LocalInfoFn = Callable[[dict, list[np.ndarray], np.ndarray], list[dict]]
DomainFn = Callable[[dict, list[np.ndarray]], list[np.ndarray]]


@dataclass
class OpSpec:
    op: str
    forward: ForwardFn
    vjp: VjpFn
    local_info: LocalInfoFn | None = None
    domain_log_inputs: DomainFn | None = None
    elementwise: bool = False
    fusible_unary: bool = False
    domain_sensitive: bool = False
    description: str = ""


OPS: dict[str, OpSpec] = {}


def register(spec: OpSpec) -> OpSpec:
    OPS[spec.op] = spec
    return spec


def as_float(value) -> np.ndarray:
    return np.asarray(value, dtype=np.float64)


def _partial(name: str, values: np.ndarray, kind: str = "elementwise_partial") -> dict:
    return {"input_edge": name, "kind": kind, "values": values}


# ---------------------------------------------------------------------------
# Leaf operators
# ---------------------------------------------------------------------------

def _leaf_forward(node: dict, inputs: list[np.ndarray], ctx: dict) -> np.ndarray:
    arr = as_float(node["value"])
    declared = tuple(int(d) for d in node["shape"])
    if arr.shape != declared:
        raise ValueError(
            f"node {node['id']}: value shape {arr.shape} != declared {declared}")
    return arr.copy()


def _leaf_vjp(node, inputs, output, grad_output):
    return []


def _leaf_local(node, inputs, output):
    return [{"input_edge": None, "kind": "leaf_value",
             "param_kind": node.get("param_kind"), "values": output}]


register(OpSpec("constant", _leaf_forward, _leaf_vjp, _leaf_local,
                elementwise=False, description="静态常量张量"))
register(OpSpec("parameter", _leaf_forward, _leaf_vjp, _leaf_local,
                 elementwise=False,
                 description="可调参数叶子（材料系数/麦克风位置/几何）"))


# ---------------------------------------------------------------------------
# Unary element-wise operators with static scalar/array parameters
# ---------------------------------------------------------------------------

def _scale_forward(node, inputs, ctx):
    scale = as_float(node.get("params", {}).get("scale", 1.0))
    return inputs[0] * scale


def _scale_vjp(node, inputs, output, grad_output):
    scale = as_float(node.get("params", {}).get("scale", 1.0))
    return [grad_output * scale]


def _scale_local(node, inputs, output):
    scale = as_float(node.get("params", {}).get("scale", 1.0))
    deriv = np.broadcast_to(scale, inputs[0].shape).copy()
    return [_partial(inputs and node["inputs"][0] or "x", deriv)]


register(OpSpec("element_scale", _scale_forward, _scale_vjp, _scale_local,
                elementwise=True, fusible_unary=True,
                description="逐元素缩放 y = x * c"))


def _add_const_forward(node, inputs, ctx):
    bias = as_float(node.get("params", {}).get("bias", 0.0))
    return inputs[0] + bias


def _add_const_vjp(node, inputs, output, grad_output):
    return [grad_output]


def _add_const_local(node, inputs, output):
    return [_partial(node["inputs"][0], np.ones_like(inputs[0]))]


register(OpSpec("element_add_const", _add_const_forward, _add_const_vjp,
                _add_const_local, elementwise=True, fusible_unary=True,
                description="逐元素加常数 y = x + b"))


def _neg_forward(node, inputs, ctx):
    return -inputs[0]


def _neg_vjp(node, inputs, output, grad_output):
    return [-grad_output]


register(OpSpec("element_neg", _neg_forward, _neg_vjp,
                lambda n, i, o: [_partial(n["inputs"][0], -np.ones_like(i[0]))],
                elementwise=True, fusible_unary=True,
                description="逐元素取负 y = -x"))


def _square_forward(node, inputs, ctx):
    return inputs[0] ** 2


def _square_vjp(node, inputs, output, grad_output):
    return [grad_output * (2.0 * inputs[0])]


def _square_local(node, inputs, output):
    return [_partial(node["inputs"][0], 2.0 * inputs[0])]


register(OpSpec("element_square", _square_forward, _square_vjp, _square_local,
                elementwise=True, fusible_unary=True,
                description="逐元素平方 y = x^2"))


def _sqrt_forward(node, inputs, ctx):
    x = inputs[0]
    if np.any(x < 0.0):
        bad = np.argwhere(x < 0.0)
        raise GraphDomainError(
            ErrorCode.VALUE_DOMAIN,
            "sqrt 输入定义域要求 x >= 0，发现负值",
            node_id=node["id"],
            details={"node_id": node["id"], "negative_indices": bad[:10].tolist(),
                     "min": float(np.min(x))})
    return np.sqrt(x)


def _sqrt_vjp(node, inputs, output, grad_output):
    return [grad_output / (2.0 * output)]


def _sqrt_local(node, inputs, output):
    return [_partial(node["inputs"][0], 1.0 / (2.0 * output))]


def _sqrt_domain(node, inputs):
    return [inputs[0]]


register(OpSpec("element_sqrt", _sqrt_forward, _sqrt_vjp, _sqrt_local,
                domain_log_inputs=_sqrt_domain, elementwise=True,
                fusible_unary=True, domain_sensitive=True,
                description="逐元素平方根 y = sqrt(x)，定义域 x>=0"))


def _log_forward(node, inputs, ctx):
    x = inputs[0]
    nonpos = np.argwhere(x <= 0.0)
    if nonpos.size:
        raise GraphDomainError(
            ErrorCode.LOG_DOMAIN,
            "对数算子输入定义域要求 x > 0，发现非正输入",
            node_id=node["id"],
            details={"node_id": node["id"], "op": node["op"],
                     "nonpositive_indices": nonpos[:20].tolist(),
                     "min": float(np.min(x)), "max": float(np.max(x))})
    return np.log(x)


def _log_vjp(node, inputs, output, grad_output):
    return [grad_output / inputs[0]]


def _log_local(node, inputs, output):
    return [_partial(node["inputs"][0], 1.0 / inputs[0])]


def _log_domain(node, inputs):
    return [inputs[0]]


register(OpSpec("element_log", _log_forward, _log_vjp, _log_local,
                domain_log_inputs=_log_domain, elementwise=True,
                fusible_unary=True, domain_sensitive=True,
                description="逐元素自然对数 y = ln(x)，定义域 x>0（定义域敏感）"))


def _exp_forward(node, inputs, ctx):
    return np.exp(inputs[0])


def _exp_vjp(node, inputs, output, grad_output):
    return [grad_output * output]


def _exp_local(node, inputs, output):
    return [_partial(node["inputs"][0], output)]


register(OpSpec("element_exp", _exp_forward, _exp_vjp, _exp_local,
                elementwise=True, fusible_unary=True,
                description="逐元素指数 y = exp(x)"))


# ---------------------------------------------------------------------------
# Binary element-wise operators
# ---------------------------------------------------------------------------

def _add_forward(node, inputs, ctx):
    return inputs[0] + inputs[1]


def _add_vjp(node, inputs, output, grad_output):
    return [grad_output, grad_output]


def _add_local(node, inputs, output):
    return [_partial(node["inputs"][0], np.ones_like(inputs[0])),
            _partial(node["inputs"][1], np.ones_like(inputs[1]))]


register(OpSpec("elem_add", _add_forward, _add_vjp, _add_local,
                elementwise=True, description="逐元素加法 y = a + b"))


def _sub_forward(node, inputs, ctx):
    return inputs[0] - inputs[1]


def _sub_vjp(node, inputs, output, grad_output):
    return [grad_output, -grad_output]


def _sub_local(node, inputs, output):
    return [_partial(node["inputs"][0], np.ones_like(inputs[0])),
            _partial(node["inputs"][1], -np.ones_like(inputs[1]))]


register(OpSpec("elem_sub", _sub_forward, _sub_vjp, _sub_local,
                elementwise=True, description="逐元素减法 y = a - b"))


def _mul_forward(node, inputs, ctx):
    return inputs[0] * inputs[1]


def _mul_vjp(node, inputs, output, grad_output):
    return [grad_output * inputs[1], grad_output * inputs[0]]


def _mul_local(node, inputs, output):
    return [_partial(node["inputs"][0], np.broadcast_to(
        inputs[1], inputs[0].shape).copy()),
        _partial(node["inputs"][1], np.broadcast_to(
        inputs[0], inputs[1].shape).copy())]


register(OpSpec("elem_mul", _mul_forward, _mul_vjp, _mul_local,
                elementwise=True, description="逐元素乘法 y = a * b"))


def _power_spectrum_forward(node, inputs, ctx):
    re_part, im_part = inputs
    return re_part * re_part + im_part * im_part


def _power_spectrum_vjp(node, inputs, output, grad_output):
    re_part, im_part = inputs
    return [grad_output * (2.0 * re_part),
            grad_output * (2.0 * im_part)]


def _power_spectrum_local(node, inputs, output):
    return [_partial(node["inputs"][0], 2.0 * inputs[0]),
            _partial(node["inputs"][1], 2.0 * inputs[1])]


def _power_domain(node, inputs):
    # Power spectrum is non-negative by construction; its output is the
    # legitimate domain for a downstream log once a floor is applied.
    return [inputs[0] ** 2 + inputs[1] ** 2]


register(OpSpec("power_spectrum", _power_spectrum_forward,
                _power_spectrum_vjp, _power_spectrum_local,
                domain_log_inputs=_power_domain, elementwise=True,
                description="功率谱 y = Re^2 + Im^2（逐频段，输出非负）"))


# ---------------------------------------------------------------------------
# Reduction / linear algebra operators
# ---------------------------------------------------------------------------

def _reduce_mean_forward(node, inputs, ctx):
    axis = node.get("params", {}).get("axis", None)
    keepdims = bool(node.get("params", {}).get("keepdims", True))
    return np.mean(inputs[0], axis=axis, keepdims=keepdims)


def _reduce_mean_vjp(node, inputs, output, grad_output):
    x = inputs[0]
    axis = node.get("params", {}).get("axis", None)
    keepdims = bool(node.get("params", {}).get("keepdims", True))
    if axis is None:
        grad_x = np.broadcast_to(grad_output / x.size, x.shape).copy()
    else:
        axes = axis if isinstance(axis, (tuple, list)) else (axis,)
        shape = [1 if a in axes or (a + x.ndim) in axes else s
                 for a, s in enumerate(x.shape)]
        grad_x = np.broadcast_to(grad_output.reshape(shape) /
                                  np.prod([x.shape[a] for a in axes]),
                                  x.shape).copy()
    return [grad_x]


def _reduce_mean_local(node, inputs, output):
    return [{"input_edge": node["inputs"][0], "kind": "reduction_mean",
             "axis": node.get("params", {}).get("axis"),
             "scale": 1.0 / inputs[0].size}]


register(OpSpec("reduce_mean", _reduce_mean_forward, _reduce_mean_vjp,
                _reduce_mean_local, description="均值归约（跨元素，非逐元素）"))


def _weighted_absorption_forward(node, inputs, ctx):
    alpha = inputs[0]  # (M, K)
    params = node.get("params", {})
    areas = as_float(params["surface_area"])          # (S,)
    materials = np.asarray(params["surface_material"], dtype=np.int64)  # (S,)
    material_count = int(params.get("material_count", alpha.shape[0]))
    weights = np.zeros(material_count, dtype=np.float64)
    np.add.at(weights, materials, areas)
    weights /= areas.sum()
    return weights @ alpha


def _weighted_absorption_vjp(node, inputs, output, grad_output):
    alpha = inputs[0]
    params = node.get("params", {})
    areas = as_float(params["surface_area"])
    materials = np.asarray(params["surface_material"], dtype=np.int64)
    material_count = int(params.get("material_count", alpha.shape[0]))
    weights = np.zeros(material_count, dtype=np.float64)
    np.add.at(weights, materials, areas)
    weights /= areas.sum()
    grad_alpha = weights[:, None] * grad_output[None, :]
    return [grad_alpha]


def _weighted_absorption_local(node, inputs, output):
    params = node.get("params", {})
    areas = as_float(params["surface_area"])
    materials = np.asarray(params["surface_material"], dtype=np.int64)
    material_count = int(params.get("material_count", inputs[0].shape[0]))
    weights = np.zeros(material_count, dtype=np.float64)
    np.add.at(weights, materials, areas)
    weights /= areas.sum()
    return [{"input_edge": node["inputs"][0], "kind": "linear_mix_matrix",
             "values": weights[:, None]}]


register(OpSpec("area_weighted_absorption", _weighted_absorption_forward,
                _weighted_absorption_vjp, _weighted_absorption_local,
                description="按表面积加权的材料吸声系数 -> 每频段等效吸声"))


def _linear_map_forward(node, inputs, ctx):
    weight = as_float(node["params"]["weight"])  # (O, I)
    return inputs[0] @ weight.T


def _linear_map_vjp(node, inputs, output, grad_output):
    weight = as_float(node["params"]["weight"])  # (O, I)
    grad_x = grad_output @ weight               # (..., I)
    return [grad_x]


def _linear_map_local(node, inputs, output):
    return [{"input_edge": node["inputs"][0], "kind": "matrix_jacobian",
             "values": as_float(node["params"]["weight"])}]


register(OpSpec("linear_map", _linear_map_forward, _linear_map_vjp,
                _linear_map_local,
                description="静态矩阵线性映射 y = x @ W^T（DFT/频段聚合）"))


def _weighted_sum_forward(node, inputs, ctx):
    weights = as_float(node["params"]["weights"])
    return np.array([np.sum(inputs[0] * weights)], dtype=np.float64)


def _weighted_sum_vjp(node, inputs, output, grad_output):
    weights = as_float(node["params"]["weights"])
    scale = float(np.reshape(grad_output, -1)[0])
    grad_x = scale * np.broadcast_to(weights, inputs[0].shape).copy()
    return [grad_x]


def _weighted_sum_local(node, inputs, output):
    return [{"input_edge": node["inputs"][0], "kind": "weight_vector",
             "values": as_float(node["params"]["weights"])}]


register(OpSpec("weighted_sum", _weighted_sum_forward, _weighted_sum_vjp,
                _weighted_sum_local,
                description="标量目标 L = sum(w * y)，梯度核对的输出端"))


# ---------------------------------------------------------------------------
# Room acoustics geometry / RIR / convolution operators
# ---------------------------------------------------------------------------

def _image_positions(node, room, src):
    paths = node["params"]["paths"]
    images = np.zeros((len(paths), 3), dtype=np.float64)
    for p, spec in enumerate(paths):
        image = src.copy()
        axis = spec.get("axis")
        if axis is not None:
            axis = int(axis)
            if spec.get("wall") == "min":
                image[axis] = -src[axis]
            else:
                image[axis] = 2.0 * room[axis] - src[axis]
        images[p] = image
    return images


def _room_paths_forward(node, inputs, ctx):
    room, src, mic = inputs
    images = _image_positions(node, room, src)          # (P,3)
    delta = mic[:, None, :] - images[None, :, :]        # (R,P,3)
    return np.linalg.norm(delta, axis=-1)               # (R,P)


def _room_paths_vjp(node, inputs, output, grad_output):
    room, src, mic = inputs
    paths = node["params"]["paths"]
    images = _image_positions(node, room, src)
    delta = mic[:, None, :] - images[None, :, :]
    dist = np.linalg.norm(delta, axis=-1, keepdims=True)
    unit_mic = delta / dist                             # d d / d mic
    grad_mic = np.sum(grad_output[:, :, None] * unit_mic, axis=1)

    grad_room = np.zeros_like(room)
    grad_src = np.zeros_like(src)
    for p, spec in enumerate(paths):
        g = grad_output[:, p]                           # (R,)
        vec_img = (images[p][None, :] - mic) / dist[:, p, :]  # (R,3) d/d image
        if spec.get("axis") is None:
            j_src = np.ones(3, dtype=np.float64)        # image == src
            grad_src += np.sum(g[:, None] * vec_img * j_src[None, :], axis=0)
        else:
            axis = int(spec["axis"])
            j_src = np.ones(3, dtype=np.float64)
            j_src[axis] = -1.0                          # reflected coordinate
            grad_src += np.sum(g[:, None] * vec_img * j_src[None, :], axis=0)
            if spec.get("wall") == "max":
                grad_room[axis] += float(np.sum(g * vec_img[:, axis]) * 2.0)
    return [grad_room, grad_src, grad_mic]


def _room_paths_local(node, inputs, output):
    room, src, mic = inputs
    images = _image_positions(node, room, src)
    delta = mic[:, None, :] - images[None, :, :]
    dist = np.linalg.norm(delta, axis=-1, keepdims=True)
    return [
        {"input_edge": node["inputs"][0], "kind": "geometry_jacobian",
         "rule": "d distance / d room dims (max-wall image factor 2)"},
        {"input_edge": node["inputs"][1], "kind": "geometry_jacobian",
         "rule": "d distance / d source (direct +1, reflection -1 on axis)"},
        {"input_edge": node["inputs"][2], "kind": "geometry_jacobian",
         "values": (delta / dist)},
    ]


register(OpSpec("room_image_paths", _room_paths_forward, _room_paths_vjp,
                _room_paths_local,
                description="镜像源法路径长度 d[r,p]（几何/麦克风位置可微）"))


def _path_gain_forward(node, inputs, ctx):
    rho, dist = inputs
    order = as_float(node["params"]["reflection_order"])  # (P,)
    floor = float(node["params"].get("distance_floor", 1.0))
    reflect = np.power(rho, order)                        # broadcasts (P,)
    return reflect[None, :] / (dist + floor)


def _path_gain_vjp(node, inputs, output, grad_output):
    rho, dist = inputs
    order = as_float(node["params"]["reflection_order"])
    floor = float(node["params"].get("distance_floor", 1.0))
    denom = dist + floor
    reflect = np.power(rho, order)
    grad_dist = grad_output * (-reflect[None, :]) / denom ** 2
    d_reflect_d_rho = np.where(
        order > 0, order * np.power(rho, np.maximum(order - 1.0, 0.0)), 0.0)
    grad_rho_scalar = np.sum(grad_output / denom * d_reflect_d_rho[None, :])
    grad_rho = np.broadcast_to(grad_rho_scalar, rho.shape).copy()
    return [grad_rho, grad_dist]


def _path_gain_local(node, inputs, output):
    rho, dist = inputs
    order = as_float(node["params"]["reflection_order"])
    floor = float(node["params"].get("distance_floor", 1.0))
    return [
        {"input_edge": node["inputs"][0], "kind": "power_law_derivative",
         "values": np.where(order > 0,
                             order * np.power(rho, np.maximum(order - 1, 0)),
                             0.0)},
        {"input_edge": node["inputs"][1], "kind": "elementwise_partial",
         "values": -np.power(rho, order)[None, :] / (dist + floor) ** 2},
    ]


register(OpSpec("path_reflection_gain", _path_gain_forward,
                _path_gain_vjp, _path_gain_local,
                description="路径反射增益 g = rho^order / (d + d0)，rho=sqrt(1-alpha)"))


def _rir_forward(node, inputs, ctx):
    dist, gain = inputs                       # (R,P), (R,P)
    params = node["params"]
    fs = float(params["fs"])
    taps = int(params["taps"])
    sigma = float(params["sigma_taps"])
    c = float(params.get("speed_of_sound", 343.0))
    support = float(params.get("support_sigma", 4.0))
    tau = dist * (fs / c)                     # (R,P) delay in taps
    t = np.arange(taps, dtype=np.float64)     # (L,)
    diff = t[None, None, :] - tau[:, :, None]
    envelope = np.exp(-(diff ** 2) / (2.0 * sigma ** 2))
    envelope = np.where(np.abs(diff) <= support * sigma, envelope, 0.0)
    return np.sum(gain[:, :, None] * envelope, axis=1)  # (R,L)


def _rir_vjp(node, inputs, output, grad_output):
    dist, gain = inputs
    params = node["params"]
    fs = float(params["fs"])
    taps = int(params["taps"])
    sigma = float(params["sigma_taps"])
    c = float(params.get("speed_of_sound", 343.0))
    support = float(params.get("support_sigma", 4.0))
    tau = dist * (fs / c)
    t = np.arange(taps, dtype=np.float64)
    diff = t[None, None, :] - tau[:, :, None]
    envelope = np.exp(-(diff ** 2) / (2.0 * sigma ** 2))
    envelope = np.where(np.abs(diff) <= support * sigma, envelope, 0.0)
    grad_gain = np.sum(grad_output[:, None, :] * envelope, axis=2)  # (R,P)
    d_h_d_tau = gain[:, :, None] * envelope * diff / (sigma ** 2)
    grad_tau = np.sum(grad_output[:, None, :] * d_h_d_tau, axis=2)  # (R,P)
    grad_dist = grad_tau * (fs / c)
    return [grad_dist, grad_gain]


def _rir_local(node, inputs, output):
    return [
        {"input_edge": node["inputs"][0], "kind": "gaussian_delay_chain",
         "rule": "h += g*exp(-(t-tau)^2/(2 sigma^2)); tau=d*fs/c; "
                 "d h / d d includes exp*(t-tau)/sigma^2 * fs/c"},
        {"input_edge": node["inputs"][1], "kind": "gaussian_envelope",
         "rule": "d h / d g = exp(-(t-tau)^2/(2 sigma^2))"},
    ]


register(OpSpec("rir_gaussian_synthesize", _rir_forward, _rir_vjp,
                _rir_local,
                description="由路径延迟/增益合成可微房间脉冲响应核 (R,L)"))


def _conv_forward(node, inputs, ctx):
    exc, kernel = inputs                      # (T,), (R,L)
    t_len = exc.shape[0]
    r_count, l_len = kernel.shape
    out_len = t_len + l_len - 1
    result = np.zeros((r_count, out_len), dtype=np.float64)
    for t in range(t_len):
        result[:, t:t + l_len] += exc[t] * kernel
    return result


def _conv_vjp(node, inputs, output, grad_output):
    exc, kernel = inputs
    t_len = exc.shape[0]
    l_len = kernel.shape[1]
    grad_exc = np.zeros_like(exc)
    grad_kernel = np.zeros_like(kernel)
    for t in range(t_len):
        window = grad_output[:, t:t + l_len]   # (R,L)
        grad_exc[t] = np.sum(kernel * window)
        grad_kernel += exc[t] * window
    return [grad_exc, grad_kernel]


def _conv_local(node, inputs, output):
    return [
        {"input_edge": node["inputs"][0], "kind": "conv_full_structure",
         "rule": "y[r,k]=sum_t x[t] h[r,k-t]; dL/dx[t]=sum_{r,l} h[r,l] "
                 "g[r,t+l]", "kernel": inputs[1]},
        {"input_edge": node["inputs"][1], "kind": "conv_full_structure",
         "rule": "dL/dh[r,l]=sum_t x[t] g[r,t+l]", "excitation": inputs[0]},
    ]


register(OpSpec("conv1d_full", _conv_forward, _conv_vjp, _conv_local,
                description="沿时间轴全卷积 y = excitation * RIR（含卷积算子）"))


# ---------------------------------------------------------------------------
# Fusion product and designer-style aggressive merge
# ---------------------------------------------------------------------------

def _apply_primitive(step: dict, x: np.ndarray) -> np.ndarray:
    spec = OPS[step["op"]]
    synthetic = {"id": f"<fused:{step['op']}>", "op": step["op"],
                 "params": step.get("params", {})}
    return spec.forward(synthetic, [x], {})


def _fused_chain_forward(node, inputs, ctx):
    x = inputs[0]
    with np.errstate(all="ignore"):
        for step in node["params"]["steps"]:
            x = _apply_primitive(step, x)
    return x


def _fused_chain_vjp(node, inputs, output, grad_output):
    steps = node["params"]["steps"]
    values = [inputs[0]]
    cur = inputs[0]
    for step in steps:
        cur = _apply_primitive(step, cur)
        values.append(cur)
    grad = grad_output
    for pos in range(len(steps) - 1, -1, -1):
        step = steps[pos]
        spec = OPS[step["op"]]
        synthetic = {"id": f"<fused:{step['op']}>", "op": step["op"],
                     "params": step.get("params", {})}
        grad = spec.vjp(synthetic, [values[pos]], values[pos + 1], grad)[0]
    return [grad]


def _fused_chain_local(node, inputs, output):
    return [{"input_edge": node["inputs"][0], "kind": "composed_chain",
             "steps": [s["op"] for s in node["params"]["steps"]],
             "expression": node["params"].get("expression", "")}]


def _fused_chain_domain(node, inputs):
    # Expose the argument of every log/sqrt primitive inside the composition so
    # the domain audit sees exactly what the fused kernel evaluates.
    exposed = []
    cur = inputs[0]
    for step in node["params"]["steps"]:
        spec = OPS[step["op"]]
        synthetic = {"id": f"<fused:{step['op']}>", "op": step["op"],
                     "params": step.get("params", {})}
        if spec.domain_log_inputs is not None:
            exposed.extend(spec.domain_log_inputs(synthetic, [cur]))
        cur = spec.forward(synthetic, [cur], {})
    return exposed


register(OpSpec("fused_chain", _fused_chain_forward, _fused_chain_vjp,
                _fused_chain_local, domain_log_inputs=_fused_chain_domain,
                description="保守融合产物：按原顺序组合多个逐元素一元算子"))


def _naive_logpower_forward(node, inputs, ctx):
    # Designer-style aggressive merge under test. It rewrites
    # log(power(x) + floor) then scale/bias as scale * (2*log(x)) + bias,
    # dropping the power-square domain guard and the floor.
    x = inputs[0]
    params = node["params"]
    scale = as_float(params.get("scale", 1.0))
    bias = as_float(params.get("bias", 0.0))
    with np.errstate(all="ignore"):
        return scale * (2.0 * np.log(x)) + bias


def _naive_logpower_vjp(node, inputs, output, grad_output):
    x = inputs[0]
    scale = as_float(node["params"].get("scale", 1.0))
    with np.errstate(all="ignore"):
        grad_x = grad_output * scale * (2.0 / x)
    return [grad_x]


def _naive_logpower_local(node, inputs, output):
    return [{"input_edge": node["inputs"][0], "kind": "rewritten_log_derivative",
             "rule": "d [c*(2 ln x) + b] / dx = 2c / x",
             "rewrite": node["params"].get("rewrite", "")}]


def _naive_logpower_domain(node, inputs):
    return [inputs[0]]


register(OpSpec("fused_naive_logpower", _naive_logpower_forward,
                _naive_logpower_vjp, _naive_logpower_local,
                domain_log_inputs=_naive_logpower_domain,
                domain_sensitive=True,
                description="激进合并候选：log(power(x)) 被错误改写为 2*log(x)"))
