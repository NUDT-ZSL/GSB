"""Join-key type normalization shared by the build and scan sides."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from .errors import KeyNormalizationError


_INTEGER_AFFINITIES = ("INT", "INTEGER", "BIGINT", "SMALLINT", "TINYINT")
_TEXT_AFFINITIES = ("CHAR", "VARCHAR", "TEXT", "CLOB", "STRING")


def infer_key_type(declared_sql_type: str | None, *, length: int | None = None) -> str:
    """Map a SQLite declared type or plan type to a filter key kind."""

    value = (declared_sql_type or "").strip().upper()
    if not value:
        return "text"
    base = value.split("(", 1)[0].strip()
    if any(base.startswith(prefix) for prefix in _INTEGER_AFFINITIES):
        return "int"
    if any(base.startswith(prefix) for prefix in _TEXT_AFFINITIES):
        return "fixedstr" if length is not None else "text"
    if base in {"REAL", "DOUBLE", "FLOAT", "NUMERIC", "DECIMAL"}:
        return "int"
    return "text"


def _type_family(kind: str) -> str:
    return "int" if kind == "int" else "string"


@dataclass(frozen=True)
class KeySpec:
    """A normalized representation of a join key column."""

    column: str
    kind: str
    length: int | None = None
    nullable: bool = False
    declared_type: str | None = None

    def __post_init__(self) -> None:
        if not self.column:
            raise KeyNormalizationError("连接键列名为空")
        kind = self.kind.lower().strip()
        aliases = {
            "integer": "int",
            "bigint": "int",
            "str": "text",
            "string": "text",
            "char": "fixedstr",
            "varchar": "text",
        }
        kind = aliases.get(kind, kind)
        if kind not in {"int", "text", "fixedstr"}:
            raise KeyNormalizationError(f"不支持的连接键类型: {self.kind}")
        object.__setattr__(self, "kind", kind)

    @classmethod
    def from_plan(
        cls,
        value: dict[str, Any] | None,
        *,
        sql_declared_type: str | None = None,
    ) -> "KeySpec":
        if not value:
            raise KeyNormalizationError("计划缺少连接键声明")
        column = value.get("column")
        if not column:
            raise KeyNormalizationError("计划连接键缺少 column")
        declared = value.get("type") or value.get("declared_type") or sql_declared_type
        length = value.get("length")
        if length is not None:
            length = int(length)
        kind = infer_key_type(declared, length=length) if value.get("type") is None else str(value["type"])
        return cls(
            column=str(column),
            kind=kind,
            length=length,
            nullable=bool(value.get("nullable", False)),
            declared_type=declared,
        )

    @property
    def family(self) -> str:
        return _type_family(self.kind)

    def normalize(self, value: Any) -> str | None:
        """Return the canonical filter representation; ``None`` means empty/null."""

        if value is None:
            return None
        if isinstance(value, bytes):
            try:
                value = value.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise KeyNormalizationError(
                    f"连接键 {self.column} 的字节值无法按 UTF-8 解码"
                ) from exc
        if self.kind == "int":
            return self._normalize_int(value)
        return self._normalize_string(value)

    def _normalize_int(self, value: Any) -> str | None:
        if isinstance(value, bool):
            return "1" if value else "0"
        if isinstance(value, int):
            return str(value)
        if isinstance(value, float):
            if not math.isfinite(value) or not value.is_integer():
                raise KeyNormalizationError(
                    f"连接键 {self.column} 的浮点值不是整数: {value!r}"
                )
            return str(int(value))
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return None
            try:
                return str(int(text, 10))
            except ValueError as exc:
                raise KeyNormalizationError(
                    f"连接键 {self.column} 不是可用整数: {value!r}"
                ) from exc
        raise KeyNormalizationError(
            f"连接键 {self.column} 的类型无法按整数归一: {type(value).__name__}"
        )

    def _normalize_string(self, value: Any) -> str | None:
        if isinstance(value, str):
            text = value
        else:
            text = str(value)
        if text == "":
            return None
        if self.kind == "fixedstr" and self.length is not None and len(text) > self.length:
            raise KeyNormalizationError(
                f"定长键 {self.column} 长度超过声明值 {self.length}: {text!r}"
            )
        return text

    def sort_value(self, normalized: str) -> Any:
        if self.kind == "int":
            return int(normalized)
        return normalized

    def normalize_sort_value(self, raw: Any) -> Any | None:
        normalized = self.normalize(raw)
        if normalized is None:
            return None
        return self.sort_value(normalized)


def normalize_key_set(spec: KeySpec, values: list[Any]) -> tuple[set[str], int, int]:
    """Return (canonical non-null set, null count, invalid count)."""

    result: set[str] = set()
    null_count = 0
    invalid_count = 0
    for value in values:
        try:
            normalized = spec.normalize(value)
        except KeyNormalizationError:
            invalid_count += 1
            continue
        if normalized is None:
            null_count += 1
            continue
        result.add(normalized)
    return result, null_count, invalid_count
