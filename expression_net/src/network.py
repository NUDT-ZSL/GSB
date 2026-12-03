"""Small expression-generation network with hand-written forward/backward.

Architecture: Linear -> CompositeActivation -> Linear -> CompositeActivation
              -> Linear (regression head).
All gradients are derived manually; reference_autodiff.py only validates them.
"""

import numpy as np

from .composite import CompositeActivation


class Linear:
    def __init__(self, in_dim, out_dim, seed, name="linear"):
        rng = np.random.default_rng(seed)
        scale = np.sqrt(1.0 / in_dim)
        self.weight = rng.normal(0.0, scale, size=(in_dim, out_dim))
        self.bias = np.zeros((out_dim,), dtype=np.float64)
        self.name = name
        self.cache = {}

    def forward(self, x):
        self.cache["x"] = np.asarray(x, dtype=np.float64)
        return self.cache["x"] @ self.weight + self.bias

    def backward(self, grad_out):
        x = self.cache["x"]
        # grad_out is already scaled by the loss (includes the 1/N mean term).
        grad_weight = x.T @ grad_out
        grad_bias = np.sum(grad_out, axis=0)
        grad_input = grad_out @ self.weight.T
        return grad_input, {
            self.name: {
                "grad_weight": grad_weight,
                "grad_bias": grad_bias,
            }
        }

    def parameters(self):
        return {"weight": self.weight, "bias": self.bias}


def mse_loss(pred, target):
    diff = pred - target
    return float(np.mean(diff**2)), diff


def mse_grad(pred, target):
    return 2.0 * (pred - target) / pred.size


class ExpressionNet:
    def __init__(self, in_dim, hidden_dims, out_dim, cfg):
        self.cfg = cfg
        seed = cfg["seed"]
        dims = [in_dim] + list(hidden_dims)
        self.linears = []
        self.composites = []
        for layer_idx in range(len(hidden_dims)):
            self.linears.append(
                Linear(dims[layer_idx], dims[layer_idx + 1],
                       seed + layer_idx * 17, name="linear_%d" % layer_idx)
            )
            self.composites.append(
                CompositeActivation(
                    dims[layer_idx + 1], cfg, name="composite_%d" % layer_idx
                )
            )
        self.head = Linear(dims[-1], out_dim, seed + 999, name="linear_head")

    def forward(self, x, record_stability=True):
        activations = [np.asarray(x, dtype=np.float64)]
        for linear, composite in zip(self.linears, self.composites):
            h = linear.forward(activations[-1])
            a = composite.forward(h, record_stability=record_stability)
            activations.append(a)
        pred = self.head.forward(activations[-1])
        self.activations = activations
        return pred

    def backward(self, pred, target):
        """Full manual backprop. Returns grads grouped per layer."""
        grads = {}
        grad = mse_grad(pred, target)
        grad, head_grads = self.head.backward(grad)
        grads.update(head_grads)

        for layer_idx in reversed(range(len(self.composites))):
            composite = self.composites[layer_idx]
            comp_grads = composite.backward(grad)
            grads.update(comp_grads)
            grad = comp_grads[composite.name]["grad_input"]
            grad, linear_grads = self.linears[layer_idx].backward(grad)
            grads.update(linear_grads)
        return grads

    def layer_parameters(self):
        params = []
        for idx, (linear, composite) in enumerate(
            zip(self.linears, self.composites)
        ):
            params.append(("linear_%d" % idx, linear.parameters()))
            params.append(("composite_%d" % idx, composite.parameters()))
        params.append(("linear_head", self.head.parameters()))
        return params

    def snapshot(self):
        snap = {}
        for name, params in self.layer_parameters():
            snap[name] = {key: value.copy() for key, value in params.items()}
        return snap

    def load_snapshot(self, snap):
        mapping = dict(self.layer_parameters())
        for name, params in snap.items():
            for key, value in params.items():
                mapping[name][key][...] = value

    def step(self, grads, learning_rate):
        update_norms = {}
        for name, params in self.layer_parameters():
            for key, param in params.items():
                if name.startswith("composite_") and key == "beta" and param is None:
                    continue
                g = grads[name]["grad_" + key]
                update_norms["%s.%s" % (name, key)] = float(np.linalg.norm(g))
                param -= learning_rate * g
        return update_norms

    def statistics(self):
        return [comp.statistics() for comp in self.composites]

    def stability_reports(self):
        return [comp.last_stability for comp in self.composites if comp.last_stability]
