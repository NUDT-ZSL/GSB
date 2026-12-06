"""依据通视与夜间亮度结果生成处置建议（每条建议均附依据）。"""
from __future__ import annotations

RAISE_MARGIN = 0.5      # 抬高安全余量（m）
RAISE_MAX_DELTA = 2.0   # 单次抬高可接受的最大幅度（m）


def recommend(visibility_results, night_results, signs, night_params):
    """对通视失败或夜间可见距离不足的标志给出抬高/迁移/增补反光膜建议。

    每条建议的 evidence 字段标明所依据的遮挡物编号或亮度阈值项。
    """
    sign_by_id = {s["id"]: s for s in signs}
    night_by_id = {r["sign_id"]: r for r in night_results}
    recs = []

    for vis in visibility_results:
        sid = vis["sign_id"]
        sign = sign_by_id[sid]
        night = night_by_id[sid]

        if not vis["visible"]:
            blocker = vis["first_blocker"]
            occ_id = vis["first_occluder_id"]
            need = blocker["clear_raise"] + RAISE_MARGIN
            evidence = {
                "occluder_id": occ_id,
                "occluder_type": blocker["type"],
                "occluder_xy": [round(blocker["x"], 2), round(blocker["y"], 2)],
                "occluder_z": round(blocker["z"], 2),
                "raise_needed": round(need, 2),
            }
            if blocker["type"] in ("cutwall", "terrain") and 0 < need <= RAISE_MAX_DELTA:
                recs.append({
                    "sign_id": sid, "action": "raise",
                    "action_label": "抬高",
                    "target_pole_height": round(sign["pole_height"] + need, 2),
                    "evidence": evidence,
                })
            else:
                recs.append({
                    "sign_id": sid, "action": "relocate",
                    "action_label": "迁移",
                    "suggestion": "沿道路向遮挡物来车方向上游迁移，避开遮挡物 %s" % occ_id,
                    "evidence": evidence,
                })

        if night["below_threshold"]:
            # 满足阈值所需的逆反射系数：RA_need = L_th * d_req^2 / (I * cos)
            need_ra = (night["threshold"] * night["required_distance"] ** 2
                       / max(night["cos_incidence"], 1e-6)
                       / night_params["headlamp_intensity"])
            recs.append({
                "sign_id": sid, "action": "retrofilm",
                "action_label": "增补反光膜",
                "target_ra": round(need_ra, 1),
                "evidence": {
                    "threshold_item": night["threshold_item"],
                    "threshold": night["threshold"],
                    "required_distance": night["required_distance"],
                    "max_visible_distance": round(night["max_visible_distance"], 2),
                    "current_ra": night["ra"],
                },
            })

        if vis["visible"] and not night["below_threshold"]:
            recs.append({
                "sign_id": sid, "action": "none",
                "action_label": "无需处置",
                "evidence": {"note": "通视与夜间亮度均满足要求"},
            })
    return recs
