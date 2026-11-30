from __future__ import annotations

import re
from pathlib import Path

from .models import WorkOrder
from .normalization import normalize_wheel_id, parse_iso_or_chinese_date, parse_wheel_ids


class WorkOrderParseError(ValueError):
    def __init__(self, path: str, message: str, line_number: int | None = None):
        self.path = path
        self.message = message
        self.line_number = line_number
        location = f"{path}:{line_number}" if line_number else path
        super().__init__(f"{location}: {message}")


_HEADER_ALIASES = {
    "工单编号": "work_order_id",
    "检修单号": "work_order_id",
    "work_order_id": "work_order_id",
    "检修日期": "inspection_date",
    "检查日期": "inspection_date",
    "inspection_date": "inspection_date",
    "轮对编号": "wheel_ids",
    "轮对号": "wheel_ids",
    "wheel_id": "wheel_ids",
    "叙述": "narrative",
    "检修叙述": "narrative",
    "工单内容": "narrative",
    "narrative": "narrative",
}

_HEADER_RE = re.compile(r"^([^：:\n]{1,20})\s*[：:]\s*(.*)$")


def parse_work_order(text: str, path: str = "<memory>") -> WorkOrder:
    if not text.strip():
        raise WorkOrderParseError(path, "工单文件为空", 1)

    lines = text.splitlines(keepends=True)
    cursor = 0
    metadata: dict[str, str] = {}
    narrative_segments: list[tuple[str, int]] = []
    narrative_found = False

    for line_number, line in enumerate(lines, start=1):
        line_without_newline = line.rstrip("\r\n")
        match = _HEADER_RE.match(line_without_newline)
        key = None
        value = ""
        if match:
            raw_key = match.group(1).strip()
            key = _HEADER_ALIASES.get(raw_key.lower()) or _HEADER_ALIASES.get(raw_key)
            value = match.group(2)

        if key == "narrative":
            narrative_found = True
            inline = value
            inline_start = cursor + match.start(2)
            if inline.strip():
                leading = len(inline) - len(inline.lstrip())
                narrative_segments.append((inline.lstrip(), inline_start + leading))
            cursor += len(line)
            continue

        if narrative_found:
            if line_without_newline or narrative_segments:
                narrative_segments.append((line_without_newline, cursor))
            cursor += len(line)
            continue

        if key:
            metadata[key] = value.strip()
            cursor += len(line)
            continue

        if not line_without_newline.strip():
            cursor += len(line)
            continue

        narrative_found = True
        narrative_segments.append((line_without_newline, cursor))
        cursor += len(line)

    if not narrative_segments:
        raise WorkOrderParseError(path, "缺少检修叙述内容", 1)

    narrative = "\n".join(segment for segment, _ in narrative_segments).strip()
    if not narrative:
        raise WorkOrderParseError(path, "缺少检修叙述内容", 1)

    first_segment = next((segment for segment in narrative_segments if segment[0].strip()), None)
    assert first_segment is not None
    narrative_start = first_segment[1] + len(first_segment[0]) - len(first_segment[0].lstrip())

    inspection_date = parse_iso_or_chinese_date(metadata.get("inspection_date"))
    if metadata.get("inspection_date") and inspection_date is None:
        raise WorkOrderParseError(path, f"检修日期格式无效：{metadata['inspection_date']}")

    wheel_ids = parse_wheel_ids(metadata.get("wheel_ids"))
    if not wheel_ids:
        wheel_ids = parse_wheel_ids(narrative)

    work_order_id = metadata.get("work_order_id") or Path(path).stem
    return WorkOrder(
        path=path,
        work_order_id=work_order_id,
        wheel_ids=wheel_ids,
        inspection_date=inspection_date,
        narrative=narrative,
        raw_text=text,
        narrative_start=narrative_start,
        metadata=metadata,
    )


def load_work_order(path: str | Path) -> WorkOrder:
    file_path = Path(path)
    try:
        text = file_path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise WorkOrderParseError(str(file_path), "文件不是有效的 UTF-8 编码") from exc
    except OSError as exc:
        raise WorkOrderParseError(str(file_path), f"无法读取文件：{exc}") from exc
    return parse_work_order(text, str(file_path))


def load_work_orders(directory: str | Path) -> list[WorkOrder]:
    path = Path(directory)
    if not path.is_dir():
        raise WorkOrderParseError(str(path), "工单目录不存在")
    files = sorted(
        file
        for file in path.iterdir()
        if file.is_file() and file.suffix.lower() in {".txt", ".md"}
    )
    if not files:
        raise WorkOrderParseError(str(path), "工单目录中没有 .txt 或 .md 文件")
    return [load_work_order(file) for file in files]
