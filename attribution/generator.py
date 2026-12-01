"""固定种子数据生成器。

运行时构造五类输入，全部为整数逻辑毫秒，保证同一 ``seed`` 重复生成逐字段一致：

* ``devices``：设备规格台账（设备标识、节点、型号、显存配额）。
* ``models``：模型部署计划（模型标识、所在设备、显存边界样本设计）。
* ``time_slices``：批次时间片 / 设备占用证据行（开算、结束时刻、时间片序号）。
* ``requests``：请求流（唯一请求标识在生成后按生成顺序编号，含到达/完成/记录总延迟）。
* ``mem_samples``：每模型显存峰值与算力占用采样。
* ``comm_windows`` / ``comm_records``：按相邻时间窗聚合的跨设备通信量与链路明细。

数据中刻意保留两类可被归因内核检出的样本：

1. 显存边界：``MODEL-ALPHA`` 峰值恰好等于配额；``MODEL-BETA`` / ``MODEL-DELTA`` 严格超配额。
2. 通信突增：``COMM-W07`` 与 ``COMM-W11`` 的窗通信量相对前窗比值超过阈值，
   且锚点请求的通信等待区间与突增窗相交，从而可精确关联模型。

另外注入 2 条请求流记账不一致行（``total_latency_ms`` 与三段几何和不等），
用于验证需求 3 的不一致标记路径；内核不会静默修正这些数值。
"""

from __future__ import annotations

import random
from typing import Any

DEFAULT_SEED = 20261202
WINDOW_MS = 10_000
WINDOW_COUNT = 14

# 跨设备链路（含同节点多卡与跨节点链路），通信明细按这些链路分摊窗总量。
COMM_LINKS = [
    ("GPU-A0", "GPU-A1"),
    ("GPU-A0", "GPU-B0"),
    ("GPU-A0", "GPU-B1"),
    ("GPU-A1", "GPU-B0"),
    ("GPU-A1", "GPU-B1"),
    ("GPU-B0", "GPU-B1"),
]

# 每个窗的跨设备通信总量（MB）。W07/W06≈2.34，W11/W10≈1.91，均高于 1.8 阈值。
TRAFFIC_SERIES_MB = [
    1800, 1650, 1900, 1750, 2100, 1950, 2050, 4800,
    2200, 2000, 2150, 4100, 2300, 2050,
]

BATCH_SIZE_CHOICES = (8, 16, 24, 32, 48, 64, 96, 128)

DEVICES: list[dict[str, Any]] = [
    {"device_id": "GPU-A0", "node_id": "NODE-A", "gpu_model": "A100-24G",
     "mem_quota_mb": 24000, "compute_tflops": 312},
    {"device_id": "GPU-A1", "node_id": "NODE-A", "gpu_model": "A100-16G",
     "mem_quota_mb": 16000, "compute_tflops": 312},
    {"device_id": "GPU-B0", "node_id": "NODE-B", "gpu_model": "A100-24G",
     "mem_quota_mb": 24000, "compute_tflops": 312},
    {"device_id": "GPU-B1", "node_id": "NODE-B", "gpu_model": "T4-8G",
     "mem_quota_mb": 8000, "compute_tflops": 65},
    # 台账中的空闲富余设备：无在跑请求与通信记录，作为迁移候选目标。
    {"device_id": "GPU-C0", "node_id": "NODE-C", "gpu_model": "A100-40G",
     "mem_quota_mb": 40000, "compute_tflops": 312},
]

