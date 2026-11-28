"""依据临床画质阈值对编码组合做优选 / 次选 / 拒绝判定。"""

from __future__ import annotations

from .errors import ERR_THRESHOLD, require


def validate_thresholds(thresholds: dict) -> None:
    require(0 < float(thresholds["max_edge_normal_dev_px"]) <= 10,
            ERR_THRESHOLD, "max_edge_normal_dev_px 须在 (0,10] 像素")
    for key in ("min_edge_ssim", "min_gum_ssim", "min_flat_ssim"):
        value = float(thresholds[key])
        require(0.0 < value <= 1.0, ERR_THRESHOLD, f"{key} 须在 (0,1]")


def evaluate_combination(report: dict, thresholds: dict) -> dict:
    """返回单组合的越阈指标列表；空列表表示通过。"""
    violations = []
    edge_dev = report["edge_deviation"]["p95_abs_px"]
    if edge_dev > float(thresholds["max_edge_normal_dev_px"]):
        violations.append({
            "metric": "edge_normal_deviation_p95_px",
            "value": edge_dev,
            "limit": float(thresholds["max_edge_normal_dev_px"]),
            "direction": "above",
        })
    zone_limits = {
        "edge": float(thresholds["min_edge_ssim"]),
        "gum": float(thresholds["min_gum_ssim"]),
        "flat": float(thresholds["min_flat_ssim"]),
    }
    for zone, lower in zone_limits.items():
        value = report["zone_metrics"][zone]["mean_ssim"]
        if value < lower:
            violations.append({
                "metric": f"{zone}_mean_ssim",
                "value": value,
                "limit": lower,
                "direction": "below",
            })
    return violations


def rank_combinations(reports: list[dict], thresholds: dict) -> dict:
    """全部组合同一阈值复现判定：先按是否通过，再按体积升序排名。"""
    validate_thresholds(thresholds)
    judged = []
    for report in reports:
        violations = evaluate_combination(report, thresholds)
        judged.append({
            "combo_id": report["combo_id"],
            "format": report["format"],
            "byte_size": report["byte_size"],
            "passed": not violations,
            "violations": violations,
        })
    accepted = sorted((j for j in judged if j["passed"]),
                      key=lambda j: j["byte_size"])
    rejected = [j for j in judged if not j["passed"]]
    decision = {
        "thresholds": thresholds,
        "preferred": accepted[0] if accepted else None,
        "second_choice": accepted[1] if len(accepted) > 1 else None,
        "rejected": [
            {
                "combo_id": j["combo_id"],
                "format": j["format"],
                "byte_size": j["byte_size"],
                "reject_reasons": [
                    f"{v['metric']}={v['value']} {v['direction']} limit={v['limit']}"
                    for v in j["violations"]
                ],
            }
            for j in rejected
        ],
        "ranking_by_bytes_after_pass": [j["combo_id"] for j in accepted],
    }
    return decision
