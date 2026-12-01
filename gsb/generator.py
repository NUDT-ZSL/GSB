"""固定种子样本生成器：产出三类来源文件并内嵌时钟偏差与因果真值。

运行 ``python3 -m gsb.cli generate`` 后在 ``<root>/data`` 下生成：

- ``catalog.json``：事件码/别名/作业约束声明/来源登记；
- ``batch_001/{task_records,vehicle_tracks,stand_events}.jsonl``：首批三个班次；
- ``batch_002/{...}.jsonl``：新增夜班次（含重估场景与增量重投记录）；
- ``truth.json``：内嵌真实时钟偏差、锚点真值、期望因果对与冲突标签；
- ``MANIFEST.json``：文件指纹与行数。

所有随机量来自 ``random.Random(SEED)``，场景时刻全部为整数毫秒，
重复运行逐字节一致（输出不含墙钟时间）。
"""

from __future__ import annotations

import json
import os
import random
from typing import Any, Dict, List, Optional, Tuple

from .catalog import (
    CANONICAL_CODES,
    LIFECYCLE_CONSTRAINTS,
    SOP_CONSTRAINTS,
    SEED,
    TIME_BASE_MS,
    default_catalog,
)
from .io_utils import ensure_dir, sha256_file, write_json, write_jsonl

BATCH_FILES = ["task_records.jsonl", "vehicle_tracks.jsonl", "stand_events.jsonl"]

# 各来源时钟相对基准 BASE_DISPATCH 的真实偏差（毫秒）：观测本地时刻 = 真实时刻 + 偏差。
TRUE_OFFSETS: Dict[str, int] = {
    "BASE_DISPATCH": 0,
    "TERM_FUEL_A": 3200,
    "TRUCK_FUEL_07": -4500,
    "TERM_CATER_B": 11800,
    "TRUCK_CATER_03": -2600,
    "TERM_TOW_C": -13500,
    "TRUCK_TOW_02": 1800,
    "TERM_CLEAN_D": 6400,
    "STAND_SENSOR_01": -900,
    "TERM_CATER_W": 5200,      # 锚点不足（仅 2 个）-> 未标定
    "TERM_TOW_G": -8000,       # 夜班新终端，3 个带散布锚点 -> 重估消解场景
}

SOURCE_META: Dict[str, Dict[str, str]] = {
    "BASE_DISPATCH": {"label": "调度基准终端", "kind": "dispatch", "team": "调度"},
    "TERM_FUEL_A": {"label": "加油一班手持终端", "kind": "team_terminal", "team": "FUEL"},
    "TRUCK_FUEL_07": {"label": "加油车车载终端", "kind": "vehicle_terminal", "team": "FUEL"},
    "TERM_CATER_B": {"label": "配餐一班终端", "kind": "team_terminal", "team": "CATER"},
    "TRUCK_CATER_03": {"label": "配餐车轨迹终端", "kind": "vehicle_terminal", "team": "CATER"},
    "TERM_TOW_C": {"label": "牵引班组终端", "kind": "team_terminal", "team": "TOW"},
    "TRUCK_TOW_02": {"label": "牵引车车载轨迹终端", "kind": "vehicle_terminal", "team": "TOW"},
    "TERM_CLEAN_D": {"label": "保洁班组终端", "kind": "team_terminal", "team": "CLEAN"},
    "STAND_SENSOR_01": {"label": "机位状态传感器", "kind": "stand_sensor", "team": "STAND"},
    "TERM_CATER_W": {"label": "配餐二班备用终端", "kind": "team_terminal", "team": "CATER"},
    "TERM_TOW_G": {"label": "牵引备用终端", "kind": "team_terminal", "team": "TOW"},
}

ANCHOR_FILE: Dict[str, str] = {
    "BASE_DISPATCH": "task_records.jsonl",
    "TERM_FUEL_A": "task_records.jsonl",
    "TERM_CATER_B": "task_records.jsonl",
    "TERM_TOW_C": "task_records.jsonl",
    "TERM_CLEAN_D": "task_records.jsonl",
    "TERM_CATER_W": "task_records.jsonl",
    "TERM_TOW_G": "task_records.jsonl",
    "TRUCK_FUEL_07": "vehicle_tracks.jsonl",
    "TRUCK_CATER_03": "vehicle_tracks.jsonl",
    "TRUCK_TOW_02": "vehicle_tracks.jsonl",
    "STAND_SENSOR_01": "stand_events.jsonl",
}

MAIN_ANCHOR_SOURCES = [
    "BASE_DISPATCH", "TERM_FUEL_A", "TRUCK_FUEL_07", "TERM_CATER_B",
    "TRUCK_CATER_03", "TERM_TOW_C", "TRUCK_TOW_02", "TERM_CLEAN_D",
    "STAND_SENSOR_01",
]


def _track_points(true_ms: int, rng: random.Random, role: str) -> List[Dict[str, int]]:
    return [
        {"t_ms": int(true_ms - 4000 + i * 2000), "x": 100 + i * 12 + rng.randint(-2, 2),
         "y": 200 + (0 if role != "TOW" else i * 7) + rng.randint(-2, 2)}
        for i in range(3)
    ]


