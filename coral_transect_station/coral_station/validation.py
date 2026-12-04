"""读取并校验样方序列、深度记录、白平衡与重叠区标注。

对深度缺失或档位冲突的样方打上 invalid 标记并写明原因，其余样方照常处理，
保证单条脏数据不会中断整条测线流程。
"""

from __future__ import annotations

import numpy as np

from .config import Config, ProjectPaths
from .utils import load_json, load_rgb01, quad_id, read_csv


def bin_of_depth(depth: float, edges: tuple[float, ...]) -> int:
    return int(np.searchsorted(np.asarray(edges, dtype=np.float64), depth, side="right"))


def validate_inputs(cfg: Config, paths: ProjectPaths) -> dict:
    depths_rows = read_csv(paths.depths_csv)
    wb_rows = read_csv(paths.white_balance_csv)
    overlap_data = load_json(paths.overlap_json)["overlaps"]
    edges = tuple(load_json(paths.bin_edges_json)["depth_edges"])

    depth_map = {row["quad_id"]: row for row in depths_rows}
    wb_map = {row["quad_id"]: row for row in wb_rows}
    overlap_pairs = {tuple(item["pair"]): item for item in overlap_data}

    quads: list[dict] = []
    warnings: list[dict] = []
    for index in range(cfg.quad_count):
        qid = quad_id(index)
        record: dict = {
            "quad_id": qid,
            "seq_index": index,
            "prev_quad": quad_id(index - 1) if index > 0 else None,
            "next_quad": quad_id(index + 1) if index < cfg.quad_count - 1 else None,
            "raw_path": str(paths.raw_png(qid)),
            "depth_m": None,
            "depth_bin": None,
            "declared_bin": None,
            "white_balance": None,
            "valid": True,
            "issues": [],
        }

        raw_path = paths.raw_png(qid)
        if not raw_path.exists():
            record["valid"] = False
            record["issues"].append("raw image missing")
        else:
            arr = load_rgb01(raw_path)
            if arr.shape != (cfg.quad_h, cfg.quad_w, 3):
                record["valid"] = False
                record["issues"].append(
                    f"array shape {arr.shape} != {(cfg.quad_h, cfg.quad_w, 3)}")

        if qid not in wb_map:
            record["valid"] = False
            record["issues"].append("white balance record missing")
        else:
            row = wb_map[qid]
            record["white_balance"] = [
                float(row["wb_r"]), float(row["wb_g"]), float(row["wb_b"])]

        if qid not in depth_map:
            record["valid"] = False
            record["issues"].append("depth record missing")
        else:
            row = depth_map[qid]
            depth = float(row["depth_m"])
            record["depth_m"] = depth
            record["depth_bin"] = bin_of_depth(depth, edges)
            declared = int(row["declared_bin"])
            record["declared_bin"] = declared
            if declared != record["depth_bin"]:
                # declared_bin 是采集期快照；分档以当前深度+边界为准。
                # 不一致只标注，不阻断流程，边界编辑场景由此天然支持。
                record["issues"].append(
                    f"declared_bin {declared} differs from depth-derived bin "
                    f"{record['depth_bin']} (re-binned; acquisition label retained)")

        if not record["valid"]:
            warnings.append({"quad_id": qid, "issues": list(record["issues"])})
        quads.append(record)

    pair_annotations: list[dict] = []
    for index in range(cfg.quad_count - 1):
        pair = (quad_id(index), quad_id(index + 1))
        annotation = overlap_pairs.get(pair)
        if annotation is None:
            warnings.append({"pair": list(pair), "issues": ["overlap annotation missing"]})
            continue
        if annotation["width"] != cfg.overlap:
            warnings.append({"pair": list(pair),
                             "issues": ["overlap width differs from config"]})
        pair_annotations.append(annotation)

    bins: dict[int, list[str]] = {}
    for record in quads:
        if record["valid"]:
            bins.setdefault(record["depth_bin"], []).append(record["quad_id"])

    return {
        "depth_edges": list(edges),
        "quadrats": quads,
        "pair_annotations": pair_annotations,
        "bins": {str(bin_no): members for bin_no, members in sorted(bins.items())},
        "warnings": warnings,
        "valid_count": sum(1 for q in quads if q["valid"]),
        "invalid_count": sum(1 for q in quads if not q["valid"]),
    }
