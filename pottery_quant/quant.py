"""对称量化参数、缩放分组、整数码生成与饱和审计。

量化约定（严格对称、有符号整数码）：

    QMAX = 2^(bit_width-1) - 1      # int8 -> 127, int4 -> 7, int16 -> 32767
    QMIN = -QMAX                     # 对称码区间
    B_g  = 标定界（默认取组内观测绝对值极大值；诊断路径可取分位数界）
    s_g  = B_g / QMAX                # 反量化步长（scale）
    zp_g = 0                         # 对称量化零点恒为 0
    q    = clamp(round(x / s_g), QMIN, QMAX)

可表示实值区间为 ``[QMIN*s, QMAX*s] = [-B_g, B_g]``，``±B_g`` 即饱和边界。
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any

import numpy as np


CODE_DTYPE = {4: np.int8, 8: np.int8, 16: np.int16}


def symmetric_code_bounds(bit_width: int) -> tuple[int, int, int]:
    qmax = 2 ** (int(bit_width) - 1) - 1
    return -qmax, qmax, qmax


def build_scale_groups(granularity: str, blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按缩放粒度把 K 个通道划分为共享缩放因子的组。

    - per_channel:    每通道一组（块内逐通道极值）
    - per_block:     每个语义特征块一组（块内全部通道共享）
    - merged_adjacent: 相邻特征块两两合并为一组（奇数块时末块单独成组）
    - global:        所有相邻块合并为一组
    """
    groups: list[dict[str, Any]] = []
    if granularity == "per_channel":
        for b in blocks:
            for k in b["cols"]:
                groups.append({
                    "group_id": f"ch{k:02d}",
                    "granularity": granularity,
                    "member_blocks": [b["block_index"]],
                    "member_block_names": [b["name"]],
                    "channels": [int(k)],
                    "label": f"{b['zh']}·通道{k - b['start'] + 1}",
                })
    elif granularity == "per_block":
        for b in blocks:
            groups.append({
                "group_id": f"blk{b['block_index']}",
                "granularity": granularity,
                "member_blocks": [b["block_index"]],
                "member_block_names": [b["name"]],
                "channels": [int(k) for k in b["cols"]],
                "label": b["zh"],
            })
    elif granularity == "merged_adjacent":
        pairs = [(i, i + 1) for i in range(0, len(blocks), 2)]
        for gid, pair in enumerate(pairs):
            member_idx = [p for p in pair if p < len(blocks)]
            cols: list[int] = []
            names: list[str] = []
            for bi in member_idx:
                cols.extend(int(k) for k in blocks[bi]["cols"])
                names.append(blocks[bi]["name"])
            groups.append({
                "group_id": f"merge{gid}",
                "granularity": granularity,
                "member_blocks": member_idx,
                "member_block_names": names,
                "channels": cols,
                "label": "+".join(blocks[bi]["zh"] for bi in member_idx),
            })
    elif granularity == "global":
        cols = [int(k) for b in blocks for k in b["cols"]]
        groups.append({
            "group_id": "global",
            "granularity": granularity,
            "member_blocks": [b["block_index"] for b in blocks],
            "member_block_names": [b["name"] for b in blocks],
            "channels": cols,
            "label": "全部特征块合并",
        })
    else:  # pragma: no cover - 配置校验已拦截
        raise ValueError(f"未知缩放粒度: {granularity}")
    return groups


def _group_values(T: np.ndarray, cols: list[int], feature_axis: int) -> np.ndarray:
    if feature_axis == 1:  # X: (M, K)，特征在列
        return T[:, cols]
    if feature_axis == 0:  # W: (K, N)，特征在行
        return T[cols, :]
    raise ValueError(f"feature_axis 必须是 0 或 1，得到 {feature_axis}")


