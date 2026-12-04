"""固定种子本地样本与配置生成。

生成内容：
- input/glacier_batch_seed<SEED>.json：12 个用例组成的批量输入，覆盖 4 种度量组合、
  3 种并列冲突程度、权重和=1/!=1、零权重、退化路与多种分块大小；
- input/single_case_demo.json：单文件路径演示用例；
- input/embedded_truth.json：由独立 oracle 预计算的逐候选真值；
- input/invalid/err_*.json + expected_codes.json：各类业务码回归夹具。

所有随机量均来自固定种子派生的 numpy Generator，重复生成结果一致。
"""
from __future__ import annotations

import json
import os
from typing import Any

import numpy as np

from . import report
from .oracle import reference_case

FIXED_SEED = 20261204

METRIC_LIBRARY: dict[str, dict[str, str]] = {
    "texture": {"label": "纹理相似度", "focus": "地表纹理与卷积特征"},
    "gradient": {"label": "亮度梯度", "focus": "明暗梯度与边缘强度"},
    "shadow": {"label": "阴影特征", "focus": "阴影分布与地形遮蔽"},
}

GLACIERS = [
    "乌鲁木齐河源1号冰川",
    "海螺沟冰川",
    "米堆冰川",
    "绒布冰川",
    "七一冰川",
    "老虎沟12号冰川",
    "音苏盖提冰川",
    "贡嘎山海螺沟冰川",
]

FEATURES = [
    "冰舌末端",
    "侧碛堤",
    "冰川前缘陡坎",
    "冰崖壁",
    "表碛覆盖段",
    "积雪线附近",
    "终碛垄",
    "冰湖边界",
]

TIME_PAIRS = [
    "2018-07 vs 2023-08",
    "2019-06 vs 2024-07",
    "2020-08 vs 2025-08",
    "2017-09 vs 2022-09",
]

