"""三版本表结构描述读取、差异记录与列式块归一化。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import CANONICAL_FIELDS, SOURCE_UNKNOWN
from .model import ColumnBlock, make_columns

SCHEMA_FILES = {
    "v1": "table_v1.json",
    "v2": "table_v2.json",
    "v3": "table_v3.json",
}


@dataclass
class SchemaCatalog:
    schema_dir: Path
    versions: dict[str, dict[str, Any]]

    @classmethod
    def load(cls, schema_dir: str | Path) -> "SchemaCatalog":
        directory = Path(schema_dir)
        versions: dict[str, dict[str, Any]] = {}
        for version, filename in SCHEMA_FILES.items():
            path = directory / filename
            with path.open("r", encoding="utf-8") as handle:
                versions[version] = json.load(handle)
        return cls(schema_dir=directory, versions=versions)

    def field_spec(self, version: str, canonical: str) -> dict[str, Any]:
        for spec in self.versions[version]["fields"]:
            if spec["canonical"] == canonical:
                return spec
        raise KeyError(f"版本 {version} 缺少规范字段 {canonical}")

    def extra_spec(self, version: str, canonical: str) -> dict[str, Any]:
        for spec in self.versions[version].get("extra_columns", []):
            if spec["canonical"] == canonical:
                return spec
        raise KeyError(f"版本 {version} 缺少扩展列 {canonical}")

    def raw_name(self, version: str, canonical: str) -> str:
        return str(self.field_spec(version, canonical)["raw_name"])

    def decode_source(self, version: str, token: Any) -> str:
        """把某版本的来源标记原始值解码为规范来源码。

        严格按该版本编码表解码；跨版本污染或无法识别的标记返回 ``UNK``，
        由来源可解析过滤级收缩，而不是猜测。
        """
        spec = self.field_spec(version, "source")
        encoding = spec.get("encoding", {})
        if token is None:
            return SOURCE_UNKNOWN
        if isinstance(token, bool):
            return SOURCE_UNKNOWN
        if isinstance(token, (int, float)):
            return str(encoding.get(str(int(token)), SOURCE_UNKNOWN))
        text = str(token)
        if text in encoding:
            return str(encoding[text])
        if text.strip().isdigit() and text.strip() in encoding:
            return str(encoding[text.strip()])
        return SOURCE_UNKNOWN

    def decode_null_mask(self, version: str, raw_mask: Any) -> int:
        """把某版本空值位表达解码为统一规范位掩码（第 k 位对应 CANONICAL_FIELDS[k]）。"""
        spec = self.field_spec(version, "null_bitmap")
        expr = spec["null_expr"]
        kind = expr["kind"]
        canonical_mask = 0
        if kind == "bitmask_int":
            value = int(raw_mask or 0)
            bit_map = expr["bits"]
            for canonical, raw_bit in bit_map.items():
                if value & (1 << int(raw_bit)):
                    canonical_mask |= 1 << CANONICAL_FIELDS.index(canonical)
        elif kind == "hex_bitmask_reversed":
            if isinstance(raw_mask, int):
                byte_value = raw_mask
            else:
                text = str(raw_mask or "0").strip()
                if text.startswith("0x") or text.startswith("0X"):
                    text = text[2:]
                byte_value = int(text or "0", 16)
            bit_map = expr["bits"]
            for canonical, raw_bit in bit_map.items():
                if byte_value & (1 << int(raw_bit)):
                    canonical_mask |= 1 << CANONICAL_FIELDS.index(canonical)
        elif kind == "field_name_list":
            raw_names = raw_mask or []
            if isinstance(raw_names, str):
                raw_names = [item.strip() for item in raw_names.split(",") if item.strip()]
            name_to_canonical = {
                field["raw_name"]: field["canonical"]
                for field in self.versions[version]["fields"]
            }
            for raw_name in raw_names:
                canonical = name_to_canonical.get(str(raw_name))
                if canonical is not None:
                    canonical_mask |= 1 << CANONICAL_FIELDS.index(canonical)
        else:  # pragma: no cover - 防御未知表达
            raise ValueError(f"未知空值位图表达: {kind}")
        return canonical_mask & 0x3F

    def schema_diff_records(self) -> list[dict[str, Any]]:
        """三版本字段命名 / 来源编码 / 空值位表达差异记录。"""
        records: list[dict[str, Any]] = []
        for canonical in CANONICAL_FIELDS + ("null_bitmap",):
            row: dict[str, Any] = {"canonical_field": canonical}
            for version in ("v1", "v2", "v3"):
                spec = self.field_spec(version, canonical)
                row[f"{version}_raw_name"] = spec["raw_name"]
                row[f"{version}_dtype"] = spec.get("dtype")
                if canonical == "source":
                    row[f"{version}_encoding"] = json.dumps(
                        spec.get("encoding", {}), ensure_ascii=False, sort_keys=True
                    )
                    row[f"{version}_encoding_note"] = spec.get("encoding_note", "")
                if canonical == "null_bitmap":
                    expr = spec["null_expr"]
                    row[f"{version}_null_expr"] = json.dumps(expr, ensure_ascii=False, sort_keys=True)
                    row[f"{version}_null_note"] = expr.get("note", "")
            records.append(row)
        return records

    def field_provenance(self, raw_blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """每个块、每个规范字段的来源版本与原始字段名记录。"""
        records: list[dict[str, Any]] = []
        for block in raw_blocks:
            version = block["schema_version"]
            for canonical in CANONICAL_FIELDS + ("null_bitmap",):
                spec = self.field_spec(version, canonical)
                records.append(
                    {
                        "block_id": block["block_id"],
                        "train_id": block["train_id"],
                        "stage": block["stage"],
                        "schema_version": version,
                        "canonical_field": canonical,
                        "source_version": version,
                        "raw_name": spec["raw_name"],
                        "raw_dtype": spec.get("dtype"),
                    }
                )
        return records

    def normalize_block(self, raw_block: dict[str, Any]) -> ColumnBlock:
        """把一个版本化列式块归一为统一内部模型。"""
        version = raw_block["schema_version"]
        columns = raw_block["columns"]
        n = int(raw_block["row_count"])

        def raw_column(canonical: str) -> list[Any]:
            name = self.raw_name(version, canonical)
            if name not in columns:
                raise KeyError(f"块 {raw_block['block_id']} 缺少原始列 {name}（{version}/{canonical}）")
            values = columns[name]
            if len(values) != n:
                raise ValueError(
                    f"块 {raw_block['block_id']} 列 {name} 长度 {len(values)} 与 row_count {n} 不一致"
                )
            return values

        train_raw = raw_column("train_id")
        stage_raw = raw_column("stage")
        checkpoint_raw = raw_column("checkpoint_id")
        item_raw = raw_column("item")
        value_raw = raw_column("value")
        source_raw = raw_column("source")
        null_raw = raw_column("null_bitmap")
        arrival_raw = columns[self.extra_spec(version, "arrival_seq")["raw_name"]]
        event_raw = columns[self.extra_spec(version, "event_seq")["raw_name"]]
        link_raw = columns[self.extra_spec(version, "link_state")["raw_name"]]

        source_canonical = [self.decode_source(version, token) for token in source_raw]
        null_masks = [self.decode_null_mask(version, mask) for mask in null_raw]

        normalized = make_columns(
            train_ids=[None if value is None else str(value) for value in train_raw],
            stages=[None if value is None else str(value) for value in stage_raw],
            checkpoint_ids=[None if value is None else str(value) for value in checkpoint_raw],
            items=[None if value is None else str(value) for value in item_raw],
            values=[None if value is None else float(value) for value in value_raw],
            source_canonical=source_canonical,
            null_mask=null_masks,
            arrival_seq=[int(value) for value in arrival_raw],
            event_seq=[int(value) for value in event_raw],
            link_state=[str(value) for value in link_raw],
            raw_source_tokens=list(source_raw),
        )

        return ColumnBlock(
            block_id=raw_block["block_id"],
            train_id=str(raw_block["train_id"]),
            stage=str(raw_block["stage"]),
            stage_label=str(raw_block.get("stage_label", raw_block["stage"])),
            schema_version=version,
            cols=normalized,
            segments=raw_block.get("segments", []),
            expectation=raw_block.get("expect", []),
        )

    def normalize_all(self, raw_blocks: list[dict[str, Any]]) -> list[ColumnBlock]:
        return [self.normalize_block(block) for block in raw_blocks]


def load_raw_blocks(path: str | Path) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if "blocks" not in payload:
        raise ValueError(f"列式块文件 {path} 缺少 blocks 数组")
    return payload
