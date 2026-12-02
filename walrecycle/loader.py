"""样本场景加载、结构校验与段—LSN 覆盖视图构建。"""

import json
import os

from .constants import (
    ERROR_CHECKPOINT_OUTSIDE,
    ERROR_CHECKPOINT_SEGNO_MISMATCH,
    ERROR_DUPLICATE_SEGNO,
    ERROR_INVALID_LSN,
    ERROR_OVERLAP,
    ERROR_SCHEMA,
    ERROR_START_GT_END,
    ERROR_WINDOW_BELOW_EARLIEST,
    ValidationError,
)
from .lsnutil import is_int

SCENARIO_FILES = (
    "wal_segments.json",
    "checkpoints.json",
    "replicas.json",
    "recovery_window.json",
)


def _load_json(path, errors):
    if not os.path.isfile(path):
        errors.append(
            {"code": ERROR_SCHEMA, "message": f"缺少必需输入文件: {os.path.basename(path)}"}
        )
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (json.JSONDecodeError, OSError) as exc:
        errors.append(
            {"code": ERROR_SCHEMA, "message": f"{os.path.basename(path)} 无法解析: {exc}"}
        )
        return None


def _require(obj, field, expected_type, errors, where):
    if not isinstance(obj, dict) or field not in obj:
        errors.append(
            {"code": ERROR_SCHEMA, "message": f"{where} 缺少字段 {field}"}
        )
        return False
    value = obj[field]
    if expected_type is int:
        if not is_int(value):
            errors.append(
                {"code": ERROR_SCHEMA, "message": f"{where}.{field} 必须为整数"}
            )
            return False
    elif not isinstance(value, expected_type):
        errors.append(
            {"code": ERROR_SCHEMA, "message": f"{where}.{field} 类型不合法"}
        )
        return False
    return True


def _check_lsn(value, errors, where):
    if value is None:
        return True
    if not is_int(value) or value < 0:
        errors.append(
            {"code": ERROR_INVALID_LSN, "message": f"{where} LSN 非法: {value!r}"}
        )
        return False
    return True


def load_raw(scenario_dir):
    """读取并做最基础的 JSON/schema 校验，返回 (raw, errors)。"""
    errors = []
    raw = {}
    for name in SCENARIO_FILES:
        raw[name.replace(".json", "")] = _load_json(os.path.join(scenario_dir, name), errors)
    manifest_path = os.path.join(scenario_dir, "manifest.json")
    raw["manifest"] = _load_json(manifest_path, errors) if os.path.isfile(manifest_path) else {}
    return raw, errors


