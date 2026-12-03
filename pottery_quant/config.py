"""本地 JSON 配置加载与严格校验。

必填字段（任务要求 8）：
    seed, block_size_candidates, scale_granularities, bit_width, score_tolerance

校验失败一律抛出 :class:`BusinessError` 并携带稳定业务错误码；
调用方负责把拒绝记录追加到 output/config_rejections.jsonl，且不得触碰已有运行目录。
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

from .errors import (
    BusinessError,
    E_CONFIG_INVALID_TYPE,
    E_CONFIG_INVALID_VALUE,
    E_CONFIG_MISSING_FIELD,
    E_CONFIG_NOT_FOUND,
    E_CONFIG_NOT_OBJECT,
    E_CONFIG_PARSE,
)

REQUIRED_FIELDS = (
    "seed",
    "block_size_candidates",
    "scale_granularities",
    "bit_width",
    "score_tolerance",
)

VALID_GRANULARITIES = (
    "per_channel",       # 每个通道独立缩放（块内逐通道极值）
    "per_block",         # 每个语义特征块共享缩放
    "merged_adjacent",   # 相邻语义块两两合并共享缩放
    "global",            # 全部相邻块合并为单一缩放
)

VALID_BIT_WIDTHS = (4, 8, 16)

DEFAULT_CONFIG: dict[str, Any] = {
    "schema_version": 1,
    "n_artifacts": 48,
    "n_types": 12,
    "feature_blocks": [
        {"name": "contour_curvature", "zh": "轮廓曲率", "channels": 8,
         "nominal_range": [-1.8, 2.0], "channel_sigma": 0.10},
        {"name": "mouth_ratio", "zh": "口径比例", "channels": 6,
         "nominal_range": [0.55, 1.50], "channel_sigma": 0.06},
        {"name": "decor_density", "zh": "纹饰密度", "channels": 8,
         "nominal_range": [0.0, 1.05], "channel_sigma": 0.08},
        {"name": "profile_symmetry", "zh": "器形对称度", "channels": 6,
         "nominal_range": [0.45, 1.02], "channel_sigma": 0.05},
    ],
    "type_pairs": [
        {"a": 1, "b": 2, "perturb": 0.022},
        {"a": 6, "b": 7, "perturb": 0.028},
    ],
    "n_hybrid_artifacts": 6,
    "artifact_noise_sigma": 0.08,
    "sparsity": {"enabled": True, "ratio": 0.28,
                 "blocks": ["decor_density", "profile_symmetry"]},
    "extreme_injection": {
        "enabled": True,
        "feature_cells": 6,
        "weight_cells": 2,
        "magnitude": 13.0,
        "sign": "random",
        "derived_seed_offset": 104729,
    },
    "close_score_gap": 0.35,
    "attribution": {"sat_pair_share": 0.5, "merge_pair_share": 0.5},
    "primary": {"block_size": 8, "scale_granularity": "per_block"},
    "artifact_batch_size": 24,
    "saturation_diagnostic": {"enabled": True, "calibration_quantile": 0.90,
                              "granularity": "per_block"},
    "recommendation_weights": {"accuracy": 0.55, "ranking": 0.25,
                               "memory": 0.12, "scale_overhead": 0.08},
    "output_dir": "output/runs",
    "run_id": None,
}


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def load_config(path: str | Path) -> dict[str, Any]:
    """读取并校验配置，返回补全默认值后的配置字典。"""
    cfg_path = Path(path)
    if not cfg_path.exists():
        raise BusinessError(E_CONFIG_NOT_FOUND, f"配置文件不存在: {cfg_path}",
                            {"path": str(cfg_path)})
    try:
        raw_text = cfg_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise BusinessError(E_CONFIG_NOT_FOUND, f"配置文件不可读: {exc}",
                            {"path": str(cfg_path)}) from exc
    try:
        raw = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise BusinessError(E_CONFIG_PARSE, f"配置 JSON 解析失败: {exc.msg}",
                            {"path": str(cfg_path), "line": exc.lineno,
                             "column": exc.colno}) from exc
    if not isinstance(raw, dict):
        raise BusinessError(E_CONFIG_NOT_OBJECT, "配置顶层必须是 JSON 对象",
                            {"path": str(cfg_path), "actual_type": type(raw).__name__})
    return validate_config(raw, source_path=str(cfg_path))


def validate_config(raw: dict[str, Any], source_path: str | None = None) -> dict[str, Any]:
    """校验原始配置字典；缺失必填字段或取值非法时抛业务错误。"""
    for field in REQUIRED_FIELDS:
        if field not in raw or raw[field] is None:
            raise BusinessError(
                E_CONFIG_MISSING_FIELD,
                f"缺少必填配置字段: {field}",
                {"field": field, "required": list(REQUIRED_FIELDS), "source": source_path},
            )

    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg.update(copy.deepcopy(raw))

    seed = cfg["seed"]
    if not _is_int(seed) or seed < 0 or seed > 2**31 - 1:
        raise BusinessError(E_CONFIG_INVALID_TYPE,
                            "seed 必须是 [0, 2^31-1] 内的整数",
                            {"field": "seed", "value": seed})

    bw = cfg["bit_width"]
    if not _is_int(bw) or bw not in VALID_BIT_WIDTHS:
        raise BusinessError(E_CONFIG_INVALID_VALUE,
                            f"bit_width 仅支持 {VALID_BIT_WIDTHS}",
                            {"field": "bit_width", "value": bw})

    tol = cfg["score_tolerance"]
    if isinstance(tol, bool) or not isinstance(tol, (int, float)) or tol <= 0 or not (tol == tol):
        raise BusinessError(E_CONFIG_INVALID_VALUE,
                            "score_tolerance 必须是正数",
                            {"field": "score_tolerance", "value": tol})
    cfg["score_tolerance"] = float(tol)

    candidates = cfg["block_size_candidates"]
    if not isinstance(candidates, list) or len(candidates) == 0:
        raise BusinessError(E_CONFIG_INVALID_TYPE,
                            "block_size_candidates 必须是非空整数列表",
                            {"field": "block_size_candidates", "value": candidates})
    norm_bs: list[int] = []
    for idx, bs in enumerate(candidates):
        if not _is_int(bs) or bs < 1 or bs > 256:
            raise BusinessError(E_CONFIG_INVALID_VALUE,
                                "block_size_candidates 每项必须是 1..256 的整数",
                                {"field": f"block_size_candidates[{idx}]", "value": bs})
        norm_bs.append(bs)
    cfg["block_size_candidates"] = norm_bs

    grans = cfg["scale_granularities"]
    if not isinstance(grans, list) or len(grans) == 0:
        raise BusinessError(E_CONFIG_INVALID_TYPE,
                            "scale_granularities 必须是非空字符串列表",
                            {"field": "scale_granularities", "value": grans})
    for idx, gran in enumerate(grans):
        if not isinstance(gran, str) or gran not in VALID_GRANULARITIES:
            raise BusinessError(E_CONFIG_INVALID_VALUE,
                                f"scale_granularities[{idx}] 非法，可选: {VALID_GRANULARITIES}",
                                {"field": f"scale_granularities[{idx}]", "value": gran})
    cfg["scale_granularities"] = list(dict.fromkeys(grans))

    blocks = cfg.get("feature_blocks")
    if not isinstance(blocks, list) or len(blocks) < 2:
        raise BusinessError(E_CONFIG_INVALID_VALUE,
                            "feature_blocks 必须是至少含 2 个特征块的列表",
                            {"field": "feature_blocks"})
    total_k = 0
    block_names: list[str] = []
    for idx, blk in enumerate(blocks):
        if not isinstance(blk, dict):
            raise BusinessError(E_CONFIG_INVALID_TYPE,
                                f"feature_blocks[{idx}] 必须是对象",
                                {"field": f"feature_blocks[{idx}]"})
        name = blk.get("name")
        channels = blk.get("channels")
        if not isinstance(name, str) or not name:
            raise BusinessError(E_CONFIG_MISSING_FIELD,
                                f"feature_blocks[{idx}].name 缺失或非法",
                                {"field": f"feature_blocks[{idx}].name"})
        if not _is_int(channels) or channels < 1 or channels > 128:
            raise BusinessError(E_CONFIG_INVALID_VALUE,
                                f"feature_blocks[{idx}].channels 必须是 1..128 整数",
                                {"field": f"feature_blocks[{idx}].channels", "value": channels})
        rng_range = blk.get("nominal_range")
        if (not isinstance(rng_range, list) or len(rng_range) != 2
                or not all(isinstance(v, (int, float)) for v in rng_range)
                or rng_range[0] >= rng_range[1]):
            raise BusinessError(E_CONFIG_INVALID_VALUE,
                                f"feature_blocks[{idx}].nominal_range 必须是 [lo, hi] 且 lo<hi",
                                {"field": f"feature_blocks[{idx}].nominal_range",
                                 "value": rng_range})
        block_names.append(name)
        total_k += channels
    if len(set(block_names)) != len(block_names):
        raise BusinessError(E_CONFIG_INVALID_VALUE, "feature_blocks.name 不得重复",
                            {"field": "feature_blocks"})
    cfg["_total_k"] = total_k

    if not _is_int(cfg.get("n_artifacts")) or not (10 <= cfg["n_artifacts"] <= 500):
        raise BusinessError(E_CONFIG_INVALID_VALUE, "n_artifacts 必须是 10..500 的整数",
                             {"field": "n_artifacts", "value": cfg.get("n_artifacts")})
    if not _is_int(cfg.get("n_types")) or not (4 <= cfg["n_types"] <= 128):
        raise BusinessError(E_CONFIG_INVALID_VALUE, "n_types 必须是 4..128 的整数",
                             {"field": "n_types", "value": cfg.get("n_types")})
    if not _is_int(cfg.get("artifact_batch_size")) or cfg["artifact_batch_size"] < 1:
        raise BusinessError(E_CONFIG_INVALID_VALUE, "artifact_batch_size 必须是正整数",
                             {"field": "artifact_batch_size",
                              "value": cfg.get("artifact_batch_size")})
    gap = cfg.get("close_score_gap")
    if isinstance(gap, bool) or not isinstance(gap, (int, float)) or gap <= 0:
        raise BusinessError(E_CONFIG_INVALID_VALUE, "close_score_gap 必须是正数",
                             {"field": "close_score_gap", "value": gap})
    cfg["close_score_gap"] = float(gap)

    primary = cfg.get("primary")
    if not isinstance(primary, dict):
        raise BusinessError(E_CONFIG_MISSING_FIELD, "缺少 primary 配置对象",
                            {"field": "primary"})
    p_bs = primary.get("block_size")
    p_gran = primary.get("scale_granularity")
    if not _is_int(p_bs) or p_bs not in cfg["block_size_candidates"]:
        raise BusinessError(E_CONFIG_INVALID_VALUE,
                            "primary.block_size 必须出现在 block_size_candidates 中",
                            {"field": "primary.block_size", "value": p_bs,
                             "candidates": cfg["block_size_candidates"]})
    if p_gran not in cfg["scale_granularities"]:
        raise BusinessError(E_CONFIG_INVALID_VALUE,
                            "primary.scale_granularity 必须出现在 scale_granularities 中",
                            {"field": "primary.scale_granularity", "value": p_gran,
                             "candidates": cfg["scale_granularities"]})

    weights = cfg.get("recommendation_weights", {})
    if not isinstance(weights, dict):
        raise BusinessError(E_CONFIG_INVALID_TYPE, "recommendation_weights 必须是对象",
                            {"field": "recommendation_weights"})
    for key in ("accuracy", "ranking", "memory", "scale_overhead"):
        w = weights.get(key, DEFAULT_CONFIG["recommendation_weights"][key])
        if isinstance(w, bool) or not isinstance(w, (int, float)) or w < 0:
            raise BusinessError(E_CONFIG_INVALID_VALUE,
                                f"recommendation_weights.{key} 必须是非负数",
                                {"field": f"recommendation_weights.{key}", "value": w})
        weights[key] = float(w)
    if sum(weights.values()) <= 0:
        raise BusinessError(E_CONFIG_INVALID_VALUE, "recommendation_weights 之和必须为正",
                            {"field": "recommendation_weights"})
    cfg["recommendation_weights"] = weights

    diag = cfg.get("saturation_diagnostic", {})
    if not isinstance(diag, dict):
        raise BusinessError(E_CONFIG_INVALID_TYPE, "saturation_diagnostic 必须是对象",
                            {"field": "saturation_diagnostic"})
    q = diag.get("calibration_quantile", 0.9)
    if isinstance(q, bool) or not isinstance(q, (int, float)) or not (0.5 <= q < 1.0):
        raise BusinessError(E_CONFIG_INVALID_VALUE,
                            "saturation_diagnostic.calibration_quantile 必须在 [0.5,1)",
                            {"field": "saturation_diagnostic.calibration_quantile", "value": q})
    if diag.get("granularity", "per_block") not in VALID_GRANULARITIES:
        raise BusinessError(E_CONFIG_INVALID_VALUE,
                            "saturation_diagnostic.granularity 非法",
                            {"field": "saturation_diagnostic.granularity",
                             "value": diag.get("granularity")})
    cfg["saturation_diagnostic"] = diag

    if not isinstance(cfg.get("output_dir"), str) or not cfg["output_dir"].strip():
        raise BusinessError(E_CONFIG_INVALID_TYPE, "output_dir 必须是非空字符串",
                            {"field": "output_dir"})
    return cfg


def canonical_config_json(cfg: dict[str, Any]) -> str:
    """用于指纹/去重的规范化 JSON（剔除运行期派生键 _total_k 不影响，保留也可）。"""
    return json.dumps(cfg, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def config_fingerprint(cfg: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_config_json(cfg).encode("utf-8")).hexdigest()


def default_run_id(cfg: dict[str, Any]) -> str:
    return f"run_seed{int(cfg['seed'])}_{config_fingerprint(cfg)[:10]}"
