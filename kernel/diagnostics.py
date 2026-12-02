"""阻断路径与阴影区域诊断视图（字符栅格 + 清单）。

视图数据全部来自引擎结论（连通求解、阻断边清单、长期阴影报告），
保证图中出现的阻断边与诊断清单一一对应。
"""

from .connectivity import _components, blocked_edges
from .rules import is_forbidden, is_occluded, is_passable
from .season import initial_canopy, advance_month


def canopy_at_month(scene, month_index):
    """复算到指定月（含）的冠层状态。"""
    canopy = initial_canopy(scene)
    for idx in range(month_index + 1):
        canopy, _, _ = advance_month(scene, canopy, scene.months[idx])
    return canopy


def render(scene, result, month_index):
    """渲染指定月的诊断视图，返回文本。"""
    month_entry = result["months"][month_index]
    canopy = canopy_at_month(scene, month_index)
    comp_of, _ = _components(scene, canopy)
    edges = blocked_edges(scene, canopy, comp_of)
    edge_cells = set()
    for edge in edges:
        edge_cells.add(edge["from"])
        edge_cells.add(edge["to"])

    entrance_cells = set(scene.entrances.values())
    spot_reach = {s["spot"]: s for s in month_entry["reachability"]["spots"]}
    spot_cells = {scene.spots[sid]: sid for sid in scene.spots}
    shade_cells = set()
    for shade in result["long_shade"]:
        if month_entry["month"] in shade["months"]:
            for occ in shade["occluders"]:
                shade_cells.add(occ["block"])

    lines = []
    header = "    " + " ".join("%2d" % x for x in range(scene.width))
    lines.append(header)
    for y in range(scene.height):
        row = []
        for x in range(scene.width):
            block = scene.block_at(x, y)
            bid = block.block_id
            if bid in entrance_cells:
                ch = "EN"
            elif bid in spot_cells:
                ch = "OK" if spot_reach[spot_cells[bid]]["reachable"] else "XX"
            elif is_forbidden(block, scene.rules):
                ch = "##"
            elif bid in edge_cells:
                ch = "!!"
            elif bid in shade_cells:
                ch = "sh"
            elif is_passable(block, scene.rules) and is_occluded(block, canopy, scene.rules):
                ch = "oc"
            elif is_passable(block, scene.rules):
                ch = ".."
            else:
                ch = "??"
            row.append(ch)
        lines.append("%2d  %s" % (y, " ".join(row)))

    lines.append("")
    lines.append("图例: EN=入口 OK=可达景点 XX=失联景点 ##=禁建 !=阻断边端点 "
                 "sh=长期阴影遮挡源 oc=遮蔽可通行带 ..=可通行")
    lines.append("月 %s 阻断边清单（与连通求解同一边定义）:" % month_entry["month"])
    if not edges:
        lines.append("  (无阻断边)")
    for edge in edges:
        lines.append("  %s -- %s  代价=%.2f  分量=%s" % (
            edge["from"], edge["to"], edge["cost"], "/".join(edge["components"])))
    lines.append("景点可达性:")
    for sid in sorted(spot_reach):
        entry = spot_reach[sid]
        if entry["reachable"]:
            lines.append("  %s: 可达  分量=%s  入口=%s" % (
                sid, entry["component"], ",".join(entry["entrances"])))
        else:
            be = entry["blocking_edge"]
            if be:
                lines.append("  %s: 失联  分量=%s  最近阻断边 %s--%s 代价=%.2f (对侧分量=%s)" % (
                    sid, entry["component"], be["from"], be["to"], be["cost"],
                    be["far_component"]))
            else:
                lines.append("  %s: 失联  分量=%s  (无候选阻断边)" % (sid, entry["component"]))
    if result["long_shade"]:
        lines.append("长期阴影景点:")
        for shade in result["long_shade"]:
            occ = ",".join("%s@%s" % (o["block"], o["direction"]) for o in shade["occluders"])
            lines.append("  %s: 月份=%s 遮挡源=%s" % (
                shade["spot"], ",".join(str(m) for m in shade["months"]), occ or "(无)"))
    return "\n".join(lines)