def validate(raw):
    """执行全部结构校验，成功返回规整后的场景对象，失败抛 ValidationError。"""
    errors = []
    segments_raw = raw.get("wal_segments")
    checkpoints_raw = raw.get("checkpoints")
    replicas_raw = raw.get("replicas")
    window_raw = raw.get("recovery_window")

    if not isinstance(segments_raw, list) or not isinstance(checkpoints_raw, list) or not isinstance(
        replicas_raw, list
    ) or not isinstance(window_raw, dict):
        raise ValidationError(
            [{"code": ERROR_SCHEMA, "message": "顶层输入结构不合法（应为固定 schema 的 JSON）"}]
        )

    segments = []
    for index, item in enumerate(segments_raw):
        where = f"wal_segments[{index}]"
        ok = (
            _require(item, "segno", int, errors, where)
            and _require(item, "start_lsn", int, errors, where)
            and _require(item, "end_lsn", int, errors, where)
        )
        if not ok:
            continue
        if not isinstance(item.get("archived"), bool):
            errors.append({"code": ERROR_SCHEMA, "message": f"{where}.archived 必须为布尔值"})
        _check_lsn(item["start_lsn"], errors, where + ".start_lsn")
        _check_lsn(item["end_lsn"], errors, where + ".end_lsn")
        segments.append(
            {
                "segno": item["segno"],
                "start_lsn": item["start_lsn"],
                "end_lsn": item["end_lsn"],
                "archived": bool(item.get("archived", False)),
                "archived_at": item.get("archived_at"),
            }
        )

    # E1005 段号重复
    seen = set()
    for seg in segments:
        if seg["segno"] in seen:
            errors.append(
                {"code": ERROR_DUPLICATE_SEGNO, "message": f"段号重复: {seg['segno']}"}
            )
        seen.add(seg["segno"])

    # E1001 起始 > 结束
    for seg in segments:
        if seg["start_lsn"] > seg["end_lsn"]:
            errors.append(
                {
                    "code": ERROR_START_GT_END,
                    "message": (
                        f"段 {seg['segno']} 起始 LSN {seg['start_lsn']} "
                        f"大于结束 LSN {seg['end_lsn']}"
                    ),
                }
            )

    # E1002 段间闭区间重叠（按起始 LSN 排序后相邻比较）
    ordered = sorted(segments, key=lambda seg: seg["start_lsn"])
    for prev, curr in zip(ordered, ordered[1:]):
        if curr["start_lsn"] <= prev["end_lsn"] and prev["start_lsn"] <= curr["end_lsn"]:
            errors.append(
                {
                    "code": ERROR_OVERLAP,
                    "message": (
                        f"段 {prev['segno']}[{prev['start_lsn']},{prev['end_lsn']}] 与 "
                        f"段 {curr['segno']}[{curr['start_lsn']},{curr['end_lsn']}] 闭区间重叠"
                    ),
                }
            )

    checkpoints = []
    for index, item in enumerate(checkpoints_raw):
        where = f"checkpoints[{index}]"
        if not _require(item, "checkpoint_lsn", int, errors, where) or not _require(
            item, "segment", int, errors, where
        ):
            continue
        _check_lsn(item["checkpoint_lsn"], errors, where + ".checkpoint_lsn")
        checkpoints.append(
            {"checkpoint_lsn": item["checkpoint_lsn"], "segment": item["segment"]}
        )

    replicas = []
    for index, item in enumerate(replicas_raw):
        where = f"replicas[{index}]"
        if not _require(item, "name", str, errors, where):
            continue
        replay = item.get("replay_lsn")
        restart = item.get("restart_lsn")
        _check_lsn(replay, errors, where + ".replay_lsn")
        _check_lsn(restart, errors, where + ".restart_lsn")
        active_slot = bool(item.get("active_slot", False))
        replicas.append(
            {
                "name": item["name"],
                "replay_lsn": replay if is_int(replay) else None,
                "active_slot": active_slot,
                "restart_lsn": restart if is_int(restart) else None,
            }
        )

    if not _require(window_raw, "window_lower_lsn", int, errors, "recovery_window"):
        window = {"window_lower_lsn": None, "window_lower_time": window_raw.get("window_lower_time")}
    else:
        _check_lsn(window_raw["window_lower_lsn"], errors, "recovery_window.window_lower_lsn")
        window = {
            "window_lower_lsn": window_raw["window_lower_lsn"],
            "window_lower_time": window_raw.get("window_lower_time"),
        }

    earliest_start = min((seg["start_lsn"] for seg in segments), default=0)

    # E1003 / E1007 检查点位置校验
    for cp in checkpoints:
        owner = next(
            (
                seg
                for seg in segments
                if seg["start_lsn"] <= cp["checkpoint_lsn"] <= seg["end_lsn"]
            ),
            None,
        )
        if owner is None:
            errors.append(
                {
                    "code": ERROR_CHECKPOINT_OUTSIDE,
                    "message": (
                        f"检查点 LSN {cp['checkpoint_lsn']} 落在全部段覆盖范围之外"
                    ),
                }
            )
        elif owner["segno"] != cp["segment"]:
            errors.append(
                {
                    "code": ERROR_CHECKPOINT_SEGNO_MISMATCH,
                    "message": (
                        f"检查点 LSN {cp['checkpoint_lsn']} 登记段 {cp['segment']} "
                        f"与实际覆盖段 {owner['segno']} 不一致"
                    ),
                }
            )

    # E1004 恢复窗口下界小于最早段起始
    if window["window_lower_lsn"] is not None and window["window_lower_lsn"] < earliest_start:
        errors.append(
            {
                "code": ERROR_WINDOW_BELOW_EARLIEST,
                "message": (
                    f"恢复窗口下界 LSN {window['window_lower_lsn']} "
                    f"小于最早段起始 LSN {earliest_start}"
                ),
            }
        )

    if errors:
        raise ValidationError(errors)

    return {
        "segments": segments,
        "checkpoints": checkpoints,
        "replicas": replicas,
        "window": window,
        "manifest": raw.get("manifest") or {},
    }


def build_coverage(segments):
    """构建段号 -> LSN 闭区间覆盖视图，标注断链、空洞、顺序异常。"""
    by_segno = sorted(segments, key=lambda seg: seg["segno"])
    by_lsn = sorted(segments, key=lambda seg: seg["start_lsn"])

    chain_breaks = []
    for prev, curr in zip(by_segno, by_segno[1:]):
        if curr["segno"] != prev["segno"] + 1:
            chain_breaks.append(
                {
                    "after_segno": prev["segno"],
                    "missing_segnos": list(range(prev["segno"] + 1, curr["segno"])),
                }
            )

    lsn_gaps = []
    for prev, curr in zip(by_lsn, by_lsn[1:]):
        if curr["start_lsn"] > prev["end_lsn"] + 1:
            lsn_gaps.append(
                {
                    "after_segno": prev["segno"],
                    "before_segno": curr["segno"],
                    "missing_lsn_from": prev["end_lsn"] + 1,
                    "missing_lsn_to": curr["start_lsn"] - 1,
                }
            )

    order_swaps = []
    segno_order = [seg["segno"] for seg in by_segno]
    lsn_order = [seg["segno"] for seg in by_lsn]
    if segno_order != lsn_order:
        order_swaps.append(
            {
                "segno_order": segno_order,
                "lsn_order": lsn_order,
                "message": "段号顺序与 LSN 起始顺序不一致",
            }
        )

    view = []
    for seg in by_segno:
        view.append(
            {
                "segno": seg["segno"],
                "start_lsn": seg["start_lsn"],
                "end_lsn": seg["end_lsn"],
                "archived": seg["archived"],
                "archived_at": seg["archived_at"],
                "closed_interval": [seg["start_lsn"], seg["end_lsn"]],
            }
        )

    return {
        "segments": view,
        "chain_breaks": chain_breaks,
        "lsn_holes": lsn_gaps,
        "order_swaps": order_swaps,
    }