# 模型部署与锚点设计。anchor 字段把某个批次固定到指定开算时刻，
# 并保证其请求的通信等待区间覆盖目标突增窗。
MODEL_PLANS: list[dict[str, Any]] = [
    {
        "model_id": "MODEL-ALPHA", "device_id": "GPU-A0", "model_kind": "molecular-logP",
        "mem_peak_mb": 24000, "mem_peak_time_ms": 63500, "peak_sample_index": 4,
        "queue_range_ms": (700, 4800), "comm_range_ms": (200, 2400),
        "n_batches": 6,
        "anchor": {"batch_index": 3, "force_start_ms": 64000, "compute_ms": 1200,
                   "window_seq": 7, "comm_range_ms": (5200, 8200), "n_requests": 4},
    },
    {
        "model_id": "MODEL-BETA", "device_id": "GPU-A1", "model_kind": "molecular-toxicity",
        "mem_peak_mb": 18432, "mem_peak_time_ms": 72400, "peak_sample_index": 4,
        "queue_range_ms": (1400, 8600), "comm_range_ms": (700, 4600),
        "n_batches": 6,
        "anchor": {"batch_index": 2, "force_start_ms": 66000, "compute_ms": 900,
                   "window_seq": 7, "comm_range_ms": (3400, 7200), "n_requests": 4},
        "anomaly": {"batch_index": 0, "request_index": 0, "latency_delta_ms": 41},
    },
    {
        "model_id": "MODEL-GAMMA", "device_id": "GPU-B0", "model_kind": "molecular-solubility",
        "mem_peak_mb": 15360, "mem_peak_time_ms": 96000, "peak_sample_index": 4,
        "queue_range_ms": (150, 2200), "comm_range_ms": (150, 2000),
        "n_batches": 6,
        "anchor": {"batch_index": 3, "force_start_ms": 107500, "compute_ms": 800,
                   "window_seq": 11, "comm_range_ms": (2200, 8000), "n_requests": 4},
    },
    {
        "model_id": "MODEL-DELTA", "device_id": "GPU-B1", "model_kind": "molecular-bioactivity",
        "mem_peak_mb": 9216, "mem_peak_time_ms": 77800, "peak_sample_index": 4,
        "queue_range_ms": (1200, 7800), "comm_range_ms": (600, 4200),
        "n_batches": 5,
        "anchor": {"batch_index": 2, "force_start_ms": 71500, "compute_ms": 700,
                   "window_seq": 7, "comm_range_ms": (2600, 6500), "n_requests": 4},
        "anomaly": {"batch_index": 1, "request_index": 1, "latency_delta_ms": -57},
    },
    {
        "model_id": "MODEL-EPSILON", "device_id": "GPU-A0", "model_kind": "molecular-property-ensemble",
        "mem_peak_mb": 11800, "mem_peak_time_ms": 112600, "peak_sample_index": 4,
        "queue_range_ms": (200, 2400), "comm_range_ms": (180, 2200),
        "n_batches": 5,
        "anchor": {"batch_index": 2, "force_start_ms": 111000, "compute_ms": 800,
                   "window_seq": 11, "comm_range_ms": (2000, 7000), "n_requests": 4},
    },
]


def _build_mem_samples(plan: dict[str, Any], model_index: int) -> list[dict[str, Any]]:
    """为单个模型生成 9 条显存/算力采样，强制峰值样本落在设计的边界时刻。"""
    sample_rng = random.Random(DEFAULT_SEED * 1009 + model_index * 97 + 1)
    samples: list[dict[str, Any]] = []
    grid_times = [4000 + i * 15000 for i in range(9)]
    peak_index = plan["peak_sample_index"]
    craft_peak = int(plan["mem_peak_mb"])
    for i in range(9):
        sample_id = f"MEMS-M{model_index + 1:02d}-{i + 1:02d}"
        if i == peak_index:
            logical_ms = int(plan["mem_peak_time_ms"])
            mem_mb = craft_peak
            util_pct = sample_rng.randint(90, 99)
        else:
            logical_ms = grid_times[i]
            mem_mb = int(craft_peak * sample_rng.uniform(0.55, 0.90))
            mem_mb = min(mem_mb, craft_peak - sample_rng.randint(200, 1600))
            mem_mb = max(mem_mb, 1200)
            util_pct = sample_rng.randint(35, 96)
        samples.append({
            "sample_id": sample_id,
            "model_id": plan["model_id"],
            "device_id": plan["device_id"],
            "logical_ms": logical_ms,
            "mem_mb": int(mem_mb),
            "compute_util_pct": int(util_pct),
        })
    return samples


def _allocate_traffic(total_mb: int, weights: list[float]) -> list[int]:
    """按权重把窗总量整数分摊到链路，最大余数法保证分摊之和恰好等于总量。"""
    weight_sum = sum(weights)
    raw = [total_mb * w / weight_sum for w in weights]
    floors = [int(x) for x in raw]
    remainder = total_mb - sum(floors)
    fractions = sorted(range(len(weights)), key=lambda i: raw[i] - floors[i], reverse=True)
    for k in range(remainder):
        floors[fractions[k % len(fractions)]] += 1
    return floors


