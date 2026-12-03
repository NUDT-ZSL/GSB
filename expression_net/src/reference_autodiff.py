"""Independent reverse-mode automatic differentiation reference.

This is a self-contained scalar/tensor reverse-mode AD engine written from
scratch. It shares no gradient code with ``composite.py`` / ``network.py`` and
is used as the objective baseline for elementwise gradient comparison. A
central finite-difference checker is also provided as a second opinion.
"""

import numpy as np

from .composite import gelu_tanh_stable, sigmoid_stable


def _unbroadcast(grad, shape):
    while grad.ndim > len(shape):
        grad = grad.sum(axis=0)
    for axis, size in enumerate(shape):
        if size == 1:
            grad = grad.sum(axis=axis, keepdims=True)
    return grad.reshape(shape)


class RefTensor:
    """A tensor node tracking a topological graph for reverse-mode AD."""

    def __init__(self, value, parents=(), backward=None):
        self.value = np.asarray(value, dtype=np.float64)
        self.parents = parents
        self._backward = backward
        self.grad = np.zeros_like(self.value)

    def _topo(self):
        order, visited = [], set()

        def walk(node):
            if id(node) in visited:
                return
            visited.add(id(node))
            for parent in node.parents:
                walk(parent)
            order.append(node)

        walk(self)
        return order

    def backward(self, upstream=None):
        if upstream is None:
            upstream = np.ones_like(self.value)
        self.grad = np.asarray(upstream, dtype=np.float64)
        for node in reversed(self._topo()):
            if node._backward is not None:
                node._backward(node.grad)

    # ----- ops -----
    def __add__(self, other):
        other = _lift(other)

        def bwd(g):
            self.grad += _unbroadcast(g, self.value.shape)
            other.grad += _unbroadcast(g, other.value.shape)

        return RefTensor(self.value + other.value, (self, other), bwd)

    def __radd__(self, other):
        return self.__add__(other)

    def __neg__(self):
        return self.__mul__(-1.0)

    def __sub__(self, other):
        other = _lift(other)

        def bwd(g):
            self.grad += _unbroadcast(g, self.value.shape)
            other.grad -= _unbroadcast(g, other.value.shape)

        return RefTensor(self.value - other.value, (self, other), bwd)

    def __mul__(self, other):
        other = _lift(other)

        def bwd(g):
            self.grad += _unbroadcast(g * other.value, self.value.shape)
            other.grad += _unbroadcast(g * self.value, other.value.shape)

        return RefTensor(self.value * other.value, (self, other), bwd)

    def __rmul__(self, other):
        return self.__mul__(other)

    def __truediv__(self, other):
        other = _lift(other)

        def bwd(g):
            self.grad += _unbroadcast(g / other.value, self.value.shape)
            other.grad += _unbroadcast(
                -g * self.value / (other.value**2), other.value.shape
            )

        return RefTensor(self.value / other.value, (self, other), bwd)

    def __pow__(self, power):
        assert isinstance(power, (int, float))
        out_val = self.value**power

        def bwd(g):
            self.grad += g * power * self.value ** (power - 1)

        return RefTensor(out_val, (self,), bwd)

    def sum(self, axis=-1, keepdims=True):
        if axis is None:
            out_val = np.array(self.value.sum())
            in_shape = self.value.shape

            def bwd(g):
                self.grad += np.broadcast_to(np.asarray(g), in_shape).copy()

            return RefTensor(out_val, (self,), bwd)
        out_val = self.value.sum(axis=axis, keepdims=keepdims)

        def bwd(g):
            self.grad += np.broadcast_to(g, self.value.shape).copy()

        return RefTensor(out_val, (self,), bwd)

    def mean(self, axis=-1, keepdims=True):
        if axis is None:
            n = self.value.size
            out_val = np.array(self.value.mean())
            in_shape = self.value.shape

            def bwd(g):
                self.grad += np.broadcast_to(
                    np.asarray(g) / n, in_shape
                ).copy()

            return RefTensor(out_val, (self,), bwd)
        n = self.value.shape[axis]
        out_val = self.value.mean(axis=axis, keepdims=keepdims)

        def bwd(g):
            self.grad += np.broadcast_to(g / n, self.value.shape).copy()

        return RefTensor(out_val, (self,), bwd)


def _lift(value):
    return value if isinstance(value, RefTensor) else RefTensor(value)


def ref_sqrt(node):
    out_val = np.sqrt(node.value)

    def bwd(g):
        node.grad += g * 0.5 / (out_val + 1e-30)

    return RefTensor(out_val, (node,), bwd)


def ref_exp(node):
    out_val = np.exp(np.clip(node.value, -50.0, 50.0))

    def bwd(g):
        node.grad += g * out_val

    return RefTensor(out_val, (node,), bwd)


def ref_tanh(node):
    out_val = np.tanh(node.value)

    def bwd(g):
        node.grad += g * (1.0 - out_val**2)

    return RefTensor(out_val, (node,), bwd)


def ref_matmul(a, b):
    """Matrix multiplication node with explicit reverse rules."""
    a = _lift(a)
    b = _lift(b)
    out_val = a.value @ b.value

    def bwd(g):
        a.grad += g @ b.value.T
        b.grad += a.value.T @ g

    return RefTensor(out_val, (a, b), bwd)


