"""解析原始声明并归一为统一任务模型。

职责：
1. 解析仪器能力声明、预约时段、测量文件任务清单；
2. 将 quota schema v1/v2/v3 三种方言归一为 ``QuotaSpec``（统一单位 minute、
   统一能力标识 CAP-*、统一逻辑时刻）；
3. 输出字段映射表 ``FIELD_MAPPING_ROWS`` 与跨版本差异清单（每条差异定位到
   具体统一字段、原始路径、来源 schema 版本与 revision）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .generator import RawBundle
from .model import (
    BaselineJob,
    CAPABILITY_CATALOG,
    Event,
    Instrument,
    QuotaSpec,
    Reservation,
    Task,
    UnifiedBundle,
    clock_to_logical,
    resolve_capability,
    resolve_priority,
)

WILDCARD = "*"


# ---------------------------------------------------------------------------
# 字段映射表（同时写入报告与 normalized_model.json）
# ---------------------------------------------------------------------------

FIELD_MAPPING_ROWS: list[dict[str, str]] = [
    # ---- 仪器能力声明 ----
    {"record_type": "instrument", "schema_version": "-", "schema_marker": "instrument-decl/v1",
     "raw_path": "$.declaration_id", "raw_example": "INST-MS-A",
     "unified_field": "Instrument.instrument_id", "transform": "直接映射", "description": "仪器唯一标识"},
    {"record_type": "instrument", "schema_version": "-", "schema_marker": "instrument-decl/v1",
     "raw_path": "$.device_name", "raw_example": "高分辨质谱仪 A",
     "unified_field": "Instrument.name", "transform": "直接映射", "description": "仪器名称"},
    {"record_type": "instrument", "schema_version": "-", "schema_marker": "instrument-decl/v1",
     "raw_path": "$.capability_tags[]", "raw_example": "['MS','LC-MS']",
     "unified_field": "Instrument.capabilities", "transform": "别名表归一为 CAP-* 元组",
     "description": "仪器能力覆盖集合，调度时做能力覆盖校验"},
    {"record_type": "instrument", "schema_version": "-", "schema_marker": "instrument-decl/v1",
     "raw_path": "$.parallel_slots", "raw_example": "2",
     "unified_field": "Instrument.slots", "transform": "整数映射", "description": "可并行测量槽位数"},
    # ---- 预约时段 ----
    {"record_type": "reservation", "schema_version": "-", "schema_marker": "reservation/v1",
     "raw_path": "$.reservation_id", "raw_example": "R-CHEM",
     "unified_field": "Reservation.reservation_id", "transform": "直接映射", "description": "预约归属主键"},
    {"record_type": "reservation", "schema_version": "-", "schema_marker": "reservation/v1",
     "raw_path": "$.owner / $.owner_name", "raw_example": "PI_LI / 李韶涵",
     "unified_field": "Reservation.owner_id/owner_name", "transform": "直接映射", "description": "预约归属人"},
    {"record_type": "reservation", "schema_version": "-", "schema_marker": "reservation/v1",
     "raw_path": "$.window_start / $.window_end", "raw_example": "60 / 300",
     "unified_field": "Reservation.window_start/window_end", "transform": "逻辑分钟（08:00 为 0）",
     "description": "预约时间窗"},
    # ---- 测量文件任务清单 ----
    {"record_type": "task", "schema_version": "-", "schema_marker": "measurement-task-list/v1",
     "raw_path": "$.task_id", "raw_example": "T-Q02",
     "unified_field": "Task.task_id", "transform": "直接映射", "description": "任务主键"},
    {"record_type": "task", "schema_version": "-", "schema_marker": "measurement-task-list/v1",
     "raw_path": "$.measurement_file", "raw_example": "MF-anchor-Q02.raw",
     "unified_field": "Task.file_name", "transform": "直接映射", "description": "测量文件"},
    {"record_type": "task", "schema_version": "-", "schema_marker": "measurement-task-list/v1",
     "raw_path": "$.booking_id", "raw_example": "R-CHEM",
     "unified_field": "Task.reservation_id", "transform": "直接映射并校验预约存在", "description": "预约归属闭包依据"},
    {"record_type": "task", "schema_version": "-", "schema_marker": "measurement-task-list/v1",
     "raw_path": "$.priority", "raw_example": "P1 / high / 4",
     "unified_field": "Task.priority_level", "transform": "PRIORITY_LEVELS 归一为 0..4 整数",
     "description": "优先级等级，越大越优先"},
    {"record_type": "task", "schema_version": "-", "schema_marker": "measurement-task-list/v1",
     "raw_path": "$.capability_needed", "raw_example": "NMR / 质谱 / CAP-MS",
     "unified_field": "Task.required_cap", "transform": "能力别名表归一为 CAP-*", "description": "所需仪器能力"},
    {"record_type": "task", "schema_version": "-", "schema_marker": "measurement-task-list/v1",
     "raw_path": "$.submitted_at", "raw_example": "96",
     "unified_field": "Task.submit_time", "transform": "逻辑整数分钟", "description": "提交逻辑时刻，排队等待起点"},
    {"record_type": "task", "schema_version": "-", "schema_marker": "measurement-task-list/v1",
     "raw_path": "$.estimated_minutes", "raw_example": "100",
     "unified_field": "Task.duration_min", "transform": "整数分钟，统一占用计量单位", "description": "预估占用时长与配额扣减量"},
    # ---- 配额 schema v1（遗留方言：小时 + 时钟字符串 + 单能力标签）----
    {"record_type": "quota_decl", "schema_version": "1", "schema_marker": "QUOTA/1.0-LEGACY",
     "raw_path": "$.doc_id", "raw_example": "QD-RC-R1",
     "unified_field": "QuotaSpec.doc_id", "transform": "直接映射", "description": "声明文档标识"},
    {"record_type": "quota_decl", "schema_version": "1", "schema_marker": "QUOTA/1.0-LEGACY",
     "raw_path": "$.revision", "raw_example": "1",
     "unified_field": "QuotaSpec.revision", "transform": "整数映射", "description": "预约配额版本链序号"},
    {"record_type": "quota_decl", "schema_version": "1", "schema_marker": "QUOTA/1.0-LEGACY",
     "raw_path": "$.owner_booking", "raw_example": "R-CHEM",
     "unified_field": "QuotaSpec.reservation_id", "transform": "字段改名", "description": "预约归属"},
    {"record_type": "quota_decl", "schema_version": "1", "schema_marker": "QUOTA/1.0-LEGACY",
     "raw_path": "$.effective_logical", "raw_example": "0",
     "unified_field": "QuotaSpec.effective_time", "transform": "直接映射逻辑分钟", "description": "声明生效逻辑时刻"},
    {"record_type": "quota_decl", "schema_version": "1", "schema_marker": "QUOTA/1.0-LEGACY",
     "raw_path": "$.time_range.begin_clock", "raw_example": "09:00",
     "unified_field": "QuotaSpec.window_start", "transform": "HH:MM -> 相对 08:00 的分钟（-480）",
     "description": "配额窗起点"},
    {"record_type": "quota_decl", "schema_version": "1", "schema_marker": "QUOTA/1.0-LEGACY",
     "raw_path": "$.time_range.end_clock", "raw_example": "13:00",
     "unified_field": "QuotaSpec.window_end", "transform": "HH:MM -> 相对 08:00 的分钟（-480）",
     "description": "配额窗终点"},
    {"record_type": "quota_decl", "schema_version": "1", "schema_marker": "QUOTA/1.0-LEGACY",
     "raw_path": "$.budget_hours", "raw_example": "2.0",
     "unified_field": "QuotaSpec.limit_min", "transform": "小时 × 60 四舍五入为整数分钟", "description": "配额上限（统一计量单位）"},
    {"record_type": "quota_decl", "schema_version": "1", "schema_marker": "QUOTA/1.0-LEGACY",
     "raw_path": "$.unit", "raw_example": "hour",
     "unified_field": "QuotaSpec.raw_unit / uom", "transform": "保留原始单位，统一 uom=minute", "description": "原始计量单位留痕"},
    {"record_type": "quota_decl", "schema_version": "1", "schema_marker": "QUOTA/1.0-LEGACY",
     "raw_path": "$.cap_tag", "raw_example": "NMR / *",
     "unified_field": "QuotaSpec.cap_scope", "transform": "能力别名归一；'*' 归一为空元组（全部能力）",
     "description": "配额适用能力范围"},
    # ---- 配额 schema v2（分钟 + windows 数组 + 别名能力列表）----
    {"record_type": "quota_decl", "schema_version": "2", "schema_marker": "quota-decl/v2",
     "raw_path": "$.declaration_id", "raw_example": "QD-RC-R2",
     "unified_field": "QuotaSpec.doc_id", "transform": "字段改名", "description": "声明文档标识"},
    {"record_type": "quota_decl", "schema_version": "2", "schema_marker": "quota-decl/v2",
     "raw_path": "$.version", "raw_example": "2",
     "unified_field": "QuotaSpec.revision", "transform": "字段改名", "description": "版本链序号"},
    {"record_type": "quota_decl", "schema_version": "2", "schema_marker": "quota-decl/v2",
     "raw_path": "$.booking_id", "raw_example": "R-CHEM",
     "unified_field": "QuotaSpec.reservation_id", "transform": "字段改名", "description": "预约归属"},
    {"record_type": "quota_decl", "schema_version": "2", "schema_marker": "quota-decl/v2",
     "raw_path": "$.effective_time", "raw_example": "40",
     "unified_field": "QuotaSpec.effective_time", "transform": "直接映射", "description": "生效逻辑时刻"},
    {"record_type": "quota_decl", "schema_version": "2", "schema_marker": "quota-decl/v2",
     "raw_path": "$.windows[].start_min / end_min", "raw_example": "60 / 300",
     "unified_field": "QuotaSpec.window_start/window_end", "transform": "直接映射逻辑分钟", "description": "配额时间窗"},
    {"record_type": "quota_decl", "schema_version": "2", "schema_marker": "quota-decl/v2",
     "raw_path": "$.windows[].quota_min", "raw_example": "180",
     "unified_field": "QuotaSpec.limit_min", "transform": "按 uom 系数归一为分钟（minute/min ×1）",
     "description": "配额上限"},
    {"record_type": "quota_decl", "schema_version": "2", "schema_marker": "quota-decl/v2",
     "raw_path": "$.windows[].uom", "raw_example": "minute / min",
     "unified_field": "QuotaSpec.uom", "transform": "统一归一为 'minute'", "description": "计量单位"},
    {"record_type": "quota_decl", "schema_version": "2", "schema_marker": "quota-decl/v2",
     "raw_path": "$.windows[].capabilities[]", "raw_example": "['GC','NMR']",
     "unified_field": "QuotaSpec.cap_scope", "transform": "别名归一为 CAP-*；'*' 表示全部", "description": "能力范围"},
    # ---- 配额 schema v3（驼峰字段 + 时钟窗口 + 小时金额 + 统一能力标识）----
    {"record_type": "quota_decl", "schema_version": "3", "schema_marker": "quota/v3",
     "raw_path": "$.doc_id", "raw_example": "QD-RC-R3",
     "unified_field": "QuotaSpec.doc_id", "transform": "直接映射", "description": "声明文档标识"},
    {"record_type": "quota_decl", "schema_version": "3", "schema_marker": "quota/v3",
     "raw_path": "$.revision", "raw_example": "3",
     "unified_field": "QuotaSpec.revision", "transform": "直接映射", "description": "版本链序号"},
    {"record_type": "quota_decl", "schema_version": "3", "schema_marker": "quota/v3",
     "raw_path": "$.reservationId", "raw_example": "R-CHEM",
     "unified_field": "QuotaSpec.reservation_id", "transform": "驼峰改名", "description": "预约归属"},
    {"record_type": "quota_decl", "schema_version": "3", "schema_marker": "quota/v3",
     "raw_path": "$.effectiveAt", "raw_example": "95",
     "unified_field": "QuotaSpec.effective_time", "transform": "驼峰改名 + 逻辑分钟", "description": "生效逻辑时刻"},
    {"record_type": "quota_decl", "schema_version": "3", "schema_marker": "quota/v3",
     "raw_path": "$.allocations[].window[0] / [1]", "raw_example": "['09:00','13:00']",
     "unified_field": "QuotaSpec.window_start/window_end", "transform": "时钟字符串 -> 逻辑分钟", "description": "配额时间窗"},
    {"record_type": "quota_decl", "schema_version": "3", "schema_marker": "quota/v3",
     "raw_path": "$.allocations[].amount", "raw_example": "6.0",
     "unified_field": "QuotaSpec.limit_min", "transform": "小时 × 60 -> 360 分钟", "description": "配额上限"},
    {"record_type": "quota_decl", "schema_version": "3", "schema_marker": "quota/v3",
     "raw_path": "$.allocations[].unit", "raw_example": "hour",
     "unified_field": "QuotaSpec.raw_unit/uom", "transform": "留痕原始单位，统一 uom=minute", "description": "计量单位"},
    {"record_type": "quota_decl", "schema_version": "3", "schema_marker": "quota/v3",
     "raw_path": "$.allocations[].capabilityScope[]", "raw_example": "['CAP-NMR']",
     "unified_field": "QuotaSpec.cap_scope", "transform": "CAP-* 直通，兼容别名", "description": "能力范围"},
]


@dataclass
class NormalizationResult:
    bundle: UnifiedBundle
    field_mappings: list[dict[str, str]] = field(default_factory=list)
    diffs: list[dict[str, Any]] = field(default_factory=list)
    capability_crosswalk: list[dict[str, Any]] = field(default_factory=list)
    parse_notes: list[str] = field(default_factory=list)


def _unit_factor(unit: str) -> int:
    text = str(unit or "minute").strip().lower()
    if text in ("minute", "minutes", "min", "m"):
        return 1
    if text in ("hour", "hours", "hr", "h"):
        return 60
    raise ValueError(f"未知配额单位: {unit!r}")


def _resolve_scope(raw_scope: Any) -> tuple[str, ...]:
    if raw_scope is None:
        return ()
    if isinstance(raw_scope, str):
        items = [raw_scope]
    else:
        items = list(raw_scope)
    caps: list[str] = []
    for item in items:
        text = str(item).strip()
        if text == WILDCARD or text == "*" or text.upper() == "ALL":
            continue
        cap = resolve_capability(text)
        if cap not in caps:
            caps.append(cap)
    return tuple(caps)


def _schema_version(doc: dict[str, Any]) -> int:
    if "schema_version" in doc:
        return int(doc["schema_version"])
    marker = str(doc.get("schema", ""))
    if "v3" in marker or marker.endswith("/3"):
        return 3
    if "v2" in marker or marker.endswith("/2"):
        return 2
    return 1


def _schema_marker(doc: dict[str, Any], version: int) -> str:
    marker = doc.get("schema")
    if marker:
        return str(marker)
    return {1: "quota-v1", 2: "quota-decl/v2", 3: "quota/v3"}[version]


def _doc_identity(doc: dict[str, Any]) -> tuple[str, int, str, int]:
    """返回 (doc_id, revision, reservation_id, effective_time)。"""
    doc_id = str(doc.get("doc_id") or doc.get("declaration_id"))
    revision = int(doc.get("revision", doc.get("version", 1)))
    reservation_id = str(doc.get("owner_booking") or doc.get("booking_id") or doc.get("reservationId"))
    if "effective_logical" in doc:
        effective = int(doc["effective_logical"])
    elif "effective_time" in doc:
        effective = int(doc["effective_time"])
    else:
        effective = int(doc["effectiveAt"])
    return doc_id, revision, reservation_id, effective


def parse_quota_doc(doc: dict[str, Any]) -> list[QuotaSpec]:
    """把一份任意 schema 版本的配额声明解析为若干归一 QuotaSpec。"""
    version = _schema_version(doc)
    marker = _schema_marker(doc, version)
    doc_id, revision, reservation_id, effective = _doc_identity(doc)
    specs: list[QuotaSpec] = []

    if version == 1:
        window = doc["time_range"]
        ws = clock_to_logical(window["begin_clock"])
        we = clock_to_logical(window["end_clock"])
        raw_amount = float(doc["budget_hours"])
        raw_unit = str(doc.get("unit", "hour"))
        limit = int(round(raw_amount * _unit_factor(raw_unit)))
        scope = _resolve_scope(doc.get("cap_tag"))
        specs.append(QuotaSpec(
            spec_id=f"{doc_id}#W1", doc_id=doc_id, reservation_id=reservation_id,
            window_id="W1", window_start=ws, window_end=we, limit_min=limit, uom="minute",
            cap_scope=scope, schema_version=version, schema_marker=marker, revision=revision,
            effective_time=effective, raw_amount=raw_amount, raw_unit=raw_unit,
            raw_paths={
                "reservation_id": "$.owner_booking",
                "effective_time": "$.effective_logical",
                "window_start": "$.time_range.begin_clock",
                "window_end": "$.time_range.end_clock",
                "limit_min": "$.budget_hours",
                "cap_scope": "$.cap_tag",
            },
        ))
    elif version == 2:
        for idx, win in enumerate(doc.get("windows", []), start=1):
            raw_amount = float(win["quota_min"])
            raw_unit = str(win.get("uom", "minute"))
            limit = int(round(raw_amount * _unit_factor(raw_unit)))
            scope = _resolve_scope(win.get("capabilities"))
            specs.append(QuotaSpec(
                spec_id=f"{doc_id}#W{idx}", doc_id=doc_id, reservation_id=reservation_id,
                window_id=f"W{idx}", window_start=int(win["start_min"]), window_end=int(win["end_min"]),
                limit_min=limit, uom="minute", cap_scope=scope, schema_version=version,
                schema_marker=marker, revision=revision, effective_time=effective,
                raw_amount=raw_amount, raw_unit=raw_unit,
                raw_paths={
                    "reservation_id": "$.booking_id",
                    "effective_time": "$.effective_time",
                    "window_start": f"$.windows[{idx - 1}].start_min",
                    "window_end": f"$.windows[{idx - 1}].end_min",
                    "limit_min": f"$.windows[{idx - 1}].quota_min",
                    "cap_scope": f"$.windows[{idx - 1}].capabilities",
                },
            ))
    elif version == 3:
        for idx, alloc in enumerate(doc.get("allocations", []), start=1):
            window = alloc["window"]
            ws = clock_to_logical(window[0])
            we = clock_to_logical(window[1])
            raw_amount = float(alloc["amount"])
            raw_unit = str(alloc.get("unit", "hour"))
            limit = int(round(raw_amount * _unit_factor(raw_unit)))
            scope = _resolve_scope(alloc.get("capabilityScope"))
            specs.append(QuotaSpec(
                spec_id=f"{doc_id}#W{idx}", doc_id=doc_id, reservation_id=reservation_id,
                window_id=f"W{idx}", window_start=ws, window_end=we, limit_min=limit, uom="minute",
                cap_scope=scope, schema_version=version, schema_marker=marker, revision=revision,
                effective_time=effective, raw_amount=raw_amount, raw_unit=raw_unit,
                raw_paths={
                    "reservation_id": "$.reservationId",
                    "effective_time": "$.effectiveAt",
                    "window_start": f"$.allocations[{idx - 1}].window[0]",
                    "window_end": f"$.allocations[{idx - 1}].window[1]",
                    "limit_min": f"$.allocations[{idx - 1}].amount",
                    "cap_scope": f"$.allocations[{idx - 1}].capabilityScope",
                },
            ))
    else:  # pragma: no cover - 防御
        raise ValueError(f"不支持的配额 schema 版本: {version}")
    return specs


_DIFF_FIELD_LABELS = {
    "schema_dialect": "配额 schema 方言",
    "schema_version": "schema 版本号",
    "revision": "声明版本号",
    "effective_time": "生效逻辑时刻",
    "window_start": "时间窗起点",
    "window_end": "时间窗终点",
    "limit_min": "配额上限（分钟）",
    "cap_scope": "能力范围",
    "uom": "计量单位",
}


def _scope_value(scope: tuple[str, ...]) -> str:
    return ",".join(scope) if scope else "*（全部能力）"


def build_cross_version_diffs(docs: list[dict[str, Any]], specs: list[QuotaSpec]) -> list[dict[str, Any]]:
    """按预约版本链逐对比较相邻 revision 的归一配额，产出字段级差异清单。"""
    specs_by_doc: dict[str, list[QuotaSpec]] = {}
    for spec in specs:
        specs_by_doc.setdefault(spec.doc_id, []).append(spec)

    docs_by_resv: dict[str, list[dict[str, Any]]] = {}
    for doc in docs:
        _, _, resv, _ = _doc_identity(doc)
        docs_by_resv.setdefault(resv, []).append(doc)

    diffs: list[dict[str, Any]] = []
    diff_seq = 0
    for resv in sorted(docs_by_resv):
        chain = sorted(docs_by_resv[resv], key=lambda d: (_doc_identity(d)[1], _doc_identity(d)[3],
                                                          _doc_identity(d)[0]))
        for prev_doc, cur_doc in zip(chain, chain[1:]):
            prev_id, prev_rev, _, prev_eff = _doc_identity(prev_doc)
            cur_id, cur_rev, _, cur_eff = _doc_identity(cur_doc)
            prev_marker = _schema_marker(prev_doc, _schema_version(prev_doc))
            cur_marker = _schema_marker(cur_doc, _schema_version(cur_doc))
            prev_specs = sorted(specs_by_doc.get(prev_id, []), key=lambda s: s.window_id)
            cur_specs = sorted(specs_by_doc.get(cur_id, []), key=lambda s: s.window_id)
            for win_idx, (old, new) in enumerate(zip(prev_specs, cur_specs), start=1):
                window_id = new.window_id or f"W{win_idx}"
                comparisons: list[tuple[str, Any, Any, str, str]] = [
                    ("schema_dialect", prev_marker, cur_marker,
                     "$.schema", "$.schema"),
                    ("schema_version", old.schema_version, new.schema_version,
                     "$.schema_version", "$.schema_version"),
                    ("revision", old.revision, new.revision,
                     _raw_revision_path(prev_doc), _raw_revision_path(cur_doc)),
                    ("effective_time", old.effective_time, new.effective_time,
                     _raw_effective_path(prev_doc), _raw_effective_path(cur_doc)),
                    ("window_start", old.window_start, new.window_start,
                     old.raw_paths.get("window_start", "?"), new.raw_paths.get("window_start", "?")),
                    ("window_end", old.window_end, new.window_end,
                     old.raw_paths.get("window_end", "?"), new.raw_paths.get("window_end", "?")),
                    ("limit_min", old.limit_min, new.limit_min,
                     old.raw_paths.get("limit_min", "?"), new.raw_paths.get("limit_min", "?")),
                    ("cap_scope", _scope_value(old.cap_scope), _scope_value(new.cap_scope),
                     old.raw_paths.get("cap_scope", "?"), new.raw_paths.get("cap_scope", "?")),
                    ("uom", old.uom, new.uom, "$.unit/uom", "$.unit/uom"),
                ]
                for field, old_val, new_val, old_path, new_path in comparisons:
                    if old_val == new_val:
                        continue
                    if field == "schema_dialect":
                        change_type = "schema_migration"
                    elif field == "limit_min":
                        change_type = "quota_value_change"
                    elif field == "cap_scope":
                        change_type = "scope_change"
                    elif field in ("window_start", "window_end"):
                        change_type = "window_change"
                    elif field in ("revision", "effective_time"):
                        change_type = "version_bump"
                    else:
                        change_type = "field_change"
                    diff_seq += 1
                    diffs.append({
                        "diff_id": f"DIFF-{diff_seq:03d}",
                        "reservation_id": resv,
                        "window_id": window_id,
                        "location": f"{resv}.{window_id}.{field}",
                        "field": field,
                        "field_label": _DIFF_FIELD_LABELS.get(field, field),
                        "change_type": change_type,
                        "from_version": {
                            "schema_version": old.schema_version if hasattr(old, "schema_version") else _schema_version(prev_doc),
                            "schema_marker": prev_marker,
                            "revision": prev_rev,
                            "doc_id": prev_id,
                            "raw_path": old_path,
                            "normalized_value": old_val,
                        },
                        "to_version": {
                            "schema_version": new.schema_version if hasattr(new, "schema_version") else _schema_version(cur_doc),
                            "schema_marker": cur_marker,
                            "revision": cur_rev,
                            "doc_id": cur_id,
                            "raw_path": new_path,
                            "normalized_value": new_val,
                        },
                    })
    return diffs


def _raw_revision_path(doc: dict[str, Any]) -> str:
    return "$.revision" if "revision" in doc else "$.version"


def _raw_effective_path(doc: dict[str, Any]) -> str:
    if "effective_logical" in doc:
        return "$.effective_logical"
    if "effective_time" in doc:
        return "$.effective_time"
    return "$.effectiveAt"


def normalize_raw(raw: RawBundle | dict[str, Any]) -> NormalizationResult:
    """把生成器产出的原始包解析为 :class:`UnifiedBundle` 与核对产物。"""
    if isinstance(raw, RawBundle):
        raw_dict = raw.to_dict()
        seed = raw.seed
    else:
        raw_dict = raw
        seed = int(raw_dict.get("seed", 0))

    notes: list[str] = []

    # 基线占用 -> 每仪器初始忙槽数
    baseline_jobs = [
        BaselineJob(
            job_id=str(job["job_id"]),
            instrument_id=str(job["instrument_id"]),
            slots=int(job.get("slots", 1)),
            complete_time=int(job["complete_time"]),
        )
        for job in raw_dict.get("baseline_jobs", [])
    ]
    initial_busy: dict[str, int] = {}
    for job in baseline_jobs:
        initial_busy[job.instrument_id] = initial_busy.get(job.instrument_id, 0) + job.slots

    instruments: list[Instrument] = []
    for item in raw_dict.get("instrument_declarations", []):
        raw_tags = tuple(str(tag) for tag in item.get("capability_tags", []))
        caps: list[str] = []
        for tag in raw_tags:
            cap = resolve_capability(tag)
            if cap not in caps:
                caps.append(cap)
        iid = str(item["declaration_id"])
        slots = int(item["parallel_slots"])
        busy = int(item.get("initial_busy", initial_busy.get(iid, 0)))
        if busy > slots:
            notes.append(f"警告：仪器 {iid} 初始占用 {busy} 超过槽位 {slots}")
        instruments.append(Instrument(
            instrument_id=iid,
            name=str(item.get("device_name", iid)),
            capabilities=tuple(caps),
            slots=slots,
            initial_busy=busy,
            raw_capability_tags=raw_tags,
            source_schema=str(item.get("declaration_schema", "instrument-decl/v1")),
        ))

    reservations: list[Reservation] = [
        Reservation(
            reservation_id=str(item["reservation_id"]),
            owner_id=str(item.get("owner", "")),
            owner_name=str(item.get("owner_name", "")),
            window_start=int(item["window_start"]),
            window_end=int(item["window_end"]),
            window_label=str(item.get("window_label", "")),
            source_schema=str(item.get("schema", "reservation/v1")),
        )
        for item in raw_dict.get("reservations", [])
    ]
    resv_ids = {r.reservation_id for r in reservations}

    tasks: list[Task] = []
    for item in raw_dict.get("task_list", []):
        resv_id = str(item["booking_id"])
        if resv_id not in resv_ids:
            raise ValueError(f"任务 {item['task_id']} 引用了未知预约 {resv_id}")
        cap = resolve_capability(str(item["capability_needed"]))
        level = resolve_priority(item["priority"])
        tasks.append(Task(
            task_id=str(item["task_id"]),
            file_name=str(item.get("measurement_file", item["task_id"])),
            reservation_id=resv_id,
            priority_raw=str(item["priority"]),
            priority_level=level,
            cap_raw=str(item["capability_needed"]),
            required_cap=cap,
            submit_time=int(item["submitted_at"]),
            duration_min=int(item["estimated_minutes"]),
            source_schema=str(item.get("source", "measurement-task-list/v1")),
        ))
    tasks.sort(key=lambda t: (t.submit_time, t.task_id))

    quota_docs = list(raw_dict.get("quota_declarations", []))
    quota_specs: list[QuotaSpec] = []
    for doc in quota_docs:
        quota_specs.extend(parse_quota_doc(doc))
    quota_specs.sort(key=lambda s: (s.effective_time, s.reservation_id, s.revision, s.window_id))

    diffs = build_cross_version_diffs(quota_docs, quota_specs)

    events: list[Event] = []
    for ev in raw_dict.get("event_stream", []):
        events.append(Event(
            seq=int(ev.get("seq", len(events))),
            time=int(ev["time"]),
            kind=str(ev["kind"]),
            data=dict(ev.get("data", {})),
        ))
    events.sort(key=lambda e: (e.time, _phase(e.kind), e.seq))

    capability_crosswalk = [
        {"unified_capability": cap_id, "name_zh": info["name_zh"], "raw_aliases": info["aliases"]}
        for cap_id, info in sorted(CAPABILITY_CATALOG.items())
    ]

    bundle = UnifiedBundle(
        seed=seed,
        instruments=instruments,
        reservations=reservations,
        tasks=tasks,
        quota_specs=quota_specs,
        events=events,
        baseline_jobs=baseline_jobs,
        raw_docs=quota_docs,
        generator_meta=dict(raw_dict.get("meta", {})),
    )
    return NormalizationResult(
        bundle=bundle,
        field_mappings=[dict(row) for row in FIELD_MAPPING_ROWS],
        diffs=diffs,
        capability_crosswalk=capability_crosswalk,
        parse_notes=notes,
    )


def _phase(kind: str) -> int:
    from .model import event_phase
    return event_phase(kind)
