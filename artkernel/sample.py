from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from .model import KernelState
from .util import read_json, sha256_value, write_json


SAMPLE_ID = "fixed-seed-621"
DEFAULT_SEED = 621
SAMPLE_FILES = (
    "manifest.json",
    "topology.json",
    "policies.json",
    "state.json",
    "events.json",
    "sample.json",
)


def _fingerprint(seed: int, name: str) -> str:
    return "sha256:" + hashlib.sha256(
        f"{seed}:{name}".encode("utf-8")
    ).hexdigest()


def _artifact(
    *,
    coordinate: str,
    version: str,
    size_bytes: int,
    dependencies: list[str],
    source_repo: str,
    seed: int,
    labels: dict[str, Any] | None = None,
    fingerprint_tag: str | None = None,
) -> dict[str, Any]:
    artifact_id = f"{coordinate}@{version}"
    return {
        "artifact_id": artifact_id,
        "coordinate": coordinate,
        "version": version,
        "fingerprint": _fingerprint(
            seed, fingerprint_tag or artifact_id
        ),
        "size_bytes": size_bytes,
        "dependencies": dependencies,
        "source_repo": source_repo,
        "labels": labels or {"scope": "release"},
    }


def build_sample(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    artifact_rows = [
        _artifact(
            coordinate="acme/base",
            version="1.0.0",
            size_bytes=100,
            dependencies=[],
            source_repo="prod",
            seed=seed,
        ),
        _artifact(
            coordinate="acme/core",
            version="1.2.0",
            size_bytes=200,
            dependencies=["acme/base@1.0.0"],
            source_repo="prod",
            seed=seed,
        ),
        _artifact(
            coordinate="acme/shared",
            version="1.0.0",
            size_bytes=60,
            dependencies=[],
            source_repo="prod",
            seed=seed,
        ),
        _artifact(
            coordinate="acme/api",
            version="2.0.0",
            size_bytes=300,
            dependencies=["acme/core@1.2.0"],
            source_repo="prod",
            seed=seed,
        ),
        _artifact(
            coordinate="acme/cli",
            version="2.0.0",
            size_bytes=150,
            dependencies=["acme/core@1.2.0"],
            source_repo="prod",
            seed=seed,
        ),
        _artifact(
            coordinate="acme/dr-tool",
            version="1.0.0",
            size_bytes=120,
            dependencies=["acme/base@1.0.0"],
            source_repo="prod",
            seed=seed,
        ),
        _artifact(
            coordinate="acme/cycle-a",
            version="1.0.0",
            size_bytes=70,
            dependencies=["acme/cycle-b@1.0.0"],
            source_repo="prod",
            seed=seed,
        ),
        _artifact(
            coordinate="acme/cycle-b",
            version="1.0.0",
            size_bytes=70,
            dependencies=["acme/cycle-a@1.0.0"],
            source_repo="prod",
            seed=seed,
        ),
        _artifact(
            coordinate="acme/optional",
            version="1.0.0",
            size_bytes=80,
            dependencies=["acme/shared@1.0.0"],
            source_repo="quarantine",
            seed=seed,
            labels={"scope": "legacy"},
        ),
        _artifact(
            coordinate="acme/new",
            version="1.1.0",
            size_bytes=30,
            dependencies=["acme/core@1.2.0"],
            source_repo="prod",
            seed=seed,
        ),
        _artifact(
            coordinate="acme/tiny",
            version="1.0.0",
            size_bytes=1,
            dependencies=["acme/core@1.2.0"],
            source_repo="prod",
            seed=seed,
        ),
        _artifact(
            coordinate="acme/audit",
            version="1.0.0",
            size_bytes=130,
            dependencies=[],
            source_repo="prod",
            seed=seed,
        ),
        _artifact(
            coordinate="acme/report",
            version="1.0.0",
            size_bytes=330,
            dependencies=[],
            source_repo="prod",
            seed=seed,
        ),
        _artifact(
            coordinate="archive/legacy",
            version="0.9.0",
            size_bytes=40,
            dependencies=[],
            source_repo="quarantine",
            seed=seed,
            labels={"scope": "legacy"},
        ),
    ]
    by_id = {row["artifact_id"]: row for row in artifact_rows}

    topology = {
        "schema": "repo-topology/v1",
        "repositories": [
            {"id": "prod", "name": "production"},
            {"id": "pre", "name": "pre-release"},
            {"id": "dr", "name": "disaster-recovery"},
            {"id": "quarantine", "name": "quarantine"},
            {"id": "cold", "name": "cold-backup"},
        ],
        "mirror_edges": [
            {"from": "prod", "to": "pre", "edge_id": "prod-pre"},
            {"from": "pre", "to": "dr", "edge_id": "pre-dr"},
            {"from": "dr", "to": "pre", "edge_id": "dr-pre-cycle"},
            {"from": "quarantine", "to": "pre", "edge_id": "quarantine-pre"},
            {"from": "quarantine", "to": "dr", "edge_id": "quarantine-dr"},
        ],
        "required_paths": [
            {
                "from": "prod",
                "to": "cold",
                "business_code": "MISSING_TOPOLOGY_EDGE",
            }
        ],
        "channels": [
            {
                "id": "prod-stable",
                "repo": "prod",
                "disk_quota_bytes": 2500,
                "batch_bandwidth_bytes": 1000,
            },
            {
                "id": "pre-stable",
                "repo": "pre",
                "disk_quota_bytes": 900,
                "batch_bandwidth_bytes": 500,
            },
            {
                "id": "dr-stable",
                "repo": "dr",
                "disk_quota_bytes": 550,
                "batch_bandwidth_bytes": 250,
            },
        ],
    }

    policies = {
        "schema": "channel-policy-set/v1",
        "documents": [
            {
                "document_id": "policy-v1",
                "schema": "channel-policy/v1",
                "version": 1,
                "declared_seq": 10,
                "rules": [
                    {
                        "id": "prod-release",
                        "channel": "prod-stable",
                        "match": {
                            "coordinate": "acme/*",
                            "labels": {"scope": "release"},
                        },
                        "effect": "allow",
                    },
                    {
                        "id": "pre-all",
                        "channel": "pre-stable",
                        "match": {"coordinate": "acme/*"},
                        "effect": "allow",
                        "allow_replace": False,
                    },
                    {
                        "id": "dr-all",
                        "channel": "dr-stable",
                        "match": {"coordinate": "acme/*"},
                        "effect": "allow",
                        "allow_replace": True,
                    },
                ],
            },
            {
                "document_id": "policy-v2",
                "schema": "channel-policy/v2",
                "version": 2,
                "declared_seq": 20,
                "rules": [
                    {
                        "rule_id": "prod-release",
                        "channels": ["prod-stable"],
                        "select": {
                            "coordinate_globs": ["acme/*"],
                            "labels": {"scope": "release"},
                        },
                        "action": "allow",
                    },
                    {
                        "rule_id": "pre-all",
                        "channels": ["pre-stable"],
                        "select": {"coordinate_globs": ["acme/*"]},
                        "action": "allow",
                        "allow_replace": False,
                    },
                    {
                        "rule_id": "dr-all",
                        "channels": ["dr-stable"],
                        "select": {"coordinate_globs": ["acme/*"]},
                        "action": "allow",
                        "allow_replace": False,
                    },
                    {
                        "rule_id": "pre-optional-deny",
                        "channels": ["pre-stable"],
                        "select": {"coordinate_globs": ["acme/optional"]},
                        "action": "deny",
                        "priority": 5,
                    },
                    {
                        "rule_id": "dr-core-freeze",
                        "channels": ["dr-stable"],
                        "select": {"coordinate_globs": ["acme/core"]},
                        "action": "allow",
                        "allow_replace": False,
                        "priority": 10,
                    },
                ],
            },
            {
                "document_id": "policy-v3",
                "schema": "channel-policy/v3",
                "version": 3,
                "declared_seq": 30,
                "rules": [
                    {
                        "id": "prod-release",
                        "channel_selector": ["prod-stable"],
                        "artifact_selector": {
                            "coordinate_globs": ["acme/*"],
                            "labels": {"scope": "release"},
                        },
                        "effect": "allow",
                    },
                    {
                        "id": "pre-all",
                        "channel_selector": ["pre-stable"],
                        "artifact_selector": {
                            "coordinate_globs": ["acme/*"]
                        },
                        "effect": "allow",
                        "allow_replace": True,
                    },
                    {
                        "id": "dr-all",
                        "channel_selector": ["dr-stable"],
                        "artifact_selector": {
                            "coordinate_globs": ["acme/*"]
                        },
                        "effect": "allow",
                        "allow_replace": True,
                    },
                    {
                        "id": "pre-optional-deny",
                        "channel_selector": ["pre-stable"],
                        "artifact_selector": {
                            "coordinate_globs": ["acme/optional"]
                        },
                        "effect": "allow",
                        "priority": 5,
                    },
                    {
                        "id": "dr-core-freeze",
                        "channel_selector": ["dr-stable"],
                        "artifact_selector": {
                            "coordinate_globs": ["acme/core"]
                        },
                        "effect": "allow",
                        "allow_replace": False,
                        "priority": 10,
                    },
                ],
            },
        ],
        "active_documents": ["policy-v1", "policy-v2", "policy-v3"],
    }

    def entry(artifact_id: str, fingerprint: str | None = None) -> dict[str, Any]:
        artifact = by_id[artifact_id]
        return {
            "fingerprint": fingerprint or artifact["fingerprint"],
            "size_bytes": artifact["size_bytes"],
            "event_seq": None,
        }

    live_ids = [
        artifact_id
        for artifact_id in by_id
        if artifact_id != "acme/new@1.1.0"
    ]
    old_tool = _fingerprint(seed, "acme/dr-tool@1.0.0:pre-old")
    old_core = _fingerprint(seed, "acme/core@1.2.0:dr-old")
    state_data = {
        "schema": "repo-state/v1",
        "live_artifacts": live_ids,
        "repo_online": {
            "prod": True,
            "pre": True,
            "dr": True,
            "quarantine": True,
            "cold": True,
        },
        "inventory": {
            "prod": {
                artifact_id: entry(artifact_id)
                for artifact_id in [
                    "acme/base@1.0.0",
                    "acme/core@1.2.0",
                    "acme/shared@1.0.0",
                    "acme/api@2.0.0",
                    "acme/cli@2.0.0",
                    "acme/dr-tool@1.0.0",
                    "acme/cycle-a@1.0.0",
                    "acme/cycle-b@1.0.0",
                    "acme/tiny@1.0.0",
                    "acme/audit@1.0.0",
                    "acme/report@1.0.0",
                ]
            },
            "pre": {
                "acme/base@1.0.0": entry("acme/base@1.0.0"),
                "acme/core@1.2.0": entry("acme/core@1.2.0"),
                "acme/dr-tool@1.0.0": entry(
                    "acme/dr-tool@1.0.0", old_tool
                ),
            },
            "dr": {
                "acme/base@1.0.0": entry("acme/base@1.0.0"),
                "acme/core@1.2.0": entry("acme/core@1.2.0", old_core),
            },
            "quarantine": {
                "acme/optional@1.0.0": entry("acme/optional@1.0.0"),
                "archive/legacy@0.9.0": entry("archive/legacy@0.9.0"),
            },
        },
    }

    events = {
        "schema": "event-log/v1",
        "events": [
            {
                "seq": 1,
                "type": "upload",
                "artifact_id": "acme/new@1.1.0",
                "repo": "prod",
                "note": "新增构建进入生产仓库",
            },
            {
                "seq": 2,
                "type": "delete",
                "artifact_id": "acme/shared@1.0.0",
                "note": "共享依赖全局删除，optional 引用链断链",
            },
            {
                "seq": 3,
                "type": "policy_rollback",
                "active_documents": ["policy-v1", "policy-v2"],
                "note": "回退到 v2，验证替换冻结与 deny 规则",
            },
            {
                "seq": 4,
                "type": "repo_offline",
                "repo": "pre",
                "note": "预发布仓库下线，灾备路径暂时中断",
            },
            {
                "seq": 5,
                "type": "topology_change",
                "add_edges": [
                    {
                        "from": "prod",
                        "to": "dr",
                        "edge_id": "prod-dr-direct",
                    }
                ],
                "note": "增加生产到灾备直连，恢复下线期间的可达路径",
            },
            {
                "seq": 6,
                "type": "repo_online",
                "repo": "pre",
                "note": "预发布仓库恢复",
            },
            {
                "seq": 7,
                "type": "policy_activate",
                "active_documents": [
                    "policy-v1",
                    "policy-v2",
                    "policy-v3",
                ],
                "note": "重新启用 v3，验证策略双口径一致",
            },
        ],
    }

    sample = {
        "schema": "artifact-kernel-sample/v1",
        "sample_id": SAMPLE_ID,
        "seed": seed,
        "description": "多版本策略、仓库环、制品依赖环、配额临界、断链与下线事件",
        "manual_boundaries": {
            "pre_quota_exact": {
                "channel": "pre-stable",
                "quota_bytes": 900,
                "reaches_exactly_with": "acme/new@1.1.0",
            },
            "pre_quota_over_by_one": {
                "channel": "pre-stable",
                "artifact": "acme/tiny@1.0.0",
                "size_bytes": 1,
            },
            "dr_batch_exact": {
                "channel": "dr-stable",
                "bandwidth_bytes": 250,
                "items": [
                    "acme/dr-tool@1.0.0",
                    "acme/audit@1.0.0",
                ],
            },
            "artifact_cycle": [
                "acme/cycle-a@1.0.0",
                "acme/cycle-b@1.0.0",
            ],
            "repo_cycle": ["pre", "dr"],
        },
    }
    sample["content_digest"] = sha256_value(
        {
            "manifest": artifact_rows,
            "topology": topology,
            "policies": policies,
            "state": state_data,
            "events": events["events"],
        }
    )

    return {
        "manifest": {
            "schema": "artifact-manifest/v1",
            "seed": seed,
            "artifacts": artifact_rows,
        },
        "topology": topology,
        "policies": policies,
        "state": state_data,
        "events": events,
        "sample": sample,
    }


def generate_sample(
    target_root: Path, sample_id: str = SAMPLE_ID
) -> Path:
    if sample_id != SAMPLE_ID:
        raise ValueError(
            f"未知样本标识 {sample_id!r}，可用样本：{SAMPLE_ID}"
        )
    data = build_sample()
    sample_dir = target_root / sample_id
    for filename in SAMPLE_FILES:
        key = filename.removesuffix(".json")
        write_json(sample_dir / filename, data[key])
    return sample_dir


def load_sample(sample_dir: Path) -> tuple[dict[str, Any], ...]:
    missing = [
        filename
        for filename in SAMPLE_FILES
        if not (sample_dir / filename).is_file()
    ]
    if missing:
        raise FileNotFoundError(
            f"样本目录 {sample_dir} 缺少文件：{', '.join(missing)}"
        )
    return tuple(
        read_json(sample_dir / filename)
        for filename in (
            "manifest.json",
            "topology.json",
            "policies.json",
            "state.json",
            "events.json",
            "sample.json",
        )
    )


def state_from_sample(
    topology: dict[str, Any],
    policies: dict[str, Any],
    manifest: dict[str, Any],
    state_data: dict[str, Any],
) -> KernelState:
    return KernelState.from_sample(
        topology, policies, manifest, state_data
    )
