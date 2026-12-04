"""照度物理模型与配置版本 → 输出比例索引。

建模约定（与生成器、真值推演共用）：
- 展项依赖表中每条 (展项, 终端, 通道) 绑定带 weight：该绑定在【变更前基准】
  配置下对展项基准照度 baseline_lux 的贡献权重，同一展项权重和为 1。
- 变更为每个被改通道给出新档位相对基准档位的比例 r（level_ratio）。
- 终端当前实际档位比例 e：确认新档则 e=r；未生效 / 失败 / 回滚到基准则 e=1。
- 展项当前模拟照度 L = baseline_lux * Σ weight * e。
- 新方案设计照度 design_lux = baseline_lux * Σ weight * r（全部生效时的目标）。
因此相对设计偏差 d = (L - design)/design = Σ weight*(e-r) / Σ weight*r，
可把总偏差逐项归因到具体终端-通道绑定。
"""

from __future__ import annotations

from typing import Any


def build_version_ratio_index(data: dict[str, Any]) -> dict[tuple[str, str], float]:
    """返回 (channel_id, config_version) -> 相对基准档位比例。"""
    index: dict[tuple[str, str], float] = {}
    for channel in data["channels"]["channels"]:
        baseline = channel.get("baseline_version")
        if baseline is not None:
            index[(channel["channel_id"], baseline)] = 1.0
    for target in data["change"]["targets"]:
        if target.get("kind") == "channel":
            index[(target["channel_id"], target["from_version"])] = 1.0
            index[(target["channel_id"], target["to_version"])] = float(target["level_ratio"])
    for edge in data["topology"].get("channel_dependencies", []):
        if edge.get("to_version_after") is not None:
            index[(edge["to_channel"], edge["to_version_after"])] = float(edge.get("level_ratio_after", 1.0))
    return index


def build_intended_ratio_map(data: dict[str, Any]) -> dict[str, float]:
    """每个受变更影响通道的【新方案目标比例】r。"""
    intended: dict[str, float] = {}
    for target in data["change"]["targets"]:
        if target.get("kind") == "channel":
            intended[target["channel_id"]] = float(target["level_ratio"])
    for edge in data["topology"].get("channel_dependencies", []):
        if edge.get("level_ratio_after") is not None:
            intended[edge["to_channel"]] = float(edge["level_ratio_after"])
    return intended


def channel_active_at(channel: dict[str, Any], tick: int) -> bool:
    """通道在逻辑时刻是否存在有效实例（停用通道在退役时刻后不可解析）。"""
    if channel.get("active", True) is False:
        retired_at = channel.get("retired_at_tick")
        if retired_at is None or int(retired_at) <= tick:
            return False
    return True


def predicted_lux(
    baseline_lux: float,
    dependencies: list[dict[str, Any]],
    effective_ratio: dict[tuple[str, str], float],
) -> float:
    """按当前各绑定实际档位比例计算展项模拟照度。"""
    total = 0.0
    for dep in dependencies:
        ratio = effective_ratio.get((dep["terminal_id"], dep["channel_id"]), 1.0)
        total += float(dep["weight"]) * ratio
    return float(baseline_lux) * total


def design_lux_from_dependencies(
    baseline_lux: float,
    dependencies: list[dict[str, Any]],
    intended_ratio: dict[str, float],
) -> float:
    """全部新配置正确生效时的设计照度。"""
    total = 0.0
    for dep in dependencies:
        total += float(dep["weight"]) * float(intended_ratio.get(dep["channel_id"], 1.0))
    return float(baseline_lux) * total


def deviation_vs_design(lux: float, design_lux: float) -> float:
    return (lux - design_lux) / design_lux if design_lux else 0.0


def attribution_terms(
    dependencies: list[dict[str, Any]],
    effective_ratio_by_binding: dict[tuple[str, str], float],
    intended_ratio: dict[str, float],
    design_factor: float,
) -> list[dict[str, float]]:
    """把相对设计的总偏差拆到每条 (终端, 通道) 绑定。

    design_factor = Σ weight*r（design_lux / baseline_lux）。
    单项归因值 = weight*(e - r)/design_factor，求和即模型总相对偏差。
    """
    terms: list[dict[str, float]] = []
    for dep in dependencies:
        key = (dep["terminal_id"], dep["channel_id"])
        eff = float(effective_ratio_by_binding.get(key, 1.0))
        intended = float(intended_ratio.get(dep["channel_id"], 1.0))
        attributed = float(dep["weight"]) * (eff - intended) / design_factor
        terms.append(
            {
                "terminal_id": dep["terminal_id"],
                "channel_id": dep["channel_id"],
                "weight": float(dep["weight"]),
                "intended_ratio": intended,
                "effective_ratio": eff,
                "attributed_rel_deviation": round(attributed, 6),
            }
        )
    return terms
