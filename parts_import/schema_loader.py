"""表定义与约束声明的加载、校验与物理 DDL 生成。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schema" / "table_definitions.json"


def load_schema(path: str | Path | None = None) -> dict[str, Any]:
    schema_path = Path(path) if path else SCHEMA_PATH
    with schema_path.open("r", encoding="utf-8") as handle:
        schema = json.load(handle)
    validate_schema(schema)
    return schema


def validate_schema(schema: dict[str, Any]) -> None:
    if "tables" not in schema or not schema["tables"]:
        raise ValueError("约束声明缺少 tables")
    table_names = {table["name"] for table in schema["tables"]}
    for table in schema["tables"]:
        if not table.get("primary_key"):
            raise ValueError(f"表 {table.get('name')} 缺少主键声明")
        columns = {col["name"] for col in table["columns"]}
        pk = table["primary_key"]
        if any(key not in columns for key in pk):
            raise ValueError(f"表 {table['name']} 主键列未在 columns 中声明")
        for uc in table.get("unique_constraints", []):
            if any(col not in columns for col in uc["columns"]):
                raise ValueError(f"表 {table['name']} 唯一约束 {uc['name']} 引用未知列")
            if uc.get("timing") not in ("IMMEDIATE", "DEFERRED"):
                raise ValueError(f"约束 {uc['name']} 检查时机非法: {uc.get('timing')}")
        for fk in table.get("foreign_keys", []):
            ref_table = fk["references"]["table"]
            if ref_table not in table_names:
                raise ValueError(f"外键 {fk['name']} 引用未知表 {ref_table}")
            if any(col not in columns for col in fk["columns"]):
                raise ValueError(f"外键 {fk['name']} 引用未知列")
            ref_cols = fk["references"]["columns"]
            ref_table_def = next(t for t in schema["tables"] if t["name"] == ref_table)
            if any(col not in {c["name"] for c in ref_table_def["columns"]} for col in ref_cols):
                raise ValueError(f"外键 {fk['name']} 被引用列不存在")
            if fk.get("timing") not in ("IMMEDIATE", "DEFERRED"):
                raise ValueError(f"外键 {fk['name']} 检查时机非法")


def table_map(schema: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {table["name"]: table for table in schema["tables"]}


def primary_key(table: dict[str, Any]) -> str:
    return table["primary_key"][0]


def physical_ddl(table: dict[str, Any]) -> str:
    """生成物理建表语句：仅落地列与主键；逻辑约束时机由引擎按声明执行。"""
    col_defs: list[str] = []
    for col in table["columns"]:
        definition = f'"{col["name"]}" {col.get("type", "TEXT")}'
        if col.get("not_null"):
            definition += " NOT NULL"
        col_defs.append(definition)
    pk_cols = ", ".join(f'"{col}"' for col in table["primary_key"])
    col_defs.append(f"PRIMARY KEY ({pk_cols})")
    return f'CREATE TABLE "{table["name"]}" (\n  ' + ",\n  ".join(col_defs) + "\n)"


def all_foreign_keys(schema: dict[str, Any]) -> list[dict[str, Any]]:
    fks: list[dict[str, Any]] = []
    for table in schema["tables"]:
        for fk in table.get("foreign_keys", []):
            fk = dict(fk)
            fk["source_table"] = table["name"]
            fks.append(fk)
    return fks


def deferred_foreign_keys(schema: dict[str, Any]) -> list[dict[str, Any]]:
    return [fk for fk in all_foreign_keys(schema) if fk.get("timing") == "DEFERRED"]


def immediate_constraints_for_table(schema: dict[str, Any], table_name: str) -> dict[str, list[dict[str, Any]]]:
    table = table_map(schema)[table_name]
    return {
        "unique": [uc for uc in table.get("unique_constraints", []) if uc.get("timing") == "IMMEDIATE"],
        "foreign_keys": [fk for fk in table.get("foreign_keys", []) if fk.get("timing") == "IMMEDIATE"],
    }


def family_labels(schema: dict[str, Any]) -> dict[str, str]:
    return {item["family_id"]: item.get("label", item["family_id"]) for item in schema.get("part_families", [])}
