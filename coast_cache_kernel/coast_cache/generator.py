"""确定性岸线巡测样本生成器。

固定种子 + 仅使用 NumPy 确定性随机数 + 固定序列化，保证同一种子重复生成
逐字节一致。产出：
  data/cache_config.json      缓存容量 / TTL / 时间基准
  data/regions.json           区域与各区域 canonical 融合特征向量
  data/terminals.json         巡测终端清单
  data/version_events.json    模型版本基线与更新事件序列
  data/truth_levels.json      各区域各版本真值变化等级表
  data/requests.jsonl         巡测终端推理请求流
  data/generation_summary.json 生成摘要（区域数/终端数/版本事件数等）
"""

from __future__ import annotations

import os

import numpy as np

from . import spec
from .inference import FEATURE_NAMES, craft_flip_vector, infer_level
from .timeline import active_version_at

# 版本更新事件链：(event_id 由顺序生成, 时刻, 区域, 旧版本, 新版本)
WAVE_A = [(region, 300.0 + index * 45.0) for index, region in enumerate(spec.REGION_CODES)]
WAVE_B = [("R01", 1150.0), ("R02", 1190.0), ("R03", 1230.0)]

# 边界探针：(区域, 目标模型版本, 触摸请求时刻, 探针请求时刻)。
# 触摸请求使用 canonical 向量确保该键缓存的是区域真值结论；探针使用
# 定向构造的越阈值向量，形成可核对的 E_DIVERGE 差异。
PROBE_PLAN = [
    ("R02", spec.MODEL_VERSIONS[0], 140.0, 143.0),
    ("R05", spec.MODEL_VERSIONS[0], 170.0, 173.0),
    ("R02", spec.MODEL_VERSIONS[1], 400.0, 403.0),
    ("R04", spec.MODEL_VERSIONS[1], 470.0, 473.0),
    ("R01", spec.MODEL_VERSIONS[2], 1200.0, 1203.0),
    ("R03", spec.MODEL_VERSIONS[2], 1280.0, 1283.0),
]

# 分相位流量：(名称, 起, 止, 常规请求数, 噪声 sigma, 区域权重)
PHASES = [
    ("early", 42.0, 285.0, 46, 0.05,
     {"R01": 0.22, "R02": 0.20, "R03": 0.16, "R04": 0.15, "R05": 0.14, "R06": 0.13}),
    ("wave_a", 292.0, 560.0, 42, 0.06,
     {"R01": 0.20, "R02": 0.19, "R03": 0.17, "R04": 0.16, "R05": 0.14, "R06": 0.14}),
    ("lull", 610.0, 975.0, 22, 0.05,
     {"R01": 0.40, "R02": 0.35, "R03": 0.20, "R04": 0.03, "R05": 0.01, "R06": 0.01}),
    ("resume", 990.0, 1140.0, 26, 0.06,
     {"R01": 0.26, "R02": 0.24, "R03": 0.18, "R04": 0.12, "R05": 0.10, "R06": 0.10}),
    ("wave_b", 1145.0, 1305.0, 26, 0.06,
     {"R01": 0.24, "R02": 0.22, "R03": 0.20, "R04": 0.13, "R05": 0.11, "R06": 0.10}),
    ("late", 1315.0, 1780.0, 54, 0.07,
     {"R01": 0.22, "R02": 0.20, "R03": 0.17, "R04": 0.15, "R05": 0.14, "R06": 0.12}),
]


def build_events() -> list[dict]:
    """构造确定性版本事件序列（含 t=0 基线事件）。"""
    events: list[dict] = [
        {
            "event_id": "EVT-0001",
            "timestamp": 0.0,
            "time_iso": spec.time_iso(0.0),
            "event_type": "MODEL_VERSION_BASELINE",
            "scope": "ALL_REGIONS",
            "region_code": "ALL",
            "from_version": None,
            "to_version": spec.INITIAL_MODEL_VERSION,
            "description": "版本切换当晚开始时的全区域基线模型版本",
        }
    ]
    sequence = 2
    for region, event_time in WAVE_A:
        events.append(
            {
                "event_id": f"EVT-{sequence:04d}",
                "timestamp": event_time,
                "time_iso": spec.time_iso(event_time),
                "event_type": "MODEL_VERSION_UPDATE",
                "scope": "REGION",
                "region_code": region,
                "from_version": spec.MODEL_VERSIONS[0],
                "to_version": spec.MODEL_VERSIONS[1],
                "description": f"{region} 岸线变化评估模型切换至 {spec.MODEL_VERSIONS[1]}",
            }
        )
        sequence += 1
    for region, event_time in WAVE_B:
        events.append(
            {
                "event_id": f"EVT-{sequence:04d}",
                "timestamp": event_time,
                "time_iso": spec.time_iso(event_time),
                "event_type": "MODEL_VERSION_UPDATE",
                "scope": "REGION",
                "region_code": region,
                "from_version": spec.MODEL_VERSIONS[1],
                "to_version": spec.MODEL_VERSIONS[2],
                "description": f"{region} 岸线变化评估模型切换至 {spec.MODEL_VERSIONS[2]}",
            }
        )
        sequence += 1
    return events


