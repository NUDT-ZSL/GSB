"""Threshold-based acceptance verdict for a quantized distillation run."""

from __future__ import annotations

from .vocab import DOMAINS, DOMAIN_NAMES

# Metric keys checked against configured per-domain thresholds.
METRIC_SPECS = (
    (
        "segment_symbol_accuracy",
        "max_segment_loss",
        "分段符号准确率损失阈值",
    ),
    (
        "word_boundary_accuracy",
        "max_word_boundary_loss",
        "词边界准确率损失阈值",
    ),
    (
        "next_token_accuracy",
        "max_next_token_loss",
        "下一词令牌准确率损失阈值",
    ),
)


def _adjustment_suggestions(config: dict) -> dict:
    """Return non-retraining tuning hints reported when a run is rejected."""
    block_size = int(config["quantization"]["block_size"])
    temperature = float(config["distillation"]["temperature"])
    return {
        "quantization_block_size": (
            f"可尝试将 block_size 从 {block_size} 调小（例如 "
            f"{max(16, block_size // 2)}）以降低块内量化误差；"
            "更小的块通常增加少量 scale 存储但改善分段符号精度。"
        ),
        "distillation_temperature": (
            f"可尝试将蒸馏温度从 {temperature:g} 调整为 "
            f"{temperature * 0.75:g} 或 {temperature * 1.25:g} 后重跑实验，"
            "以增强硬规则信号或缓和跨领域路由干扰；本命令不自动重训。"
        ),
        "routing_review": (
            "检查 science 领域路由权重，降低 current/pinyin 教师权重，"
            "避免缩略规则带偏数理化分段符号。"
        ),
    }


def build_verdict(config: dict, loss_table: dict, compression: dict) -> dict:
    """Evaluate every configured threshold and produce a final adjudication."""
    threshold_cfg = config["thresholds"]
    checks = []
    rejected = False

    for domain in DOMAINS:
        for metric_key, threshold_key, threshold_label in METRIC_SPECS:
            threshold = float(threshold_cfg[domain][threshold_key])
            observed = float(
                loss_table[domain][metric_key]["total_loss_vs_teacher"]
            )
            passed = observed <= threshold + 1e-12
            check = {
                "domain": domain,
                "domain_name": DOMAIN_NAMES[domain],
                "metric": metric_key,
                "threshold_name": f"thresholds.{domain}.{threshold_key}",
                "threshold_label": threshold_label,
                "threshold": threshold,
                "observed_loss": observed,
                "passed": bool(passed),
                "reason": (
                    f"{DOMAIN_NAMES[domain]} {threshold_label} {threshold:.4f}，"
                    f"实测损失 {observed:.4f}，"
                    + ("未超过阈值" if passed else "超过阈值")
                ),
            }
            checks.append(check)
            rejected = rejected or not passed

    min_ratio = float(threshold_cfg["min_compression_ratio"])
    observed_ratio = float(compression["primary_compression_ratio"])
    ratio_passed = observed_ratio + 1e-12 >= min_ratio
    checks.append(
        {
            "domain": "all",
            "domain_name": "全局",
            "metric": "primary_compression_ratio",
            "threshold_name": "thresholds.min_compression_ratio",
            "threshold_label": "最小压缩比要求",
            "threshold": min_ratio,
            "observed_loss": observed_ratio,
            "passed": bool(ratio_passed),
            "reason": (
                f"最小压缩比要求 {min_ratio:.4f}，实测压缩比 "
                f"{observed_ratio:.4f}，"
                + ("满足要求" if ratio_passed else "压缩比不足")
            ),
        }
    )
    rejected = rejected or not ratio_passed

    triggered = [
        {
            "threshold_name": item["threshold_name"],
            "domain": item["domain"],
            "metric": item["metric"],
            "observed_loss": item["observed_loss"],
            "threshold": item["threshold"],
        }
        for item in checks
        if not item["passed"]
    ]
    verdict = {
        "final_conclusion": "REJECT" if rejected else "ACCEPT",
        "accepted": not rejected,
        "checks": checks,
        "triggered_thresholds": triggered,
        "summary": (
            "所有领域准确率损失与压缩比均满足配置阈值，接受当前量化压缩档位。"
            if not rejected
            else "存在超阈值领域损失或压缩比不足，拒绝当前量化压缩档位。"
        ),
    }
    if rejected:
        verdict["adjustment_suggestions"] = _adjustment_suggestions(config)
    return verdict


__all__ = ["build_verdict", "METRIC_SPECS"]