def ref_add_bias(node, bias):
    """Bias broadcast-add node."""
    bias = _lift(bias)
    out_val = node.value + bias.value

    def bwd(g):
        node.grad += g
        bias.grad += _unbroadcast(g, bias.value.shape)

    return RefTensor(out_val, (node, bias), bwd)


def ref_gelu(node):
    """Reference GELU built explicitly from RefTensor primitive ops."""
    const = np.sqrt(2.0 / np.pi)
    inner = const * (node + 0.044715 * node**3)
    return 0.5 * node * (1.0 + ref_tanh(inner))


def ref_sigmoid(node):
    """Reference sigmoid built explicitly from RefTensor exp primitive."""
    one = _lift(np.ones_like(node.value))
    return one / (one + ref_exp(-node))


def reference_composite_forward(x, gamma, beta, cfg):
    """Mirror CompositeActivation.forward using the AD graph."""
    x = np.clip(np.asarray(x, dtype=np.float64), -cfg["extreme_input_clip"],
                cfg["extreme_input_clip"])
    xt = RefTensor(x)
    gamma_t = RefTensor(gamma)
    beta_t = RefTensor(beta) if beta is not None else None

    if cfg["normalization"] == "LayerNorm":
        mean = xt.mean(axis=-1, keepdims=True)
        centered = xt - mean
        var = (centered**2).mean(axis=-1, keepdims=True)
        var = _max_floor(var, cfg["variance_floor"])
        inv_std = ref_sqrt(var + cfg["epsilon"]) ** -1
        normalized = centered * inv_std
        pre = normalized * gamma_t + beta_t
    else:
        var = (xt**2).mean(axis=-1, keepdims=True)
        var = _max_floor(var, cfg["variance_floor"])
        inv_std = ref_sqrt(var + cfg["epsilon"]) ** -1
        normalized = xt * inv_std
        pre = normalized * gamma_t

    if cfg["activation"] == "GELU":
        out = ref_gelu(pre)
    else:
        out = ref_sigmoid(pre)
    return out, {"x": xt, "gamma": gamma_t, "beta": beta_t}


def _max_floor(node, floor):
    out_val = np.maximum(node.value, floor)

    def bwd(g):
        node.grad += g * (node.value >= floor).astype(np.float64)

    return RefTensor(out_val, (node,), bwd)


def reference_composite_grads(x, grad_out, gamma, beta, cfg):
    """Run reverse-mode AD and return grad_input / grad_gamma / grad_beta."""
    out, nodes = reference_composite_forward(x, gamma, beta, cfg)
    # sum(out * grad_out) makes the scalar loss whose upstream is grad_out.
    scalar = (out * RefTensor(grad_out)).sum(axis=None, keepdims=False)
    scalar.backward()
    return {
        "forward": out.value,
        "grad_input": nodes["x"].grad,
        "grad_gamma": nodes["gamma"].grad,
        "grad_beta": None if nodes["beta"] is None else nodes["beta"].grad,
    }


def numerical_gradient(loss_fn, param, h=1e-5):
    """Central finite differences, independent of both manual and AD code."""
    grad = np.zeros_like(param, dtype=np.float64)
    it = np.nditer(param, flags=["multi_index"], op_flags=["readwrite"])
    while not it.finished:
        idx = it.multi_index
        original = param[idx]
        param[idx] = original + h
        plus = loss_fn()
        param[idx] = original - h
        minus = loss_fn()
        param[idx] = original
        grad[idx] = (plus - minus) / (2.0 * h)
        it.iternext()
    return grad


def numerical_composite_grads(x, gamma, beta, cfg, h=1e-5):
    """Finite-difference gradients of a scalar loss through one composite layer."""

    def forward_value(data, g, b):
        out, _ = reference_composite_forward(data, g, b, cfg)
        return out.value

    # Use a fixed random upstream weight to define a scalar loss.
    rng = np.random.default_rng(0)
    weight = rng.normal(size=x.shape)

    loss_x = lambda: float(np.sum(forward_value(x, gamma, beta) * weight))
    num_grad_x = numerical_gradient(loss_x, x, h)
    loss_g = lambda: float(np.sum(forward_value(x, gamma, beta) * weight))
    num_grad_gamma = numerical_gradient(loss_g, gamma, h)
    num_grad_beta = None
    if beta is not None:
        loss_b = lambda: float(np.sum(forward_value(x, gamma, beta) * weight))
        num_grad_beta = numerical_gradient(loss_b, beta, h)

    # Analytic AD gradient of the same scalar loss for cross checking.
    ad = reference_composite_grads(x, weight, gamma, beta, cfg)
    return {
        "upstream_weight": weight,
        "numerical": {
            "grad_input": num_grad_x,
            "grad_gamma": num_grad_gamma,
            "grad_beta": num_grad_beta,
        },
        "autodiff": ad,
    }


# Re-export stable scalar activations for parity tests.
__all__ = [
    "RefTensor",
    "reference_composite_forward",
    "reference_composite_grads",
    "numerical_gradient",
    "numerical_composite_grads",
    "gelu_tanh_stable",
    "sigmoid_stable",
]
