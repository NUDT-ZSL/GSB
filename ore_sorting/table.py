"""轻量表格容器与 CSV/JSON 读写，避免引入 pandas 依赖。

Table 内部以“按列存储的 numpy 数组 + 字符串 ID 列”的方式组织数据，
支持按行索引切片、按列取值与追加新列，足以支撑整条离线流水线。
"""

import csv
import json
import math

import numpy as np


class Table:
    """按列存储的表格。

    参数
    ----
    columns : 列名顺序
    data    : dict[列名, np.ndarray | list[str]]
    """

    def __init__(self, columns, data):
        self.columns = list(columns)
        self.data = data

    def __len__(self):
        return len(self.data[self.columns[0]])

    def col(self, name):
        return self.data[name]

    def set_col(self, name, values):
        if name not in self.data:
            self.columns.append(name)
        self.data[name] = np.asarray(values, dtype=float)

    def row(self, idx):
        out = {}
        for name in self.columns:
            value = self.data[name][idx]
            out[name] = value
        return out

    def take(self, indices):
        indices = np.asarray(indices)
        new_data = {}
        for name in self.columns:
            new_data[name] = self.data[name][indices]
        return Table(self.columns, new_data)

    def matrix(self, col_names):
        return np.column_stack([np.asarray(self.data[name], dtype=float) for name in col_names])

    def to_csv(self, path, float_format="%.6f"):
        with open(path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(self.columns)
            n_rows = len(self)
            for i in range(n_rows):
                row = []
                for name in self.columns:
                    value = self.data[name][i]
                    if isinstance(value, str):
                        row.append(value)
                    elif isinstance(value, (np.floating, float)):
                        row.append(float_format % float(value))
                    else:
                        row.append(str(value))
                writer.writerow(row)


def _to_float(token):
    """把 CSV 字段转 float；空串/非数字返回 nan。"""
    if not isinstance(token, str):
        return float(token)
    token = token.strip()
    if token == "":
        return float("nan")
    try:
        return float(token)
    except ValueError:
        return float("nan")


def read_csv_raw(path):
    """读取 CSV 为 dict[列名, list[str]]，保留原始文本以便定位坏数据。"""
    with open(path, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        header = reader.fieldnames or []
        rows = [dict(r) for r in reader]
    return header, rows


def write_json(path, obj):
    """把 dict/list 结构写成 UTF-8 JSON，numpy 类型统一转换。"""

    def default(value):
        if isinstance(value, (np.integer,)):
            return int(value)
        if isinstance(value, (np.floating,)):
            value = float(value)
            return value if math.isfinite(value) else None
        if isinstance(value, np.ndarray):
            return value.tolist()
        raise TypeError(f"不可序列化的类型: {type(value)!r}")

    with open(path, "w", encoding="utf-8") as handle:
        json.dump(obj, handle, ensure_ascii=False, indent=2, default=default)


def build_table_from_rows(columns, rows, numeric_cols):
    """把原始字符串行组装成 Table；numeric_cols 转为 float 数组。"""
    data = {}
    n = len(rows)
    for name in columns:
        if name in numeric_cols:
            data[name] = np.array([_to_float(r.get(name, "")) for r in rows], dtype=float)
        else:
            data[name] = np.array([(r.get(name, "") or "").strip() for r in rows])
    return Table(columns, data)
