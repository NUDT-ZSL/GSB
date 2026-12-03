"""Composite activation layer: (LayerNorm | RMSNorm) -> affine -> (GELU | Sigmoid).

The forward pass is written for numerical stability (centering, eps handling,
extreme-value clipping and saturation guards) and records every intermediate
statistic. The backward pass is a hand-derived Jacobian chain rule; no
automatic-differentiation framework is used to produce the main gradients.
"""

import numpy as np


def gelu_tanh_raw(z):
    """Naive GELU (tanh approx) without any internal guard."""
    return 0.5 * z * (1.0 + np.tanh(np.sqrt(2.0 / np.pi) * (z + 0.044715 * z**3)))


def gelu_tanh_stable(z):
    """Overflow-protected GELU (tanh approx)."""
    z_safe = np.clip(z, -1e4, 1e4)
    inner = np.sqrt(2.0 / np.pi) * (z_safe + 0.044715 * z_safe**3)
    return 0.5 * z_safe * (1.0 + np.tanh(inner))


def gelu_tanh_deriv(z):
    """Analytic derivative of the tanh-approx GELU."""
    z_safe = np.clip(z, -1e4, 1e4)
    const = np.sqrt(2.0 / np.pi)
    inner = const * (z_safe + 0.044715 * z_safe**3)
    tanh_inner = np.tanh(inner)
    inner_deriv = const * (1.0 + 3.0 * 0.044715 * z_safe**2)
    return 0.5 * (1.0 + tanh_inner) + 0.5 * z_safe * (1.0 - tanh_inner**2) * inner_deriv


def sigmoid_raw(z):
    return 1.0 / (1.0 + np.exp(-z))


def sigmoid_stable(z):
    """Branchwise stable sigmoid avoiding positive-argument exp overflow."""
    out = np.empty_like(z, dtype=np.float64)
    positive = z >= 0.0
    out[positive] = 1.0 / (1.0 + np.exp(-z[positive]))
    exp_pos = np.exp(z[~positive])
    out[~positive] = exp_pos / (1.0 + exp_pos)
    return out


