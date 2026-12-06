"""台账装载与校验：对齐坐标表、层位描述表、实验测量表与邻接关系表。

校验规则（对应业务要求 1）：
- 坐标 x/y 可解析且落在种子配置给定的数值范围内；
- 层位描述非空；
- 邻接边两端采样点均已在坐标表登记，且不允许自环、端点缺失；
- 三张表按采样点编号对齐，缺行/缺字段/非法数值均生成带表名与字段路径的
  装载问题清单（severity=error 的条目会使相关点位被排除出有效样本）。
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import PROPERTIES


HEADER_ALIASES: dict[str, list[str]] = {
    "sample_id": ["sample_id", "sampleid", "sid", "id", "采样点编号", "样品编号",
                  "点位编号", "样点编号", "采样点号", "编号"],
    "x_m": ["x_m", "x", "coord_x", "coordinate_x", "east", "横坐标", "坐标x",
            "x坐标", "东坐标"],
    "y_m": ["y_m", "y", "coord_y", "coordinate_y", "north", "纵坐标", "坐标y",
            "y坐标", "北坐标"],
    "horizon_description": ["horizon_description", "horizon", "horizon_desc",
                            "description", "层位描述", "土层描述", "剖面描述",
                            "层位", "土壤层位"],
    "edge_id": ["edge_id", "edgeid", "eid", "id", "边编号", "邻接编号", "关系编号"],
    "sample_id_a": ["sample_id_a", "sample_a", "a", "endpoint_a", "source",
                    "起点编号", "采样点a", "端点a", "邻接点a"],
    "sample_id_b": ["sample_id_b", "sample_b", "b", "endpoint_b", "target",
                    "终点编号", "采样点b", "端点b", "邻接点b"],
    "organic_matter_gkg": ["organic_matter_gkg", "organic_matter", "om_gkg", "om",
                           "有机质", "有机质gkg", "有机质含量"],
    "ph_h2o": ["ph_h2o", "ph", "ph_value", "ph值", "酸碱度", "ph(h2o)"],
    "total_nitrogen_gkg": ["total_nitrogen_gkg", "total_n", "tn_gkg", "tn",
                           "全氮", "全氮gkg", "全氮含量"],
    "available_phosphorus_mgkg": ["available_phosphorus_mgkg", "available_p", "ap",
                                  "有效磷", "有效磷mgkg", "速效磷"],
    "clay_pct": ["clay_pct", "clay", "clay_percent", "clay_pct", "黏粒", "黏粒含量",
                 "粘粒", "粘粒含量"],
}


def _norm_header(name: str) -> str:
    return name.strip().lower().replace(" ", "").replace("_", "").replace("\ufeff", "")


def resolve_columns(fieldnames: list[str], canonical: list[str]) -> dict[str, str]:
    """把规范字段名映射到 CSV 中实际表头（支持中英文别名）。"""
    normalized = {_norm_header(name): name for name in fieldnames if name is not None}
    mapping: dict[str, str] = {}
    for canon in canonical:
        for alias in HEADER_ALIASES.get(canon, [canon]):
            key = _norm_header(alias)
            if key in normalized:
                mapping[canon] = normalized[key]
                break
    return mapping


@dataclass
class Issue:
    severity: str
    table: str
    source_file: str
    record_key: str
    field_path: str
    code: str
    message: str
    raw_value: str = ""

    def as_row(self) -> dict[str, Any]:
        return {
            "severity": self.severity,
            "table": self.table,
            "source_file": self.source_file,
            "record_key": self.record_key,
            "field_path": self.field_path,
            "code": self.code,
            "message": self.message,
            "raw_value": self.raw_value,
        }


@dataclass
class ValidSample:
    sample_id: str
    x: float
    y: float
    horizon: str
    measurements: dict[str, float]


@dataclass
class AdjacencyRow:
    edge_id: str
    sample_id_a: str
    sample_id_b: str
    row_number: int


@dataclass
class LoadResult:
    ledger_dir: Path
    issues: list[Issue] = field(default_factory=list)
    samples: list[ValidSample] = field(default_factory=list)
    adjacency_rows: list[AdjacencyRow] = field(default_factory=list)
    registered_ids: set[str] = field(default_factory=set)
    table_row_counts: dict[str, int] = field(default_factory=dict)

    @property
    def errors(self) -> list[Issue]:
        return [issue for issue in self.issues if issue.severity == "error"]

    def usable_edges(self) -> list[AdjacencyRow]:
        """两端均为有效样本、非自环的邻接边（供建图）。"""
        valid_ids = {sample.sample_id for sample in self.samples}
        return [
            edge for edge in self.adjacency_rows
            if edge.sample_id_a in valid_ids and edge.sample_id_b in valid_ids
            and edge.sample_id_a != edge.sample_id_b
        ]


def _read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fieldnames = reader.fieldnames or []
        rows = [dict(row) for row in reader]
    return list(fieldnames), rows


def _parse_float(raw: str) -> float | None:
    text = (raw or "").strip()
    if text == "":
        return None
    try:
        return float(text)
    except ValueError:
        return None


def load_ledger(cfg: dict[str, Any], ledger_dir: str | Path) -> LoadResult:
    """装载并校验全部台账表，返回 LoadResult。"""
    ledger_dir = Path(ledger_dir)
    validation_cfg = cfg["validation"]
    x_range = validation_cfg["coord_x_range"]
    y_range = validation_cfg["coord_y_range"]
    prop_ranges = validation_cfg["property_ranges"]

    result = LoadResult(ledger_dir=ledger_dir)

    def add_issue(severity: str, table: str, source_file: str, record_key: str,
                   field_path: str, code: str, message: str, raw_value: str = "") -> None:
        result.issues.append(Issue(
            severity=severity, table=table, source_file=source_file,
            record_key=record_key, field_path=field_path, code=code,
            message=message, raw_value=raw_value[:200],
        ))

    # ---------------- 坐标表 ----------------
    coord_file = ledger_dir / "coordinates.csv"
    coord_values: dict[str, tuple[float, float]] = {}
    coord_ok: dict[str, bool] = {}
    if not coord_file.exists():
        add_issue("error", "coordinates", coord_file.name, "", "table",
                  "TABLE_MISSING", "坐标表 coordinates.csv 不存在")
    else:
        headers, rows = _read_csv(coord_file)
        result.table_row_counts["coordinates"] = len(rows)
        cols = resolve_columns(headers, ["sample_id", "x_m", "y_m"])
        for offset, row in enumerate(rows):
            row_no = offset + 2
            sid = (row.get(cols.get("sample_id", ""), "") or "").strip() if cols.get("sample_id") else ""
            key = sid or f"row{row_no}"
            if not sid:
                add_issue("error", "coordinates", coord_file.name, key, "sample_id",
                          "MISSING_SAMPLE_ID", f"第 {row_no} 行采样点编号为空")
                continue
            if sid in result.registered_ids:
                add_issue("error", "coordinates", coord_file.name, sid, "sample_id",
                          "DUPLICATE_SAMPLE_ID", "坐标表中采样点编号重复")
            result.registered_ids.add(sid)

            x_raw = row.get(cols.get("x_m", ""), "") if cols.get("x_m") else ""
            y_raw = row.get(cols.get("y_m", ""), "") if cols.get("y_m") else ""
            x_val = _parse_float(x_raw)
            y_val = _parse_float(y_raw)
            ok = True
            if x_val is None:
                ok = False
                add_issue("error", "coordinates", coord_file.name, sid, "x_m",
                          "INVALID_OR_MISSING_NUMBER",
                          f"坐标 X 缺失或不是数值（行 {row_no}）", x_raw or "")
            elif not (x_range[0] <= x_val <= x_range[1]):
                ok = False
                add_issue("error", "coordinates", coord_file.name, sid, "x_m",
                          "COORD_OUT_OF_RANGE",
                          f"坐标 X={x_val} 超出配置范围 [{x_range[0]}, {x_range[1]}]（行 {row_no}）",
                          x_raw)
            if y_val is None:
                ok = False
                add_issue("error", "coordinates", coord_file.name, sid, "y_m",
                          "INVALID_OR_MISSING_NUMBER",
                          f"坐标 Y 缺失或不是数值（行 {row_no}）", y_raw or "")
            elif not (y_range[0] <= y_val <= y_range[1]):
                ok = False
                add_issue("error", "coordinates", coord_file.name, sid, "y_m",
                          "COORD_OUT_OF_RANGE",
                          f"坐标 Y={y_val} 超出配置范围 [{y_range[0]}, {y_range[1]}]（行 {row_no}）",
                          y_raw)
            if x_val is not None and y_val is not None:
                coord_values[sid] = (x_val, y_val)
            coord_ok[sid] = ok

    # ---------------- 层位描述表 ----------------
    horizon_file = ledger_dir / "horizons.csv"
    horizon_by_id: dict[str, str] = {}
    horizon_ok: dict[str, bool] = {}
    if not horizon_file.exists():
        add_issue("error", "horizons", horizon_file.name, "", "table",
                  "TABLE_MISSING", "层位描述表 horizons.csv 不存在")
    else:
        headers, rows = _read_csv(horizon_file)
        result.table_row_counts["horizons"] = len(rows)
        cols = resolve_columns(headers, ["sample_id", "horizon_description"])
        desc_col = cols.get("horizon_description")
        for offset, row in enumerate(rows):
            row_no = offset + 2
            sid = (row.get(cols.get("sample_id", ""), "") or "").strip() if cols.get("sample_id") else ""
            key = sid or f"row{row_no}"
            if not sid:
                add_issue("error", "horizons", horizon_file.name, key, "sample_id",
                          "MISSING_SAMPLE_ID", f"第 {row_no} 行采样点编号为空")
                continue
            if sid not in result.registered_ids:
                add_issue("error", "horizons", horizon_file.name, sid, "sample_id",
                          "ORPHAN_RECORD", "层位表记录的采样点未在坐标表登记")
            description = (row.get(desc_col, "") or "").strip() if desc_col else ""
            horizon_by_id[sid] = description
            if not description:
                horizon_ok[sid] = False
                add_issue("error", "horizons", horizon_file.name, sid,
                           "horizon_description", "EMPTY_HORIZON_DESCRIPTION",
                           f"层位描述为空（行 {row_no}），该点位不能进入有效样本")
            else:
                horizon_ok[sid] = True

    # ---------------- 实验测量表 ----------------
    measurement_file = ledger_dir / "measurements.csv"
    measurements_by_id: dict[str, dict[str, float]] = {}
    meas_ok: dict[str, bool] = {}
    if not measurement_file.exists():
        add_issue("error", "measurements", measurement_file.name, "", "table",
                  "TABLE_MISSING", "实验测量表 measurements.csv 不存在")
    else:
        headers, rows = _read_csv(measurement_file)
        result.table_row_counts["measurements"] = len(rows)
        cols = resolve_columns(headers, ["sample_id"] + PROPERTIES)
        for offset, row in enumerate(rows):
            row_no = offset + 2
            sid = (row.get(cols.get("sample_id", ""), "") or "").strip() if cols.get("sample_id") else ""
            key = sid or f"row{row_no}"
            if not sid:
                add_issue("error", "measurements", measurement_file.name, key, "sample_id",
                          "MISSING_SAMPLE_ID", f"第 {row_no} 行采样点编号为空")
                continue
            if sid not in result.registered_ids:
                add_issue("error", "measurements", measurement_file.name, sid, "sample_id",
                          "ORPHAN_RECORD", "测量表记录的采样点未在坐标表登记")
            values: dict[str, float] = {}
            row_ok = True
            for prop in PROPERTIES:
                col = cols.get(prop)
                raw = row.get(col, "") if col else ""
                value = _parse_float(raw)
                if value is None:
                    row_ok = False
                    add_issue("error", "measurements", measurement_file.name, sid, prop,
                              "INVALID_OR_MISSING_NUMBER",
                              f"性质 {prop} 缺失或不是数值（行 {row_no}）", raw or "")
                    continue
                low, high = prop_ranges[prop]
                if not (low <= value <= high):
                    row_ok = False
                    add_issue("error", "measurements", measurement_file.name, sid, prop,
                              "MEASUREMENT_OUT_OF_RANGE",
                              f"性质 {prop}={value} 超出物理合理范围 [{low}, {high}]", raw)
                values[prop] = value
            measurements_by_id[sid] = values
            meas_ok[sid] = row_ok and len(values) == len(PROPERTIES)

    # ---------------- 三表对齐：缺行检查 ----------------
    for sid in sorted(result.registered_ids):
        if sid not in horizon_by_id:
            add_issue("error", "horizons", horizon_file.name, sid, "sample_id",
                      "MISSING_TABLE_ROW", "坐标表已登记但层位描述表缺少该采样点行")
            horizon_ok[sid] = False
        if sid not in measurements_by_id:
            add_issue("error", "measurements", measurement_file.name, sid, "sample_id",
                      "MISSING_TABLE_ROW", "坐标表已登记但实验测量表缺少该采样点行")
            meas_ok[sid] = False

    # ---------------- 邻接关系表 ----------------
    adjacency_file = ledger_dir / "adjacency.csv"
    seen_pairs: set[tuple[str, str]] = set()
    if not adjacency_file.exists():
        add_issue("error", "adjacency", adjacency_file.name, "", "table",
                  "TABLE_MISSING", "邻接关系表 adjacency.csv 不存在")
    else:
        headers, rows = _read_csv(adjacency_file)
        result.table_row_counts["adjacency"] = len(rows)
        cols = resolve_columns(headers, ["edge_id", "sample_id_a", "sample_id_b"])
        for offset, row in enumerate(rows):
            row_no = offset + 2
            eid = (row.get(cols.get("edge_id", ""), "") or "").strip() if cols.get("edge_id") else ""
            eid = eid or f"row{row_no}"
            a = (row.get(cols.get("sample_id_a", ""), "") or "").strip() if cols.get("sample_id_a") else ""
            b = (row.get(cols.get("sample_id_b", ""), "") or "").strip() if cols.get("sample_id_b") else ""
            if not a:
                add_issue("error", "adjacency", adjacency_file.name, eid, "sample_id_a",
                          "MISSING_ENDPOINT", f"邻接边 {eid} 端点 A 为空（行 {row_no}）")
            if not b:
                add_issue("error", "adjacency", adjacency_file.name, eid, "sample_id_b",
                          "MISSING_ENDPOINT", f"邻接边 {eid} 端点 B 为空（行 {row_no}）")
            if a and a not in result.registered_ids:
                add_issue("error", "adjacency", adjacency_file.name, eid, "sample_id_a",
                          "ENDPOINT_NOT_REGISTERED",
                          f"邻接边 {eid} 端点 {a} 未在坐标表登记（行 {row_no}）", a)
            if b and b not in result.registered_ids:
                add_issue("error", "adjacency", adjacency_file.name, eid, "sample_id_b",
                          "ENDPOINT_NOT_REGISTERED",
                          f"邻接边 {eid} 端点 {b} 未在坐标表登记（行 {row_no}）", b)
            if a and b and a == b:
                add_issue("error", "adjacency", adjacency_file.name, eid, "sample_id_a",
                          "SELF_LOOP", f"邻接边 {eid} 两端为同一采样点 {a}，自环非法")
            result.adjacency_rows.append(AdjacencyRow(eid, a, b, row_no))
            if a and b and a != b and a in result.registered_ids and b in result.registered_ids:
                pair = tuple(sorted((a, b)))
                if pair in seen_pairs:
                    add_issue("info", "adjacency", adjacency_file.name, eid,
                               "sample_id_a,sample_id_b", "DUPLICATE_EDGE",
                               f"邻接边 {eid} 与已登记边 {pair} 重复，建图时去重")
                seen_pairs.add(pair)

    # 已登记但因字段不合格被排除的邻接边给出警告
    valid_id_set: set[str] = set()
    for sid in sorted(result.registered_ids):
        if coord_ok.get(sid) and horizon_ok.get(sid) and meas_ok.get(sid) and sid in coord_values:
            valid_id_set.add(sid)
    for edge in result.adjacency_rows:
        if edge.sample_id_a in result.registered_ids and edge.sample_id_b in result.registered_ids \
                and edge.sample_id_a != edge.sample_id_b:
            missing = [sid for sid in (edge.sample_id_a, edge.sample_id_b) if sid not in valid_id_set]
            if missing:
                add_issue("warning", "adjacency", adjacency_file.name, edge.edge_id,
                          "sample_id_a,sample_id_b", "EDGE_ENDPOINT_NOT_VALID_SAMPLE",
                          f"邻接边 {edge.edge_id} 端点 {missing} 未通过有效样本校验，建图时跳过")

    # ---------------- 汇总有效样本表 ----------------
    for sid in sorted(valid_id_set):
        x, y = coord_values[sid]
        result.samples.append(ValidSample(
            sample_id=sid, x=x, y=y,
            horizon=horizon_by_id.get(sid, ""),
            measurements=dict(measurements_by_id.get(sid, {})),
        ))
    return result
