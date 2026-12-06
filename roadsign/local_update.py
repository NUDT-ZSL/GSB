"""单标志调整后的依赖范围判定与局部重算，并与全量重算比对。

依赖关系：
- 晕渲像素仅依赖高度场（含 1 像素光晕邻域），不依赖标志参数；
- 视线通视依赖标志的杆高/位置与其视线穿越的地形块；
- 夜间亮度仅依赖该标志的逆反射系数与车灯参数。
因此调整标志 k 时：受影响标志 = {k}（及其视线穿越块内其它标志的关联视线），
受影响地形块 = 标志 k 各视线穿越的块与其杆位所在块，仅对这些块/视线局部重算。
"""
from __future__ import annotations

import numpy as np

from . import terrain as terrain_mod
from . import visibility as vis_mod
from . import night as night_mod

BLOCKS = 4  # 地形块划分：BLOCKS x BLOCKS


def block_grid(n):
    """返回 (blocks, block_size)。"""
    size = (n + BLOCKS - 1) // BLOCKS
    return BLOCKS, size


def block_id_of(n, px, py):
    blocks, size = block_grid(n)
    bx = min(int(px) // size, blocks - 1)
    by = min(int(py) // size, blocks - 1)
    return by * blocks + bx


def block_pixels(n, block_id):
    """块内像素切片 (row_slice, col_slice)。"""
    blocks, size = block_grid(n)
    by, bx = divmod(block_id, blocks)
    r0, c0 = by * size, bx * size
    return slice(r0, min(r0 + size, n)), slice(c0, min(c0 + size, n))


def sightline_blocks(sign, sight_points, n):
    """标志各视线（含杆位）穿越的地形块编号集合。"""
    blocks = {block_id_of(n, sign["x"], sign["y"])}
    for sp_id in sign["sight_point_ids"]:
        sp = sight_points[sp_id]
        steps = max(2, int(max(abs(sp["x"] - sign["x"]), abs(sp["y"] - sign["y"]))))
        for i in range(steps + 1):
            t = i / steps
            blocks.add(block_id_of(n, sign["x"] + (sp["x"] - sign["x"]) * t,
                                   sign["y"] + (sp["y"] - sign["y"]) * t))
    return sorted(blocks)


def affected_scope(manifest, sign_id):
    """按依赖关系判定受影响标志清单与地形块清单。

    仅标志 k 自身的结论依赖其杆高/反光参数，故受影响标志为 {k}；
    受影响地形块为标志 k 各视线穿越的块与其杆位所在块（用于局部晕渲核对）。
    """
    signs = manifest["signs"]
    sight_points = manifest["sight_points"]
    n = manifest["grid"]["n"]
    sign = signs[sign_id]
    blocks = sightline_blocks(sign, sight_points, n)
    return {"sign_ids": [sign_id], "block_ids": blocks}


def _recompute(manifest, layers, sign_ids=None, block_ids=None):
    """重算引擎：sign_ids/block_ids 为 None 时全量，否则局部。"""
    n = manifest["grid"]["n"]
    cell = manifest["grid"]["cell"]
    light = manifest["light"]
    night_p = manifest["night"]
    signs = manifest["signs"]
    sight_points = manifest["sight_points"]

    hs = terrain_mod.hillshade(layers["total"], cell,
                               light["azimuth_deg"], light["altitude_deg"])
    if block_ids is not None:
        hill = np.full((n, n), np.nan)
        shadow = np.zeros((n, n), dtype=bool)
        for b in block_ids:
            rs, cs = block_pixels(n, b)
            hill[rs, cs] = hs["hillshade"][rs, cs]
            shadow[rs, cs] = hs["shadow_mask"][rs, cs]
    else:
        hill = hs["hillshade"]
        shadow = hs["shadow_mask"]

    sel = signs if sign_ids is None else [s for s in signs if s["id"] in sign_ids]
    vis = vis_mod.assess_signs(layers, cell, sel, sight_points)
    night = night_mod.assess_night(sel, night_p["headlamp_intensity"],
                                   night_p["recognition_threshold"],
                                   night_p["required_distance"])
    return {"hillshade": hill, "shadow_mask": shadow,
            "visibility": vis, "night": night}


def adjust_and_verify(manifest, layers, sign_id, new_height=None, new_ra=None):
    """调整单标志参数 -> 局部重算 -> 全量重算 -> 逐像素/逐标志比对。"""
    import copy
    new_manifest = copy.deepcopy(manifest)
    sign = new_manifest["signs"][sign_id]
    if new_height is not None:
        sign["pole_height"] = float(new_height)
    if new_ra is not None:
        sign["ra"] = float(new_ra)

    scope = affected_scope(new_manifest, sign_id)
    local = _recompute(new_manifest, layers,
                       sign_ids=scope["sign_ids"], block_ids=scope["block_ids"])
    full = _recompute(new_manifest, layers)

    # --- 逐像素比对（受影响块） ---
    first_diff = None
    pixel_consistent = True
    for b in scope["block_ids"]:
        rs, cs = block_pixels(manifest["grid"]["n"], b)
        diff = np.abs(local["hillshade"][rs, cs] - full["hillshade"][rs, cs])
        idx = np.argwhere(diff > 1e-12)
        if idx.size:
            pixel_consistent = False
            r, c = idx[0]
            first_diff = {"type": "pixel", "block_id": b,
                          "row": int(rs.start + r), "col": int(cs.start + c)}
            break
        if not np.array_equal(local["shadow_mask"][rs, cs], full["shadow_mask"][rs, cs]):
            pixel_consistent = False
            first_diff = {"type": "shadow_mask", "block_id": b}
            break

    # --- 逐标志比对 ---
    full_vis = {v["sign_id"]: v for v in full["visibility"]}
    sign_consistent = True
    for lv in local["visibility"]:
        fv = full_vis[lv["sign_id"]]
        if lv["visible"] != fv["visible"] or lv["n_blocked"] != fv["n_blocked"]:
            sign_consistent = False
            first_diff = first_diff or {
                "type": "sign", "sign_id": lv["sign_id"],
                "sight_point_id": next(
                    (a["sight_point_id"] for a, b in
                     zip(lv["sightlines"], fv["sightlines"])
                     if a["visible"] != b["visible"]), None),
            }
            break
        for a, b in zip(lv["sightlines"], fv["sightlines"]):
            if a["visible"] != b["visible"]:
                sign_consistent = False
                first_diff = first_diff or {
                    "type": "sightline", "sign_id": lv["sign_id"],
                    "sight_point_id": a["sight_point_id"]}
                break

    return {
        "adjusted_sign_id": sign_id,
        "adjustment": {"pole_height": new_height, "ra": new_ra},
        "affected_sign_ids": scope["sign_ids"],
        "affected_block_ids": scope["block_ids"],
        "local": local,
        "full": full,
        "consistent": pixel_consistent and sign_consistent,
        "pixel_consistent": pixel_consistent,
        "sign_consistent": sign_consistent,
        "first_divergence": first_diff,
    }
