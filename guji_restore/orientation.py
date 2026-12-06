"""需求 2：依据折痕线与版心相对位置、书页两面镜像关系推断装订朝向。

证据优先级：折痕线-版心相对位置 > 版心相对纸面中心偏移。
多条证据冲突时按优先级裁决，并记录实际采用的证据。
"""

from __future__ import annotations

from .measure import PageMeasure, STATUS_MISSING_PAGE

ORIENT_LEFT = "L"      # 装订边在左
ORIENT_RIGHT = "R"     # 装订边在右
ORIENT_UNKNOWN = "unknown"


def infer_orientation(pm: PageMeasure) -> dict:
    """返回 orientation/evidence/detail；无法确定时为候选状态。"""
    if pm.status == STATUS_MISSING_PAGE or pm.polygon is None:
        return {"orientation": ORIENT_UNKNOWN, "evidence": "none",
                "detail": "缺页或页缘无效，朝向保留为候选"}

    paper_cx = 0.5 * (pm.polygon[0][0] + pm.polygon[1][0])
    evidences = []

    # 证据 A：折痕线相对版心的位置（折痕靠近装订边）
    if pm.fold_lines and pm.block_rect:
        block_cx = 0.5 * (pm.block_rect[0] + pm.block_rect[2])
        orient = ORIENT_LEFT if pm.fold_lines[0]["x"] < block_cx else ORIENT_RIGHT
        evidences.append(("fold_line", orient,
                          "折痕x=%.1f 版心cx=%.1f" % (pm.fold_lines[0]["x"], block_cx)))

    # 证据 B：版心相对纸面中心的偏移（书页两面互为镜像，版心远离装订边）
    if pm.block_rect:
        block_cx = 0.5 * (pm.block_rect[0] + pm.block_rect[2])
        if abs(block_cx - paper_cx) > 1.0:
            orient = ORIENT_LEFT if block_cx > paper_cx else ORIENT_RIGHT
            evidences.append(("block_offset", orient,
                              "版心cx=%.1f 纸面cx=%.1f" % (block_cx, paper_cx)))

    if not evidences:
        return {"orientation": ORIENT_UNKNOWN, "evidence": "none",
                "detail": "无折痕与版心证据，朝向保留为候选"}

    # 按优先级裁决：fold_line 优先于 block_offset
    evidences.sort(key=lambda e: 0 if e[0] == "fold_line" else 1)
    chosen = evidences[0]
    conflict = len({e[1] for e in evidences}) > 1
    detail = ("证据冲突，按优先级采用 " if conflict else "采用 ") + \
             "%s: %s" % (chosen[0], chosen[2])
    return {"orientation": chosen[1], "evidence": chosen[0],
            "detail": detail, "evidence_conflict": conflict,
            "all_evidence": [[e[0], e[1]] for e in evidences]}


def group_pages(measures: list) -> dict:
    """按朝向分组：多数朝向为装订组，其余保留候选。"""
    orientations = {pm.page_id: infer_orientation(pm) for pm in measures}
    votes = {}
    for rec in orientations.values():
        if rec["orientation"] != ORIENT_UNKNOWN:
            votes[rec["orientation"]] = votes.get(rec["orientation"], 0) + 1
    main = max(votes, key=votes.get) if votes else ORIENT_UNKNOWN
    groups = {"binding_group": [], "candidates": []}
    for pm in measures:
        rec = orientations[pm.page_id]
        if main != ORIENT_UNKNOWN and rec["orientation"] == main:
            groups["binding_group"].append(pm.page_id)
        else:
            groups["candidates"].append(pm.page_id)
    return {"main_orientation": main, "groups": groups, "orientations": orientations}
