"""需求 7：版本化裁决台账（本地文件、append-only、可回看）。

布局（``--ledger`` 目录，默认 <output>/ledger）：
- ``shard_decision_events.jsonl``：全局追加事件流，每次运行每个分片一条事件，
  带单调递增的 ``record_version``（按分片累计）与 ``run_id``；旧结论永不被覆盖。
- ``by_session/<session_id>.jsonl``：按会话标识组织的同源事件，按逻辑时刻可回看。
- ``shard_history.json``：每个分片的版本索引与各版本摘要。
- ``latest_decisions.json``：每个分片最新版本的完整裁决（便于程序对账）。
- ``ledger_manifest.json``：台账元信息与事件计数。

同一会话再次提交产生新 run 时，同一 shard_id 获得新 record_version；
查询历史可拿到当时的裁决、保护来源、过期依据与容量账目。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .io_utils import append_jsonl, read_json, read_jsonl, write_json


class DecisionLedger:
    def __init__(self, ledger_dir: Path | str):
        self.dir = Path(ledger_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.session_dir = self.dir / "by_session"
        self.session_dir.mkdir(parents=True, exist_ok=True)
        self.events_path = self.dir / "shard_decision_events.jsonl"
        self.history_path = self.dir / "shard_history.json"
        self.latest_path = self.dir / "latest_decisions.json"
        self.manifest_path = self.dir / "ledger_manifest.json"
        self.history: dict[str, dict[str, Any]] = self._load_history()

    def _load_history(self) -> dict[str, dict[str, Any]]:
        if self.history_path.is_file():
            data = read_json(self.history_path)
            if isinstance(data, dict) and "shards" in data:
                return data["shards"]
            if isinstance(data, dict):
                return data
        return {}

    def append_run(
        self,
        *,
        run_id: str,
        recorded_at: str,
        input_dir: str,
        input_fingerprints: dict[str, str],
        capacity_account: dict[str, Any],
        decisions: dict[str, dict[str, Any]],
        provenance: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """把一次运行的全部分片裁决作为新版本追加。"""
        provenance = provenance or {}
        events: list[dict[str, Any]] = []
        session_events: dict[str, list[dict[str, Any]]] = {}

        for shard_id in sorted(decisions):
            decision = decisions[shard_id]
            entry = self.history.setdefault(
                shard_id,
                {"shard_id": shard_id, "session_id": decision["session_id"], "versions": []},
            )
            version = len(entry["versions"]) + 1
            event = {
                "event_type": "shard_decision",
                "record_version": version,
                "shard_id": shard_id,
                "session_id": decision["session_id"],
                "shard_index": decision["shard_index"],
                "logical_time": decision["last_active_at"],
                "run_id": run_id,
                "recorded_at": recorded_at,
                "input_dir": input_dir,
                "input_fingerprints": input_fingerprints,
                "provenance": provenance.get(shard_id, "computed"),
                "decision": decision["decision"],
                "reason_code": decision["reason_code"],
                "reason": decision["reason"],
                "bytes": decision["bytes"],
                "last_active_at": decision["last_active_at"],
                "expired": decision["expired"],
                "session_disposition": decision["session_disposition"],
                "retention_deadline": decision["retention_deadline"],
                "expiry_basis": decision["expiry_basis"],
                "protection_sources": decision["protection_sources"],
                "capacity_account": capacity_account,
                "overwrite_count": decision.get("overwrite_count", 0),
                "report_count": decision.get("report_count", 1),
            }
            events.append(event)
            session_events.setdefault(decision["session_id"], []).append(event)
            entry["session_id"] = decision["session_id"]
            entry["versions"].append(
                {
                    "record_version": version,
                    "run_id": run_id,
                    "recorded_at": recorded_at,
                    "logical_time": decision["last_active_at"],
                    "decision": decision["decision"],
                    "reason_code": decision["reason_code"],
                    "provenance": event["provenance"],
                    "bytes": decision["bytes"],
                    "protection_source_ids": [
                        f"{s['kind']}:{s['source_id']}"
                        + (f"@{s['version']}" if s.get("version") else "")
                        for s in decision["protection_sources"]
                    ],
                }
            )

        append_jsonl(self.events_path, events)
        for session_id, rows in session_events.items():
            safe = session_id.replace("/", "_")
            append_jsonl(self.session_dir / f"{safe}.jsonl", rows)

        latest = {
            shard_id: self._latest_event(shard_id)
            for shard_id in sorted(self.history)
        }
        write_json(
            self.history_path,
            {
                "schema": "heat-reclaim/shard-history/v1",
                "updated_at": recorded_at,
                "shard_count": len(self.history),
                "shards": self.history,
            },
        )
        write_json(self.latest_path, {"schema": "heat-reclaim/latest-decisions/v1", "decisions": latest})
        manifest = {
            "schema": "heat-reclaim/ledger-manifest/v1",
            "ledger_dir": str(self.dir),
            "updated_at": recorded_at,
            "event_count": len(read_jsonl(self.events_path)),
            "shard_count": len(self.history),
            "runs": self._run_index(),
        }
        write_json(self.manifest_path, manifest)
        return {"appended_events": len(events), "shard_count": len(self.history), "manifest": manifest}

    def _latest_event(self, shard_id: str) -> dict[str, Any]:
        versions = self.history[shard_id]["versions"]
        latest_version = versions[-1]["record_version"]
        for event in reversed(read_jsonl(self.events_path)):
            if event.get("shard_id") == shard_id and event.get("record_version") == latest_version:
                return event
        return versions[-1]

    def _run_index(self) -> list[dict[str, Any]]:
        index: dict[str, dict[str, Any]] = {}
        for event in read_jsonl(self.events_path):
            run = index.setdefault(
                event["run_id"],
                {"run_id": event["run_id"], "recorded_at": event["recorded_at"], "shard_events": 0},
            )
            run["shard_events"] += 1
        return [index[k] for k in sorted(index)]

    def shard_versions(self, shard_id: str) -> list[dict[str, Any]]:
        return [e for e in read_jsonl(self.events_path) if e.get("shard_id") == shard_id]

    def session_events(self, session_id: str) -> list[dict[str, Any]]:
        path = self.session_dir / f"{session_id.replace('/', '_')}.jsonl"
        return read_jsonl(path)

    def summary(self) -> dict[str, Any]:
        return read_json(self.manifest_path) if self.manifest_path.is_file() else {}


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