def generate_dataset(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    """生成完整、确定性的归因输入数据集。"""
    rng = random.Random(seed)

    devices = [dict(d) for d in DEVICES]
    models = [
        {"model_id": p["model_id"], "device_id": p["device_id"],
         "model_kind": p["model_kind"], "pressure": "anchor"}
        for p in MODEL_PLANS
    ]

    mem_samples: list[dict[str, Any]] = []
    for model_index, plan in enumerate(MODEL_PLANS):
        mem_samples.extend(_build_mem_samples(plan, model_index))

    # ---- 批次草稿：先确定每批请求的分子批大小与计算时长 ----
    batch_specs: list[dict[str, Any]] = []
    for model_index, plan in enumerate(MODEL_PLANS):
        for batch_index in range(plan["n_batches"]):
            anchor_cfg = plan.get("anchor")
            is_anchor = anchor_cfg is not None and anchor_cfg["batch_index"] == batch_index
            n_requests = anchor_cfg["n_requests"] if is_anchor else rng.randint(3, 5)
            sizes = [rng.choice(BATCH_SIZE_CHOICES) for _ in range(n_requests)]
            molecule_count = sum(sizes)
            if is_anchor:
                compute_ms = int(anchor_cfg["compute_ms"])
            else:
                compute_ms = 150 + 5 * molecule_count
            batch_specs.append({
                "batch_id_draft": f"BATCH-{plan['model_id'].split('-')[1]}-{batch_index + 1:02d}",
                "model_index": model_index,
                "model_id": plan["model_id"],
                "device_id": plan["device_id"],
                "batch_index": batch_index,
                "sizes": sizes,
                "molecule_count": molecule_count,
                "compute_ms": compute_ms,
                "anchor": anchor_cfg if is_anchor else None,
                "anomaly": plan.get("anomaly"),
                "start_ms": None,
                "end_ms": None,
            })

    # ---- 按设备顺序铺时间片：同设备批次串行、不重叠 ----
    slices: list[dict[str, Any]] = []
    global_seq = 0
    for device_index, device in enumerate(devices):
        device_specs = [s for s in batch_specs if s["device_id"] == device["device_id"]]
        cursor = 6000 + device_index * 1500
        device_slice_seq = 0
        for spec in device_specs:
            device_slice_seq += 1
            if spec["anchor"] is not None:
                start_ms = int(spec["anchor"]["force_start_ms"])
                if start_ms < cursor + 200:
                    # 固定锚点若被前置批次挤占，顺延以保证不重叠（本种子参数下不会发生）。
                    start_ms = cursor + 200
            else:
                start_ms = cursor + rng.randint(300, 1800)
            end_ms = start_ms + spec["compute_ms"]
            global_seq += 1
            slice_id = f"TS-{global_seq:04d}"
            evidence_id = f"OCC-EVID-{global_seq:04d}"
            spec["start_ms"] = start_ms
            spec["end_ms"] = end_ms
            spec["slice_id"] = slice_id
            spec["evidence_id"] = evidence_id
            spec["device_slice_seq"] = device_slice_seq
            slices.append({
                "slice_id": slice_id,
                "evidence_id": evidence_id,
                "slice_seq": global_seq,
                "device_slice_seq": device_slice_seq,
                "slice_label": f"{device['device_id']}#S{device_slice_seq:02d}",
                "batch_id": spec["batch_id_draft"],
                "model_id": spec["model_id"],
                "device_id": spec["device_id"],
                "start_ms": int(start_ms),
                "end_ms": int(end_ms),
                "compute_ms": int(end_ms - start_ms),
                "molecule_count": int(spec["molecule_count"]),
            })
            cursor = end_ms + rng.randint(900, 3200)

    slice_by_batch_draft = {s["batch_id"]: s for s in slices}

    # ---- 请求流：段优先构造，时间戳由边界反推，保证三段真值精确 ----
    requests: list[dict[str, Any]] = []
    for spec in batch_specs:
        plan = MODEL_PLANS[spec["model_index"]]
        start_ms = spec["start_ms"]
        end_ms = spec["end_ms"]
        compute_ms = spec["compute_ms"]
        anchor_cfg = spec["anchor"]
        anomaly_cfg = spec["anomaly"]
        for request_index, batch_size in enumerate(spec["sizes"]):
            if anchor_cfg is not None:
                queue_lo, queue_hi = plan["queue_range_ms"]
                queue_ms = rng.randint(queue_lo, queue_hi)
                comm_lo, comm_hi = anchor_cfg["comm_range_ms"]
                comm_ms = rng.randint(comm_lo, comm_hi)
            else:
                queue_lo, queue_hi = plan["queue_range_ms"]
                queue_ms = rng.randint(queue_lo, queue_hi)
                comm_lo, comm_hi = plan["comm_range_ms"]
                comm_ms = rng.randint(comm_lo, comm_hi)
            # 到达时刻不得早于逻辑时钟零点。
            queue_ms = max(0, min(int(queue_ms), int(start_ms) - 1000))
            arrival_ms = int(start_ms - queue_ms)
            completion_ms = int(end_ms + comm_ms)
            total_latency_ms = int(queue_ms + compute_ms + comm_ms)
            latency_delta = 0
            if (anomaly_cfg is not None
                    and anomaly_cfg["batch_index"] == spec["batch_index"]
                    and anomaly_cfg["request_index"] == request_index):
                latency_delta = int(anomaly_cfg["latency_delta_ms"])
                total_latency_ms += latency_delta
            requests.append({
                "request_id": None,  # 统一编号后回填
                "model_id": spec["model_id"],
                "device_id": spec["device_id"],
                "batch_id": spec["slice_id"],
                "batch_size": int(batch_size),
                "arrival_ms": arrival_ms,
                "completion_ms": completion_ms,
                "total_latency_ms": total_latency_ms,
                "latency_log_delta_ms": latency_delta,
                "_batch_draft": spec["batch_id_draft"],
            })

    requests.sort(key=lambda r: (r["arrival_ms"], r["model_id"], r["batch_id"]))
    for index, req in enumerate(requests, start=1):
        req["request_id"] = f"REQ-{index:05d}"

    # ---- 通信时间窗与链路明细 ----
    comm_windows: list[dict[str, Any]] = []
    comm_records: list[dict[str, Any]] = []
    for seq, traffic_mb in enumerate(TRAFFIC_SERIES_MB):
        window_id = f"COMM-W{seq:02d}"
        start_ms = seq * WINDOW_MS
        end_ms = start_ms + WINDOW_MS
        comm_windows.append({
            "window_id": window_id,
            "window_seq": seq,
            "window_start_ms": start_ms,
            "window_end_ms": end_ms,
            "traffic_mb": int(traffic_mb),
        })
        weights = [rng.uniform(0.15, 1.0) for _ in COMM_LINKS]
        allocations = _allocate_traffic(int(traffic_mb), weights)
        for link_index, ((src, dst), mb) in enumerate(zip(COMM_LINKS, allocations)):
            comm_records.append({
                "record_id": f"COMM-REC-W{seq:02d}-L{link_index + 1:02d}",
                "window_id": window_id,
                "window_seq": seq,
                "window_start_ms": start_ms,
                "window_end_ms": end_ms,
                "src_device": src,
                "dst_device": dst,
                "traffic_mb": int(mb),
            })

    return {
        "seed": int(seed),
        "generator": "attribution.generator",
        "window_ms": WINDOW_MS,
        "devices": devices,
        "models": models,
        "model_plans": MODEL_PLANS,
        "time_slices": slices,
        "requests": requests,
        "mem_samples": mem_samples,
        "comm_windows": comm_windows,
        "comm_records": comm_records,
    }


def build_handcrafted_fixture() -> dict[str, Any]:
    """人工构造的验收真值数据集（数值全部为手填整数，含一条不一致样本）。

    真值设计：
      R-T1: 队列 3000 / 计算 1000 / 通信 4000 = 总延迟 8000
            批次 [28000,29000]，到达 25000，完成 33000；通信区间 [29000,33000] 与
            突增窗 TW3=[30000,40000) 相交。
      R-T2: 队列 1000 / 计算 1000 / 通信 6000 = 8000（同批次）。
      R-T3: 队列 1000 / 计算 800 / 通信 2500 = 4300（M-TEST-Y，同触达 TW3）。
      R-T4: 队列 200 / 计算 600 / 通信 500 = 1300（通信落在 TW1，不关联 TW3）。
      R-T5: 三段和 1500，但记录总延迟 1600 -> 差额 -100，必须标记不一致。
      R-T6: 队列 1200 / 计算 800 / 通信 1000 = 3000（M-TEST-Q，纯排队+通信瓶颈，
            无显存边界、不触达突增窗，用于覆盖配额建议的纯瓶颈分支）。
    显存边界：M-TEST-X 峰值 10000 恰好等于 DEV-TEST-A 配额；
              M-TEST-Y 峰值 6200 严格超过 DEV-TEST-B 配额 5000（幅度 1200）。
    通信突增：TW3 流量 400 / 前窗 TW2 流量 110 ≈ 3.636 >= 1.8。
    """
    devices = [
        {"device_id": "DEV-TEST-A", "node_id": "NODE-TEST-1", "gpu_model": "TEST-A",
         "mem_quota_mb": 10000, "compute_tflops": 100},
        {"device_id": "DEV-TEST-B", "node_id": "NODE-TEST-2", "gpu_model": "TEST-B",
         "mem_quota_mb": 5000, "compute_tflops": 80},
        {"device_id": "DEV-TEST-C", "node_id": "NODE-TEST-3", "gpu_model": "TEST-C",
         "mem_quota_mb": 20000, "compute_tflops": 120},
    ]
    models = [
        {"model_id": "M-TEST-X", "device_id": "DEV-TEST-A", "model_kind": "truth-x", "pressure": "truth"},
        {"model_id": "M-TEST-Y", "device_id": "DEV-TEST-B", "model_kind": "truth-y", "pressure": "truth"},
        {"model_id": "M-TEST-Z", "device_id": "DEV-TEST-A", "model_kind": "truth-z", "pressure": "truth"},
        {"model_id": "M-TEST-Q", "device_id": "DEV-TEST-C", "model_kind": "truth-q", "pressure": "truth"},
    ]
    slices = [
        {"slice_id": "TS-T01", "evidence_id": "OCC-TEST-01", "slice_seq": 1,
         "device_slice_seq": 1, "slice_label": "DEV-TEST-A#S01", "batch_id": "BATCH-TX",
         "model_id": "M-TEST-X", "device_id": "DEV-TEST-A",
         "start_ms": 28000, "end_ms": 29000, "compute_ms": 1000, "molecule_count": 10},
        {"slice_id": "TS-T02", "evidence_id": "OCC-TEST-02", "slice_seq": 2,
         "device_slice_seq": 1, "slice_label": "DEV-TEST-B#S01", "batch_id": "BATCH-TY",
         "model_id": "M-TEST-Y", "device_id": "DEV-TEST-B",
         "start_ms": 31000, "end_ms": 31800, "compute_ms": 800, "molecule_count": 8},
        {"slice_id": "TS-T03", "evidence_id": "OCC-TEST-03", "slice_seq": 3,
         "device_slice_seq": 2, "slice_label": "DEV-TEST-A#S02", "batch_id": "BATCH-TZ",
         "model_id": "M-TEST-Z", "device_id": "DEV-TEST-A",
         "start_ms": 12000, "end_ms": 12600, "compute_ms": 600, "molecule_count": 6},
        {"slice_id": "TS-T04", "evidence_id": "OCC-TEST-04", "slice_seq": 4,
         "device_slice_seq": 3, "slice_label": "DEV-TEST-A#S03", "batch_id": "BATCH-TW",
         "model_id": "M-TEST-X", "device_id": "DEV-TEST-A",
         "start_ms": 40000, "end_ms": 40700, "compute_ms": 700, "molecule_count": 7},
        {"slice_id": "TS-T05", "evidence_id": "OCC-TEST-05", "slice_seq": 5,
         "device_slice_seq": 1, "slice_label": "DEV-TEST-C#S01", "batch_id": "BATCH-TQ",
         "model_id": "M-TEST-Q", "device_id": "DEV-TEST-C",
         "start_ms": 60000, "end_ms": 60800, "compute_ms": 800, "molecule_count": 9},
    ]
    requests = [
        {"request_id": "R-T1", "model_id": "M-TEST-X", "device_id": "DEV-TEST-A",
         "batch_id": "TS-T01", "batch_size": 32, "arrival_ms": 25000,
         "completion_ms": 33000, "total_latency_ms": 8000, "latency_log_delta_ms": 0},
        {"request_id": "R-T2", "model_id": "M-TEST-X", "device_id": "DEV-TEST-A",
         "batch_id": "TS-T01", "batch_size": 16, "arrival_ms": 27000,
         "completion_ms": 35000, "total_latency_ms": 8000, "latency_log_delta_ms": 0},
        {"request_id": "R-T3", "model_id": "M-TEST-Y", "device_id": "DEV-TEST-B",
         "batch_id": "TS-T02", "batch_size": 24, "arrival_ms": 30000,
         "completion_ms": 34300, "total_latency_ms": 4300, "latency_log_delta_ms": 0},
        {"request_id": "R-T4", "model_id": "M-TEST-Z", "device_id": "DEV-TEST-A",
         "batch_id": "TS-T03", "batch_size": 8, "arrival_ms": 11800,
         "completion_ms": 13100, "total_latency_ms": 1300, "latency_log_delta_ms": 0},
        {"request_id": "R-T5", "model_id": "M-TEST-X", "device_id": "DEV-TEST-A",
         "batch_id": "TS-T04", "batch_size": 12, "arrival_ms": 39500,
         "completion_ms": 41000, "total_latency_ms": 1600, "latency_log_delta_ms": 100},
        {"request_id": "R-T6", "model_id": "M-TEST-Q", "device_id": "DEV-TEST-C",
         "batch_id": "TS-T05", "batch_size": 20, "arrival_ms": 58800,
         "completion_ms": 61800, "total_latency_ms": 3000, "latency_log_delta_ms": 0},
    ]
    mem_samples = [
        {"sample_id": "MEMS-TX-01", "model_id": "M-TEST-X", "device_id": "DEV-TEST-A",
         "logical_ms": 50000, "mem_mb": 10000, "compute_util_pct": 97},
        {"sample_id": "MEMS-TX-02", "model_id": "M-TEST-X", "device_id": "DEV-TEST-A",
         "logical_ms": 42000, "mem_mb": 9100, "compute_util_pct": 70},
        {"sample_id": "MEMS-TY-01", "model_id": "M-TEST-Y", "device_id": "DEV-TEST-B",
         "logical_ms": 52000, "mem_mb": 6200, "compute_util_pct": 95},
        {"sample_id": "MEMS-TY-02", "model_id": "M-TEST-Y", "device_id": "DEV-TEST-B",
         "logical_ms": 44000, "mem_mb": 4800, "compute_util_pct": 60},
        {"sample_id": "MEMS-TZ-01", "model_id": "M-TEST-Z", "device_id": "DEV-TEST-A",
         "logical_ms": 46000, "mem_mb": 4000, "compute_util_pct": 55},
        {"sample_id": "MEMS-TQ-01", "model_id": "M-TEST-Q", "device_id": "DEV-TEST-C",
         "logical_ms": 62000, "mem_mb": 5000, "compute_util_pct": 88},
    ]
    windows = []
    traffic = [100, 120, 110, 400]
    for seq, mb in enumerate(traffic):
        windows.append({
            "window_id": f"TW{seq}", "window_seq": seq,
            "window_start_ms": seq * 10000, "window_end_ms": (seq + 1) * 10000,
            "traffic_mb": mb,
        })
    records = [
        {"record_id": "TCR-01", "window_id": "TW3", "window_seq": 3,
         "window_start_ms": 30000, "window_end_ms": 40000,
         "src_device": "DEV-TEST-A", "dst_device": "DEV-TEST-B", "traffic_mb": 260},
        {"record_id": "TCR-02", "window_id": "TW3", "window_seq": 3,
         "window_start_ms": 30000, "window_end_ms": 40000,
         "src_device": "DEV-TEST-B", "dst_device": "DEV-TEST-C", "traffic_mb": 140},
        {"record_id": "TCR-03", "window_id": "TW2", "window_seq": 2,
         "window_start_ms": 20000, "window_end_ms": 30000,
         "src_device": "DEV-TEST-A", "dst_device": "DEV-TEST-B", "traffic_mb": 110},
    ]
    return {
        "seed": 0,
        "generator": "handcrafted-fixture",
        "window_ms": 10000,
        "devices": devices,
        "models": models,
        "model_plans": [],
        "time_slices": slices,
        "requests": requests,
        "mem_samples": mem_samples,
        "comm_windows": windows,
        "comm_records": records,
    }