# 用例设计：tie_size=截断处并列组大小；tie_excluded=其中落在 K 之外的数量。
# K 由 higher_count + (tie_size - tie_excluded) 自动确定，保证并列组恰好骑在截断位置。
CASE_SPECS: list[dict[str, Any]] = [
    {
        "tag": "A01", "title": "天山一号冰川·三路全量·权重和1·并列截断",
        "glacier": "乌鲁木齐河源1号冰川", "combo": ["texture", "gradient", "shadow"],
        "weights": {"texture": 0.50, "gradient": 0.30, "shadow": 0.20},
        "n": 24, "k": 8, "chunk_size": 6, "tie_size": 4, "tie_excluded": 2,
    },
    {
        "tag": "A02", "title": "海螺沟冰川·三路·权重和4(非1)·并列截断",
        "glacier": "海螺沟冰川", "combo": ["texture", "gradient", "shadow"],
        "weights": {"texture": 2.0, "gradient": 1.5, "shadow": 0.5},
        "n": 20, "k": 6, "chunk_size": 5, "tie_size": 3, "tie_excluded": 1,
    },
    {
        "tag": "B01", "title": "米堆冰川·纹理+梯度·无并列",
        "glacier": "米堆冰川", "combo": ["texture", "gradient"],
        "weights": {"texture": 0.6, "gradient": 0.4},
        "n": 17, "k": 5, "chunk_size": 4, "tie_size": 1, "tie_excluded": 0,
    },
    {
        "tag": "B02", "title": "绒布冰川·纹理+梯度·并列但全部入选",
        "glacier": "绒布冰川", "combo": ["texture", "gradient"],
        "weights": {"texture": 0.8, "gradient": 0.2},
        "n": 15, "k": 5, "chunk_size": 3, "tie_size": 3, "tie_excluded": 0,
    },
    {
        "tag": "C01", "title": "七一冰川·纹理+阴影·大并列组截断",
        "glacier": "七一冰川", "combo": ["texture", "shadow"],
        "weights": {"texture": 0.55, "shadow": 0.45},
        "n": 31, "k": 10, "chunk_size": 7, "tie_size": 5, "tie_excluded": 3,
    },
    {
        "tag": "C02", "title": "老虎沟12号冰川·纹理+阴影·低权重阴影",
        "glacier": "老虎沟12号冰川", "combo": ["texture", "shadow"],
        "weights": {"texture": 0.9, "shadow": 0.1},
        "n": 12, "k": 4, "chunk_size": 3, "tie_size": 2, "tie_excluded": 1,
    },
    {
        "tag": "D01", "title": "音苏盖提冰川·梯度+阴影·五连并列强争议",
        "glacier": "音苏盖提冰川", "combo": ["gradient", "shadow"],
        "weights": {"gradient": 0.5, "shadow": 0.5},
        "n": 12, "k": 4, "chunk_size": 3, "tie_size": 5, "tie_excluded": 2,
    },
    {
        "tag": "D02", "title": "贡嘎山冰川·梯度+阴影·大块分块无并列",
        "glacier": "贡嘎山海螺沟冰川", "combo": ["gradient", "shadow"],
        "weights": {"gradient": 0.7, "shadow": 0.3},
        "n": 18, "k": 7, "chunk_size": 8, "tie_size": 1, "tie_excluded": 0,
    },
    {
        "tag": "E01", "title": "天山一号冰川·阴影路退化(恒值)·并列截断",
        "glacier": "乌鲁木齐河源1号冰川", "combo": ["texture", "gradient", "shadow"],
        "weights": {"texture": 0.5, "gradient": 0.3, "shadow": 0.2},
        "n": 16, "k": 5, "chunk_size": 4, "tie_size": 3, "tie_excluded": 1,
        "degenerate": "shadow",
    },
    {
        "tag": "E02", "title": "米堆冰川·三路·梯度零权重·并列截断",
        "glacier": "米堆冰川", "combo": ["texture", "gradient", "shadow"],
        "weights": {"texture": 0.6, "gradient": 0.0, "shadow": 0.4},
        "n": 14, "k": 4, "chunk_size": 5, "tie_size": 2, "tie_excluded": 1,
    },
    {
        "tag": "F01", "title": "海螺沟冰川·三路·并列组全部入选",
        "glacier": "海螺沟冰川", "combo": ["texture", "gradient", "shadow"],
        "weights": {"texture": 0.5, "gradient": 0.3, "shadow": 0.2},
        "n": 25, "k": 7, "chunk_size": 10, "tie_size": 3, "tie_excluded": 0,
    },
    {
        "tag": "F02", "title": "绒布冰川·纹理+梯度·极小分块(2)强并列",
        "glacier": "绒布冰川", "combo": ["texture", "gradient"],
        "weights": {"texture": 0.5, "gradient": 0.5},
        "n": 9, "k": 3, "chunk_size": 2, "tie_size": 4, "tie_excluded": 2,
    },
]

SINGLE_DEMO_SPEC: dict[str, Any] = {
    "tag": "S01", "title": "单文件演示·天山冰川复核批次",
    "glacier": "乌鲁木齐河源1号冰川",
    "combo": ["texture", "gradient", "shadow"],
    "weights": {"texture": 0.45, "gradient": 0.35, "shadow": 0.20},
    "n": 18, "k": 6, "chunk_size": 4, "tie_size": 3, "tie_excluded": 1,
}


