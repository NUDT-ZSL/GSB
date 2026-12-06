"""Relative depth estimation from a single grayscale inspection photo."""

import numpy as np

SCALES = (1.0, 2.0, 4.0)
LAMBDA_SMOOTH = 0.8
DATA_LOWPASS_SIGMA = 1.5
LOW_TEXTURE_QUANTILE = 0.25
CG_TOL = 1e-12
CG_MAXITER = 4000


def gaussian_kernel1d(sigma):
    radius = max(1, int(3.0 * sigma))
    x = np.arange(-radius, radius + 1, dtype=np.float64)
    k = np.exp(-0.5 * (x / sigma) ** 2)
    return k / k.sum()


def _convolve_axis(img, kernel, axis):
    radius = (kernel.size - 1) // 2
    pad = [(0, 0)] * img.ndim
    pad[axis] = (radius, radius)
    padded = np.pad(img, pad, mode="edge")
    out = np.zeros_like(img)
    for i, w in enumerate(kernel):
        sl = [slice(None)] * img.ndim
        sl[axis] = slice(i, i + img.shape[axis])
        out += w * padded[tuple(sl)]
    return out


def gaussian_blur(img, sigma):
    k = gaussian_kernel1d(sigma)
    return _convolve_axis(_convolve_axis(img, k, 0), k, 1)


def _grad_mag(img):
    gx = np.zeros_like(img)
    gy = np.zeros_like(img)
    gx[:, 1:-1] = 0.5 * (img[:, 2:] - img[:, :-2])
    gx[:, 0] = img[:, 1] - img[:, 0]
    gx[:, -1] = img[:, -1] - img[:, -2]
    gy[1:-1, :] = 0.5 * (img[2:, :] - img[:-2, :])
    gy[0, :] = img[1, :] - img[0, :]
    gy[-1, :] = img[-1, :] - img[-2, :]
    return np.hypot(gx, gy)


def multi_scale_texture_energy(img):
    energy = np.zeros_like(img)
    for sigma in SCALES:
        energy += _grad_mag(gaussian_blur(img, sigma))
    return energy


def _laplacian(x, w_right, w_down):
    out = np.zeros_like(x)
    d = (x[:, :-1] - x[:, 1:]) * w_right
    out[:, :-1] += d
    out[:, 1:] -= d
    d = (x[:-1, :] - x[1:, :]) * w_down
    out[:-1, :] += d
    out[1:, :] -= d
    return out


def _cg_solve(matvec, b, tol=CG_TOL, maxiter=CG_MAXITER):
    x = b.copy()
    r = b - matvec(x)
    p = r.copy()
    rs = float(np.dot(r.ravel(), r.ravel()))
    bnorm = float(np.sqrt(np.dot(b.ravel(), b.ravel()))) + 1e-30
    for _ in range(maxiter):
        ap = matvec(p)
        alpha = rs / (float(np.dot(p.ravel(), ap.ravel())) + 1e-30)
        x += alpha * p
        r -= alpha * ap
        rs_new = float(np.dot(r.ravel(), r.ravel()))
        if np.sqrt(rs_new) / bnorm < tol:
            rs = rs_new
            break
        p = r + (rs_new / rs) * p
        rs = rs_new
    return x


def estimate_relative_depth(img):
    """Return (rel_depth, residual, low_texture_mask, diagnostics)."""
    img = np.asarray(img, dtype=np.float64)
    energy = multi_scale_texture_energy(img)
    e_med = float(np.median(energy)) + 1e-12

    w_data = energy / (energy + e_med)
    low_texture = energy < LOW_TEXTURE_QUANTILE * e_med

    g = _grad_mag(gaussian_blur(img, 1.0))
    tau = float(np.quantile(g, 0.7)) + 1e-12
    w_edge = np.exp(-((g / tau) ** 2))
    w_right = 0.5 * (w_edge[:, :-1] + w_edge[:, 1:])
    w_down = 0.5 * (w_edge[:-1, :] + w_edge[1:, :])

    low_passed = gaussian_blur(img, DATA_LOWPASS_SIGMA)
    d0 = low_passed / (float(low_passed.mean()) + 1e-12)
    b = w_data * d0

    def matvec(x):
        return w_data * x + LAMBDA_SMOOTH * _laplacian(x, w_right, w_down)

    depth = _cg_solve(matvec, b)
    residual = matvec(depth) - b
    diagnostics = {
        "lambda_smooth": LAMBDA_SMOOTH,
        "texture_median": e_med,
        "low_texture_pixels": int(low_texture.sum()),
        "residual_max": float(np.abs(residual).max()),
    }
    return depth, residual, low_texture, diagnostics