class SampleGenerator:
    def __init__(self, root: str, seed: int = SEED):
        self.root = root
        self.seed = seed
        self.rng = random.Random(seed)
        self.catalog = default_catalog()
        self.batches: Dict[str, Dict[str, List[Dict[str, Any]]]] = {
            "batch_001": {name: [] for name in BATCH_FILES},
            "batch_002": {name: [] for name in BATCH_FILES},
        }
        self.truth_anchors: List[Dict[str, Any]] = []
        self.truth_events: List[Dict[str, Any]] = []
        self.truth_anomalies: List[Dict[str, Any]] = []
        self.truth_conflicts: List[Dict[str, Any]] = []
        self.expected_pairs: List[Dict[str, Any]] = []
        self._seq = 0

    def _rid(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}-{self._seq:04d}"

    # ------------------------------------------------------------------ records
    def add_record(self, batch: str, fname: str, record: Dict[str, Any]) -> None:
        self.batches[batch][fname].append(record)

    def emit_event(
        self,
        batch: str,
        fname: str,
        rid: str,
        source_id: str,
        shift_id: str,
        flight_no: str,
        stand_id: str,
        work_object: str,
        event_code: str,
        true_ms: int,
        *,
        noise: bool = True,
        raw_override: Optional[int] = None,
        anchor_id: Optional[str] = None,
        extra: Optional[Dict[str, Any]] = None,
        truth_node: Optional[Tuple[str, str]] = None,
    ) -> Dict[str, Any]:
        bias = TRUE_OFFSETS[source_id]
        if raw_override is not None:
            raw_ms = int(raw_override)
            noise_ms = 0
        else:
            noise_ms = self.rng.randint(-250, 250) if noise else 0
            raw_ms = int(true_ms + bias + noise_ms)
        record: Dict[str, Any] = {
            "record_id": rid,
            "source_id": source_id,
            "shift_id": shift_id,
            "flight_no": flight_no,
            "stand_id": stand_id,
            "work_object": work_object,
            "event_code": event_code,
            "event_time_ms": raw_ms,
        }
        if anchor_id is not None:
            record["anchor_id"] = anchor_id
        if extra:
            record.update(extra)
        self.add_record(batch, fname, record)
        node_type, phase = truth_node or self._code_phase(event_code, source_id, extra)
        self.truth_events.append({
            "record_id": rid,
            "source_id": source_id,
            "batch": batch,
            "file": fname,
            "shift_id": shift_id,
            "flight_no": flight_no,
            "work_object": work_object,
            "event_code": event_code,
            "node_type": node_type,
            "phase": phase,
            "true_ms": int(true_ms),
            "noise_ms": noise_ms,
            "raw_ms": raw_ms,
        })
        return record

    def _code_phase(self, code: str, source_id: str, extra: Optional[Dict[str, Any]]):
        from .catalog import resolve_code

        canonical, _, _ = resolve_code(source_id, code, self.catalog)
        info = CANONICAL_CODES.get(canonical or code, {})
        node = info.get("node", "?")
        phase = info.get("phase", "?")
        if node == "__ROLE__":
            role = (extra or {}).get("vehicle_role") or (SOURCE_META.get(source_id, {}).get("team"))
            node = role
            if code == "VEHICLE_EXIT":
                phase = {"FUEL": "END", "CATER": "REMOVE", "CLEAN": "END",
                         "TOW": "END", "STAND": "OFF_BLOCK"}.get(role, "END")
        return node, phase

    # ------------------------------------------------------------------ anchors
    def emit_anchors(self) -> None:
        shifts = [
            ("SH-01", "batch_001", [TIME_BASE_MS + 1_000_000, TIME_BASE_MS + 2_000_000,
                                    TIME_BASE_MS + 3_000_000],
             {"TERM_CLEAN_D": {0: {"spike": 20000}}},
             {"TERM_CATER_W": [0, 1]}),
            ("SH-02", "batch_001", [TIME_BASE_MS + 10_000_000, TIME_BASE_MS + 11_000_000,
                                    TIME_BASE_MS + 12_000_000],
             {"TRUCK_CATER_03": {1: {"spike": -18000}}},
             {}),
            ("SH-03", "batch_001", [TIME_BASE_MS + 20_000_000, TIME_BASE_MS + 21_000_000,
                                    TIME_BASE_MS + 22_000_000],
             {}, {}),
            ("SH-04", "batch_002", [TIME_BASE_MS + 30_000_000, TIME_BASE_MS + 31_000_000,
                                    TIME_BASE_MS + 32_000_000],
             {"TERM_CATER_B": {2: {"spike": 25000}},
              "TERM_TOW_G": {0: {"delta": -7950}, 1: {"delta": -8050},
                             2: {"delta": -7900}}},
             {"TERM_TOW_G": [0, 1, 2]}),
        ]
        for shift_id, batch, anchor_times, overrides, extra_observers in shifts:
            for idx, true_ms in enumerate(anchor_times):
                anchor_id = f"ANC-{shift_id}-{idx + 1}"
                observers = list(MAIN_ANCHOR_SOURCES)
                for sid, idxs in extra_observers.items():
                    if idx in idxs and sid not in observers:
                        observers.append(sid)
                truth_anchor = {"anchor_id": anchor_id, "shift_id": shift_id,
                                "true_ms": int(true_ms), "observations": []}
                for sid in observers:
                    fname = ANCHOR_FILE[sid]
                    spec = overrides.get(sid, {}).get(idx)
                    bias = TRUE_OFFSETS[sid]
                    if spec and "delta" in spec:
                        raw_ms = int(true_ms + spec["delta"])
                        delta_ms = spec["delta"]
                    elif spec and "spike" in spec:
                        raw_ms = int(true_ms + bias + spec["spike"])
                        delta_ms = bias + spec["spike"]
                    else:
                        raw_ms = int(true_ms + bias)
                        delta_ms = bias
                    rid = f"T-ANC-{anchor_id}-{sid}"
                    extra = None
                    if fname == "vehicle_tracks.jsonl":
                        role = SOURCE_META[sid]["team"]
                        extra = {"vehicle_id": f"VEH-{sid}", "vehicle_role": role,
                                 "points": _track_points(raw_ms, self.rng, role)}
                    elif fname == "stand_events.jsonl":
                        extra = {"stand_id": "D-ANCHOR"}
                    record = {
                        "record_id": rid,
                        "source_id": sid,
                        "shift_id": shift_id,
                        "flight_no": None,
                        "stand_id": extra.get("stand_id") if extra else None,
                        "work_object": "ANCHOR",
                        "event_code": "SHIFT_SYNC",
                        "event_time_ms": raw_ms,
                        "anchor_id": anchor_id,
                    }
                    if extra:
                        record.update(extra)
                    self.add_record(batch, fname, record)
                    truth_anchor["observations"].append({
                        "source_id": sid, "raw_ms": raw_ms, "delta_ms": delta_ms,
                        "file": fname, "record_id": rid,
                    })
                self.truth_anchors.append(truth_anchor)

    # ------------------------------------------------------------------ flights
    def _standard_milestones(self, batch: str, shift: str, flight: str, stand: str,
                             fo: int, *, tow_start_source: str = "TERM_TOW_C",
                             fuel_end_source: str = "TERM_FUEL_A",
                             cater_remove_sources: Optional[List[Tuple[str, str, str]]] = None,
                             emit_track_evidence: bool = True) -> None:
        """发射标准 SOP 序列；返回各里程碑真实时刻供场景定制。"""
        def ev(rid, sid, fname, obj, code, rel, **kw):
            return self.emit_event(batch, fname, rid, sid, shift, flight, stand,
                                    obj, code, fo + rel, **kw)

        ev(f"T-{flight}-SOB", "STAND_SENSOR_01", "stand_events.jsonl", "STAND",
           "STAND_ON_BLOCK", 0)
        ev(f"T-{flight}-FS", "TERM_FUEL_A", "task_records.jsonl", "FUEL",
           "FUEL_START", 15_000)
        ev(f"T-{flight}-CS", "TERM_CATER_B", "task_records.jsonl", "CATER",
           "CATER_START", 20_000)
        ev(f"T-{flight}-CLS", "TERM_CLEAN_D", "task_records.jsonl", "CLEAN",
           "CLEAN_START", 25_000)
        ev(f"T-{flight}-FE", fuel_end_source,
           "vehicle_tracks.jsonl" if fuel_end_source == "TRUCK_FUEL_07" else "task_records.jsonl",
           "FUEL", "FUEL_COMPLETE", 240_000,
           extra={"vehicle_id": "FUEL-TRUCK-07", "vehicle_role": "FUEL",
                  "points": _track_points(fo + 240_000, self.rng, "FUEL")}
           if fuel_end_source == "TRUCK_FUEL_07" else None)
        ev(f"T-{flight}-CLE", "TERM_CLEAN_D", "task_records.jsonl", "CLEAN",
           "CLEAN_COMPLETE", 280_000)
        if cater_remove_sources is None:
            cater_remove_sources = [
                ("TERM_CATER_B", "task_records.jsonl", "CATER_REMOVE"),
                ("TRUCK_CATER_03", "vehicle_tracks.jsonl", "VEHICLE_EXIT"),
            ]
        for idx, (sid, fname, code) in enumerate(cater_remove_sources):
            extra = None
            if fname == "vehicle_tracks.jsonl":
                extra = {"vehicle_id": "CATER-TRUCK-03", "vehicle_role": "CATER",
                         "points": _track_points(fo + 300_000, self.rng, "CATER")}
            ev(f"T-{flight}-CR-{idx}", sid, fname, "CATER", code, 300_000, extra=extra)
        ev(f"T-{flight}-TS", tow_start_source,
           "task_records.jsonl" if tow_start_source in ("TERM_TOW_C", "TERM_TOW_G")
           else "vehicle_tracks.jsonl",
           "TOW", "TOW_START", 305_000,
           extra=({"vehicle_id": f"TOW-TRACTOR-{tow_start_source[-2:]}",
                   "vehicle_role": "TOW",
                   "points": _track_points(fo + 305_000, self.rng, "TOW")}
                  if tow_start_source not in ("TERM_TOW_C", "TERM_TOW_G") else None))
        ev(f"T-{flight}-TE", "TERM_TOW_C", "task_records.jsonl", "TOW",
           "TOW_COMPLETE", 360_000)
        ev(f"T-{flight}-SOFF", "STAND_SENSOR_01", "stand_events.jsonl", "STAND",
           "STAND_OFF_BLOCK", 380_000)
        if emit_track_evidence:
            self.emit_event(batch, "vehicle_tracks.jsonl", f"V-{flight}-CATER-IN",
                            "TRUCK_CATER_03", shift, flight, stand, "CATER",
                            "VEHICLE_ENTER", fo + 18_000,
                            extra={"vehicle_id": "CATER-TRUCK-03", "vehicle_role": "CATER",
                                   "points": _track_points(fo + 18_000, self.rng, "CATER")})
        return {"SOB": fo, "FS": fo + 15_000, "CS": fo + 20_000, "CLS": fo + 25_000,
                "FE": fo + 240_000, "CLE": fo + 280_000, "CR": fo + 300_000,
                "TS": fo + 305_000, "TE": fo + 360_000, "SOFF": fo + 380_000}

    def build_flights(self) -> None:
        # ---------------- batch_001 / SH-01：F1 旗舰正常航班（重复+别名+异常注入）
        f1 = "CA1001"
        fo1 = TIME_BASE_MS + 1_500_000
        self._standard_milestones("batch_001", "SH-01", f1, "D12", fo1)
        # 别名成功解析：加油完成使用中文别名，且由加油手持终端登记（与车端完成重复归并）。
        self.emit_event("batch_001", "task_records.jsonl", "T-CA1001-FE-ALIAS",
                        "TERM_FUEL_A", "SH-01", f1, "D12", "加油作业", "加油完成",
                        fo1 + 240_000)
        # 加油车车载终端同对象完成登记（跨来源重复登记，归一后应归并到同一 FUEL-END）。
        self.emit_event("batch_001", "vehicle_tracks.jsonl", "T-CA1001-FE-TRUCK",
                        "TRUCK_FUEL_07", "SH-01", f1, "D12", "FUEL", "FUEL_COMPLETE",
                        fo1 + 240_000,
                        extra={"vehicle_id": "FUEL-TRUCK-07", "vehicle_role": "FUEL",
                               "points": _track_points(fo1 + 240_000, self.rng, "FUEL")})
        # 配餐撤车的同码重复登记（不同 record_id，模拟多班组重复登记）。
        self.emit_event("batch_001", "task_records.jsonl", "T-CA1001-CR-DUP",
                        "TERM_CATER_B", "SH-01", f1, "D12", "CATER", "CATER_TRUCK_OUT",
                        fo1 + 300_000)
        # 异常：未知事件码（保留占位，不静默丢弃）。
        self.emit_event("batch_001", "task_records.jsonl", "T-CA1001-UNKNOWN-CODE",
                        "TERM_FUEL_A", "SH-01", f1, "D12", "FUEL", "FUEL_RECHECK_X9",
                        fo1 + 25_000)
        self.truth_anomalies.append({"anomaly_id": "ANOM-UNKNOWN-CODE",
                                     "category": "UNKNOWN_EVENT_CODE",
                                     "record_id": "T-CA1001-UNKNOWN-CODE",
                                     "batch": "batch_001", "file": "task_records.jsonl"})
        # 异常：作业对象别名无法解析。
        self.emit_event("batch_001", "task_records.jsonl", "T-CA1001-ALIAS-OBJ",
                        "TERM_FUEL_A", "SH-01", f1, "D12", "OBJ-UNKNOWN-77", "FUEL_START",
                        fo1 + 16_000)
        self.truth_anomalies.append({"anomaly_id": "ANOM-ALIAS-OBJ",
                                     "category": "ALIAS_UNRESOLVED",
                                     "record_id": "T-CA1001-ALIAS-OBJ",
                                     "batch": "batch_001", "file": "task_records.jsonl"})
        # 异常：缺失主体标识（无 source_id）。
        self.add_record("batch_001", "task_records.jsonl", {
            "record_id": "T-CA1002-NOSRC", "shift_id": "SH-01", "flight_no": "CA1002",
            "stand_id": "D13", "work_object": "CLEAN", "event_code": "CLEAN_COMPLETE",
            "event_time_ms": TIME_BASE_MS + 2_500_000 + 281_000,
        })
        self.truth_anomalies.append({"anomaly_id": "ANOM-MISSING-SRC",
                                     "category": "MISSING_SUBJECT_ID",
                                     "record_id": "T-CA1002-NOSRC",
                                     "batch": "batch_001", "file": "task_records.jsonl"})
        # 坏 JSON 行（写入阶段追加到 stand_events.jsonl 末尾）。
        self.truth_anomalies.append({"anomaly_id": "ANOM-MALFORMED",
                                     "category": "MALFORMED_JSON",
                                     "record_id": None, "batch": "batch_001",
                                     "file": "stand_events.jsonl", "raw_contains": "T-B1-BADJSON"})
        self.expected_pairs.extend(self._oracle_pairs(f1, extra_decls=[]))

        # ---------------- F2：拆分登记归并（两台加油车别名 -> 同一 FUEL 节点）
        f2 = "CA1002"
        fo2 = TIME_BASE_MS + 2_500_000
        self._standard_milestones("batch_001", "SH-01", f2, "D13", fo2,
                                  fuel_end_source="TERM_FUEL_A",
                                  cater_remove_sources=[
                                      ("TERM_CATER_B", "task_records.jsonl", "CATER_REMOVE")],
                                  emit_track_evidence=False)
        # 用两条拆分完成登记替换/补充 FUEL-END：对象别名 FUEL_T1 / FUEL_T2 均归并到 FUEL。
        self.emit_event("batch_001", "task_records.jsonl", "T-CA1002-FE-SPLIT-1",
                        "TERM_FUEL_A", "SH-01", f2, "D13", "FUEL_T1", "FUEL_COMPLETE",
                        fo2 + 238_000, noise=False)
        self.emit_event("batch_001", "vehicle_tracks.jsonl", "T-CA1002-FE-SPLIT-2",
                        "TRUCK_FUEL_07", "SH-01", f2, "D13", "FUEL_T2", "FUEL_COMPLETE",
                        fo2 + 242_000, noise=False,
                        extra={"vehicle_id": "FUEL-TRUCK-07", "vehicle_role": "FUEL",
                               "points": _track_points(fo2 + 242_000, self.rng, "FUEL")})
        self.expected_pairs.extend(self._oracle_pairs(f2, extra_decls=[]))

        # ---------------- F4：未标定来源 TERM_CATER_W（锚点仅 2 个）
        f4 = "CA1004"
        fo4 = TIME_BASE_MS + 2_800_000
        self._standard_milestones(
            "batch_001", "SH-01", f4, "D14", fo4,
            cater_remove_sources=[("TERM_CATER_W", "task_records.jsonl", "CATER_REMOVE")],
            emit_track_evidence=False)
        self.truth_conflicts.append({
            "scenario_id": "CF-F4-GAP", "flight_no": f4, "class": "EVIDENCE_GAP",
            "kind": "UNCALIBRATED_SOURCE", "source_id": "TERM_CATER_W",
            "key": {"from": {"object": "CATER", "phase": "REMOVE"},
                    "to": {"object": "TOW", "phase": "START"}},
            "expected_disposition": "MANUAL_REVIEW"})
        self.expected_pairs.extend(self._oracle_pairs(f4, extra_decls=[]))

        # ---------------- F3：同源生命周期倒挂（录入时刻错误，偏差调整无法消解）
        f3 = "CA1003"
        fo3 = TIME_BASE_MS + 10_500_000
        self._standard_milestones("batch_001", "SH-02", f3, "D11", fo3)
        # 标准 FUEL-END 已由 _standard_milestones 发射（fo3+240000）；
        # 这里再发射一条“错误晚/早录入”的完成记录会造成两条 END，故改为：
        # 直接向 F3 追加一条覆盖语义的错误完成记录（同节点同相位，聚合取 max/min 规则下
        # 仅一条有效 END 时以其为准；为确定性，下面在写盘前移除 F3 标准 FE 记录）。
        # （移除逻辑见 _prune_scenario_records）
        self.truth_conflicts.append({
            "scenario_id": "CF-F3-LIFE", "flight_no": f3, "class": "TIME_INVERSION",
            "kind": "LIFECYCLE", "source_id": "TERM_FUEL_A",
            "key": {"from": {"object": "FUEL", "phase": "START"},
                    "to": {"object": "FUEL", "phase": "END"}},
            "expected_disposition": "MANUAL_REVIEW",
            "note": "完成时刻被误录为早于开始；同一来源恒定偏移不改变同源先后"})
        self.expected_pairs.extend(self._oracle_pairs(f3, extra_decls=[]))

        # ---------------- F5：车辆轨迹片段作为主要证据的正常航班
        f5 = "CA1005"
        fo5 = TIME_BASE_MS + 11_500_000
        self._standard_milestones(
            "batch_001", "SH-02", f5, "D15", fo5,
            cater_remove_sources=[("TRUCK_CATER_03", "vehicle_tracks.jsonl", "VEHICLE_EXIT")],
            emit_track_evidence=True)
        # 轨迹片段自带的进入事件作为 CATER.START 证据（与班组开始登记并行）。
        self.emit_event("batch_001", "vehicle_tracks.jsonl", "V-CA1005-CATER-ENTER2",
                        "TRUCK_CATER_03", "SH-02", f5, "D15", "CATER", "VEHICLE_ENTER",
                        fo5 + 19_000,
                        extra={"vehicle_id": "CATER-TRUCK-03", "vehicle_role": "CATER",
                               "points": _track_points(fo5 + 19_000, self.rng, "CATER")})
        self.expected_pairs.extend(self._oracle_pairs(f5, extra_decls=[]))

        # ---------------- F6：中文别名广泛使用的正常航班（SH-03）
        f6 = "CA1006"
        fo6 = TIME_BASE_MS + 20_500_000
        self._standard_milestones("batch_001", "SH-03", f6, "D16", fo6)
        self.emit_event("batch_001", "task_records.jsonl", "T-CA1006-CR-CN",
                        "TERM_CATER_B", "SH-03", f6, "D16", "配餐作业", "配餐撤车",
                        fo6 + 300_000)
        self.expected_pairs.extend(self._oracle_pairs(f6, extra_decls=[]))

        # ================= batch_002 / SH-04 夜班 =================
        # ---------------- F7：单一来源偏差重估可消解的边界倒挂
        f7 = "CA9001"
        fo7 = TIME_BASE_MS + 30_500_000
        self._standard_milestones("batch_002", "SH-04", f7, "D21", fo7,
                                   tow_start_source="TERM_TOW_G",
                                   cater_remove_sources=[],
                                   emit_track_evidence=False)
        # 配餐撤车为零噪声基准边界（与 TOW_START 构成 30ms 的紧贴正确顺序）。
        cr7_true = fo7 + 300_000
        self.emit_event("batch_002", "task_records.jsonl", "T-CA9001-CR-CRAFT",
                        "TERM_CATER_B", "SH-04", f7, "D21", "CATER", "CATER_REMOVE",
                        cr7_true, noise=False)
        # 用精心构造的 TOW_START 替换标准 TS（标准记录 id T-CA9001-TS 指向 TERM_TOW_G
        # 且按真实偏差 -8000 + 随机噪声发射；这里改为零噪声、真实时刻仅晚 CR 30ms）。
        ts_true = fo7 + 300_030
        self.emit_event("batch_002", "task_records.jsonl", "T-CA9001-TS-CRAFT",
                        "TERM_TOW_G", "SH-04", f7, "D21", "TOW", "TOW_START",
                        ts_true, noise=False)
        self.truth_conflicts.append({
            "scenario_id": "CF-F7-RESOLVE", "flight_no": f7, "class": "TIME_INVERSION",
            "kind": "CROSS_EDGE", "source_id": "TERM_TOW_G",
            "key": {"from": {"object": "CATER", "phase": "REMOVE"},
                    "to": {"object": "TOW", "phase": "START"}},
            "expected_disposition": "RESOLVED_BY_REESTIMATE",
            "robust_offset_ms": -7950, "true_offset_ms": -8000,
            "anchor_interval_ms": [-8050, -7900]})
        self.expected_pairs.extend(self._oracle_pairs(f7, extra_decls=[]))

        # ---------------- F8：归一后仍大幅倒挂且无锚点证据可调整 -> 人工
        f8 = "CA9002"
        fo8 = TIME_BASE_MS + 31_200_000
        self._emit_f8(f8, fo8)
        self.truth_conflicts.append({
            "scenario_id": "CF-F8-INV", "flight_no": f8, "class": "TIME_INVERSION",
            "kind": "CROSS_EDGE",
            "key": {"from": {"object": "CATER", "phase": "REMOVE"},
                    "to": {"object": "TOW", "phase": "START"}},
            "expected_disposition": "MANUAL_REVIEW"})
        self.expected_pairs.extend(self._oracle_pairs(f8, extra_decls=[]))

        # ---------------- F9：航班级约束声明成环（时刻并列不矛盾）-> 偏序冲突
        f9 = "CA9003"
        fo9 = TIME_BASE_MS + 31_800_000
        self._emit_f9(f9, fo9)
        f9_decls = [
            {"id": "F9-DECL-1", "from_node": "FUEL", "from_phase": "END",
             "to_node": "CATER", "to_phase": "REMOVE"},
            {"id": "F9-DECL-2", "from_node": "CATER", "from_phase": "REMOVE",
             "to_node": "FUEL", "to_phase": "END"},
        ]
        self.emit_event("batch_002", "task_records.jsonl", "T-CA9003-CONSTRAINT-DECL",
                        "BASE_DISPATCH", "SH-04", f9, "D23", "DECL", "CONSTRAINT_DECL",
                        fo9 + 5_000, noise=False, extra={"declarations": f9_decls})
        self.truth_conflicts.append({
            "scenario_id": "CF-F9-CYCLE", "flight_no": f9, "class": "PARTIAL_ORDER_CONFLICT",
            "kind": "CYCLE",
            "cyclic_milestones": [{"object": "FUEL", "phase": "END"},
                                  {"object": "CATER", "phase": "REMOVE"}],
            "expected_disposition": "MANUAL_REVIEW"})
        self.expected_pairs.extend(self._oracle_pairs(f9, extra_decls=f9_decls))

        # ---------------- F10：夜班正常航班（牵引车车载终端登记）
        f10 = "CA9004"
        fo10 = TIME_BASE_MS + 32_200_000
        self._standard_milestones("batch_002", "SH-04", f10, "D24", fo10,
                                 tow_start_source="TRUCK_TOW_02",
                                 cater_remove_sources=[
                                     ("TRUCK_CATER_03", "vehicle_tracks.jsonl", "VEHICLE_EXIT")],
                                 emit_track_evidence=True)
        self.expected_pairs.extend(self._oracle_pairs(f10, extra_decls=[]))

        # 增量重投：把 batch_001 中 F1 的到位记录原样在 batch_002 重投一次（同 record_id）。
        sob_record = next(r for r in self.batches["batch_001"]["stand_events.jsonl"]
                          if r["record_id"] == "T-CA1001-SOB")
        redelivered = dict(sob_record)
        redelivered["note"] = "batch_002 重投的旧班次记录（应按 record_id 去重）"
        self.add_record("batch_002", "stand_events.jsonl", redelivered)
        self.truth_anomalies.append({"anomaly_id": "ANOM-REDELIVER",
                                     "category": "RECORD_REDELIVERY",
                                     "record_id": "T-CA1001-SOB",
                                     "batch": "batch_002", "file": "stand_events.jsonl"})

    def _emit_f8(self, flight: str, fo: int) -> None:
        """F8 定制时间线：仅 K05（配餐撤车 -> 牵引开始）被大幅反转。"""
        b = "batch_002"
        self.emit_event(b, "stand_events.jsonl", f"T-{flight}-SOB", "STAND_SENSOR_01",
                        "SH-04", flight, "D22", "STAND", "STAND_ON_BLOCK", fo + 0)
        self.emit_event(b, "task_records.jsonl", f"T-{flight}-FS", "TERM_FUEL_A",
                        "SH-04", flight, "D22", "FUEL", "FUEL_START", fo + 15_000)
        self.emit_event(b, "task_records.jsonl", f"T-{flight}-CS", "TERM_CATER_B",
                        "SH-04", flight, "D22", "CATER", "CATER_START", fo + 20_000)
        self.emit_event(b, "task_records.jsonl", f"T-{flight}-CLS", "TERM_CLEAN_D",
                        "SH-04", flight, "D22", "CLEAN", "CLEAN_START", fo + 25_000)
        self.emit_event(b, "task_records.jsonl", f"T-{flight}-FE", "TERM_FUEL_A",
                        "SH-04", flight, "D22", "FUEL", "FUEL_COMPLETE", fo + 200_000,
                        noise=False)
        self.emit_event(b, "task_records.jsonl", f"T-{flight}-CLE", "TERM_CLEAN_D",
                        "SH-04", flight, "D22", "CLEAN", "CLEAN_COMPLETE", fo + 220_000,
                        noise=False)
        # 牵引开始被登记在 fo+250s（早于配餐撤车 fo+290s 达 40s），两源偏差均精确可估。
        ts_norm = fo + 250_000
        self.emit_event(b, "task_records.jsonl", f"T-{flight}-TS", "TERM_TOW_C",
                        "SH-04", flight, "D22", "TOW", "TOW_START", ts_norm,
                        raw_override=ts_norm + TRUE_OFFSETS["TERM_TOW_C"])
        cr_norm = fo + 290_000
        self.emit_event(b, "task_records.jsonl", f"T-{flight}-CR", "TERM_CATER_B",
                        "SH-04", flight, "D22", "CATER", "CATER_REMOVE", cr_norm,
                        raw_override=cr_norm + TRUE_OFFSETS["TERM_CATER_B"])
        self.emit_event(b, "task_records.jsonl", f"T-{flight}-TE", "TERM_TOW_C",
                        "SH-04", flight, "D22", "TOW", "TOW_COMPLETE", fo + 310_000,
                        noise=False)
        self.emit_event(b, "stand_events.jsonl", f"T-{flight}-SOFF", "STAND_SENSOR_01",
                        "SH-04", flight, "D22", "STAND", "STAND_OFF_BLOCK", fo + 330_000)

    def _emit_f9(self, flight: str, fo: int) -> None:
        """F9：FUEL-END 与 CATER-REMOVE 时刻并列（240s），声明成环后无时刻倒挂。"""
        b = "batch_002"
        self.emit_event(b, "stand_events.jsonl", f"T-{flight}-SOB", "STAND_SENSOR_01",
                        "SH-04", flight, "D23", "STAND", "STAND_ON_BLOCK", fo + 0)
        self.emit_event(b, "task_records.jsonl", f"T-{flight}-FS", "TERM_FUEL_A",
                        "SH-04", flight, "D23", "FUEL", "FUEL_START", fo + 15_000)
        self.emit_event(b, "task_records.jsonl", f"T-{flight}-CS", "TERM_CATER_B",
                        "SH-04", flight, "D23", "CATER", "CATER_START", fo + 20_000)
        self.emit_event(b, "task_records.jsonl", f"T-{flight}-CLS", "TERM_CLEAN_D",
                        "SH-04", flight, "D23", "CLEAN", "CLEAN_START", fo + 25_000)
        tie = fo + 240_000
        self.emit_event(b, "task_records.jsonl", f"T-{flight}-FE", "TERM_FUEL_A",
                        "SH-04", flight, "D23", "FUEL", "FUEL_COMPLETE", tie, noise=False)
        self.emit_event(b, "task_records.jsonl", f"T-{flight}-CR", "TERM_CATER_B",
                        "SH-04", flight, "D23", "CATER", "CATER_REMOVE", tie, noise=False)
        self.emit_event(b, "task_records.jsonl", f"T-{flight}-CLE", "TERM_CLEAN_D",
                        "SH-04", flight, "D23", "CLEAN", "CLEAN_COMPLETE", fo + 270_000,
                        noise=False)
        self.emit_event(b, "task_records.jsonl", f"T-{flight}-TS", "TERM_TOW_C",
                        "SH-04", flight, "D23", "TOW", "TOW_START", fo + 300_000)
        self.emit_event(b, "task_records.jsonl", f"T-{flight}-TE", "TERM_TOW_C",
                        "SH-04", flight, "D23", "TOW", "TOW_COMPLETE", fo + 360_000)
        self.emit_event(b, "stand_events.jsonl", f"T-{flight}-SOFF", "STAND_SENSOR_01",
                        "SH-04", flight, "D23", "STAND", "STAND_OFF_BLOCK", fo + 380_000)

    # ------------------------------------------------------------------ oracle
    def _oracle_pairs(self, flight: str, extra_decls: List[Dict[str, str]]):
        """独立的期望因果对预言机：在里程碑图上求传递闭包；有环时只取环外诱导子图。"""
        vertices = set()
        edges = set()
        for lc in LIFECYCLE_CONSTRAINTS:
            a = (lc["node"], lc["from_phase"])
            b = (lc["node"], lc["to_phase"])
            vertices.update([a, b])
            edges.add((a, b))
        for k in SOP_CONSTRAINTS:
            a = (k["from_node"], k["from_phase"])
            b = (k["to_node"], k["to_phase"])
            vertices.update([a, b])
            edges.add((a, b))
        for d in extra_decls:
            a = (d["from_node"], d["from_phase"])
            b = (d["to_node"], d["to_phase"])
            vertices.update([a, b])
            edges.add((a, b))

        # 传递闭包（Floyd-Warshall 风格），用于判定哪些顶点位于环上。
        reach = {v: set() for v in vertices}
        for a, b in edges:
            reach[a].add(b)
        for k in vertices:
            for i in vertices:
                if k in reach[i]:
                    reach[i].update(reach[k])
        cyclic = {v for v in vertices if v in reach[v]}
        outside = sorted(v for v in vertices if v not in cyclic)
        out_set = set(outside)
        adj = {v: set() for v in outside}
        for a, b in edges:
            if a in out_set and b in out_set:
                adj[a].add(b)
        closure = {v: set() for v in outside}
        for a, bs in adj.items():
            closure[a].update(bs)
        for k in outside:
            for i in outside:
                if k in closure[i]:
                    closure[i].update(closure[k])
        pairs = []
        for before in outside:
            for after in sorted(closure[before]):
                pairs.append({
                    "flight_no": flight,
                    "before_object": before[0], "before_phase": before[1],
                    "after_object": after[0], "after_phase": after[1],
                })
        return pairs

    # ------------------------------------------------------------------ write
    def prune_standard_duplicates(self) -> None:
        """F3/F7 等场景用定制记录替换标准发射记录：移除被 CRAFT 记录取代的标准 TS/FE。"""
        # F3：删除标准 FUEL-END，追加同源错误时刻 END（归一后早于 START）。
        task1 = self.batches["batch_001"]["task_records.jsonl"]
        task1[:] = [r for r in task1 if r.get("record_id") != "T-CA1003-FE"]
        fo3 = TIME_BASE_MS + 10_500_000
        bad_end_norm = fo3 + 8_000  # 早于 FUEL_START(fo3+15000)
        self.emit_event("batch_001", "task_records.jsonl", "T-CA1003-FE-BAD",
                        "TERM_FUEL_A", "SH-02", "CA1003", "D11", "FUEL",
                        "FUEL_COMPLETE", bad_end_norm,
                        raw_override=bad_end_norm + TRUE_OFFSETS["TERM_FUEL_A"],
                        noise=False)
        # F7：删除标准 TOW_START（TERM_TOW_G 带随机噪声版），保留 CRAFT 版本。
        task2 = self.batches["batch_002"]["task_records.jsonl"]
        task2[:] = [r for r in task2 if r.get("record_id") != "T-CA9001-TS"]
        # F2：标准 FE 来自 TERM_FUEL_A（T-CA1002-FE），与两条拆分记录同相位；
        # 为严格体现“拆分登记”，移除标准单条 FE，只保留 SPLIT-1/2。
        task1[:] = [r for r in task1 if r.get("record_id") != "T-CA1002-FE"]
        # F6 额外中文 CR 与标准 CR 同相位重复，保留（重复登记归并演示）。

    def write(self) -> Dict[str, Any]:
        data_dir = os.path.join(self.root, "data")
        ensure_dir(data_dir)
        write_json(os.path.join(data_dir, "catalog.json"), self.catalog)

        manifest = {"seed": self.seed, "schema": "gsb-sample-manifest/1",
                    "time_base_ms": TIME_BASE_MS, "batches": {}}
        for batch, files in self.batches.items():
            batch_dir = os.path.join(data_dir, batch)
            ensure_dir(batch_dir)
            manifest["batches"][batch] = {"files": {}}
            for fname, rows in files.items():
                path = os.path.join(batch_dir, fname)
                write_jsonl(path, rows)
                manifest["batches"][batch]["files"][fname] = {
                    "records": len(rows), "sha256": sha256_file(path)}
        # 追加一行故意损坏的 JSON（坏行占位/异常登记演示）。
        bad_path = os.path.join(data_dir, "batch_001", "stand_events.jsonl")
        with open(bad_path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write('{"record_id": "T-B1-BADJSON", "source_id": "STAND_SENSOR_01", '
                         '"event_code": "STAND_ON_BLOCK", "event_time_ms": NOT_A_NUMBER}\n')
        manifest["batches"]["batch_001"]["files"]["stand_events.jsonl"]["records"] += 1
        manifest["batches"]["batch_001"]["files"]["stand_events.jsonl"]["malformed_lines"] = 1
        manifest["batches"]["batch_001"]["files"]["stand_events.jsonl"]["sha256"] = \
            sha256_file(bad_path)

        truth = {
            "schema": "gsb-truth/1",
            "seed": self.seed,
            "time_base_ms": TIME_BASE_MS,
            "reference_source": "BASE_DISPATCH",
            "true_offsets_ms": TRUE_OFFSETS,
            "source_meta": SOURCE_META,
            "anchors": self.truth_anchors,
            "events": self.truth_events,
            "expected_causal_pairs": self.expected_pairs,
            "injected_anomalies": self.truth_anomalies,
            "conflicts": self.truth_conflicts,
            "note": "观测本地时刻 = 真实时刻 + 来源偏差 + 事件噪声；锚点正常观测无噪声，"
                    "离群锚点为确定性尖峰；F7 锚点带受控散布。",
        }
        write_json(os.path.join(data_dir, "truth.json"), truth)
        write_json(os.path.join(data_dir, "MANIFEST.json"), manifest)
        return manifest


def generate(root: str, seed: int = SEED) -> Dict[str, Any]:
    gen = SampleGenerator(root, seed=seed)
    gen.emit_anchors()
    gen.build_flights()
    gen.prune_standard_duplicates()
    return gen.write()


def main(argv: Optional[List[str]] = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="生成 GSB 固定种子样本与内嵌真值")
    parser.add_argument("--root", default=os.getcwd(), help="工作区根目录（其下生成 data/）")
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args(argv)
    manifest = generate(args.root, args.seed)
    total = sum(f["records"] for b in manifest["batches"].values()
                for f in b["files"].values())
    print(json.dumps({"generated": True, "root": os.path.join(args.root, "data"),
                      "seed": args.seed, "total_lines": total,
                      "batches": list(manifest["batches"])}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