class CompositeActivation:
    """Normalization + optional affine scale/bias + activation."""

    def __init__(self, num_features, cfg, name="composite"):
        self.num_features = num_features
        self.name = name
        self.normalization = cfg["normalization"]
        self.activation = cfg["activation"]
        self.epsilon = float(cfg["epsilon"])
        self.variance_floor = float(cfg["variance_floor"])
        self.extreme_clip = float(cfg["extreme_input_clip"])
        self.gelu_sat = float(cfg["gelu_sat_thresh"])
        self.sigmoid_sat = float(cfg["sigmoid_sat_thresh"])
        self.grad_floor = float(cfg["grad_protect_floor"])

        rng = np.random.default_rng(cfg["seed"] + abs(hash(name)) % 100000)
        self.gamma = rng.normal(1.0, 0.05, size=(num_features,)).astype(np.float64)
        # RMSNorm has no bias; LayerNorm keeps a trainable bias.
        self.beta = (
            rng.normal(0.0, 0.05, size=(num_features,)).astype(np.float64)
            if self.normalization == "LayerNorm"
            else None
        )
        self.cache = {}
        self.last_stability = {}

    # ---------------------------------------------------------------- forward
    def forward(self, x, record_stability=True):
        x = np.asarray(x, dtype=np.float64)

        # --- extreme input protection (centering alone cannot remove scale) ---
        overflow_mask = np.abs(x) > self.extreme_clip
        x_clip = np.clip(x, -self.extreme_clip, self.extreme_clip)

        if self.normalization == "LayerNorm":
            mean = np.mean(x_clip, axis=-1, keepdims=True)
            x_centered = x_clip - mean  # explicit centering for stability
            var_raw = np.mean(x_centered**2, axis=-1, keepdims=True)
        elif self.normalization == "RMSNorm":
            mean = np.zeros((x_clip.shape[0], 1), dtype=np.float64)
            x_centered = x_clip
            var_raw = np.mean(x_clip**2, axis=-1, keepdims=True)
        else:
            raise ValueError("unknown normalization: %s" % self.normalization)

        # --- tiny variance / eps handling ---
        tiny_var_mask = var_raw < self.variance_floor
        var_used = np.maximum(var_raw, self.variance_floor)
        inv_std = 1.0 / np.sqrt(var_used + self.epsilon)
        normalized = x_centered * inv_std

        if self.normalization == "LayerNorm":
            pre_act = normalized * self.gamma + self.beta
        else:
            pre_act = normalized * self.gamma

        # --- activation with saturation / overflow protection ---
        if self.activation == "GELU":
            out_raw = gelu_tanh_raw(pre_act)
            out = gelu_tanh_stable(pre_act)
            sat_mask = np.abs(pre_act) > self.gelu_sat
            underflow_mask = np.abs(pre_act) < self.grad_floor
        elif self.activation == "Sigmoid":
            out_raw = sigmoid_raw(pre_act)
            out = sigmoid_stable(pre_act)
            sat_mask = np.abs(pre_act) > self.sigmoid_sat
            underflow_mask = (np.abs(pre_act) < self.grad_floor) | (
                (pre_act < 0.0) & (pre_act < -self.sigmoid_sat * 0.5)
                & (np.exp(np.clip(pre_act, -50.0, 50.0)) < self.grad_floor)
            )
        else:
            raise ValueError("unknown activation: %s" % self.activation)

        self.cache = {
            "x": x,
            "x_clip": x_clip,
            "mean": mean,
            "x_centered": x_centered,
            "var_raw": var_raw,
            "var_used": var_used,
            "inv_std": inv_std,
            "normalized": normalized,
            "pre_act": pre_act,
            "out": out,
        }

        if record_stability:
            self.last_stability = self._build_stability(
                x, x_clip, overflow_mask, var_raw, var_used, tiny_var_mask,
                pre_act, out_raw, out, sat_mask, underflow_mask,
            )
        return out

    def _build_stability(self, x, x_clip, overflow_mask, var_raw, var_used,
                         tiny_var_mask, pre_act, out_raw, out,
                         sat_mask, underflow_mask):
        finite_raw = np.isfinite(out_raw)
        raw_vs_guard = np.where(finite_raw, np.abs(out_raw - out), np.abs(out))
        return {
            "layer": self.name,
            "normalization": self.normalization,
            "activation": self.activation,
            "element_count": int(x.size),
            "input_clip": {
                "elements_outside_clip_bounds": int(overflow_mask.sum()),
                "max_abs_input": float(np.max(np.abs(x))),
                "max_abs_diff_after_clip": float(np.max(np.abs(x - x_clip))),
            },
            "variance": {
                "min_raw_variance": float(np.min(var_raw)),
                "min_used_variance": float(np.min(var_used)),
                "tiny_variance_elements": int(np.broadcast_to(tiny_var_mask, var_raw.shape).sum()),
                "max_abs_var_diff": float(np.max(np.abs(var_used - var_raw))),
                "epsilon": self.epsilon,
            },
            "activation_guards": {
                "saturated_elements": int(sat_mask.sum()),
                "underflow_protected_elements": int(underflow_mask.sum()),
                "raw_produced_nan_or_inf": int((~finite_raw).sum()),
                "max_abs_diff_raw_vs_protected": float(np.max(raw_vs_guard)),
                "mean_abs_diff_raw_vs_protected": float(np.mean(raw_vs_guard)),
            },
            "elementwise": {
                "overflow_guard_mask": overflow_mask.astype(bool),
                "tiny_variance_mask": np.broadcast_to(tiny_var_mask, x.shape).astype(bool),
                "saturation_mask": sat_mask.astype(bool),
                "underflow_mask": underflow_mask.astype(bool),
                "raw_minus_protected": (out_raw - out).astype(np.float64),
            },
        }

    # ---------------------------------------------------------------- backward
    def backward(self, grad_out):
        """Hand-derived chain rule. Returns dict of gradients grouped by layer."""
        c = self.cache
        grad_out = np.asarray(grad_out, dtype=np.float64)

        # ---- activation Jacobian (elementwise) ----
        if self.activation == "GELU":
            d_act = gelu_tanh_deriv(c["pre_act"])
        else:
            sig = sigmoid_stable(c["pre_act"])
            d_act = sig * (1.0 - sig)

        # Saturation-region diagnostics: flag near-vanishing activation grads.
        # The main gradient stays exact (so it matches the independent AD
        # reference); protection is reported, not substituted into the math.
        sat_vanish = d_act < self.grad_floor
        d_act_protected = np.where(sat_vanish, self.grad_floor, d_act)
        grad_pre = grad_out * d_act

        # ---- affine ----
        grad_gamma = np.sum(grad_pre * c["normalized"], axis=0)
        grad_beta = (
            np.sum(grad_pre, axis=0) if self.normalization == "LayerNorm" else None
        )
        grad_norm = grad_pre * self.gamma

        # ---- normalization Jacobian ----
        inv_std = c["inv_std"]
        if self.normalization == "LayerNorm":
            n = self.num_features
            g_xc = grad_norm * inv_std
            g_var = np.sum(
                grad_norm * c["x_centered"] * -0.5 * inv_std**3,
                axis=-1, keepdims=True,
            )
            g_mu = np.sum(-g_xc, axis=-1, keepdims=True) + g_var * np.mean(
                -2.0 * c["x_centered"], axis=-1, keepdims=True
            )
            grad_x = g_xc + g_var * 2.0 * c["x_centered"] / n + g_mu / n
        else:
            # RMSNorm: x_hat = x / sqrt(mean(x^2)+eps), no centering.
            # dL/dx = inv_std*dL/dxhat - x * (sum(dL/dxhat * x) * inv_std)
            #         / (N * mean_sq)
            n = self.num_features
            mean_sq = c["var_used"] + self.epsilon
            dot = np.sum(grad_norm * c["x_clip"], axis=-1, keepdims=True)
            grad_x = grad_norm * inv_std - c["x_clip"] * (dot * inv_std / (n * mean_sq))

        grads = {
            self.name: {
                "grad_input": grad_x.astype(np.float64),
                "grad_gamma": grad_gamma.astype(np.float64),
                "grad_beta": None if grad_beta is None else grad_beta.astype(np.float64),
                "activation_deriv": d_act.astype(np.float64),
                "activation_deriv_protected_floor_diagnostic":
                    d_act_protected.astype(np.float64),
                "saturation_vanish_elements": int(sat_vanish.sum()),
            }
        }
        return grads

    def parameters(self):
        params = {"gamma": self.gamma}
        if self.beta is not None:
            params["beta"] = self.beta
        return params

    def statistics(self):
        """Per-layer intermediate statistics for error attribution."""
        c = self.cache
        if not c:
            return {}
        return {
            "layer": self.name,
            "normalization": self.normalization,
            "activation": self.activation,
            "mean": _stats(c["mean"]),
            "raw_variance": _stats(c["var_raw"]),
            "used_variance": _stats(c["var_used"]),
            "inv_std": _stats(c["inv_std"]),
            "normalized": _stats(c["normalized"]),
            "pre_activation": _stats(c["pre_act"]),
            "activation_output": _stats(c["out"]),
        }
def _stats(tensor):
    tensor = np.asarray(tensor, dtype=np.float64)
    return {
        "shape": list(tensor.shape),
        "min": float(np.min(tensor)),
        "max": float(np.max(tensor)),
        "mean": float(np.mean(tensor)),
        "std": float(np.std(tensor)),
        "has_nan": bool(np.isnan(tensor).any()),
        "has_inf": bool(np.isinf(tensor).any()),
    }