def build_case(spec: dict[str, Any], seed: int) -> dict[str, Any]:
    """按设计的高低分带与完全相同的并列原型构造一个输入用例。"""
    rng = np.random.default_rng(seed)
    metrics = list(spec["combo"])
    n = int(spec["n"])
    k = int(spec["k"])
    tie_size = int(spec["tie_size"])
    tie_excluded = int(spec.get("tie_excluded", 0))
    tie_selected = tie_size - tie_excluded
    higher_count = k - tie_selected
    low_count = n - higher_count - tie_size
    if higher_count < 1 or low_count < 1:
        raise ValueError(f"用例 {spec['tag']} 的 K/并列设计无法容纳高低分带: {spec}")

    tie_value = 40
    rows: list[dict[str, int]] = []
    for _ in range(higher_count):
        rows.append({metric: int(rng.integers(72, 100)) for metric in metrics})
    for metric in metrics:
        rows[0][metric] = 100

    tie_row = {metric: tie_value for metric in metrics}
    for _ in range(tie_size):
        rows.append(dict(tie_row))

    for _ in range(low_count):
        rows.append({metric: int(rng.integers(0, 31)) for metric in metrics})
    for metric in metrics:
        rows[-1][metric] = 0

    degenerate = spec.get("degenerate")
    if degenerate:
        if degenerate not in metrics:
            raise ValueError(f"退化路 {degenerate} 不在组合 {metrics} 中")
        for row in rows:
            row[degenerate] = 50

    tag = spec["tag"]
    candidates: list[dict[str, Any]] = []
    score_columns: dict[str, list[float]] = {metric: [] for metric in metrics}
    for index, row in enumerate(rows):
        candidates.append(
            {
                "candidate_id": f"CID-{tag}-{index + 1:04d}",
                "region": spec.get("glacier") or GLACIERS[index % len(GLACIERS)],
                "time_pair": TIME_PAIRS[(index + seed) % len(TIME_PAIRS)],
                "boundary_feature": FEATURES[index % len(FEATURES)],
                "segment_order_in_design": index + 1,
                "note": "固定种子生成的冰川边界段落候选，分数为多度量相似度",
            }
        )
        for metric in metrics:
            score_columns[metric].append(float(row[metric]))

    permutation = rng.permutation(n)
    candidates = [candidates[int(i)] for i in permutation]
    for metric in metrics:
        score_columns[metric] = [score_columns[metric][int(i)] for i in permutation]

    return {
        "schema_version": "1.0",
        "case_id": f"CASE-{tag}",
        "title": spec["title"],
        "seed": seed,
        "generation": {
            "fixed_seed": FIXED_SEED,
            "case_seed": seed,
            "design": {
                "higher_count": higher_count,
                "tie_size": tie_size,
                "tie_excluded": tie_excluded,
                "tie_selected_by_id_order": tie_selected,
                "low_count": low_count,
                "tie_raw_archetype": tie_row,
                "degenerate_metric": degenerate,
            },
        },
        "candidates": candidates,
        "metrics": metrics,
        "metric_labels": {metric: METRIC_LIBRARY[metric]["label"] for metric in metrics},
        "scores": score_columns,
        "weights": {metric: float(spec["weights"][metric]) for metric in metrics},
        "k": k,
        "chunk_size": int(spec["chunk_size"]),
    }


def generate_batch(seed: int = FIXED_SEED) -> dict[str, Any]:
    cases = [
        build_case(spec, seed=seed + index * 7919 + 101)
        for index, spec in enumerate(CASE_SPECS)
    ]
    return {
        "schema_version": "1.0",
        "generated_by": "glacier_operator/generate.py",
        "seed": seed,
        "description": "冰川边界候选多路相似度融合裁决固定种子样本集",
        "cases": cases,
    }


