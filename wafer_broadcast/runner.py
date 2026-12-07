"""逐样本处理主管线与双跑一致性校验。"""

from __future__ import annotations

import numpy as np

from . import activation, broadcast, contrib, numeric_ref
from .errors import (
    E_BROADCAST,
    E_NEG_STRIDE,
    E_NO_INPUT,
    E_PARAM_OVERFLOW,
    BusinessError,
)


def _err(sample: str, code: str, message: str, tensor=None, dim=None) -> BusinessError:
    return BusinessError(
        code=code,
        sample=sample,
        tensor=tensor,
        dim_index=dim,
        feature_size=None,
        param_size=None,
        message=message,
    )


def process_sample(bundle: dict) -> dict:
    """处理单个样本，返回结构化结果（异常时只含 status/errors 并跳过）。"""
    sample = bundle["id"]
    features = bundle["features"]
    scale = bundle["scale"]
    bias = bundle["bias"]

    # 1) 输入数量为零 -> E_NO_INPUT，中止该样本。
    if len(features) == 0:
        return {
            "sample": sample,
            "status": "aborted",
            "errors": [
                _err(sample, E_NO_INPUT, "复合激活输入数量为零").to_dict()
            ],
        }

    feature_shape = tuple(next(iter(features.values())).shape)

    # 2) 逐维广播兼容判定（收集全部不兼容维度，不抛异常）。
    plan = broadcast.build_plan(sample, feature_shape, {"scale": scale, "bias": bias})
    if not plan.ok:
        codes = sorted({e.code for e in plan.errors})
        return {
            "sample": sample,
            "status": "aborted",
            "errors": [e.to_dict() for e in plan.errors],
            "error_codes": codes,
        }

    # 3) 建立步幅视图；负步长（含切片翻转产生的）在此处被 E_NEG_STRIDE 拦截。
    views: dict[str, np.ndarray] = {}
    view_inputs = [("scale", scale), ("bias", bias), *features.items()]
    for name, arr in view_inputs:
        view, entry, view_errors = broadcast.make_broadcast_view(
            arr, feature_shape, name, sample
        )
        if view_errors:
            return {
                "sample": sample,
                "status": "aborted",
                "errors": [e.to_dict() for e in view_errors],
                "error_codes": [E_NEG_STRIDE],
            }
        if name in ("scale", "bias"):
            views[name] = view
            plan.entries.append(entry)

    # 5) 前向。
    fwd = activation.forward(features, views["scale"], views["bias"])

    # 6) 解析反向（全输出形状梯度）。
    bwd = activation.backward(features, fwd)

    # 7) 归约回原始形状（长度 1 可扩展轴显式压缩求和）。
    reduction_info: dict[str, dict] = {}
    grad_scale, reduction_info["scale"] = broadcast.reduce_to_original(
        bwd["scale_full"], scale.shape
    )
    grad_bias, reduction_info["bias"] = broadcast.reduce_to_original(
        bwd["bias_full"], bias.shape
    )
    # 质量守恒：显式压缩求和前后，梯度总贡献必须一致（防遗漏/重复累加）。
    if not np.isclose(grad_scale.sum(), bwd["scale_full"].sum(), rtol=0, atol=1e-12):
        raise RuntimeError(f"{sample} scale 归约前后梯度质量不守恒")
    if not np.isclose(grad_bias.sum(), bwd["bias_full"].sum(), rtol=0, atol=1e-12):
        raise RuntimeError(f"{sample} bias 归约前后梯度质量不守恒")
    grad_features = {}
    for name, arr in features.items():
        grad_features[name], _ = broadcast.reduce_to_original(
            bwd["features"][name], arr.shape
        )

    # 8) 被广播参数维度的贡献分解。
    contributions = [
        contrib.decompose(plan.entry("scale"), bwd["scale_full"]),
        contrib.decompose(plan.entry("bias"), bwd["bias_full"]),
    ]

    # 9) 独立数值微分参考与逐元素比对。
    numeric = numeric_ref.numeric_gradient(features, scale, bias)
    analytic = {
        "scale": grad_scale,
        "bias": grad_bias,
        **{f"feature:{k}": v for k, v in grad_features.items()},
    }
    numeric_keyed = {
        "scale": numeric["scale"],
        "bias": numeric["bias"],
        **{k: v for k, v in numeric.items() if k.startswith("feature:")},
    }
    broadcast_inputs = {"scale", "bias"}
    comparison = numeric_ref.compare_gradients(
        analytic, numeric_keyed, broadcast_inputs
    )

    # 10) 访存统计。
    stats = broadcast.memory_stats(
        plan, list(features), features, reduction_info
    )

    return {
        "sample": sample,
        "status": "ok",
        "inject": bundle.get("inject"),
        "out_shape": list(feature_shape),
        "n_features": len(features),
        "score": fwd["score"],
        "gradients": {
            "scale": grad_scale,
            "bias": grad_bias,
            "features": grad_features,
        },
        "contributions": contributions,
        "gradient_check": comparison,
        "memory_stats": stats,
    }


def _to_jsonable(obj):
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, (np.floating, np.integer)):
        return obj.item()
    if isinstance(obj, dict):
        return {k: _to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_to_jsonable(v) for v in obj]
    return obj


def run_pipeline(bundles: list[dict]) -> dict:
    """跑全部样本，异常样本跳过且不影响其余样本。"""
    results = []
    aborted = []
    for bundle in bundles:
        result = process_sample(bundle)
        results.append(result)
        if result["status"] != "ok":
            aborted.append(
                {
                    "sample": result["sample"],
                    "codes": result.get("error_codes")
                    or sorted({e["code"] for e in result["errors"]}),
                    "errors": result["errors"],
                }
            )
    summary = {
        "total": len(bundles),
        "ok": sum(1 for r in results if r["status"] == "ok"),
        "aborted": len(aborted),
        "aborted_samples": aborted,
    }
    return {"summary": summary, "results": results}


def rerun_consistency(descriptors: list[dict]) -> dict:
    """同一组描述重跑两次，逐字段比对（含访存统计）。

    两次运行各自按固定种子重新物化输入，而不是 ``deepcopy``——后者会把
    负步长切片重建成连续数组，抹掉负步长注入。重新物化保证两次输入完全
    独立、数值一致且步长（含负步长）被完整保留。
    """
    from .loader import materialize

    run_a = _to_jsonable(
        run_pipeline([materialize(desc) for desc in descriptors])
    )
    run_b = _to_jsonable(
        run_pipeline([materialize(desc) for desc in descriptors])
    )
    identical = run_a == run_b
    return {
        "identical": identical,
        "first": run_a,
        "second": run_b,
    }
