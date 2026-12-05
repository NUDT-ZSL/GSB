"""原始记录解析与逐条校验。

输入为确定性生成器产出的原始字典序列，或 `--input-dir` 下的 JSON 文件。
所有非法记录都会产生一条 Rejection 并被跳过，不影响其他批次实例。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from .model import (
    BatchManifest,
    MaterialItem,
    ParsedDataset,
    Rejection,
    SignalEvent,
    SupplementRecord,
    ReasonCode,
)

COMMON_EVENT_FIELDS = ("event_id", "terminal_id", "batch_no", "logical_time")
SIGN_REQUIRED_FIELDS = ("signer", "handover_point")
RECEIPT_REQUIRED_FIELDS = ("transaction_id",)
MANIFEST_REQUIRED_FIELDS = ("terminal_id", "batch_no", "created_logical_time")
SUPPLEMENT_REQUIRED_FIELDS = ("supplement_id", "terminal_id", "batch_no", "logical_time")


def parse_logical_time(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("逻辑时刻不能是布尔值")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    if isinstance(value, float) and value.is_integer():
        return int(value)
    raise ValueError(f"无法解析为整数逻辑时刻: {value!r}")


def _as_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _parse_material(item: Any, source: str, index: int, rejections: list[Rejection]) -> Optional[MaterialItem]:
    if not isinstance(item, dict):
        rejections.append(
            Rejection(source, index, ReasonCode.INVALID_MATERIAL.value, "资料项不是对象", None)
        )
        return None
    item_id = _as_str(item.get("item_id"))
    kind = _as_str(item.get("kind"))
    if not item_id or not kind:
        rejections.append(
            Rejection(
                source,
                index,
                ReasonCode.INVALID_MATERIAL.value,
                f"资料项缺少 item_id/kind: {item!r}",
                item_id=item_id,
            )
        )
        return None
    resources = item.get("resource_ids") or []
    if not isinstance(resources, list):
        resources = []
    return MaterialItem(
        item_id=item_id,
        kind=kind,
        name=_as_str(item.get("name")) or item_id,
        mileage=_as_str(item.get("mileage")) or "",
        resource_ids=[str(r) for r in resources],
        location=_as_str(item.get("location")) or "",
    )


def parse_dataset(raw: dict[str, Any], seed: Optional[int] = None) -> ParsedDataset:
    rejections: list[Rejection] = []
    manifests: dict[str, BatchManifest] = {}

    for index, record in enumerate(raw.get("manifest_records", []) or []):
        source = "manifest_records"
        if not isinstance(record, dict):
            rejections.append(Rejection(source, index, ReasonCode.BAD_RECORD.value, "清单记录不是 JSON 对象"))
            continue
        manifest_id = _as_str(record.get("manifest_id"))
        missing = [field for field in MANIFEST_REQUIRED_FIELDS if _as_str(record.get(field)) is None]
        if missing:
            rejections.append(
                Rejection(
                    source, index, ReasonCode.MISSING_REQUIRED_FIELD.value,
                    f"资料清单缺少必备字段: {', '.join(missing)}",
                    event_id=manifest_id,
                    terminal_id=_as_str(record.get("terminal_id")),
                    batch_no=_as_str(record.get("batch_no")),
                )
            )
            continue
        try:
            created_time = parse_logical_time(record.get("created_logical_time"))
        except ValueError as exc:
            rejections.append(
                Rejection(
                    source, index, ReasonCode.INVALID_LOGICAL_TIME.value, str(exc),
                    event_id=manifest_id,
                    terminal_id=_as_str(record.get("terminal_id")),
                    batch_no=_as_str(record.get("batch_no")),
                    logical_time=record.get("created_logical_time"),
                )
            )
            continue
        terminal_id = str(record["terminal_id"])
        batch_no = str(record["batch_no"])
        uid = f"{terminal_id}/{batch_no}"
        if uid in manifests:
            rejections.append(
                Rejection(
                    source, index, ReasonCode.DUPLICATE_MANIFEST.value,
                    f"批次实例键 {uid} 的资料清单重复，保留首条",
                    event_id=manifest_id, terminal_id=terminal_id, batch_no=batch_no,
                    logical_time=created_time,
                )
            )
            continue
        materials: list[MaterialItem] = []
        for material_index, material in enumerate(record.get("materials", []) or []):
            parsed = _parse_material(material, f"{source}:{uid}", material_index, rejections)
            if parsed is not None:
                materials.append(parsed)
        depends_on = [str(dep) for dep in (record.get("depends_on") or []) if _as_str(dep)]
        manifests[uid] = BatchManifest(
            terminal_id=terminal_id,
            batch_no=batch_no,
            batch_title=_as_str(record.get("batch_title")) or uid,
            created_logical_time=created_time,
            handover_point=_as_str(record.get("handover_point")) or "未指定交接点",
            materials=materials,
            depends_on=depends_on,
            manifest_id=manifest_id,
        )

    seen_event_ids: set[str] = set()
    last_time: dict[tuple[str, str], int] = {}
    sign_events: list[SignalEvent] = []
    receipt_events: list[SignalEvent] = []

    def parse_event_sequence(records: Any, kind: str, source: str, required: tuple[str, ...]) -> list[SignalEvent]:
        accepted: list[SignalEvent] = []
        for index, record in enumerate(records or []):
            if not isinstance(record, dict):
                rejections.append(Rejection(source, index, ReasonCode.BAD_RECORD.value, "事件记录不是 JSON 对象"))
                continue
            event_id = _as_str(record.get("event_id"))
            terminal_id = _as_str(record.get("terminal_id"))
            batch_no = _as_str(record.get("batch_no"))
            raw_time = record.get("logical_time")

            missing_common = [field for field in COMMON_EVENT_FIELDS if _as_str(record.get(field)) is None]
            if missing_common:
                rejections.append(
                    Rejection(
                        source, index, ReasonCode.MISSING_REQUIRED_FIELD.value,
                        f"事件缺少必备字段: {', '.join(missing_common)}",
                        event_id=event_id, terminal_id=terminal_id, batch_no=batch_no, logical_time=raw_time,
                    )
                )
                continue
            assert terminal_id is not None and batch_no is not None

            try:
                logical_time = parse_logical_time(raw_time)
            except ValueError as exc:
                rejections.append(
                    Rejection(
                        source, index, ReasonCode.INVALID_LOGICAL_TIME.value, str(exc),
                        event_id=event_id, terminal_id=terminal_id, batch_no=batch_no, logical_time=raw_time,
                    )
                )
                continue

            if event_id is not None and event_id in seen_event_ids:
                rejections.append(
                    Rejection(
                        source, index, ReasonCode.DUPLICATE_EVENT_ID.value,
                        f"事件标识 {event_id} 在事件序列中重复，该条跳过",
                        event_id=event_id, terminal_id=terminal_id, batch_no=batch_no, logical_time=logical_time,
                    )
                )
                continue
            if event_id is not None:
                seen_event_ids.add(event_id)

            uid = f"{terminal_id}/{batch_no}"
            if uid not in manifests:
                same_batch = [m for m in manifests.values() if m.batch_no == batch_no]
                if same_batch:
                    owned = same_batch[0]
                    reason_code = ReasonCode.TERMINAL_BATCH_MISMATCH.value
                    reason = (
                        f"批次号 {batch_no} 归属终端 {owned.terminal_id}，"
                        f"事件却标注终端 {terminal_id}，终端-批次归属非法"
                    )
                else:
                    reason_code = ReasonCode.UNKNOWN_BATCH_OWNERSHIP.value
                    reason = f"事件归属批次 {uid} 不存在于资料清单，拒收并跳过"
                rejections.append(
                    Rejection(
                        source, index, reason_code, reason,
                        event_id=event_id, terminal_id=terminal_id, batch_no=batch_no,
                        logical_time=logical_time,
                    )
                )
                continue

            missing_kind = [field for field in required if _as_str(record.get(field)) is None]
            if missing_kind:
                rejections.append(
                    Rejection(
                        source, index, ReasonCode.MISSING_REQUIRED_FIELD.value,
                        f"{'回执' if kind == 'RECEIPT' else '签署'}事件缺少必备字段: {', '.join(missing_kind)}",
                        event_id=event_id, terminal_id=terminal_id, batch_no=batch_no, logical_time=logical_time,
                    )
                )
                continue

            channel = (uid, kind)
            previous = last_time.get(channel)
            if previous is not None and logical_time <= previous:
                if logical_time == previous:
                    code = ReasonCode.DUPLICATE_LOGICAL_TIME.value
                    reason = (
                        f"同一批次同一信号通道逻辑时刻重复: {logical_time} "
                        f"（上一接受事件时刻 {previous}）"
                    )
                else:
                    code = ReasonCode.NON_MONOTONIC_LOGICAL_TIME.value
                    reason = (
                        f"事件逻辑时刻 {logical_time} 早于同通道上一接受事件时刻 {previous}，"
                        "破坏序列单调性"
                    )
                rejections.append(
                    Rejection(
                        source, index, code, reason,
                        event_id=event_id, terminal_id=terminal_id, batch_no=batch_no,
                        logical_time=logical_time,
                    )
                )
                continue
            last_time[channel] = logical_time

            if kind == "SIGN":
                source_party = f"资料员 {record.get('signer')} @ {record.get('handover_point')}"
            else:
                source_party = str(record.get("source_gateway") or f"上传网关/{terminal_id}")
            arrival = record.get("arrival_seq")
            arrival_seq = arrival if isinstance(arrival, int) and not isinstance(arrival, bool) else None
            accepted.append(
                SignalEvent(
                    event_id=event_id or f"{kind}-{uid}-{index}",
                    kind=kind,
                    terminal_id=terminal_id,
                    batch_no=batch_no,
                    logical_time=logical_time,
                    source_party=source_party,
                    payload=dict(record),
                    arrival_seq=arrival_seq,
                )
            )
        return accepted

    sign_events = parse_event_sequence(raw.get("sign_records", []), "SIGN", "sign_records", SIGN_REQUIRED_FIELDS)
    receipt_events = parse_event_sequence(
        raw.get("receipt_records", []), "RECEIPT", "receipt_records", RECEIPT_REQUIRED_FIELDS
    )

    supplements: list[SupplementRecord] = []
    seen_supplement_ids: set[str] = set()
    for index, record in enumerate(raw.get("supplement_records", []) or []):
        source = "supplement_records"
        if not isinstance(record, dict):
            rejections.append(Rejection(source, index, ReasonCode.BAD_RECORD.value, "补传记录不是 JSON 对象"))
            continue
        supplement_id = _as_str(record.get("supplement_id"))
        terminal_id = _as_str(record.get("terminal_id"))
        batch_no = _as_str(record.get("batch_no"))
        raw_time = record.get("logical_time")
        missing = [field for field in SUPPLEMENT_REQUIRED_FIELDS if _as_str(record.get(field)) is None]
        if missing:
            rejections.append(
                Rejection(
                    source, index, ReasonCode.MISSING_REQUIRED_FIELD.value,
                    f"补传记录缺少必备字段: {', '.join(missing)}",
                    event_id=supplement_id, terminal_id=terminal_id, batch_no=batch_no, logical_time=raw_time,
                )
            )
            continue
        assert terminal_id is not None and batch_no is not None
        try:
            logical_time = parse_logical_time(raw_time)
        except ValueError as exc:
            rejections.append(
                Rejection(
                    source, index, ReasonCode.INVALID_LOGICAL_TIME.value, str(exc),
                    event_id=supplement_id, terminal_id=terminal_id, batch_no=batch_no, logical_time=raw_time,
                )
            )
            continue
        uid = f"{terminal_id}/{batch_no}"
        if uid not in manifests:
            rejections.append(
                Rejection(
                    source, index, ReasonCode.UNKNOWN_BATCH_OWNERSHIP.value,
                    f"补传记录归属批次 {uid} 不存在于资料清单",
                    event_id=supplement_id, terminal_id=terminal_id, batch_no=batch_no,
                    logical_time=logical_time,
                )
            )
            continue
        if supplement_id and supplement_id in seen_supplement_ids:
            rejections.append(
                Rejection(
                    source, index, ReasonCode.DUPLICATE_EVENT_ID.value,
                    f"补传标识 {supplement_id} 重复",
                    event_id=supplement_id, terminal_id=terminal_id, batch_no=batch_no, logical_time=logical_time,
                )
            )
            continue
        if supplement_id:
            seen_supplement_ids.add(supplement_id)
        items: list[MaterialItem] = []
        for material_index, material in enumerate(record.get("items", []) or []):
            parsed = _parse_material(material, f"{source}:{supplement_id}", material_index, rejections)
            if parsed is not None:
                items.append(parsed)
        resources = record.get("updated_resource_ids") or []
        if not isinstance(resources, list):
            resources = []
        arrival = record.get("arrival_seq")
        supplements.append(
            SupplementRecord(
                supplement_id=supplement_id or f"SUP-{uid}-{index}",
                terminal_id=terminal_id,
                batch_no=batch_no,
                logical_time=logical_time,
                source_party=_as_str(record.get("source_party")) or f"补传通道/{terminal_id}",
                items=items,
                updated_resource_ids=[str(r) for r in resources],
                note=_as_str(record.get("note")) or "",
                arrival_seq=arrival if isinstance(arrival, int) and not isinstance(arrival, bool) else None,
            )
        )

    observed_times = [event.logical_time for event in sign_events + receipt_events]
    observed_times.extend(sup.logical_time for sup in supplements)
    if observed_times:
        horizon = max(observed_times)
    elif manifests:
        horizon = max(manifest.created_logical_time for manifest in manifests.values())
    else:
        horizon = 0

    meta = dict(raw.get("meta") or {})
    config = {
        "seed": seed if seed is not None else meta.get("seed"),
        "batch_count": meta.get("batch_count", len(manifests)),
        "timeout_limit": meta.get("timeout_limit"),
    }
    return ParsedDataset(
        manifests=manifests,
        sign_events=sign_events,
        receipt_events=receipt_events,
        supplements=supplements,
        rejections=rejections,
        horizon=horizon,
        seed=config["seed"],
        config=config,
        meta=meta,
        ground_truth=raw.get("ground_truth"),
        raw=raw,
    )


_FILE_MAP = {
    "manifests.json": "manifest_records",
    "manifest_records.json": "manifest_records",
    "sign_events.json": "sign_records",
    "sign_records.json": "sign_records",
    "receipt_events.json": "receipt_records",
    "receipt_records.json": "receipt_records",
    "supplement_records.json": "supplement_records",
    "supplements.json": "supplement_records",
    "dependency_edges.json": "dependency_edges",
}


def load_input_dir(path: str | Path) -> tuple[dict[str, Any], Optional[dict[str, Any]]]:
    directory = Path(path)
    if not directory.is_dir():
        raise FileNotFoundError(f"输入目录不存在: {directory}")
    raw: dict[str, Any] = {"format": "input-dir/v1", "meta": {"input_dir": str(directory)}}
    for filename, key in _FILE_MAP.items():
        file_path = directory / filename
        if not file_path.exists():
            continue
        with file_path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
        if isinstance(payload, list):
            raw[key] = payload
        elif isinstance(payload, dict):
            raw[key] = payload.get(key, payload.get("records", payload))
    truth: Optional[dict[str, Any]] = None
    truth_path = directory / "ground_truth.json"
    if truth_path.exists():
        with truth_path.open("r", encoding="utf-8") as handle:
            truth = json.load(handle)
        raw["ground_truth"] = truth
    return raw, truth
