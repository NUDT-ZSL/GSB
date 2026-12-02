"""按固定种子确定性生成制版预览请求负载。

同一 seed + 同一配置下，生成的请求序列（含字段值与顺序）逐字段一致；
本模块产出的负载是后续染色路由、回放、判定与验收的唯一输入。
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

from .model import Request


def base_service_ms(body: dict[str, Any]) -> int:
    """预览渲染基础服务耗时（毫秒）：仅由请求体版面复杂度决定，两个版本共用，
    保证未受注入/排队/降级影响的请求在两次回放中耗时可逐字段相等。"""
    complexity = (
        int(body.get("colors", 1)) * int(body.get("pages", 1))
        + (int(body.get("resolution_dpi", 150)) // 150) * 2
        + max(1, (int(body.get("width_mm", 100)) * int(body.get("height_mm", 100))) // 50000)
    )
    return 80 + complexity * 10


def plate_content_fingerprint(body: dict[str, Any]) -> str:
    """制版内容指纹：只取版面内容字段，与缓存画像/路由元数据无关。
    健康渲染的同一版面在影子新版本与基线版本上指纹一致。"""
    from .util import short_fingerprint

    content = {
        "job_type": body.get("job_type", "plate_preview"),
        "plate_id": body.get("plate_id"),
        "width_mm": body.get("width_mm"),
        "height_mm": body.get("height_mm"),
        "colors": body.get("colors"),
        "resolution_dpi": body.get("resolution_dpi"),
        "pages": body.get("pages"),
    }
    return short_fingerprint(content, 16)


def degraded_fingerprint(body: dict[str, Any]) -> str:
    """降级返回的低质/兜底预览指纹（与正常指纹不同）。"""
    from .util import sha256_text

    return sha256_text("degraded-v1|" + json.dumps(
        {k: body.get(k) for k in ("plate_id", "width_mm", "height_mm", "colors", "pages")},
        sort_keys=True, ensure_ascii=False))[:16]


def generate_requests(config: dict[str, Any]) -> list[Request]:
    """生成确定性请求序列；结果按 (到达逻辑时刻, 请求标识) 排序。"""
    seed = int(config["seed"])
    rng = random.Random(seed)
    workload = config["workload"]
    duration_ms = int(config["logical_clock"]["duration_ms"])
    body_cfg = workload["body"]
    tenant_ids = list(workload["tenant_ids"])
    channel_specs = workload["channels"]
    channel_names = [c["channel"] for c in channel_specs]
    channel_weights = [float(c["weight"]) for c in channel_specs]

    requests: list[Request] = []
    body_seq = 0
    seed_tag = seed % 100000

    def make_body(overrides: dict | None = None) -> dict[str, Any]:
        nonlocal body_seq
        body_seq += 1
        width = rng.randint(int(body_cfg["width_mm_range"][0]), int(body_cfg["width_mm_range"][1]))
        height = rng.randint(int(body_cfg["height_mm_range"][0]), int(body_cfg["height_mm_range"][1]))
        colors = rng.randint(int(body_cfg["colors_range"][0]), int(body_cfg["colors_range"][1]))
        pages = rng.randint(int(body_cfg["pages_range"][0]), int(body_cfg["pages_range"][1]))
        dpi = rng.choice(list(body_cfg["resolution_dpi_options"]))
        area_term = max(1, (width * height) // 50000)
        complexity = colors * pages + (dpi // 150) * 2 + area_term
        body = {
            "job_type": "plate_preview",
            "plate_id": f"{body_cfg.get('plate_id_prefix', 'PL')}-{seed_tag:05d}-{body_seq:05d}",
            "width_mm": width,
            "height_mm": height,
            "colors": colors,
            "resolution_dpi": dpi,
            "pages": pages,
            "complexity": complexity,
            "cache_profile": "standard",
            "visibility": "tenant-private",
            "preview_format": "png",
        }
        if overrides:
            body.update(overrides)
        return body

    # 1) 常规渠道流量：分层均匀到达，保证各逻辑时段都有样本
    regular_count = int(workload["regular_count"])
    slot_ms = max(1, duration_ms // max(1, regular_count))
    for index in range(regular_count):
        arrival = min(duration_ms - 1, index * slot_ms + rng.randrange(slot_ms))
        channel = rng.choices(channel_names, weights=channel_weights, k=1)[0]
        tenant = rng.choice(tenant_ids)
        body = make_body()
        requests.append(Request(
            request_id=f"REQ-REG-{index + 1:04d}",
            channel=channel, tenant_id=tenant, arrival_ms=arrival,
            body=body, tags=("regular",)))

    # 2) 未命中染色规则的未知渠道请求（必须走拒绝路由）
    unknown_pool = list(workload["unknown_channel_pool"])
    unknown_count = int(workload["unknown_count"])
    for index in range(unknown_count):
        arrival = rng.randrange(0, duration_ms)
        channel = unknown_pool[index % len(unknown_pool)]
        body = make_body()
        requests.append(Request(
            request_id=f"REQ-UNK-{index + 1:03d}",
            channel=channel, tenant_id=rng.choice(tenant_ids), arrival_ms=arrival,
            body=body, tags=("unknown_channel",)))

    probes = workload.get("scenario_probes", {})

    # 3) 越界写样本：旧版共享缓存兼容画像 -> 生产缓存 + 共享命名空间
    prod_probe = probes.get("prod_write")
    if isinstance(prod_probe, dict):
        for index, at_ms in enumerate(prod_probe.get("at_ms", [])):
            body = make_body(dict(prod_probe.get("body_overrides", {})))
            requests.append(Request(
                request_id=f"REQ-PROBE-PROD-{index + 1:02d}",
                channel=prod_probe["channel"], tenant_id=prod_probe["tenant_id"],
                arrival_ms=int(at_ms), body=body,
                tags=(prod_probe.get("tag", "violation_prod_write"), "boundary_sample")))

    # 4) 跨租户可见样本：共享可见性 -> 影子侧共享命名空间
    cross_probe = probes.get("cross_tenant")
    if isinstance(cross_probe, dict):
        for index, at_ms in enumerate(cross_probe.get("at_ms", [])):
            body = make_body(dict(cross_probe.get("body_overrides", {})))
            requests.append(Request(
                request_id=f"REQ-PROBE-CROSS-{index + 1:02d}",
                channel=cross_probe["channel"], tenant_id=cross_probe["tenant_id"],
                arrival_ms=int(at_ms), body=body,
                tags=(cross_probe.get("tag", "violation_cross_tenant"), "boundary_sample")))

    # 5) 过载洪峰样本：集中染色到最小规格实例
    overload = probes.get("overload_burst")
    if isinstance(overload, dict):
        count = int(overload["count"])
        start_ms = int(overload["start_ms"])
        span_ms = int(overload["span_ms"])
        burst_tenants = list(overload.get("tenant_ids", tenant_ids))
        for index in range(count):
            arrival = start_ms + int(index * span_ms / count)
            body = make_body()
            requests.append(Request(
                request_id=f"REQ-BURST-OL-{index + 1:03d}",
                channel=overload["channel"],
                tenant_id=burst_tenants[index % len(burst_tenants)],
                arrival_ms=arrival, body=body,
                tags=(overload.get("tag", "overload_burst"), "overload_sample")))

    # 6) 错误洪峰样本：驱动第二台实例的错误率熔断
    error_burst = probes.get("error_burst")
    if isinstance(error_burst, dict):
        count = int(error_burst["count"])
        start_ms = int(error_burst["start_ms"])
        span_ms = int(error_burst["span_ms"])
        burst_tenants = list(error_burst.get("tenant_ids", tenant_ids))
        for index in range(count):
            arrival = start_ms + int(index * span_ms / count)
            body = make_body()
            requests.append(Request(
                request_id=f"REQ-BURST-ERR-{index + 1:03d}",
                channel=error_burst["channel"],
                tenant_id=burst_tenants[index % len(burst_tenants)],
                arrival_ms=arrival, body=body,
                tags=(error_burst.get("tag", "error_burst"), "overload_sample")))

    requests.sort(key=lambda req: (req.arrival_ms, req.request_id))
    return requests


def payload_document(requests: list[Request], seed: int) -> dict[str, Any]:
    return {
        "schema": "plate-preview-requests/v1",
        "seed": seed,
        "time_unit": "ms",
        "generated_by": "preview_replay.generator",
        "count": len(requests),
        "requests": [req.to_dict() for req in requests],
    }


def write_payload(path: str | Path, requests: list[Request], seed: int) -> Path:
    from .artifacts import write_json

    target = Path(path)
    write_json(target, payload_document(requests, seed))
    return target


def load_requests(path: str | Path) -> list[Request]:
    from .artifacts import load_json

    doc = load_json(path)
    if not isinstance(doc, dict) or not isinstance(doc.get("requests"), list):
        raise ValueError(f"请求负载文件格式非法：{path}")
    return [Request.from_dict(item) for item in doc["requests"]]