def _canonical_vectors(rng: np.random.Generator) -> dict[str, list[float]]:
    vectors: dict[str, list[float]] = {}
    for region in spec.REGION_CODES:
        raw = rng.uniform(0.05, 0.95, size=spec.FEATURE_DIM)
        vectors[region] = [round(float(component), 6) for component in raw]
    return vectors


def _build_request_specs(
    rng: np.random.Generator,
    canonical: dict[str, list[float]],
    events: list[dict],
) -> list[dict]:
    specs: list[dict] = []
    insertion = 0

    def add(timestamp: float, region: str, terminal: str, vector: list[float], source: str, **extra) -> None:
        nonlocal insertion
        record = {
            "_insertion": insertion,
            "timestamp": round(float(timestamp), 3),
            "region_code": region,
            "terminal_id": terminal,
            "feature_version": spec.FEATURE_VERSION,
            "feature_vector": vector,
            "source": source,
        }
        record.update(extra)
        specs.append(record)
        insertion += 1

    # 1) 每个区域 v1 键的 canonical 锚点请求（最早出现，保证首条结论即真值）。
    for index, region in enumerate(spec.REGION_CODES):
        add(4.0 + index * 7.0, region, spec.TERMINAL_IDS[index], canonical[region], "anchor")

    # 2) 分相位常规流量：确定性到达时刻 + 区域/终端抽样 + 观测噪声向量。
    for phase_name, start, end, count, sigma, weights in PHASES:
        step = (end - start) / count
        base_times = np.linspace(start + 1.0, end - 1.0, count)
        jitter = rng.uniform(-step * 0.35, step * 0.35, size=count)
        times = np.round(np.clip(base_times + jitter, start, end), 3)
        weight_array = np.array([weights[region] for region in spec.REGION_CODES], dtype=float)
        weight_array = weight_array / weight_array.sum()
        regions = rng.choice(spec.REGION_CODES, size=count, p=weight_array)
        terminal_choices = np.array(spec.TERMINAL_IDS)
        terminals = terminal_choices[rng.integers(0, spec.TERMINAL_COUNT, size=count)]
        for index in range(count):
            region = str(regions[index])
            noise = rng.normal(0.0, sigma, size=spec.FEATURE_DIM)
            vector = [
                round(float(np.clip(canonical[region][component] + noise[component], 0.0, 1.0)), 6)
                for component in range(spec.FEATURE_DIM)
            ]
            add(float(times[index]), region, str(terminals[index]), vector, f"regular:{phase_name}")

    # 3) 每次版本更新前 10s 的 canonical 预热（保证旧版本条目仍驻留可被失效），
    #    以及更新后 8s 的 canonical 切换后请求（产生可归因的重推理）。
    update_events = [event for event in events if event["event_type"] == "MODEL_VERSION_UPDATE"]
    for event in update_events:
        region = event["region_code"]
        event_time = float(event["timestamp"])
        add(event_time - 10.0, region, spec.TERMINAL_IDS[int(region[-2:]) - 1], canonical[region], "warmup",
            related_event_id=event["event_id"])
        add(event_time + 8.0, region, spec.TERMINAL_IDS[(int(region[-2:])) % spec.TERMINAL_COUNT],
            canonical[region], "post_switch", related_event_id=event["event_id"])

    # 4) 边界探针触摸 + 越阈值探针，构造确定性 E_DIVERGE 场景。
    for region, version, touch_time, probe_time in PROBE_PLAN:
        add(touch_time, region, spec.TERMINAL_IDS[int(region[-2:]) - 1], canonical[region], "probe_touch",
            probe_model_version=version)
        crafted = craft_flip_vector(version, canonical[region])
        if crafted is None:  # 理论上不会发生；保留确定性兜底。
            vector = [round(float(np.clip(value + 0.6, 0.0, 1.0)), 6) for value in canonical[region]]
            level, score = infer_level(version, vector)
        else:
            vector, level, score = crafted
        add(probe_time, region, spec.TERMINAL_IDS[(int(region[-2:]) + 2) % spec.TERMINAL_COUNT],
            vector, "boundary_probe", probe_model_version=version,
            probe_expected_level=level, probe_expected_score=score)

    # 5) 按处理时刻稳定排序并分配请求 ID。
    specs.sort(key=lambda record: (record["timestamp"], record["_insertion"]))
    for index, record in enumerate(specs, start=1):
        record["request_id"] = f"REQ-{index:04d}"
        record["time_iso"] = spec.time_iso(record["timestamp"])
        del record["_insertion"]

    # 6) 键首现规范化：每条 (区域,模型版本) 键的第一条请求使用区域 canonical
    #    向量，确保缓存写入的首条结论与真值表严格一致（后续差异由比对环节捕获）。
    seen_keys: set[str] = set()
    for record in specs:
        version = active_version_at(events, record["region_code"], record["timestamp"])
        key = spec.cache_key(record["region_code"], version)
        if key not in seen_keys:
            seen_keys.add(key)
            record["feature_vector"] = list(canonical[record["region_code"]])
            record["canonical_first_anchor"] = True
    return specs


