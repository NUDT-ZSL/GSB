"""季节光照可达计算。

受光时段比例: 太阳高度角超过遮挡角的时段占比。
遮挡角 = 相邻八邻域内遮蔽区块的最大冠层覆盖度 * shade_canopy_factor。
缺少太阳高度角序列的月份抛 E_LIGHT，绝不按零值兜底。
"""

from .errors import KernelError
from .model import DIRECTIONS
from .rules import is_occluded


def spot_light(scene, canopy, month_param, spot_bid):
    if month_param.sun_altitudes is None:
        raise KernelError(
            "E_LIGHT",
            "月 %s 缺少太阳高度角序列，无法计算受光" % month_param.month,
            {"field": "sun_altitudes", "month": month_param.month},
        )
    rules = scene.rules
    block = scene.blocks[spot_bid]
    occluders = []
    shade_angle = 0.0
    for name, dx, dy in DIRECTIONS:
        nb = scene.block_at(block.x + dx, block.y + dy)
        if nb is not None and is_occluded(nb, canopy, rules):
            occluders.append({"block": nb.block_id, "direction": name})
            angle = canopy[nb.block_id] * rules["shade_canopy_factor"]
            if angle > shade_angle:
                shade_angle = angle
    alts = month_param.sun_altitudes
    lit = sum(1 for a in alts if a > shade_angle)
    return {
        "lit_ratio": lit / len(alts),
        "shade_angle": shade_angle,
        "occluders": occluders,
    }


def long_shade_report(scene, monthly_light):
    """连续多月受光比例低于阈值的景点标为长期阴影，并给出遮挡来源区块与方位。"""
    rules = scene.rules
    threshold = rules["light_threshold"]
    need = rules["long_shade_months"]
    report = []
    for sid in sorted(scene.spots):
        ratios = [m["light"][sid]["lit_ratio"] for m in monthly_light]
        best_run = []
        run = []
        for idx, ratio in enumerate(ratios):
            if ratio < threshold:
                run.append(idx)
                if len(run) > len(best_run):
                    best_run = list(run)
            else:
                run = []
        if len(best_run) >= need:
            sources = {}
            for idx in best_run:
                for occ in monthly_light[idx]["light"][sid]["occluders"]:
                    key = (occ["block"], occ["direction"])
                    sources[key] = {"block": occ["block"], "direction": occ["direction"]}
            report.append({
                "spot": sid,
                "months": [monthly_light[idx]["month"] for idx in best_run],
                "lit_ratios": [ratios[idx] for idx in best_run],
                "occluders": [sources[k] for k in sorted(sources)],
            })
    return report
