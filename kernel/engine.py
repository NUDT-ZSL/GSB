"""推演引擎：布局生成 -> 逐月季节推进 -> 连通求解 -> 光照可达 -> 长期阴影汇总。

支持从快照状态续算，并提供续算结果与连续推演结果的逐字段比对（E_DIFF）。
"""

from .connectivity import solve_reachability
from .errors import KernelError
from .layout import generate_layout
from .light import long_shade_report, spot_light
from .season import advance_month, initial_canopy


def run(scene, version="v1", start_index=0, canopy=None, layout=None, prior_months=None):
    """从 start_index 月（含）推演到场景末尾，返回完整结果字典。"""
    layout = layout if layout is not None else generate_layout(scene)
    canopy = dict(canopy) if canopy is not None else initial_canopy(scene)
    months_out = list(prior_months) if prior_months else []

    for idx in range(start_index, len(scene.months)):
        month_param = scene.months[idx]
        canopy, occluded, cost_changes = advance_month(scene, canopy, month_param)
        reach = solve_reachability(scene, canopy)
        light = {}
        for sid in sorted(scene.spots):
            light[sid] = spot_light(scene, canopy, month_param, scene.spots[sid])
        months_out.append({
            "month": month_param.month,
            "occluded_blocks": occluded,
            "cost_changes": cost_changes,
            "reachability": reach,
            "light": light,
        })

    return {
        "scene_id": scene.scene_id,
        "version": version,
        "layout": layout,
        "months": months_out,
        "canopy": canopy,
        "long_shade": long_shade_report(scene, months_out),
    }


def _first_diff(a, b, path):
    """递归比对两个结果对象，返回 (路径, 值A, 值B) 或 None。确定性键序。"""
    if type(a) is not type(b):
        return (path, a, b)
    if isinstance(a, dict):
        for key in sorted(set(a) | set(b)):
            if key not in a or key not in b:
                return ("%s.%s" % (path, key), a.get(key), b.get(key))
            found = _first_diff(a[key], b[key], "%s.%s" % (path, key))
            if found:
                return found
        return None
    if isinstance(a, list):
        if len(a) != len(b):
            return (path + ".length", len(a), len(b))
        for idx, (x, y) in enumerate(zip(a, b)):
            found = _first_diff(x, y, "%s[%d]" % (path, idx))
            if found:
                return found
        return None
    if a != b:
        return (path, a, b)
    return None


def _spot_of_path(path):
    """从差异路径中提取涉事景点编号（无景点语境时返回 '-'）。"""
    for token in path.replace("]", "").replace("[", ".").split("."):
        if token.startswith("SP"):
            return token
    return "-"


def verify_resume(scene, snapshot_result, version):
    """用快照状态续算剩余月份，并与一次连续推演逐字段比对。

    不一致时抛 E_DIFF，列出首个差异景点编号与字段名。
    """
    done = len(snapshot_result["months"])
    resumed = run(
        scene,
        version=version,
        start_index=done,
        canopy=snapshot_result["canopy"],
        layout=snapshot_result["layout"],
        prior_months=snapshot_result["months"],
    )
    continuous = run(scene, version=version)
    for label in ("layout", "months", "canopy", "long_shade"):
        found = _first_diff(resumed[label], continuous[label], label)
        if found:
            path, got, want = found
            raise KernelError(
                "E_DIFF",
                "快照续算与连续推演不一致: %s (续算=%r 连续=%r)" % (path, got, want),
                {"spot": _spot_of_path(path), "field": path},
            )
    return resumed
