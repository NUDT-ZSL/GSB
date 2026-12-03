"""配置加载、深合并与校验。"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

from .errors import InvalidConfigError, InvalidConvergenceThresholdError

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.default.json"


def default_config() -> dict[str, Any]:
    with DEFAULT_CONFIG_PATH.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """递归合并：``override`` 中的键覆盖 ``base``，字典递归合并。"""
    merged = deepcopy(base)
    for key, value in override.items():
        if (
            key in merged
            and isinstance(merged[key], dict)
            and isinstance(value, dict)
        ):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = deepcopy(value)
    return merged


def load_config(
    config_path: str | Path | None = None,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = default_config()
    if config_path is not None:
        path = Path(config_path)
        if not path.exists():
            raise InvalidConfigError(
                f"配置文件不存在: {path}",
                details={"config_key": "config_path", "value": str(path)},
            )
        try:
            with path.open("r", encoding="utf-8") as handle:
                user_cfg = json.load(handle)
        except json.JSONDecodeError as exc:
            raise InvalidConfigError(
                f"配置文件 JSON 解析失败: {path} 第 {exc.lineno} 行: {exc.msg}",
                details={"config_key": "config_path", "path": str(path)},
            ) from exc
        if not isinstance(user_cfg, dict):
            raise InvalidConfigError(
                "配置文件顶层必须是 JSON 对象",
                details={"config_key": "config_path", "path": str(path)},
            )
        cfg = deep_merge(cfg, user_cfg)
    if overrides:
        cfg = deep_merge(cfg, overrides)
    validate_config(cfg)
    return cfg


def _require_number(cfg: dict[str, Any], dotted_key: str, *, positive: bool = False,
                    nonnegative: bool = False, allow_zero: bool = True) -> float:
    node: Any = cfg
    for part in dotted_key.split("."):
        if not isinstance(node, dict) or part not in node:
            raise InvalidConfigError(
                f"缺少配置键 {dotted_key}",
                details={"config_key": dotted_key},
            )
        node = node[part]
    if isinstance(node, bool) or not isinstance(node, (int, float)):
        raise InvalidConfigError(
            f"配置键 {dotted_key} 必须是数值，实际为 {type(node).__name__}: {node!r}",
            details={"config_key": dotted_key, "value": node},
        )
    value = float(node)
    if positive and value <= 0:
        raise InvalidConfigError(
            f"配置键 {dotted_key} 必须为正数，实际值: {node!r}",
            details={"config_key": dotted_key, "value": node},
        )
    if nonnegative and value < 0:
        raise InvalidConfigError(
            f"配置键 {dotted_key} 不能为负数，实际值: {node!r}",
            details={"config_key": dotted_key, "value": node},
        )
    if not allow_zero and value == 0:
        raise InvalidConfigError(
            f"配置键 {dotted_key} 不能为 0，实际值: {node!r}",
            details={"config_key": dotted_key, "value": node},
        )
    return value


def _require_int(cfg: dict[str, Any], dotted_key: str, *, minimum: int = 1) -> int:
    value = _require_number(cfg, dotted_key, positive=True)
    if not float(value).is_integer():
        raise InvalidConfigError(
            f"配置键 {dotted_key} 必须是整数，实际值: {value!r}",
            details={"config_key": dotted_key, "value": value},
        )
    ivalue = int(value)
    if ivalue < minimum:
        raise InvalidConfigError(
            f"配置键 {dotted_key} 必须 >= {minimum}，实际值: {ivalue}",
            details={"config_key": dotted_key, "value": ivalue, "minimum": minimum},
        )
    return ivalue


def _require_unit_interval(cfg: dict[str, Any], dotted_key: str, *, allow_boundary: bool = True) -> float:
    value = _require_number(cfg, dotted_key)
    if allow_boundary:
        if not 0.0 <= value <= 1.0:
            raise InvalidConfigError(
                f"配置键 {dotted_key} 必须在 [0, 1] 区间，实际值: {value}",
                details={"config_key": dotted_key, "value": value},
            )
    elif not 0.0 < value < 1.0:
        raise InvalidConfigError(
            f"配置键 {dotted_key} 必须在 (0, 1) 区间，实际值: {value}",
            details={"config_key": dotted_key, "value": value},
        )
    return value


def validate_config(cfg: dict[str, Any]) -> None:
    """校验全部配置；收敛阈值非法使用专门错误码。"""
    gen = cfg.get("generator")
    if not isinstance(gen, dict):
        raise InvalidConfigError("缺少 generator 配置段", details={"config_key": "generator"})
    _require_int(cfg, "generator.seed", minimum=0)
    n_chunks = _require_int(cfg, "generator.n_chunks", minimum=12)
    names = gen.get("class_names")
    if not isinstance(names, list) or len(names) < 2:
        raise InvalidConfigError(
            "generator.class_names 至少需要 2 个成熟度类别",
            details={"config_key": "generator.class_names", "value": names},
        )
    proportions = gen.get("class_proportions")
    if not isinstance(proportions, list) or len(proportions) != len(names):
        raise InvalidConfigError(
            "generator.class_proportions 长度必须与 class_names 一致",
            details={"config_key": "generator.class_proportions"},
        )
    if any(not isinstance(p, (int, float)) or p <= 0 for p in proportions):
        raise InvalidConfigError(
            "generator.class_proportions 必须全部为正数",
            details={"config_key": "generator.class_proportions", "value": proportions},
        )
    thresholds = gen.get("thresholds")
    if not isinstance(thresholds, list) or len(thresholds) != len(names) - 1:
        raise InvalidConfigError(
            "generator.thresholds 数量必须为类别数减 1",
            details={"config_key": "generator.thresholds"},
        )
    if any(not isinstance(t, (int, float)) or not 0 < t < 1 for t in thresholds):
        raise InvalidConfigError(
            "generator.thresholds 必须全部位于 (0, 1)",
            details={"config_key": "generator.thresholds", "value": thresholds},
        )
    if thresholds != sorted(thresholds):
        raise InvalidConfigError(
            "generator.thresholds 必须按升序排列",
            details={"config_key": "generator.thresholds", "value": thresholds},
        )
    _require_unit_interval(cfg, "generator.missing_rate")
    illegal_rows = _require_int(cfg, "generator.illegal_rows", minimum=0)
    if illegal_rows >= n_chunks:
        raise InvalidConfigError(
            f"generator.illegal_rows={illegal_rows} 必须小于 n_chunks={n_chunks}",
            details={"config_key": "generator.illegal_rows", "value": illegal_rows},
        )
    _require_number(cfg, "generator.boundary_width", positive=True)

    features = cfg.get("features")
    if not isinstance(features, dict):
        raise InvalidConfigError("缺少 features 配置段", details={"config_key": "features"})
    columns = features.get("columns")
    if not isinstance(columns, list) or not columns or not all(isinstance(c, str) and c for c in columns):
        raise InvalidConfigError(
            "features.columns 必须是非空字符串列表（空特征列无法填补）",
            details={"config_key": "features.columns", "value": columns},
        )
    if len(set(columns)) != len(columns):
        raise InvalidConfigError(
            "features.columns 存在重复列名",
            details={"config_key": "features.columns", "value": columns},
        )
    ranges = features.get("physical_ranges")
    if not isinstance(ranges, dict) or not ranges:
        raise InvalidConfigError(
            "features.physical_ranges 必须是非空对象",
            details={"config_key": "features.physical_ranges"},
        )
    for col, rng in ranges.items():
        if col not in columns:
            raise InvalidConfigError(
                f"物理量程配置了未知特征列 {col!r}",
                details={"config_key": f"features.physical_ranges.{col}", "value": rng},
            )
        if (
            not isinstance(rng, list)
            or len(rng) != 2
            or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in rng)
            or rng[0] >= rng[1]
        ):
            raise InvalidConfigError(
                f"特征列 {col!r} 的物理量程必须是 [下界, 上界] 且下界 < 上界",
                details={"config_key": f"features.physical_ranges.{col}", "value": rng},
            )

    _require_unit_interval(cfg, "seeds.ratio", allow_boundary=False)
    _require_int(cfg, "seeds.selection_seed", minimum=0)
    _require_int(cfg, "seeds.min_per_class", minimum=1)

    k = _require_int(cfg, "graph.knn_k", minimum=1)
    if k >= n_chunks:
        raise InvalidConfigError(
            f"graph.knn_k={k} 必须小于样本数 n_chunks={n_chunks}",
            details={"config_key": "graph.knn_k", "value": k, "n_chunks": n_chunks},
        )
    _require_number(cfg, "graph.sigma_scale", positive=True)
    if cfg["graph"].get("symmetrize", "union") not in {"union", "intersection"}:
        raise InvalidConfigError(
            "graph.symmetrize 仅支持 'union' 或 'intersection'",
            details={"config_key": "graph.symmetrize", "value": cfg["graph"].get("symmetrize")},
        )

    prop = cfg.get("propagation")
    if not isinstance(prop, dict):
        raise InvalidConfigError("缺少 propagation 配置段", details={"config_key": "propagation"})
    tol = prop.get("tol")
    if isinstance(tol, bool) or not isinstance(tol, (int, float)) or tol <= 0 or not _finite(tol):
        raise InvalidConvergenceThresholdError(
            f"收敛阈值 propagation.tol 非法: {tol!r}；必须是大于 0 的有限数值",
            details={"config_key": "propagation.tol", "value": tol},
        )
    _require_int(cfg, "propagation.max_iter", minimum=1)
    _require_unit_interval(cfg, "propagation.restart_alpha")

    _require_int(cfg, "pseudo.rounds", minimum=1)
    _require_unit_interval(cfg, "pseudo.conf_min")
    _require_unit_interval(cfg, "pseudo.disagree_max")
    if cfg["pseudo"].get("boundary_conf_min") is not None:
        _require_unit_interval(cfg, "pseudo.boundary_conf_min")
    if cfg["pseudo"].get("rule_mode", "and") not in {"and", "conf_only"}:
        raise InvalidConfigError(
            "pseudo.rule_mode 仅支持 'and' 或 'conf_only'",
            details={"config_key": "pseudo.rule_mode", "value": cfg["pseudo"].get("rule_mode")},
        )
    if cfg["pseudo"].get("disagreement_basis", "current") not in {"current", "seed"}:
        raise InvalidConfigError(
            "pseudo.disagreement_basis 仅支持 'current'（当轮重训练分类器）或 'seed'（固定种子分类器）",
            details={"config_key": "pseudo.disagreement_basis",
                     "value": cfg["pseudo"].get("disagreement_basis")},
        )

    clf = cfg.get("classifier")
    if not isinstance(clf, dict) or clf.get("type") != "logreg":
        raise InvalidConfigError(
            "classifier.type 当前仅支持 'logreg'",
            details={"config_key": "classifier.type", "value": clf.get("type") if isinstance(clf, dict) else clf},
        )
    _require_number(cfg, "classifier.C", positive=True)
    _require_int(cfg, "classifier.max_iter", minimum=1)
    _require_int(cfg, "classifier.random_state", minimum=0)

    _require_unit_interval(cfg, "final.low_conf_threshold")
    _require_unit_interval(cfg, "final.boundary_margin")
    _require_int(cfg, "final.min_class_count", minimum=1)
    ci = cfg["final"].get("ci_confidence")
    if ci not in (0.9, 0.95, 0.99):
        raise InvalidConfigError(
            f"final.ci_confidence 仅支持 0.90 / 0.95 / 0.99，实际: {ci!r}",
            details={"config_key": "final.ci_confidence", "value": ci},
        )

    exp = cfg.get("experiment")
    if not isinstance(exp, dict):
        raise InvalidConfigError("缺少 experiment 配置段", details={"config_key": "experiment"})
    ratios = exp.get("seed_ratios")
    if not isinstance(ratios, list) or not ratios or any(
        not isinstance(r, (int, float)) or isinstance(r, bool) or not 0 < r < 1 for r in ratios
    ):
        raise InvalidConfigError(
            "experiment.seed_ratios 必须是非空且全部位于 (0,1) 的列表",
            details={"config_key": "experiment.seed_ratios", "value": ratios},
        )
    prop_rounds = exp.get("prop_rounds")
    if not isinstance(prop_rounds, list) or not prop_rounds or any(
        not isinstance(v, int) or isinstance(v, bool) or v < 1 for v in prop_rounds
    ):
        raise InvalidConfigError(
            "experiment.prop_rounds 必须是非空正整数列表（传播最大轮数）",
            details={"config_key": "experiment.prop_rounds", "value": prop_rounds},
        )
    _require_unit_interval(cfg, "experiment.holdout_ratio", allow_boundary=False)
    _require_int(cfg, "experiment.experiment_seed", minimum=0)

    acc = cfg.get("acceptance")
    if isinstance(acc, dict):
        for key in (
            "rank_spearman_min",
            "prop_accuracy_min",
            "pseudo_precision_min",
            "boundary_reject_rate_min",
        ):
            if key in acc:
                _require_unit_interval(cfg, f"acceptance.{key}")
        if "gain_min" in acc:
            _require_number(cfg, "acceptance.gain_min")

    out = cfg.get("output")
    if not isinstance(out, dict) or not isinstance(out.get("results_dir"), str) or not out["results_dir"]:
        raise InvalidConfigError(
            "output.results_dir 必须是非空字符串",
            details={"config_key": "output.results_dir"},
        )


def _finite(value: float) -> bool:
    import math

    return math.isfinite(value)
