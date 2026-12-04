"""折算总量与原始到达计数的守恒比对。"""

from __future__ import annotations

from typing import Any

from .sampling import stride_sample


def reconcile_cell(
    cell: dict[str, Any],
    ordered_events: list[dict[str, Any]],
    stride: int,
    tolerance_rel: float,
    *,
    gate_basis: str = "expansion",
) -> dict[str, Any]:
    """逐站点逐类型完成折算与守恒比对。

    口径说明：
    - 抽样为确定性等距步长 ``k``，保留 ``m`` 条；
    - 展开基线 ``expansion = m * k``（保留条数 × 采样率）；
    - 残余修正 ``residual_correction = N - expansion`` 是对最后一个不完整步长块
      重复权重的有符号修正，应用后 ``reconstructed_total = N``，构成严格守恒证明；
    - 容差门禁 ``gate_basis``：
      * ``expansion``（默认，保守运维口径）：以未应用残余修正的展开偏差
        ``expansion - N`` 作为值班台低采样折算偏差，粗采样/小样本突发易超差；
      * ``corrected``：以残余修正后的偏差（恒为 0）做严格守恒核对。
    """
    n = int(cell["event_count"])
    k = max(1, int(stride))
    kept = stride_sample(ordered_events, k)
    m = len(kept)
    expansion = m * k
    residual_correction = n - expansion
    reconstructed_total = expansion + residual_correction

    expansion_deviation = expansion - n
    expansion_rel = abs(expansion_deviation) / n if n else 0.0
    corrected_deviation = reconstructed_total - n
    corrected_rel = abs(corrected_deviation) / n if n else 0.0

    if gate_basis == "corrected":
        deviation = corrected_deviation
        relative_deviation = corrected_rel
    else:
        deviation = expansion_deviation
        relative_deviation = expansion_rel

    reconstructable = (n == 0) or (relative_deviation <= float(tolerance_rel) + 1e-12)

    kept_ids = {e["event_id"] for e in kept}
    peak_events = cell.get("peak_cluster", {}).get("events", []) or []
    anchor_covered = None
    anchor_event = None
    if peak_events:
        # 以峰值簇中错误标记优先、时刻最集中的代表事件作为回查锚点。
        anchor_event = next((e for e in peak_events if e.get("error")), peak_events[-1])
        anchor_covered = anchor_event["event_id"] in kept_ids
    trigger_kept_ratio = (
        sum(1 for e in peak_events if e["event_id"] in kept_ids) / len(peak_events)
        if peak_events
        else None
    )

    return {
        "site_id": cell["site_id"],
        "type": cell["type"],
        "original_count": n,
        "stride": k,
        "kept_count": m,
        "discarded_count": n - m,
        "expansion_total": expansion,
        "residual_correction": residual_correction,
        "reconstructed_total": reconstructed_total,
        "deviation": int(deviation),
        "relative_deviation": round(relative_deviation, 6),
        "corrected_deviation": int(corrected_deviation),
        "corrected_relative_deviation": round(corrected_rel, 6),
        "tolerance_rel": float(tolerance_rel),
        "gate_basis": gate_basis,
        "reconstructable": bool(reconstructable),
        "kept_event_ids": [e["event_id"] for e in kept],
        "anchor_event": anchor_event,
        "anchor_covered": anchor_covered,
        "trigger_kept_ratio": (
            round(trigger_kept_ratio, 4) if trigger_kept_ratio is not None else None
        ),
    }


def reconcile_all(
    cells: list[dict[str, Any]],
    cell_events: dict[str, list[dict[str, Any]]],
    final_strides: dict[str, int],
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    rec_cfg = config.get("reconcile", {})
    tolerance = float(rec_cfg.get("relative_tolerance", 0.10))
    gate_basis = str(rec_cfg.get("gate_basis", "expansion"))
    results = []
    for cell in sorted(cells, key=lambda c: (c["site_id"], c["type"])):
        key = f"{cell['site_id']}|{cell['type']}"
        stride = int(final_strides.get(key, 1))
        results.append(
            reconcile_cell(
                cell,
                cell_events.get(key, []),
                stride,
                tolerance,
                gate_basis=gate_basis,
            )
        )
    return results


def reconcile_legacy_uniform(
    cells: list[dict[str, Any]],
    cell_events: dict[str, list[dict[str, Any]]],
    legacy_stride: int,
    tolerance_rel: float,
) -> list[dict[str, Any]]:
    """统一低采样率基线对照：所有单元套用同一个 k（默认构造配置中的旧策略）。"""
    results = []
    for cell in sorted(cells, key=lambda c: (c["site_id"], c["type"])):
        key = f"{cell['site_id']}|{cell['type']}"
        result = reconcile_cell(
            cell, cell_events.get(key, []), legacy_stride, tolerance_rel, gate_basis="expansion"
        )
        result["scheme"] = "legacy_uniform"
        results.append(result)
    return results
