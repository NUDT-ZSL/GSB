"""固定种子样本生成器。

产出仓库内数据文件（不依赖外部数据集）：
    nodes.txt          节点集合
    edges.csv          线索依赖边表 edge_id,src,dst,weight
    phases.csv         相位序列 edge_id,phase,kind,truth_*
    sample_manifest.json 种子、计数与生成参数

三类相位样本：
    normal   常规随机相位（大范围，覆盖多次象限翻转）
    boundary 接近象限边界 m*PI/2 的相位（含恰好落在边界上的样本）
    period   整周期倍数相位 k*2*PI（含 k=0 与负倍数）
所有特殊样本都带已知角度真值（truth_m / truth_offset / truth_k）。
"""

from __future__ import annotations

import csv
import json
import math
import platform
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .constants import DEFAULT_SEED

NODES_FILE = "nodes.txt"
EDGES_FILE = "edges.csv"
PHASES_FILE = "phases.csv"
MANIFEST_FILE = "sample_manifest.json"

PHASE_FIELDS = [
    "edge_id",
    "phase",
    "kind",
    "truth_m",
    "truth_offset",
    "truth_k",
    "truth_note",
]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _build_specs(
    seed: int,
    n_normal: int,
    n_boundary: int,
    n_period: int,
) -> list[dict[str, Any]]:
    """生成相位规格列表；顺序经固定种子洗牌，使分块混合三类样本。"""
    rng = np.random.default_rng(seed)
    specs: list[dict[str, Any]] = []

    for _ in range(n_normal):
        phase = float(rng.uniform(-6.0 * math.pi, 6.0 * math.pi))
        specs.append(
            {
                "kind": "normal",
                "phase": phase,
                "truth_m": "",
                "truth_offset": "",
                "truth_k": "",
                "truth_note": "uniform(-6pi,6pi); truth equals sampled float",
            }
        )

    boundary_m_values = list(range(-8, 9))
    for i in range(n_boundary):
        m = int(boundary_m_values[i % len(boundary_m_values)])
        if i % 5 == 0:
            offset = 0.0
            note = f"exact quadrant boundary m={m}"
        else:
            magnitude = float(10.0 ** rng.uniform(-13.0, -5.0))
            offset = float(magnitude * rng.choice([-1.0, 1.0]))
            note = f"m*pi/2 + offset, m={m}, |offset| in [1e-13,1e-5]"
        phase = m * (math.pi / 2.0) + offset
        specs.append(
            {
                "kind": "boundary",
                "phase": float(phase),
                "truth_m": m,
                "truth_offset": repr(offset),
                "truth_k": "",
                "truth_note": note,
            }
        )

    period_k_values = list(range(-4, 5))
    for i in range(n_period):
        k = int(period_k_values[i % len(period_k_values)])
        phase = k * (2.0 * math.pi)
        specs.append(
            {
                "kind": "period",
                "phase": float(phase),
                "truth_m": "",
                "truth_offset": "",
                "truth_k": k,
                "truth_note": f"integer period multiple {k}*2*pi",
            }
        )

    order = rng.permutation(len(specs))
    return [specs[i] for i in order]


def generate_dataset(
    data_dir: str | Path,
    seed: int = DEFAULT_SEED,
    n_normal: int = 1500,
    n_boundary: int = 120,
    n_period: int = 120,
    n_nodes: int = 32,
) -> dict[str, Any]:
    """在 data_dir 下生成完整样本束并返回 manifest 字典。"""
    data_path = Path(data_dir)
    data_path.mkdir(parents=True, exist_ok=True)

    rng = np.random.default_rng(seed + 101)
    node_ids = [f"N{idx:03d}" for idx in range(n_nodes)]

    with (data_path / NODES_FILE).open("w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(node_ids) + "\n")

    specs = _build_specs(seed, n_normal, n_boundary, n_period)
    total = len(specs)

    edges_path = data_path / EDGES_FILE
    phases_path = data_path / PHASES_FILE
    kind_counts = {"normal": 0, "boundary": 0, "period": 0}

    with edges_path.open("w", encoding="utf-8", newline="") as ef, \
            phases_path.open("w", encoding="utf-8", newline="") as pf:
        edge_writer = csv.writer(ef)
        phase_writer = csv.DictWriter(pf, fieldnames=PHASE_FIELDS)
        edge_writer.writerow(["edge_id", "src", "dst", "weight"])
        phase_writer.writeheader()

        for ordinal, spec in enumerate(specs):
            edge_id = f"E{ordinal + 1:06d}"
            src = node_ids[int(rng.integers(0, n_nodes))]
            dst = node_ids[int(rng.integers(0, n_nodes))]
            if rng.random() < 0.12:
                weight = 0.0
            else:
                weight = round(float(rng.uniform(0.0, 10.0)), 6)

            edge_writer.writerow([edge_id, src, dst, f"{weight:.6f}"])
            phase_row = {
                "edge_id": edge_id,
                "phase": repr(spec["phase"]),
                "kind": spec["kind"],
                "truth_m": spec["truth_m"],
                "truth_offset": spec["truth_offset"],
                "truth_k": spec["truth_k"],
                "truth_note": spec["truth_note"],
            }
            phase_writer.writerow(phase_row)
            kind_counts[spec["kind"]] += 1

    manifest = {
        "seed": seed,
        "generated_at_utc": _utc_now_iso(),
        "generator": "phase_exp.generator",
        "python": platform.python_version(),
        "numpy": np.__version__,
        "counts": {
            "nodes": n_nodes,
            "edges": total,
            "normal": kind_counts["normal"],
            "boundary": kind_counts["boundary"],
            "period": kind_counts["period"],
        },
        "params": {
            "n_normal": n_normal,
            "n_boundary": n_boundary,
            "n_period": n_period,
            "n_nodes": n_nodes,
        },
        "files": {
            "nodes": NODES_FILE,
            "edges": EDGES_FILE,
            "phases": PHASES_FILE,
        },
        "truth_description": (
            "boundary 行 truth_m 表示目标象限边界倍数 m*pi/2，"
            "truth_offset 为叠加偏移；period 行 truth_k 表示整周期倍数 k。"
        ),
    }
    with (data_path / MANIFEST_FILE).open("w", encoding="utf-8", newline="\n") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=2)
        fh.write("\n")

    return manifest
