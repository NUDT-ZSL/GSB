"""Load OCR blocks, issue/layout table and compute the publication anchor."""

from __future__ import annotations

import csv
import hashlib
import json
import shlex
from datetime import date
from pathlib import Path
from typing import Any

from .errors import InputFormatError


REQUIRED_ISSUE_COLUMNS = {"issue_id", "publish_date"}
NOTICE_CONTENT_CLASSES = {"notice", "advertisement", "ad", "public_notice", "告示", "启事", "广告"}
NOTICE_SECTION_MARKERS = ("启事", "广告", "告示", "招贴")


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_issues(path: str | Path) -> dict[str, Any]:
    issue_path = Path(path)
    if not issue_path.exists():
        raise InputFormatError(f"刊期对照表不存在：{issue_path}")
    with issue_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise InputFormatError("刊期对照表为空或缺少表头")
        columns = {name.strip() for name in reader.fieldnames if name}
        missing = REQUIRED_ISSUE_COLUMNS - columns
        if missing:
            raise InputFormatError(
                f"刊期对照表缺少必需列：{', '.join(sorted(missing))}；"
                "至少需要 issue_id,publish_date"
            )
        rows: list[dict[str, str]] = []
        for row_number, row in enumerate(reader, start=2):
            clean = {
                (key.strip() if key else key): (value.strip() if isinstance(value, str) else value)
                for key, value in row.items()
            }
            clean["_row_number"] = str(row_number)
            rows.append(clean)

    by_issue: dict[str, list[dict[str, str]]] = {}
    by_layout: dict[str, dict[str, str]] = {}
    for row in rows:
        issue_id = row.get("issue_id", "")
        if issue_id:
            by_issue.setdefault(issue_id, []).append(row)
        layout_ref = row.get("layout_ref", "")
        if layout_ref:
            if layout_ref in by_layout:
                raise InputFormatError(f"layout_ref 重复：{layout_ref}")
            by_layout[layout_ref] = row
    return {"rows": rows, "by_issue": by_issue, "by_layout": by_layout, "path": str(issue_path)}


def _parse_directive_payload(payload: str) -> dict[str, str]:
    try:
        tokens = shlex.split(payload)
    except ValueError as exc:
        raise InputFormatError(f"无法解析 @block 指令：{payload} ({exc})") from exc
    metadata: dict[str, str] = {}
    for token in tokens:
        if "=" not in token:
            raise InputFormatError(f"@block 指令中存在缺少 = 的字段：{token}")
        key, value = token.split("=", 1)
        metadata[key.strip()] = value.strip()
    if "block_id" not in metadata:
        raise InputFormatError("@block 指令必须包含 block_id")
    return metadata


def _load_annotated_text(path: Path) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    lines = path.read_text(encoding="utf-8").splitlines()
    index = 0
    while index < len(lines):
        stripped = lines[index].strip()
        if not stripped.startswith("@block"):
            index += 1
            continue
        header_line = index + 1
        metadata = _parse_directive_payload(stripped[len("@block"):].strip())
        content_lines: list[str] = []
        content_start_line = header_line + 1
        end_line: int | None = None
        index += 1
        while index < len(lines):
            if lines[index].strip() == "@endblock":
                end_line = index + 1
                break
            content_lines.append(lines[index])
            index += 1
        if end_line is None:
            raise InputFormatError(
                f"块 {metadata.get('block_id')} 从第 {header_line} 行开始，但缺少 @endblock"
            )
        block = dict(metadata)
        block.update(
            {
                "text": "\n".join(content_lines),
                "source_file": str(path),
                "source_format": "annotated_text",
                "header_line": header_line,
                "text_line_start": content_start_line,
                "text_line_end": end_line - 1,
                "end_line": end_line,
            }
        )
        blocks.append(block)
        index += 1
    if not blocks:
        raise InputFormatError(f"OCR 正文未解析到任何 @block 块：{path}")
    return blocks


def _normalize_json_block(raw: dict[str, Any], path: Path) -> dict[str, Any]:
    aliases = {
        "id": "block_id",
        "block": "block_id",
        "ocr_text": "text",
        "content": "text",
        "body": "text",
        "issue": "issue_id",
        "issue_id": "issue_id",
        "layout": "layout_ref",
        "layout_id": "layout_ref",
    }
    block: dict[str, Any] = {}
    for key, value in raw.items():
        target = aliases.get(key, key)
        block[target] = value
    if not block.get("block_id"):
        raise InputFormatError(f"JSON OCR 块缺少 block_id：{raw}")
    if not isinstance(block.get("text"), str):
        raise InputFormatError(f"OCR 块 {block['block_id']} 缺少字符串 text 字段")
    block.setdefault("source_file", str(path))
    block.setdefault("source_format", path.suffix.lstrip("."))
    return block


