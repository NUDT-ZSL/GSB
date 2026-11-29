"""Deterministic fixed-seed donation preflight sample generator."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Iterable

from .constants import (
    DEFAULT_SEED,
    GENERATOR_VERSION,
    INTERFACE_TYPES,
    SCHEMA_VERSION,
)

PROJECTS = (
    ("PRJ-001", "乡村儿童阅读角"),
    ("PRJ-002", "社区老人助餐"),
    ("PRJ-003", "山区净水计划"),
    ("PRJ-004", "困境学生助学"),
    ("PRJ-005", "流浪动物救助"),
    ("PRJ-006", "乡村学校美育"),
    ("PRJ-007", "罕见病家庭支持"),
    ("PRJ-008", "湿地生态守护"),
    ("PRJ-009", "残障人士就业"),
    ("PRJ-010", "灾后家园重建"),
    ("PRJ-011", "乡村医生培训"),
    ("PRJ-012", "青少年心理关怀"),
)

CLIENT_TEMPLATES = (
    {
        "id": "web-chrome",
        "decodable_encodings": ["br", "gzip", "deflate", "identity"],
        "preference_weights": {
            "br": 9,
            "gzip": 7,
            "deflate": 5,
            "identity": 0,
        },
    },
    {
        "id": "web-safari",
        "decodable_encodings": ["br", "gzip", "identity"],
        "preference_weights": {"br": 8, "gzip": 8, "identity": 0},
    },
    {
        "id": "miniapp-android",
        "decodable_encodings": ["gzip", "deflate", "identity"],
        "preference_weights": {"gzip": 8, "deflate": 6, "identity": 0},
    },
    {
        "id": "miniapp-ios",
        "decodable_encodings": ["br", "gzip", "identity"],
        "preference_weights": {"br": 10, "gzip": 4, "identity": 0},
    },
    {
        "id": "partner-basic",
        "decodable_encodings": ["deflate", "identity"],
        "preference_weights": {"deflate": 5, "identity": 0},
    },
    {
        "id": "partner-legacy",
        "decodable_encodings": ["identity"],
        "preference_weights": {"identity": 1},
    },
    {
        "id": "partner-modern",
        "decodable_encodings": ["br", "deflate", "identity"],
        "preference_weights": {"br": 6, "deflate": 6, "identity": 0},
    },
)

CLIENT_IDS_BY_CHANNEL = {
    "web": ("web-chrome", "web-safari"),
    "miniapp": ("miniapp-android", "miniapp-ios"),
    "partner": ("partner-basic", "partner-legacy", "partner-modern"),
}


def stable_int(seed: int, *parts: str) -> int:
    text = "|".join((str(seed),) + tuple(str(part) for part in parts))
    return int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "big")


def stable_choice(seed: int, values: Iterable[Any], *parts: str) -> Any:
    seq = tuple(values)
    if not seq:
        raise ValueError("stable_choice requires at least one value")
    return seq[stable_int(seed, *parts) % len(seq)]


def _upstream_instances() -> list[dict[str, Any]]:
    return [
        {
            "id": "donation-a",
            "region": "east-1",
            "backup_instance_ids": ["donation-b", "donation-c"],
            "interfaces": {
                "donation_submit": {
                    "available_encodings": ["br", "gzip", "identity"],
                    "compression_levels": {"br": 5, "gzip": 6},
                    "allow_plaintext_fallback": True,
                },
                "project_query": {
                    "available_encodings": ["deflate", "br", "identity"],
                    "compression_levels": {"deflate": 6, "br": 4},
                    "allow_plaintext_fallback": True,
                },
            },
        },
        {
            "id": "donation-b",
            "region": "east-2",
            "backup_instance_ids": ["donation-a", "donation-c"],
            "interfaces": {
                "donation_submit": {
                    "available_encodings": ["gzip", "identity"],
                    "compression_levels": {"gzip": 6},
                    "allow_plaintext_fallback": True,
                },
                "project_query": {
                    "available_encodings": ["br", "gzip"],
                    "compression_levels": {"br": 4, "gzip": 7},
                    "allow_plaintext_fallback": False,
                },
            },
        },
        {
            "id": "donation-c",
            "region": "west-1",
            "backup_instance_ids": ["donation-a", "donation-b"],
            "interfaces": {
                "donation_submit": {
                    "available_encodings": ["deflate", "gzip"],
                    "compression_levels": {"deflate": 8, "gzip": 5},
                    "allow_plaintext_fallback": False,
                },
                "project_query": {
                    "available_encodings": ["gzip"],
                    "compression_levels": {"gzip": 9},
                    "allow_plaintext_fallback": False,
                },
            },
        },
    ]


def _scenarios() -> list[tuple[str, str, str, str]]:
    """Return (channel, client, interface, primary instance) scenarios."""

    rows: list[tuple[str, str, str, str]] = [
        ("web", "web-chrome", "donation_submit", "donation-a"),
        ("miniapp", "miniapp-android", "donation_submit", "donation-a"),
        ("partner", "partner-basic", "project_query", "donation-a"),
        ("web", "web-safari", "project_query", "donation-a"),
        ("miniapp", "miniapp-ios", "donation_submit", "donation-a"),
        ("partner", "partner-legacy", "project_query", "donation-a"),
        ("web", "web-chrome", "project_query", "donation-a"),
        ("miniapp", "miniapp-android", "project_query", "donation-a"),
        # donation-a is interrupted; these requests are served by donation-b.
        ("web", "web-chrome", "donation_submit", "donation-a"),
        ("miniapp", "miniapp-android", "donation_submit", "donation-a"),
        ("partner", "partner-basic", "donation_submit", "donation-a"),
        ("web", "web-safari", "project_query", "donation-a"),
        ("miniapp", "miniapp-android", "project_query", "donation-a"),
        ("partner", "partner-modern", "project_query", "donation-a"),
        # donation-a has recovered.
        ("web", "web-chrome", "donation_submit", "donation-a"),
        ("partner", "partner-legacy", "project_query", "donation-a"),
        ("miniapp", "miniapp-android", "project_query", "donation-a"),
        ("web", "web-safari", "donation_submit", "donation-a"),
        # donation-a is interrupted again; these requests are served by donation-c.
        ("web", "web-chrome", "donation_submit", "donation-a"),
        ("miniapp", "miniapp-android", "donation_submit", "donation-a"),
        ("partner", "partner-legacy", "donation_submit", "donation-a"),
        ("web", "web-safari", "project_query", "donation-a"),
        ("partner", "partner-modern", "project_query", "donation-a"),
        ("miniapp", "miniapp-ios", "project_query", "donation-a"),
        # donation-a has recovered again.
        ("web", "web-chrome", "project_query", "donation-a"),
        ("miniapp", "miniapp-android", "donation_submit", "donation-a"),
        ("partner", "partner-basic", "donation_submit", "donation-a"),
        ("web", "web-safari", "donation_submit", "donation-a"),
        ("partner", "partner-modern", "project_query", "donation-a"),
        ("miniapp", "miniapp-ios", "donation_submit", "donation-a"),
        # Direct requests to secondary instances exercise non-failover paths.
        ("partner", "partner-legacy", "project_query", "donation-c"),
        ("partner", "partner-modern", "project_query", "donation-c"),
        ("web", "web-chrome", "project_query", "donation-c"),
        ("miniapp", "miniapp-android", "donation_submit", "donation-c"),
        ("partner", "partner-legacy", "donation_submit", "donation-b"),
        ("web", "web-chrome", "project_query", "donation-b"),
    ]
    return rows


def _request_time(index: int) -> int:
    """Place requests around the fixed event timeline."""

    if index <= 8:
        return index
    if index <= 14:
        return index + 1
    if index <= 18:
        return index + 2
    if index <= 24:
        return index + 3
    return index + 4


def generate_sample(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    channels = []
    channel_names = {
        "web": "网页捐赠",
        "miniapp": "小程序捐赠",
        "partner": "合作伙伴回调",
    }
    for channel_id in ("web", "miniapp", "partner"):
        clients = []
        for client_id in CLIENT_IDS_BY_CHANNEL[channel_id]:
            template = next(
                item for item in CLIENT_TEMPLATES if item["id"] == client_id
            )
            clients.append(
                {
                    "id": template["id"],
                    "decodable_encodings": list(template["decodable_encodings"]),
                    "preference_weights": dict(template["preference_weights"]),
                }
            )
        channels.append(
            {"id": channel_id, "name": channel_names[channel_id], "clients": clients}
        )

    requests = []
    for index, (channel_id, client_id, interface_type, primary) in enumerate(
        _scenarios(), start=1
    ):
        request_id = f"req-{index:04d}"
        project_id, project_title = stable_choice(
            seed, PROJECTS, "project", request_id
        )
        amount_cents = 1000 + stable_int(seed, "amount", request_id) % 499000
        variant = ("small", "medium", "large")[index % 3]
        request = {
            "id": request_id,
            "time": _request_time(index),
            "channel_id": channel_id,
            "client_id": client_id,
            "interface_type": interface_type,
            "primary_instance_id": primary,
            "project_id": project_id,
            "project_title": project_title,
            "amount_cents": amount_cents,
            "payload_variant": variant,
            "memo": stable_choice(
                seed,
                (
                    "愿每一份善意都有回响",
                    "让公益项目被更多人看见",
                    "高峰期间请保障捐赠请求可追踪",
                ),
                "memo",
                request_id,
            ),
        }
        requests.append(request)

    events = [
        {
            "id": "evt-0001",
            "time": 9,
            "sequence": 1,
            "type": "instance_down",
            "instance_id": "donation-a",
            "failover_instance_id": "donation-b",
            "reason": "planned transient interruption drill",
        },
        {
            "id": "evt-0002",
            "time": 16,
            "sequence": 1,
            "type": "instance_up",
            "instance_id": "donation-a",
            "reason": "primary recovered",
        },
        {
            "id": "evt-0003",
            "time": 22,
            "sequence": 1,
            "type": "instance_down",
            "instance_id": "donation-a",
            "failover_instance_id": "donation-c",
            "reason": "second transient interruption drill",
        },
        {
            "id": "evt-0004",
            "time": 28,
            "sequence": 1,
            "type": "instance_up",
            "instance_id": "donation-a",
            "reason": "primary recovered again",
        },
    ]

    return {
        "schema_version": SCHEMA_VERSION,
        "metadata": {
            "project": "公益捐赠压缩编码协商离线预演",
            "seed": seed,
            "generator_version": GENERATOR_VERSION,
            "interfaces": list(INTERFACE_TYPES),
        },
        "channels": channels,
        "upstream_instances": _upstream_instances(),
        "requests": requests,
        "events": events,
    }


def baseline_strategy() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "name": "baseline",
        "description": "原始固定种子样本，不覆盖任何策略参数。",
        "channel_weights": {},
        "interface_encodings": {},
        "interface_fallback": {},
    }


def adjusted_strategy() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "name": "peak-adjustment",
        "description": "高峰演练策略：网页端更偏好 gzip；C 实例查询接口开放 identity；B 实例提交接口增加 deflate。",
        "channel_weights": {
            "web": {"br": 3, "gzip": 10, "deflate": 2, "identity": 0}
        },
        "interface_encodings": {
            "donation-b": {"donation_submit": ["deflate", "gzip", "identity"]},
            "donation-c": {"project_query": ["gzip", "identity"]},
        },
        "interface_fallback": {
            "donation-c": {"project_query": True},
        },
    }


def dump_json_bytes(value: Any) -> bytes:
    text = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    return text.encode("utf-8")


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(dump_json_bytes(value))


def write_sample_bundle(out_dir: Path, seed: int = DEFAULT_SEED) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    sample = generate_sample(seed)
    baseline = baseline_strategy()
    adjusted = adjusted_strategy()
    sample_path = out_dir / "samples.json"
    baseline_path = out_dir / "strategy_baseline.json"
    adjusted_path = out_dir / "strategy_adjusted.json"
    write_json(sample_path, sample)
    write_json(baseline_path, baseline)
    write_json(adjusted_path, adjusted)
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "generator_version": GENERATOR_VERSION,
        "seed": seed,
        "sample_file": sample_path.name,
        "sample_sha256": hashlib.sha256(sample_path.read_bytes()).hexdigest(),
        "baseline_strategy_file": baseline_path.name,
        "baseline_strategy_sha256": hashlib.sha256(
            baseline_path.read_bytes()
        ).hexdigest(),
        "adjusted_strategy_file": adjusted_path.name,
        "adjusted_strategy_sha256": hashlib.sha256(
            adjusted_path.read_bytes()
        ).hexdigest(),
        "counts": {
            "channels": len(sample["channels"]),
            "clients": sum(len(channel["clients"]) for channel in sample["channels"]),
            "upstream_instances": len(sample["upstream_instances"]),
            "requests": len(sample["requests"]),
            "events": len(sample["events"]),
        },
    }
    write_json(out_dir / "manifest.json", manifest)
    return manifest