def compute_group_params(
    T: np.ndarray,
    groups: list[dict[str, Any]],
    bit_width: int,
    feature_axis: int,
    calibration: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """逐组统计极值并推导对称量化 scale / zero_point / 可表示区间。

    calibration 为 None 或 mode=="extrema" 时，标定界取组内绝对极值；
    mode=="quantile_clip" 时取绝对分位数界（用于饱和压力诊断）。
    """
    qmin, qmax, _ = symmetric_code_bounds(bit_width)
    calibration = calibration or {"mode": "extrema"}
    mode = calibration.get("mode", "extrema")
    quantile = float(calibration.get("quantile", 0.9))
    params: list[dict[str, Any]] = []
    for g in groups:
        vals = _group_values(T, g["channels"], feature_axis)
        vmin = float(np.min(vals))
        vmax = float(np.max(vals))
        absmax = float(max(abs(vmin), abs(vmax)))
        if mode == "quantile_clip":
            bound = float(np.quantile(np.abs(vals), quantile))
            bound = max(bound, 1e-12)
        else:
            bound = absmax if absmax > 0 else 1.0
        scale = bound / qmax
        params.append({
            "group_id": g["group_id"],
            "label": g["label"],
            "granularity": g["granularity"],
            "member_blocks": g["member_blocks"],
            "member_block_names": g["member_block_names"],
            "channels": list(g["channels"]),
            "tensor": "X" if feature_axis == 1 else "W",
            "extrema_min": vmin,
            "extrema_max": vmax,
            "extrema_absmax": absmax,
            "calibration_mode": mode,
            "calibration_quantile": quantile if mode == "quantile_clip" else None,
            "calibration_bound": bound,
            "bit_width": bit_width,
            "qmin": qmin,
            "qmax": qmax,
            "scale": float(scale),
            "zero_point": 0,
            "representable_interval": [float(qmin * scale), float(qmax * scale)],
            "saturation_bound": [-bound, bound],
            "fixed_point_q16_scale": int(round(scale * 65536)),
            "fixed_point_q16_inv_scale": int(round(65536.0 / scale)),
        })
    return params


@dataclass
class QuantizedTensor:
    codes: np.ndarray                  # 截断后的整数码（int64 工作精度）
    raw_codes: np.ndarray              # 截断前四舍五入的原始码
    stored_dtype: np.dtype             # 落盘/访存口径的码 dtype
    params: list[dict[str, Any]]
    events: list[dict[str, Any]] = field(default_factory=list)


def quantize_tensor(
    T: np.ndarray,
    params: list[dict[str, Any]],
    feature_axis: int,
    tensor_name: str,
) -> QuantizedTensor:
    """按组参数量化，逐元素判定越界并记录饱和截断事件。"""
    bit_width = int(params[0]["bit_width"]) if params else 8
    stored_dtype = CODE_DTYPE.get(bit_width, np.int8)
    qmin, qmax, _ = symmetric_code_bounds(bit_width)
    codes = np.zeros(T.shape, dtype=np.int64)
    raw_codes = np.zeros(T.shape, dtype=np.int64)
    events: list[dict[str, Any]] = []

    for p in params:
        cols = p["channels"]
        scale = p["scale"]
        vals = _group_values(T, cols, feature_axis)
        raw_float = np.round(vals / scale)
        raw = raw_float.astype(np.int64)
        clipped = np.clip(raw, qmin, qmax)

        if feature_axis == 1:
            codes[:, cols] = clipped
            raw_codes[:, cols] = raw
        else:
            codes[cols, :] = clipped
            raw_codes[cols, :] = raw

        over_idx = np.argwhere(raw > qmax)
        under_idx = np.argwhere(raw < qmin)
        for coord in over_idx:
            if feature_axis == 1:
                row, k = int(coord[0]), int(cols[coord[1]])
                value = float(T[row, k])
                pos = {"artifact_index": row, "type_index": None, "channel": k}
            else:
                k = int(cols[coord[0]])
                j = int(coord[1])
                value = float(T[k, j])
                pos = {"artifact_index": None, "type_index": j, "channel": k}
            raw_code = int(raw[tuple(coord)])
            clamped_code = int(clipped[tuple(coord)])
            dequant_clamped = clamped_code * scale
            events.append({
                "tensor": tensor_name,
                "group_id": p["group_id"],
                "block": p["member_block_names"],
                "position": pos,
                "direction": "positive_overflow",
                "value": value,
                "boundary_real": float(p["saturation_bound"][1]),
                "scale": scale,
                "raw_code": raw_code,
                "clamped_code": clamped_code,
                "truncation_codes": raw_code - clamped_code,
                "truncation_real": float(abs(value - dequant_clamped)),
                "signed_residual": float(value - dequant_clamped),
            })
        for coord in under_idx:
            if feature_axis == 1:
                row, k = int(coord[0]), int(cols[coord[1]])
                value = float(T[row, k])
                pos = {"artifact_index": row, "type_index": None, "channel": k}
            else:
                k = int(cols[coord[0]])
                j = int(coord[1])
                value = float(T[k, j])
                pos = {"artifact_index": None, "type_index": j, "channel": k}
            raw_code = int(raw[tuple(coord)])
            clamped_code = int(clipped[tuple(coord)])
            dequant_clamped = clamped_code * scale
            events.append({
                "tensor": tensor_name,
                "group_id": p["group_id"],
                "block": p["member_block_names"],
                "position": pos,
                "direction": "negative_overflow",
                "value": value,
                "boundary_real": float(p["saturation_bound"][0]),
                "scale": scale,
                "raw_code": raw_code,
                "clamped_code": clamped_code,
                "truncation_codes": raw_code - clamped_code,
                "truncation_real": float(abs(value - dequant_clamped)),
                "signed_residual": float(value - dequant_clamped),
            })

    return QuantizedTensor(codes=codes, raw_codes=raw_codes,
                           stored_dtype=stored_dtype, params=params, events=events)


def params_as_rows(params: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把参数表展开为 CSV 友好的扁平行（区间/列表转字符串）。"""
    rows: list[dict[str, Any]] = []
    for p in params:
        rows.append({
            "tensor": p["tensor"],
            "group_id": p["group_id"],
            "label": p["label"],
            "granularity": p["granularity"],
            "member_blocks": "|".join(p["member_block_names"]),
            "channels": "|".join(str(c) for c in p["channels"]),
            "n_channels": len(p["channels"]),
            "extrema_min": round(p["extrema_min"], 9),
            "extrema_max": round(p["extrema_max"], 9),
            "extrema_absmax": round(p["extrema_absmax"], 9),
            "calibration_mode": p["calibration_mode"],
            "calibration_bound": round(p["calibration_bound"], 9),
            "bit_width": p["bit_width"],
            "qmin": p["qmin"],
            "qmax": p["qmax"],
            "scale": f"{p['scale']:.12g}",
            "zero_point": p["zero_point"],
            "representable_lo": f"{p['representable_interval'][0]:.12g}",
            "representable_hi": f"{p['representable_interval'][1]:.12g}",
            "sat_bound_lo": f"{p['saturation_bound'][0]:.12g}",
            "sat_bound_hi": f"{p['saturation_bound'][1]:.12g}",
            "fixed_q16_scale": p["fixed_point_q16_scale"],
            "fixed_q16_inv_scale": p["fixed_point_q16_inv_scale"],
        })
    return rows


def independent_extrema_audit(
    X: np.ndarray,
    W: np.ndarray,
    blocks: list[dict[str, Any]],
    bit_width: int,
    produced_tables: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    """按极值独立复算缩放参数与合并结果，逐组核对已产出的参数表。

    ``produced_tables`` 键为粒度名，值为 :func:`compute_group_params` 产出的 X/W 参数
    （调用方把 X、W 参数合并传入时用 ``tensor`` 字段区分）。
    """
    qmin, qmax, _ = symmetric_code_bounds(bit_width)
    checks: list[dict[str, Any]] = []

    def expected_params(T: np.ndarray, feature_axis: int, granularity: str):
        groups = build_scale_groups(granularity, blocks)
        out = []
        for g in groups:
            vals = _group_values(T, g["channels"], feature_axis)
            absmax = float(np.max(np.abs(vals)))
            bound = absmax if absmax > 0 else 1.0
            out.append({
                "group_id": g["group_id"],
                "tensor": "X" if feature_axis == 1 else "W",
                "scale": bound / qmax,
                "bound": bound,
                "zp": 0,
                "channels": list(g["channels"]),
            })
        return out

    for granularity, produced in produced_tables.items():
        expected = (expected_params(X, 1, granularity)
                    + expected_params(W, 0, granularity))
        produced_by_key = {(p["tensor"], p["group_id"]): p for p in produced}
        for exp in expected:
            key = (exp["tensor"], exp["group_id"])
            act = produced_by_key.get(key)
            if act is None:
                checks.append({"granularity": granularity, "tensor": exp["tensor"],
                               "group_id": exp["group_id"], "match": False,
                               "deviation_source": "missing_parameter_row",
                               "expected_scale": exp["scale"], "actual_scale": None})
                continue
            scale_diff = abs(act["scale"] - exp["scale"])
            bound_diff = abs(act["calibration_bound"] - exp["bound"])
            zp_ok = int(act["zero_point"]) == exp["zp"]
            channels_ok = list(act["channels"]) == exp["channels"]
            scale_ok = scale_diff <= 1e-12 * max(1.0, abs(exp["scale"]))
            bound_ok = bound_diff <= 1e-10 * max(1.0, exp["bound"])
            match = scale_ok and bound_ok and zp_ok and channels_ok
            sources: list[str] = []
            if not channels_ok:
                sources.append("group_partition_mismatch")
            if not zp_ok:
                sources.append("zero_point_mismatch")
            if act.get("calibration_mode", "extrema") != "extrema":
                sources.append("calibration_policy_clip")
            elif not match:
                sources.append("floating_point_rounding")
            if granularity != "per_channel" and granularity != "per_block":
                sources.append("adjacent_block_merge_pooled_extrema")
            checks.append({
                "granularity": granularity,
                "tensor": exp["tensor"],
                "group_id": exp["group_id"],
                "match": bool(match),
                "expected_scale": exp["scale"],
                "actual_scale": float(act["scale"]),
                "scale_abs_diff": scale_diff,
                "expected_bound": exp["bound"],
                "actual_bound": float(act["calibration_bound"]),
                "zero_point_ok": zp_ok,
                "channels_ok": channels_ok,
                "deviation_sources": sources,
            })
    all_match = all(c["match"] for c in checks)
    return {
        "method": "独立按组内观测绝对极值复算 s=B/QMAX、zp=0，并按合并分组复算池化极值",
        "bit_width": bit_width,
        "qmin": qmin,
        "qmax": qmax,
        "n_checks": len(checks),
        "all_match": bool(all_match),
        "mismatch_count": sum(0 if c["match"] else 1 for c in checks),
        "checks": checks,
    }
