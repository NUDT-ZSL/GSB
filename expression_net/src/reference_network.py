"""Reference expression network built entirely on the reverse-mode AD engine.

It mirrors ``ExpressionNet`` but constructs a RefTensor graph and reuses the
main network's initial parameter values, so the two implementations can be
compared element by element on identical data and weights.
"""

import numpy as np

from .reference_autodiff import (
    RefTensor,
    ref_add_bias,
    ref_gelu,
    ref_matmul,
    ref_sigmoid,
    ref_sqrt,
)


def _ref_linear(x, weight, bias):
    return ref_add_bias(ref_matmul(x, weight), bias)


def _ref_layer_norm(x, gamma, beta, cfg):
    mean = x.mean(axis=-1, keepdims=True)
    centered = x - mean
    var = (centered**2).mean(axis=-1, keepdims=True)
    var = _floor(var, cfg["variance_floor"])
    inv_std = ref_sqrt(var + cfg["epsilon"]) ** -1
    normalized = centered * inv_std
    return normalized * gamma + beta


def _ref_rms_norm(x, gamma, cfg):
    var = (x**2).mean(axis=-1, keepdims=True)
    var = _floor(var, cfg["variance_floor"])
    inv_std = ref_sqrt(var + cfg["epsilon"]) ** -1
    normalized = x * inv_std
    return normalized * gamma


def _floor(node, floor):
    out_val = np.maximum(node.value, floor)

    def bwd(g):
        node.grad += g * (node.value >= floor).astype(np.float64)

    return RefTensor(out_val, (node,), bwd)


def reference_network_forward(net, x):
    """Build an AD graph reusing the main network's current parameter arrays."""
    cfg = net.cfg
    xt = RefTensor(np.asarray(x, dtype=np.float64))
    ref_params = {}
    h = xt

    for idx, (linear, composite) in enumerate(
        zip(net.linears, net.composites)
    ):
        w = RefTensor(linear.weight)
        b = RefTensor(linear.bias)
        ref_params["linear_%d.weight" % idx] = w
        ref_params["linear_%d.bias" % idx] = b
        h = _ref_linear(h, w, b)

        gamma = RefTensor(composite.gamma)
        ref_params["composite_%d.gamma" % idx] = gamma
        if cfg["normalization"] == "LayerNorm":
            beta = RefTensor(composite.beta)
            ref_params["composite_%d.beta" % idx] = beta
            pre = _ref_layer_norm(h, gamma, beta, cfg)
        else:
            pre = _ref_rms_norm(h, gamma, cfg)
        if cfg["activation"] == "GELU":
            h = ref_gelu(pre)
        else:
            h = ref_sigmoid(pre)

    head_w = RefTensor(net.head.weight)
    head_b = RefTensor(net.head.bias)
    ref_params["linear_head.weight"] = head_w
    ref_params["linear_head.bias"] = head_b
    pred = _ref_linear(h, head_w, head_b)
    return pred, xt, ref_params


def reference_network_grads(net, x, target):
    """Return reference forward prediction and all parameter gradients."""
    pred, xt, ref_params = reference_network_forward(net, x)
    target_t = RefTensor(np.asarray(target, dtype=np.float64))
    diff = pred - target_t
    n = pred.value.size
    loss = (diff**2).sum(axis=None, keepdims=False)
    # Inject the 1/N mean scaling used by the manual MSE gradient.
    loss.backward(upstream=np.ones_like(loss.value) / n)

    grads = {name: node.grad for name, node in ref_params.items()}
    grads["input"] = xt.grad
    return {"pred": pred.value, "grads": grads}