def generate_dataset(data_dir: str, seed: int = spec.SEED) -> dict:
    """生成全部确定性数据集文件，返回生成摘要。"""
    os.makedirs(data_dir, exist_ok=True)
    rng = np.random.default_rng(seed)

    events = build_events()
    event_hash = spec.event_sequence_hash(events)
    canonical = _canonical_vectors(rng)
    requests = _build_request_specs(rng, canonical, events)

    # 真值变化等级表：区域 canonical 观测在各模型版本下的推理等级（基准）。
    truth_rows: list[dict] = []
    truth_levels: dict[str, dict[str, dict]] = {}
    for region in spec.REGION_CODES:
        truth_levels[region] = {}
        for version in spec.MODEL_VERSIONS:
            level, score = infer_level(version, canonical[region])
            entry = {
                "region_code": region,
                "model_version": version,
                "true_level": level,
                "level_label": spec.LEVEL_LABELS[level],
                "canonical_score": round(score, 6),
            }
            truth_rows.append(entry)
            truth_levels[region][version] = entry

    config = {
        "seed": seed,
        "generator": "coast_cache_kernel.generator",
        "numpy_version": np.__version__,
        "region_count": spec.REGION_COUNT,
        "terminal_count": spec.TERMINAL_COUNT,
        "feature_dim": spec.FEATURE_DIM,
        "feature_version": spec.FEATURE_VERSION,
        "feature_names": FEATURE_NAMES,
        "cache_capacity": spec.CACHE_CAPACITY,
        "ttl_seconds": spec.TTL_SECONDS,
        "ttl_basis": "absolute_from_entry_created_at",
        "span_seconds": spec.SPAN_SECONDS,
        "time_base_iso": spec.TIME_BASE.isoformat(),
        "level_scale": {"0": "L0_STABLE", "1": "L1_MINOR_CHANGE",
                        "2": "L2_MODERATE_CHANGE", "3": "L3_SEVERE_CHANGE"},
        "model_versions": spec.MODEL_VERSIONS,
        "initial_model_version": spec.INITIAL_MODEL_VERSION,
    }

    regions_doc = {
        "region_count": spec.REGION_COUNT,
        "feature_dim": spec.FEATURE_DIM,
        "feature_names": FEATURE_NAMES,
        "regions": [
            {"region_code": region, "canonical_feature_vector": canonical[region]}
            for region in spec.REGION_CODES
        ],
    }
    terminals_doc = {
        "terminal_count": spec.TERMINAL_COUNT,
        "terminal_ids": spec.TERMINAL_IDS,
    }
    events_doc = {
        "seed": seed,
        "initial_model_version": spec.INITIAL_MODEL_VERSION,
        "event_sequence_hash": event_hash,
        "events": events,
    }
    truth_doc = {
        "seed": seed,
        "level_scale": config["level_scale"],
        "truth_table": truth_rows,
        "truth_levels": truth_levels,
    }

    spec.write_json(os.path.join(data_dir, "cache_config.json"), config)
    spec.write_json(os.path.join(data_dir, "regions.json"), regions_doc)
    spec.write_json(os.path.join(data_dir, "terminals.json"), terminals_doc)
    spec.write_json(os.path.join(data_dir, "version_events.json"), events_doc)
    spec.write_json(os.path.join(data_dir, "truth_levels.json"), truth_doc)
    spec.write_jsonl(os.path.join(data_dir, "requests.jsonl"), requests)

    source_counts: dict[str, int] = {}
    for request in requests:
        key = request["source"].split(":")[0]
        source_counts[key] = source_counts.get(key, 0) + 1

    generated_files = [
        "cache_config.json", "regions.json", "terminals.json",
        "version_events.json", "truth_levels.json", "requests.jsonl",
    ]
    summary = {
        "seed": seed,
        "region_count": spec.REGION_COUNT,
        "terminal_count": spec.TERMINAL_COUNT,
        "version_event_count": len(events),
        "baseline_event_count": 1,
        "model_update_event_count": len(events) - 1,
        "request_count": len(requests),
        "source_counts": source_counts,
        "feature_dim": spec.FEATURE_DIM,
        "cache_capacity": spec.CACHE_CAPACITY,
        "ttl_seconds": spec.TTL_SECONDS,
        "event_sequence_hash": event_hash,
        "generated_files": {
            name: spec.file_sha256(os.path.join(data_dir, name)) for name in generated_files
        },
    }
    spec.write_json(os.path.join(data_dir, "generation_summary.json"), summary)
    return summary


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="生成确定性海岸巡测样本数据集")
    parser.add_argument("--data-dir", default=os.path.join(os.path.dirname(os.path.dirname(__file__)), "data"))
    parser.add_argument("--seed", type=int, default=spec.SEED)
    args = parser.parse_args()
    result = generate_dataset(args.data_dir, args.seed)
    print(
        f"生成完成: 区域 {result['region_count']} 个, 终端 {result['terminal_count']} 台, "
        f"版本事件 {result['version_event_count']} 个, 请求 {result['request_count']} 条, "
        f"目录 {args.data_dir}"
    )