def load_ocr_blocks(path: str | Path) -> list[dict[str, Any]]:
    ocr_path = Path(path)
    if not ocr_path.exists():
        raise InputFormatError(f"版面 OCR 正文不存在：{ocr_path}")
    suffix = ocr_path.suffix.lower()
    if suffix == ".txt" or suffix == ".text":
        return _load_annotated_text(ocr_path)
    if suffix == ".jsonl":
        blocks: list[dict[str, Any]] = []
        for line_number, line in enumerate(ocr_path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                raw = json.loads(line)
            except json.JSONDecodeError as exc:
                raise InputFormatError(f"第 {line_number} 行不是合法 JSON：{exc}") from exc
            blocks.append(_normalize_json_block(raw, ocr_path))
        if not blocks:
            raise InputFormatError(f"JSONL OCR 文件没有块：{ocr_path}")
        return blocks
    if suffix == ".json":
        payload = json.loads(ocr_path.read_text(encoding="utf-8"))
        if isinstance(payload, dict):
            raw_blocks = payload.get("blocks") or payload.get("ocr_blocks")
            if not isinstance(raw_blocks, list):
                raise InputFormatError("JSON OCR 文件需要包含 blocks 数组")
        elif isinstance(payload, list):
            raw_blocks = payload
        else:
            raise InputFormatError("JSON OCR 顶层必须是块数组或含 blocks 的对象")
        return [_normalize_json_block(raw, ocr_path) for raw in raw_blocks]
    raise InputFormatError(f"不支持的 OCR 文件格式：{suffix}（支持 .txt/.json/.jsonl）")


def build_anchor(block: dict[str, Any], issues: dict[str, Any]) -> dict[str, Any]:
    issue_id = str(block.get("issue_id") or "").strip()
    layout_ref = str(block.get("layout_ref") or "").strip()
    layout_row = issues["by_layout"].get(layout_ref) if layout_ref else None
    issue_rows = issues["by_issue"].get(issue_id, []) if issue_id else []
    row = layout_row or (issue_rows[0] if issue_rows else None)

    anchor: dict[str, Any] = {
        "status": "ok",
        "issue_id": (row or {}).get("issue_id") or issue_id or None,
        "issue_no": (row or {}).get("issue_no") or block.get("issue_no"),
        "publish_date": None,
        "newspaper": (row or {}).get("newspaper") or block.get("newspaper"),
        "table_section": (row or {}).get("section"),
        "table_page": (row or {}).get("page"),
        "table_column": (row or {}).get("column"),
        "table_position": (row or {}).get("position"),
        "layout_ref": layout_ref or (row or {}).get("layout_ref"),
        "table_content_class": (row or {}).get("content_class"),
        "row_number": (row or {}).get("_row_number"),
        "warnings": [],
    }

    if layout_row and issue_id and layout_row.get("issue_id") != issue_id:
        anchor["warnings"].append(
            f"OCR 块 issue_id={issue_id} 与 layout_ref={layout_ref} 对应期号 "
            f"{layout_row.get('issue_id')} 不一致；以刊期对照表版面行锚点为准"
        )

    publish_date = (row or {}).get("publish_date", "").strip() if row else ""
    if not row:
        anchor["status"] = "missing_issue"
        anchor["reason"] = f"期号 {issue_id or '<空>'} 未在刊期对照表中找到对应行"
        return anchor
    if not publish_date:
        anchor["status"] = "missing_publish_date"
        anchor["reason"] = f"期号 {issue_id} 在刊期对照表中的出版日期为空"
        return anchor
    try:
        date.fromisoformat(publish_date)
    except ValueError as exc:
        anchor["status"] = "invalid_publish_date"
        anchor["reason"] = f"出版日期 {publish_date} 不是 YYYY-MM-DD：{exc}"
        return anchor
    anchor["publish_date"] = publish_date
    return anchor


def classify_block(block: dict[str, Any], anchor: dict[str, Any]) -> tuple[bool, str | None]:
    """Return ``(is_news, exclusion_reason)`` using table/column identifiers."""
    content_class = str(
        anchor.get("table_content_class") or block.get("content_class") or "news"
    ).strip().lower()
    section = str(anchor.get("table_section") or block.get("section") or "").strip()
    if content_class in NOTICE_CONTENT_CLASSES:
        return False, f"栏目标识 content_class={content_class} 属于非新闻告示/广告，已隔离"
    if any(marker in section for marker in NOTICE_SECTION_MARKERS):
        return False, f"栏目“{section}”属于启事/广告/告示类，已按栏目标识隔离"
    return True, None


def block_source_coordinates(block: dict[str, Any], anchor: dict[str, Any]) -> dict[str, Any]:
    return {
        "source_file": block.get("source_file"),
        "source_format": block.get("source_format"),
        "block_id": block["block_id"],
        "issue_id": anchor.get("issue_id") or block.get("issue_id"),
        "issue_no": anchor.get("issue_no") or block.get("issue_no"),
        "layout_ref": anchor.get("layout_ref") or block.get("layout_ref"),
        "section": anchor.get("table_section") or block.get("section"),
        "page": anchor.get("table_page") or block.get("page"),
        "column": anchor.get("table_column") or block.get("column"),
        "position": anchor.get("table_position") or block.get("position"),
        "bbox": block.get("bbox"),
        "header_line": block.get("header_line"),
        "text_line_start": block.get("text_line_start"),
        "text_line_end": block.get("text_line_end"),
        "end_line": block.get("end_line"),
        "table_row": anchor.get("row_number"),
    }
