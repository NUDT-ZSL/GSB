"""端到端编排内核，可在同一份卷映像上反复运行并支持重启续跑。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .accounts import block_ledger, build_accounts
from .audit import cross_check
from .deletion import adjudicate_batch
from .errors import CowError
from .index import build_version_index
from .loader import load_volume, sha256_file
from .models import DeleteOrder, ReaderEvent, ReadRequest
from .refs import compute_refs
from .store import Store


class Engine:
    def __init__(self, state_dir: str | Path) -> None:
        self.store = Store(state_dir)
        self.state = self.store.load()
        self.volume = None
        self.index = None

    # ------------------------------------------------------------------
    # 状态管理
    # ------------------------------------------------------------------
    def _fresh_state(self, volume) -> dict[str, Any]:
        return {
            "volume_id": volume.volume_id,
            "volume_source": volume.source_path,
            "volume_digest": volume.source_digest,
            "deleted": [],
            "reclaimed": [],
            "active_readers": {},
            "processed_reader_events": [],
            "requests": [],
            "adjudications": [],
            "deferred_reclaim": [],
            "phases_done": [],
        }

    def _bind_volume(self, volume_path: str | Path):
        volume = load_volume(volume_path)
        if not self.state:
            self.state = self._fresh_state(volume)
        else:
            current = sha256_file(volume_path)
            if current != self.state["volume_digest"]:
                raise CowError("E_VOLUME_CHANGED",
                               {"expected_digest": self.state["volume_digest"],
                                "actual_digest": current})
        self.volume = volume
        self.index = build_version_index(volume)
        return volume

    def _sets(self) -> tuple[set[str], set[str]]:
        return set(self.state["deleted"]), set(self.state["reclaimed"])

    def _current_refs(self):
        return compute_refs(self.volume, self.index,
                            set(self.state["deleted"]),
                            self.state["active_readers"])

    def _save(self) -> None:
        self.store.save(self.state)

    # ------------------------------------------------------------------
    # 读取请求
    # ------------------------------------------------------------------
    def process_requests(self, raw_requests: list[dict]) -> list[dict]:
        results = []
        deleted, reclaimed = self._sets()
        for raw in raw_requests:
            request = ReadRequest.from_dict(raw)
            try:
                resolutions = self.index.resolve_range(
                    request.view, request.start_lba, request.end_lba,
                    deleted, reclaimed,
                )
                statuses = {item.status for item in resolutions}
                code = "E_BLOCK_RECLAIMED" if "reclaimed" in statuses else "OK"
                record = {
                    "request_id": request.request_id, "view": request.view,
                    "range": [request.start_lba, request.end_lba],
                    "code": code,
                    "blocks": [item.to_dict() for item in resolutions],
                }
            except CowError as exc:
                record = {
                    "request_id": request.request_id, "view": request.view,
                    "range": [request.start_lba, request.end_lba],
                    "code": exc.code, "error": exc.to_dict(), "blocks": [],
                }
            results.append(record)
            self.state["requests"].append(record)
        self._save()
        return results

    # ------------------------------------------------------------------
    # 活动读者
    # ------------------------------------------------------------------
    def process_reader_events(self, raw_events: list[dict]) -> list[dict]:
        results = []
        for raw in raw_events:
            event = ReaderEvent.from_dict(raw)
            key = f"{event.reader_id}:{event.action}:{event.view}"
            if key in self.state["processed_reader_events"]:
                results.append({"reader_id": event.reader_id, "action": event.action,
                                "view": event.view, "code": "OK",
                                "note": "幂等跳过：事件已处理"})
                continue
            try:
                if event.view not in self.volume.snapshots:
                    raise CowError("E_VIEW_NOT_FOUND",
                                   {"reader_id": event.reader_id, "view": event.view})
                if event.action == "register":
                    self.state["active_readers"][event.reader_id] = event.view
                elif event.action == "release":
                    self.state["active_readers"].pop(event.reader_id, None)
                else:
                    raise CowError("E_BAD_READER_ACTION",
                                   {"reader_id": event.reader_id,
                                    "action": event.action})
                self.state["processed_reader_events"].append(key)
                results.append({"reader_id": event.reader_id,
                                "action": event.action, "view": event.view,
                                "code": "OK"})
            except CowError as exc:
                results.append({"reader_id": event.reader_id,
                                "action": event.action, "view": event.view,
                                "code": exc.code, "error": exc.to_dict()})
        self._save()
        return results

    # ------------------------------------------------------------------
    # 删除裁决
    # ------------------------------------------------------------------
    def process_delete_orders(self, raw_orders: list[dict]) -> list[dict]:
        orders = [DeleteOrder.from_dict(raw) for raw in raw_orders]
        deleted = set(self.state["deleted"])
        reclaimed_before = set(self.state["reclaimed"])
        adjudications, _ = adjudicate_batch(
            self.volume, self.index, orders, deleted,
            self.state["active_readers"], self.state["deferred_reclaim"],
            {"ids": reclaimed_before},
        )
        payload = [item.to_dict() for item in adjudications]
        self.state["deleted"] = sorted(deleted)

        reclaimed = set(self.state["reclaimed"])
        for item in adjudications:
            if item.allowed:
                reclaimed.update(item.reclaimed_block_ids)
        self.state["reclaimed"] = sorted(reclaimed)
        self.state["adjudications"].extend(payload)
        self._save()
        return payload

    # ------------------------------------------------------------------
    # 审计 + 账目
    # ------------------------------------------------------------------
    def run_audit(self) -> dict:
        requests = [ReadRequest.from_dict(item)
                    for item in self._request_inputs()]
        deleted, reclaimed = self._sets()
        result = cross_check(self.volume, self.index, requests, deleted, reclaimed)
        self._save()
        return result

    def _request_inputs(self) -> list[dict]:
        return [{"request_id": item["request_id"], "view": item["view"],
                 "start_lba": item["range"][0], "end_lba": item["range"][1]}
                for item in self.state["requests"]]

    def build_report(self) -> dict:
        deleted, reclaimed = self._sets()
        refs = compute_refs(self.volume, self.index, deleted,
                            self.state["active_readers"])

        class _Adj:  # 账目模块只需要 reclaimed_bytes 字段
            def __init__(self, value: int) -> None:
                self.reclaimed_bytes = value

        adj = [_Adj(item.get("reclaimed_bytes", 0))
               for item in self.state["adjudications"]]
        accounts = build_accounts(self.volume, self.index, refs, deleted,
                                  reclaimed, adj)
        audit = cross_check(
            self.volume, self.index,
            [ReadRequest.from_dict(item) for item in self._request_inputs()],
            deleted, reclaimed,
        )
        return {
            "volume_id": self.state["volume_id"],
            "snapshot_chain": [
                {"sid": sid, "parent": self.volume.snapshots[sid].parent,
                 "logical_time": self.volume.snapshots[sid].logical_time,
                 "chain_to_root": self.index.chain(sid)}
                for sid in sorted(self.volume.snapshots)
            ],
            "active_readers": dict(sorted(self.state["active_readers"].items())),
            "deleted_snapshots": sorted(deleted),
            "reclaimed_blocks": sorted(reclaimed),
            "deferred_reclaim": self.state["deferred_reclaim"],
            "block_retention_ledger": block_ledger(refs, reclaimed),
            "read_results": self.state["requests"],
            "adjudications": self.state["adjudications"],
            "cross_check": audit,
            "accounts": accounts,
        }

    # ------------------------------------------------------------------
    # 分阶段运行（重启时已完成阶段自动跳过）
    # ------------------------------------------------------------------
    def run_phase(self, phase_dir: str | Path, volume_path: str | Path) -> dict:
        phase_dir = Path(phase_dir)
        phase_name = phase_dir.name
        self._bind_volume(volume_path)
        if phase_name in self.state["phases_done"]:
            return {"phase": phase_name, "skipped": True,
                    "reason": "重启续跑：该阶段已完成，状态从 state.json 继承"}

        reader_path = phase_dir / "readers.json"
        request_path = phase_dir / "requests.json"
        delete_path = phase_dir / "deletes.json"

        reader_results = (self.process_reader_events(
            self._load_list(reader_path)) if reader_path.exists() else [])
        request_results = (self.process_requests(
            self._load_list(request_path)) if request_path.exists() else [])
        delete_results = (self.process_delete_orders(
            self._load_list(delete_path)) if delete_path.exists() else [])

        self.state["phases_done"].append(phase_name)
        self._save()
        report = self.build_report()
        report["phase_summary"] = {
            "phase": phase_name,
            "reader_events": reader_results,
            "requests": request_results,
            "delete_orders": delete_results,
        }
        self.store.write_report(f"report-{phase_name}.json", report)
        return report

    @staticmethod
    def _load_list(path: Path) -> list[dict]:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, dict):
            for key in ("requests", "events", "orders", "readers", "deletes"):
                if key in payload and isinstance(payload[key], list):
                    return payload[key]
            raise ValueError(f"{path} 中未找到列表字段")
        return payload
