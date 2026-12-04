"""版本化资源存储：JSON 文件持久化 + 进程内锁 + 原子写入 + CAS 裁决。

一致性要点
----------
* 所有读改写都在同一把 ``threading.RLock`` 内完成，Flask 多线程请求
  也会被串行化，版本比较与内容替换之间不存在竞态。
* 状态先在内存副本上构建，再通过“同目录临时文件 + fsync +
  ``os.replace``”单次原子落盘；只有落盘成功后才发布为当前内存状态。
  因此写入失败时对象必然停留在旧版本、旧内容，不会出现版本号已加一
  而内容未替换（或反之）的撕裂状态。
* 启动时严格校验存储文件：JSON 损坏、结构缺失、未知 schema 版本都
  抛出 :class:`StoreStartupError`，由入口打印文件与问题后拒绝启动，
  绝不加载部分数据。
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from . import SCHEMA_VERSION, STORE_FILENAME
from .schema import (
    config_summary,
    is_positive_int,
    normalize_update_config,
)


class StoreStartupError(Exception):
    """存储文件无法安全加载（损坏或 schema 未知），服务必须拒绝启动。"""

    def __init__(self, path: str | Path, reason: str):
        self.path = str(path)
        self.reason = reason
        super().__init__(f"存储文件校验失败 {self.path}：{reason}")


class StoreWriteError(Exception):
    """原子写回失败；调用方应放弃本次修改，内存状态保持不变。"""

    def __init__(self, path: str | Path, reason: str):
        self.path = str(path)
        self.reason = reason
        super().__init__(f"存储文件写回失败 {self.path}：{reason}")


class ObjectNotFound(KeyError):
    def __init__(self, object_id: str):
        self.object_id = object_id
        super().__init__(f"监测配置对象不存在: {object_id}")


class ObjectAlreadyExists(Exception):
    def __init__(self, object_id: str):
        self.object_id = object_id
        super().__init__(f"对象已存在，不能重复导入: {object_id}")


def now_iso() -> str:
    """带本地时区的毫秒级 ISO-8601 时间戳。"""
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def _fresh_state() -> dict[str, Any]:
    return {
        "schemaVersion": SCHEMA_VERSION,
        "createdAt": now_iso(),
        "updatedAt": now_iso(),
        "decisionSeq": 0,
        "objects": {},
        "decisions": [],
        "imports": [],
    }


class VersionStore:
    """单文件版本存储。一个数据目录对应一个 ``store.json``。"""

    def __init__(self, data_dir: str | Path, store_filename: str = STORE_FILENAME):
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / store_filename
        self._lock = threading.RLock()
        self._state: dict[str, Any] = self._load_state()

    # ------------------------------------------------------------------ 启动加载
    def _load_state(self) -> dict[str, Any]:
        if not self.path.exists():
            return _fresh_state()
        try:
            raw = self.path.read_text(encoding="utf-8")
        except OSError as exc:
            raise StoreStartupError(self.path, f"文件短暂不可读或无权限: {exc}") from exc

        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise StoreStartupError(
                self.path,
                f"JSON 语法损坏（第 {exc.lineno} 行第 {exc.colno} 列：{exc.msg}）",
            ) from exc

        if not isinstance(data, dict):
            raise StoreStartupError(self.path, "根节点必须是 JSON 对象")

        schema_version = data.get("schemaVersion")
        if "schemaVersion" not in data:
            raise StoreStartupError(self.path, "缺少 schemaVersion 字段，无法识别存储格式")
        if schema_version != SCHEMA_VERSION:
            raise StoreStartupError(
                self.path,
                f"未知 schema 版本 {schema_version!r}（本服务支持 {SCHEMA_VERSION}），拒绝加载",
            )

        objects = data.get("objects")
        if not isinstance(objects, dict):
            raise StoreStartupError(self.path, "objects 字段必须是对象映射")
        for object_id, record in objects.items():
            if not isinstance(record, dict):
                raise StoreStartupError(self.path, f"objects.{object_id} 必须是对象")
            for field in ("objectId", "name", "monitoringParameters", "resourceVersion"):
                if field not in record:
                    raise StoreStartupError(self.path, f"objects.{object_id} 缺少字段 {field}")
            if record.get("objectId") != object_id:
                raise StoreStartupError(
                    self.path,
                    f"objects.{object_id} 的 objectId 字段与键不一致（{record.get('objectId')!r}）",
                )
            if not isinstance(record["name"], str) or not record["name"].strip():
                raise StoreStartupError(self.path, f"objects.{object_id}.name 非法")
            if not isinstance(record["monitoringParameters"], dict) or not record["monitoringParameters"]:
                raise StoreStartupError(self.path, f"objects.{object_id}.monitoringParameters 非法")
            if not is_positive_int(record["resourceVersion"]):
                raise StoreStartupError(
                    self.path,
                    f"objects.{object_id}.resourceVersion 不是正整数: {record['resourceVersion']!r}",
                )

        decisions = data.get("decisions", [])
        if not isinstance(decisions, list):
            raise StoreStartupError(self.path, "decisions 字段必须是数组")
        for index, decision in enumerate(decisions):
            if not isinstance(decision, dict) or "decisionId" not in decision:
                raise StoreStartupError(self.path, f"decisions[{index}] 缺少 decisionId")

        data.setdefault("decisionSeq", len(decisions))
        if not is_positive_int(data["decisionSeq"]) and data["decisionSeq"] != 0:
            raise StoreStartupError(self.path, "decisionSeq 非法")
        data.setdefault("imports", [])
        if not isinstance(data["imports"], list):
            raise StoreStartupError(self.path, "imports 字段必须是数组")
        return data

    # ------------------------------------------------------------------ 原子写盘
    def _atomic_write(self, state: dict[str, Any]) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".store-", suffix=".tmp", dir=str(self.data_dir))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(state, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, self.path)
            self._fsync_directory()
        except OSError as exc:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise StoreWriteError(self.path, str(exc)) from exc

    def _fsync_directory(self) -> None:
        """fsync 目录，保证 rename 元数据落盘；平台不支持时忽略。"""
        try:
            flags = os.O_RDONLY
            if hasattr(os, "O_DIRECTORY"):
                flags |= os.O_DIRECTORY
            dir_fd = os.open(str(self.data_dir), flags)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass

    def _commit(self, new_state: dict[str, Any]) -> None:
        """先持久化新状态，成功后才发布；失败时 self._state 保持旧值。"""
        new_state["updatedAt"] = now_iso()
        self._atomic_write(new_state)
        self._state = new_state

    # ------------------------------------------------------------------ 查询
    @property
    def schema_version(self) -> int:
        return SCHEMA_VERSION

    def list_objects(self) -> list[dict[str, Any]]:
        with self._lock:
            return [self._object_summary(record) for record in self._state["objects"].values()]

    @staticmethod
    def _object_summary(record: dict[str, Any]) -> dict[str, Any]:
        return {
            "objectId": record["objectId"],
            "name": record["name"],
            "resourceVersion": record["resourceVersion"],
            "parameterCount": len(record["monitoringParameters"]),
            "createdAt": record.get("createdAt"),
            "updatedAt": record.get("updatedAt"),
            "summary": config_summary(record),
        }

    def get_object(self, object_id: str) -> dict[str, Any]:
        with self._lock:
            record = self._state["objects"].get(object_id)
            if record is None:
                raise ObjectNotFound(object_id)
            return copy.deepcopy(record)

    def get_decisions(self, object_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            decisions = self._state["decisions"]
            if object_id is not None:
                decisions = [item for item in decisions if item["objectId"] == object_id]
            return copy.deepcopy(decisions)

    def get_audits(self, object_id: str | None = None) -> list[dict[str, Any]]:
        """冲突审计条目（verdict=conflict），按发生顺序返回。"""
        with self._lock:
            audits = [
                item
                for item in self._state["decisions"]
                if item.get("verdict") == "conflict"
                and (object_id is None or item["objectId"] == object_id)
            ]
            return copy.deepcopy(audits)

    def diagnostics(self, object_id: str | None = None) -> dict[str, Any]:
        """诊断视图数据：每个对象的完整裁决链与一致性核对。"""
        with self._lock:
            object_ids = [object_id] if object_id is not None else list(self._state["objects"].keys())
            result_objects: list[dict[str, Any]] = []
            for oid in object_ids:
                record = self._state["objects"].get(oid)
                if record is None:
                    raise ObjectNotFound(oid)
                decisions = [d for d in self._state["decisions"] if d["objectId"] == oid]
                accepted = [d for d in decisions if d.get("verdict") == "accepted"]
                last_accepted = accepted[-1] if accepted else None
                current_fingerprint = config_summary(record)["fingerprint"]
                last_fingerprint = (
                    last_accepted.get("configFingerprint") if last_accepted else None
                )
                consistent = (
                    last_accepted is None
                    or current_fingerprint == last_fingerprint
                )
                result_objects.append(
                    {
                        "object": copy.deepcopy(record),
                        "currentSummary": config_summary(record),
                        "decisions": copy.deepcopy(decisions),
                        "conflictAudits": copy.deepcopy(
                            [d for d in decisions if d.get("verdict") == "conflict"]
                        ),
                        "lastAcceptedDecisionId": last_accepted["decisionId"] if last_accepted else None,
                        "lastAcceptedAt": last_accepted["timestamp"] if last_accepted else None,
                        "lastAcceptedFingerprint": last_accepted.get("configFingerprint") if last_accepted else None,
                        "contentMatchesLastSuccess": consistent,
                    }
                )
            return {
                "schemaVersion": SCHEMA_VERSION,
                "generatedAt": now_iso(),
                "objects": result_objects,
            }

    # ------------------------------------------------------------------ 导入
    def import_manifest(self, normalized_objects: list[dict[str, Any]], *, batch_id: str | None = None) -> list[dict[str, Any]]:
        """整批建立版本基线；调用前必须已通过 :mod:`rvs.schema` 全量校验。"""
        with self._lock:
            for item in normalized_objects:
                if item["objectId"] in self._state["objects"]:
                    raise ObjectAlreadyExists(item["objectId"])

            timestamp = now_iso()
            new_state = copy.deepcopy(self._state)
            baselines: list[dict[str, Any]] = []
            for item in normalized_objects:
                record = {
                    "objectId": item["objectId"],
                    "name": item["name"],
                    "monitoringParameters": copy.deepcopy(item["monitoringParameters"]),
                    "resourceVersion": item["resourceVersion"],
                    "createdAt": timestamp,
                    "updatedAt": timestamp,
                }
                new_state["objects"][item["objectId"]] = record
                baselines.append(
                    {
                        "objectId": record["objectId"],
                        "name": record["name"],
                        "resourceVersion": record["resourceVersion"],
                        "summary": config_summary(record),
                    }
                )
            new_state["imports"].append(
                {
                    "batchId": batch_id or f"IMPORT-{len(new_state['imports']) + 1:04d}",
                    "timestamp": timestamp,
                    "objectIds": [item["objectId"] for item in normalized_objects],
                    "initialVersions": {
                        item["objectId"]: item["resourceVersion"] for item in normalized_objects
                    },
                }
            )
            self._commit(new_state)
            return baselines

    # ------------------------------------------------------------------ 更新裁决
    def _next_decision_id(self, state: dict[str, Any]) -> tuple[int, str]:
        seq = int(state.get("decisionSeq", 0)) + 1
        return seq, f"D-{seq:06d}"

    def apply_update(
        self,
        object_id: str,
        submitted_version: Any,
        terminal_id: str,
        config_payload: Any,
    ) -> dict[str, Any]:
        """执行一次更新裁决。

        返回 ``{"outcome": "accepted"|"conflict", ...}``。
        版本类型合法性由路由层保证（此处仍做防御性判断）。
        配置内容非法时抛 :class:`ConfigValidationError`，不产生版本变化。
        """
        with self._lock:
            current_record = self._state["objects"].get(object_id)
            if current_record is None:
                raise ObjectNotFound(object_id)

            current_version = current_record["resourceVersion"]
            timestamp = now_iso()
            seq, decision_id = self._next_decision_id(self._state)
            base_decision: dict[str, Any] = {
                "decisionId": decision_id,
                "seq": seq,
                "objectId": object_id,
                "terminalId": terminal_id or "unknown-terminal",
                "timestamp": timestamp,
                "submittedVersion": submitted_version,
                "currentVersionAtDecision": current_version,
            }

            if submitted_version != current_version:
                decision = {
                    **base_decision,
                    "verdict": "conflict",
                    "httpStatus": 409,
                    "effectiveVersion": current_version,
                    "auditId": decision_id,
                    "reason": (
                        f"提交 resourceVersion={submitted_version!r} 与当前版本 "
                        f"{current_version} 不一致，更新被拒绝"
                    ),
                }
                new_state = copy.deepcopy(self._state)
                new_state["decisionSeq"] = seq
                new_state["decisions"].append(decision)
                self._commit(new_state)
                return {
                    "outcome": "conflict",
                    "decision": copy.deepcopy(decision),
                    "currentVersion": current_version,
                    "submittedVersion": submitted_version,
                }

            normalized = normalize_update_config(config_payload, current_record)
            new_version = current_version + 1
            new_record = copy.deepcopy(current_record)
            new_record["name"] = normalized["name"]
            new_record["monitoringParameters"] = normalized["monitoringParameters"]
            new_record["resourceVersion"] = new_version
            new_record["updatedAt"] = timestamp
            summary = config_summary(new_record)

            decision = {
                **base_decision,
                "verdict": "accepted",
                "httpStatus": 200,
                "effectiveVersion": new_version,
                "reason": "resourceVersion 匹配，版本递增与内容替换已原子写回",
                "configSnapshot": {
                    "name": normalized["name"],
                    "monitoringParameters": copy.deepcopy(normalized["monitoringParameters"]),
                },
                "configFingerprint": summary["fingerprint"],
                "summary": summary,
            }

            new_state = copy.deepcopy(self._state)
            new_state["decisionSeq"] = seq
            new_state["objects"][object_id] = new_record
            new_state["decisions"].append(decision)
            self._commit(new_state)
            return {
                "outcome": "accepted",
                "decision": copy.deepcopy(decision),
                "object": copy.deepcopy(new_record),
                "summary": summary,
                "newVersion": new_version,
                "previousVersion": current_version,
            }

    def record_invalid_attempt(
        self,
        object_id: str | None,
        submitted_version: Any,
        terminal_id: str,
        reason: str,
        http_status: int = 400,
    ) -> dict[str, Any] | None:
        """把参数非法的更新尝试也记入裁决链（对象存在时），便于诊断视图完整。"""
        with self._lock:
            if object_id is None or object_id not in self._state["objects"]:
                return None
            current_version = self._state["objects"][object_id]["resourceVersion"]
            timestamp = now_iso()
            seq, decision_id = self._next_decision_id(self._state)
            decision = {
                "decisionId": decision_id,
                "seq": seq,
                "objectId": object_id,
                "terminalId": terminal_id or "unknown-terminal",
                "timestamp": timestamp,
                "submittedVersion": submitted_version,
                "currentVersionAtDecision": current_version,
                "verdict": "invalid_param",
                "httpStatus": http_status,
                "effectiveVersion": current_version,
                "reason": reason,
            }
            new_state = copy.deepcopy(self._state)
            new_state["decisionSeq"] = seq
            new_state["decisions"].append(decision)
            try:
                self._commit(new_state)
            except StoreWriteError:
                return None
            return copy.deepcopy(decision)
