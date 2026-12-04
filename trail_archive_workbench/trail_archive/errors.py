"""统一错误码：图像损坏 E_DECODE，字段缺失 E_SCHEMA。"""
from __future__ import annotations

from pathlib import Path
from typing import Any


E_DECODE = "E_DECODE"
E_SCHEMA = "E_SCHEMA"
E_STATE = "E_STATE"


class WorkbenchError(Exception):
    """带业务错误码与定位信息的工作台异常。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        page_id: str | None = None,
        field_path: str | None = None,
        path: str | Path | None = None,
    ) -> None:
        self.code = code
        self.page_id = page_id
        self.field_path = field_path
        self.path = str(path) if path is not None else None
        loc = []
        if page_id:
            loc.append(f"page_id={page_id}")
        if field_path:
            loc.append(f"field={field_path}")
        if self.path:
            loc.append(f"path={self.path}")
        suffix = f" [{', '.join(loc)}]" if loc else ""
        super().__init__(f"{code}: {message}{suffix}")


def require_fields(
    obj: Any,
    required: list[str] | tuple[str, ...],
    *,
    page_id: str | None = None,
    path_prefix: str = "",
    source: str | Path | None = None,
) -> dict[str, Any]:
    """校验字典必填字段，缺失时抛 E_SCHEMA 并指出页面标识与字段路径。"""
    if not isinstance(obj, dict):
        raise WorkbenchError(
            E_SCHEMA,
            f"期望对象为字典，实际为 {type(obj).__name__}",
            page_id=page_id,
            field_path=path_prefix or "<root>",
            path=source,
        )
    for key in required:
        if key not in obj or obj[key] is None or obj[key] == "":
            field_path = f"{path_prefix}.{key}" if path_prefix else key
            raise WorkbenchError(
                E_SCHEMA,
                f"缺少必填字段 '{key}'",
                page_id=page_id or obj.get("page_id") or None,
                field_path=field_path,
                path=source,
            )
    return obj


def require_page_ref(manifest_entry: dict[str, Any], *, index: int, source: str | Path) -> str:
    """校验 manifest 中单个页面条目，返回 page_id。"""
    prefix = f"manifest.pages[{index}]"
    require_fields(
        manifest_entry,
        ["page_id", "dir", "scan"],
        path_prefix=prefix,
        source=source,
    )
    page_id = str(manifest_entry["page_id"])
    if not page_id or any(ch.isspace() for ch in page_id):
        raise WorkbenchError(
            E_SCHEMA,
            "page_id 不能为空或含空白字符",
            page_id=page_id or None,
            field_path=f"{prefix}.page_id",
            path=source,
        )
    return page_id
