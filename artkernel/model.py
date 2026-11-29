from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Artifact:
    artifact_id: str
    coordinate: str
    version: str
    fingerprint: str
    size_bytes: int
    dependencies: list[str]
    source_repo: str
    labels: dict[str, Any] = field(default_factory=dict)
    upload_event: int | None = None
    deleted_event: int | None = None
    live: bool = True

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "Artifact":
        artifact_id = value.get("artifact_id")
        coordinate = value.get("coordinate")
        version = value.get("version")
        if not artifact_id:
            artifact_id = f"{coordinate}@{version}"
        return cls(
            artifact_id=artifact_id,
            coordinate=str(coordinate),
            version=str(version),
            fingerprint=str(value["fingerprint"]),
            size_bytes=int(value["size_bytes"]),
            dependencies=list(value.get("dependencies", [])),
            source_repo=str(value["source_repo"]),
            labels=dict(value.get("labels", {})),
            upload_event=value.get("upload_event"),
            deleted_event=value.get("deleted_event"),
            live=bool(value.get("live", True)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "artifact_id": self.artifact_id,
            "coordinate": self.coordinate,
            "version": self.version,
            "fingerprint": self.fingerprint,
            "size_bytes": self.size_bytes,
            "dependencies": list(self.dependencies),
            "source_repo": self.source_repo,
            "labels": dict(self.labels),
            "upload_event": self.upload_event,
            "deleted_event": self.deleted_event,
            "live": self.live,
        }


@dataclass
class Channel:
    channel_id: str
    repo_id: str
    disk_quota_bytes: int
    batch_bandwidth_bytes: int

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "Channel":
        return cls(
            channel_id=str(value["id"]),
            repo_id=str(value["repo"]),
            disk_quota_bytes=int(value["disk_quota_bytes"]),
            batch_bandwidth_bytes=int(value["batch_bandwidth_bytes"]),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.channel_id,
            "repo": self.repo_id,
            "disk_quota_bytes": self.disk_quota_bytes,
            "batch_bandwidth_bytes": self.batch_bandwidth_bytes,
        }


@dataclass
class InventoryEntry:
    fingerprint: str
    size_bytes: int
    event_seq: int | None = None

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "InventoryEntry":
        return cls(
            fingerprint=str(value["fingerprint"]),
            size_bytes=int(value["size_bytes"]),
            event_seq=value.get("event_seq"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "fingerprint": self.fingerprint,
            "size_bytes": self.size_bytes,
            "event_seq": self.event_seq,
        }


@dataclass
class KernelState:
    artifacts: dict[str, Artifact]
    artifact_order: list[str]
    repos: list[str]
    repo_online: dict[str, bool]
    edges: list[dict[str, str]]
    expected_paths: list[dict[str, Any]]
    channels: dict[str, Channel]
    channel_order: list[str]
    inventory: dict[str, dict[str, InventoryEntry]]
    policy_documents: dict[str, dict[str, Any]]
    policy_order: list[str]
    active_policy_ids: list[str]
    event_seq: int = 0
    event_history: list[dict[str, Any]] = field(default_factory=list)

    def clone(self) -> "KernelState":
        return copy.deepcopy(self)

    def live_artifacts(self) -> list[Artifact]:
        return [
            self.artifacts[artifact_id]
            for artifact_id in self.artifact_order
            if self.artifacts[artifact_id].live
        ]

    def all_artifacts(self) -> list[Artifact]:
        return [self.artifacts[artifact_id] for artifact_id in self.artifact_order]

    def channel_inventory(self, channel_id: str) -> dict[str, InventoryEntry]:
        channel = self.channels[channel_id]
        return self.inventory.setdefault(channel.repo_id, {})

    def snapshot_dict(self) -> dict[str, Any]:
        return {
            "event_seq": self.event_seq,
            "artifacts": {
                artifact_id: artifact.to_dict()
                for artifact_id, artifact in self.artifacts.items()
            },
            "artifact_order": list(self.artifact_order),
            "repos": list(self.repos),
            "repo_online": dict(self.repo_online),
            "edges": [dict(edge) for edge in self.edges],
            "expected_paths": copy.deepcopy(self.expected_paths),
            "channels": [
                self.channels[channel_id].to_dict()
                for channel_id in self.channel_order
            ],
            "inventory": {
                repo_id: {
                    artifact_id: entry.to_dict()
                    for artifact_id, entry in sorted(entries.items())
                }
                for repo_id, entries in self.inventory.items()
            },
            "active_policy_ids": list(self.active_policy_ids),
            "event_history": copy.deepcopy(self.event_history),
        }

    @classmethod
    def from_sample(
        cls,
        topology: dict[str, Any],
        policies: dict[str, Any],
        manifest: dict[str, Any],
        state_data: dict[str, Any],
    ) -> "KernelState":
        raw_artifacts = manifest["artifacts"]
        artifacts = {
            row["artifact_id"]: Artifact.from_dict(row) for row in raw_artifacts
        }
        artifact_order = [row["artifact_id"] for row in raw_artifacts]

        channels = {
            row["id"]: Channel.from_dict(row) for row in topology["channels"]
        }
        channel_order = [row["id"] for row in topology["channels"]]

        policy_documents = {
            doc["document_id"]: copy.deepcopy(doc) for doc in policies["documents"]
        }
        policy_order = [doc["document_id"] for doc in policies["documents"]]
        active_policy_ids = list(
            policies.get("active_documents", policy_order)
        )

        inventory: dict[str, dict[str, InventoryEntry]] = {}
        for repo_id, entries in state_data.get("inventory", {}).items():
            inventory[repo_id] = {
                artifact_id: InventoryEntry.from_dict(entry)
                for artifact_id, entry in entries.items()
            }

        live_ids = set(state_data.get("live_artifacts", artifact_order))
        for artifact in artifacts.values():
            artifact.live = artifact.artifact_id in live_ids
            if not artifact.live:
                artifact.deleted_event = state_data.get("deleted_event_by_artifact", {}).get(
                    artifact.artifact_id
                )

        repos = [row["id"] for row in topology["repositories"]]
        repo_online = {
            repo_id: bool(state_data.get("repo_online", {}).get(repo_id, True))
            for repo_id in repos
        }

        return cls(
            artifacts=artifacts,
            artifact_order=artifact_order,
            repos=repos,
            repo_online=repo_online,
            edges=[
                {
                    "from": str(edge["from"]),
                    "to": str(edge["to"]),
                    **(
                        {"edge_id": str(edge["edge_id"])}
                        if edge.get("edge_id") is not None
                        else {}
                    ),
                }
                for edge in topology.get("mirror_edges", [])
            ],
            expected_paths=copy.deepcopy(topology.get("required_paths", [])),
            channels=channels,
            channel_order=channel_order,
            inventory=inventory,
            policy_documents=policy_documents,
            policy_order=policy_order,
            active_policy_ids=active_policy_ids,
            event_seq=int(state_data.get("event_seq", 0)),
        )