def build_invalid_fixtures(fixture_dir: str) -> list[dict[str, Any]]:
    """生成各类业务码夹具，返回 [{file, expected_code, description}]。"""
    report.ensure_dir(fixture_dir)
    base_spec = {
        "tag": "ERR",
        "title": "异常业务码夹具基线",
        "glacier": "测试冰川",
        "combo": ["texture", "gradient", "shadow"],
        "weights": {"texture": 0.5, "gradient": 0.3, "shadow": 0.2},
        "n": 6,
        "k": 3,
        "chunk_size": 2,
        "tie_size": 1,
        "tie_excluded": 0,
    }
    base = build_case(base_spec, seed=FIXED_SEED + 999)
    base.pop("generation", None)

    fixtures: list[dict[str, Any]] = []

    def write_case(filename: str, payload: dict[str, Any], code: int, description: str) -> None:
        path = os.path.join(fixture_dir, filename)
        report.write_json(path, payload)
        fixtures.append({"file": filename, "expected_code": code, "description": description})

    missing_channel = json.loads(json.dumps(base, ensure_ascii=False))
    del missing_channel["scores"]["shadow"]
    write_case("err_10_missing_channel.json", missing_channel, 10, "缺少 shadow 分数路")

    length_mismatch = json.loads(json.dumps(base, ensure_ascii=False))
    length_mismatch["scores"]["gradient"] = length_mismatch["scores"]["gradient"][:-2]
    write_case(
        "err_11_length_mismatch.json",
        length_mismatch,
        11,
        "gradient 路长度 4 与候选数 6 错位",
    )

    duplicate = json.loads(json.dumps(base, ensure_ascii=False))
    duplicate["candidates"][1]["candidate_id"] = duplicate["candidates"][0]["candidate_id"]
    write_case("err_12_duplicate_id.json", duplicate, 12, "第二个候选复用第一个候选标识")

    k_over = json.loads(json.dumps(base, ensure_ascii=False))
    k_over["k"] = len(base["candidates"]) + 2
    write_case("err_13_k_over.json", k_over, 13, "K=8 超过候选数 6")

    k_zero = json.loads(json.dumps(base, ensure_ascii=False))
    k_zero["k"] = 0
    write_case("err_13_k_zero.json", k_zero, 13, "K=0 非法")

    weights_negative = json.loads(json.dumps(base, ensure_ascii=False))
    weights_negative["weights"]["texture"] = -0.2
    write_case("err_14_weights_negative.json", weights_negative, 14, "texture 权重为负")

    weights_zero = json.loads(json.dumps(base, ensure_ascii=False))
    weights_zero["weights"] = {"texture": 0.0, "gradient": 0.0, "shadow": 0.0}
    write_case("err_14_weights_all_zero.json", weights_zero, 14, "权重全部为零")

    chunk_bad = json.loads(json.dumps(base, ensure_ascii=False))
    chunk_bad["chunk_size"] = 0
    write_case("err_15_chunk_zero.json", chunk_bad, 15, "chunk_size=0 非法")

    syntax_path = os.path.join(fixture_dir, "err_03_bad_json.json")
    with open(syntax_path, "w", encoding="utf-8") as handle:
        handle.write('{"case_id": "BROKEN", "candidates": [')
    fixtures.append({"file": "err_03_bad_json.json", "expected_code": 3, "description": "JSON 语法截断"})

    report.write_json(
        os.path.join(fixture_dir, "expected_codes.json"),
        {"seed": FIXED_SEED, "fixtures": fixtures},
    )
    return fixtures


def generate_all(base_dir: str = ".", seed: int = FIXED_SEED) -> dict[str, Any]:
    input_dir = os.path.join(base_dir, "input")
    fixture_dir = os.path.join(input_dir, "invalid")
    report.ensure_dir(input_dir)
    report.ensure_dir(fixture_dir)

    batch = generate_batch(seed)
    batch_name = f"glacier_batch_seed{seed}.json"
    batch_path = report.write_json(os.path.join(input_dir, batch_name), batch)

    single_case = build_case(SINGLE_DEMO_SPEC, seed=seed + 20260101)
    single_case.pop("generation", None)
    single_path = report.write_json(os.path.join(input_dir, "single_case_demo.json"), single_case)

    truth = {
        "seed": seed,
        "oracle": "glacier_operator/oracle.py 独立纯 Python 参考实现",
        "note": "逐候选内嵌真值：统计量/归一化/贡献/融合/排名/裁决；验收时与引擎输出逐项核对",
        "cases": [
            {
                "case_id": case["case_id"],
                "designed_plan": case.get("generation", {}).get("design"),
                "truth": reference_case(case),
            }
            for case in batch["cases"]
        ],
        "single_demo": {"case_id": single_case["case_id"], "truth": reference_case(single_case)},
    }
    results_dir = os.path.join(base_dir, "results")
    report.ensure_dir(results_dir)
    truth_path = report.write_json(os.path.join(results_dir, "embedded_truth.json"), truth)

    fixtures = build_invalid_fixtures(fixture_dir)

    return {
        "input_dir": input_dir,
        "batch": batch_path,
        "batch_name": batch_name,
        "single": single_path,
        "truth": truth_path,
        "fixture_dir": fixture_dir,
        "fixtures": fixtures,
    }
