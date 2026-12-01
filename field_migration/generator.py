"""Fixed-seed scenario generator for fully offline reproduction."""

from __future__ import annotations

import random
from datetime import timedelta
from pathlib import Path
from typing import Any

from .io import write_json
from .model import DEFAULT_TIMELINE_START, format_iso, parse_iso
from .payload import install_virtual_payload


def _node_specs() -> list[dict[str, Any]]:
    return [
        {
            "id": "n-alpha",
            "capacity_bytes": 8_500_000,
            "region": "采集站-A",
            "accepting_migrations": True,
        },
        {
            "id": "n-beta",
            "capacity_bytes": 5_000_000,
            "region": "中心-B",
            "accepting_migrations": True,
        },
        {
            "id": "n-gamma",
            "capacity_bytes": 6_000_000,
            "region": "中心-C",
            "accepting_migrations": True,
        },
        {
            "id": "n-delta",
            "capacity_bytes": 4_500_000,
            "region": "中心-D",
            "accepting_migrations": True,
        },
    ]


def _terminal_specs() -> list[dict[str, Any]]:
    return [
        {"id": "term-01", "label": "河谷访谈机", "is_new": False, "failed": False},
        {"id": "term-02", "label": "村口录音笔", "is_new": False, "failed": False},
        {"id": "term-03", "label": "祠堂采录终端", "is_new": False, "failed": False},
        {"id": "term-04", "label": "夜谈录音机", "is_new": True, "failed": False},
        {"id": "term-05", "label": "旧式磁带转录机", "is_new": False, "failed": True},
        {"id": "term-06", "label": "方言对照终端", "is_new": False, "failed": False},
    ]


def generate_scenario(seed: int = 20261202) -> dict[str, Any]:
    """Create a deterministic scenario whose JSON bytes depend only on seed."""

    rng = random.Random(int(seed))
    nodes = _node_specs()
    terminals = _terminal_specs()
    terminal_ids = [terminal["id"] for terminal in terminals]
    distribution = (
        ["n-alpha"] * 12
        + ["n-beta"] * 2
        + ["n-gamma"] * 3
        + ["n-delta"] * 2
    )
    recordings = [
        ("河谷口述史", 840),
        ("婚俗访谈", 1320),
        ("祭祀仪式", 2160),
        ("方言词汇", 600),
        ("迁徙记忆", 1680),
        ("节庆歌谣", 960),
        ("手工艺访谈", 1140),
        ("村民座谈", 2400),
        ("童谣采录", 420),
        ("家族谱牒", 1860),
        ("劳作号子", 720),
        ("口传故事", 2040),
        ("边界村落", 1560),
        ("年节记录", 1080),
        ("语言接触", 1920),
        ("祭词复述", 1260),
        ("生活史", 2280),
        ("器物名称", 540),
        ("仪式问答", 1500),
    ]
    base_time = parse_iso(DEFAULT_TIMELINE_START) - timedelta(days=30)
    chunks: list[dict[str, Any]] = []
    for index, node_id in enumerate(distribution):
        size = rng.randint(430_000, 1_450_000)
        terminal_id = terminal_ids[index % len(terminal_ids)]
        title, duration = recordings[index]
        chunk_id = f"chunk-{index + 1:03d}"
        checksum = install_virtual_payload(chunk_id, size)
        chunks.append(
            {
                "id": chunk_id,
                "terminal_id": terminal_id,
                "node_id": node_id,
                "size_bytes": size,
                "duration_seconds": duration,
                "checksum": f"sha256:{checksum}",
                "recording_title": title,
                "recorded_at": format_iso(base_time + timedelta(hours=index * 7)),
                "payload_format": "virtual-deterministic-v1",
            }
        )

    upload_usage = [
        rng.randint(120_000, 2_900_000)
        for _ in range(24)
    ]
    upload_usage[3] = 4_000_000
    upload_usage[8] = 4_000_000
    upload_usage[13] = 4_000_000
    events = [
        {
            "at_batch": 2,
            "type": "terminal_added",
            "terminal_id": "term-07",
            "node_id": "n-alpha",
            "upload_usage_delta_bps": 260_000,
            "reason": "新增祭祀仪式采录终端",
        },
        {
            "at_batch": 5,
            "type": "terminal_failed",
            "terminal_id": "term-02",
            "node_id": "n-alpha",
            "upload_usage_delta_bps": -180_000,
            "reason": "终端故障后停止上传",
        },
        {
            "at_batch": 5,
            "type": "upload_change",
            "node_id": "n-gamma",
            "upload_usage_delta_bps": 350_000,
            "reason": "新增录音上传占用",
        },
    ]
    scenario: dict[str, Any] = {
        "schema_version": 1,
        "seed": int(seed),
        "timeline_start": DEFAULT_TIMELINE_START,
        "description": "固定种子生成的语言学田野调查再均衡场景",
        "chunks": chunks,
        "nodes": nodes,
        "terminals": terminals,
        "bandwidth": {
            "uplink_limit_bps": 4_000_000,
            "upload_usage_bps": upload_usage,
            "batch_seconds": 2,
            "migration_reserve_ratio": 1.0,
        },
        "events": events,
    }
    return scenario


def write_scenario_bundle(scenario: dict[str, Any], out_dir: str | Path) -> dict[str, str]:
    """Write both the combined and split inputs; all files are deterministic."""

    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    paths = {
        "scenario": target / "scenario.json",
        "chunks": target / "chunks.json",
        "nodes": target / "nodes.json",
        "terminals": target / "terminals.json",
        "bandwidth": target / "bandwidth.json",
        "events": target / "events.json",
    }
    write_json(paths["scenario"], scenario)
    write_json(
        paths["chunks"],
        {
            "schema_version": scenario.get("schema_version", 1),
            "seed": scenario.get("seed"),
            "timeline_start": scenario.get("timeline_start"),
            "description": scenario.get("description"),
            "chunks": scenario["chunks"],
        },
    )
    write_json(paths["nodes"], {"nodes": scenario["nodes"]})
    write_json(paths["terminals"], {"terminals": scenario["terminals"]})
    write_json(paths["bandwidth"], scenario["bandwidth"])
    write_json(paths["events"], {"events": scenario["events"]})
    return {key: str(value) for key, value in paths.items()}

