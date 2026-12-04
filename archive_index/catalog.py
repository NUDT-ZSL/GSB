"""档案目录文件解析、校验与倒排归集（业务要求 1）。

目录文本格式（UTF-8，``#`` 开头为注释/元数据）::

    # archive-catalog/1
    # seed: 42
    # fields: archive_id|terms|open_year|security
    100001|经济,合同|2018|公开

字段约定：
- archive_id：纯十进制档案号（允许前导零），索引中以 int 数值升序排列；
- terms：主题词集合，逗号（中英文）/分号分隔；
- open_year：整数年份，默认合法区间 [1900, 2100]；
- security：密级中文标签或英文键（见 model.SECURITY_ALIASES）。

无效裁决：
- 档案号缺失/非数字、年份缺失/非整数/越界、密级未知、字段数不对、无主题词
  → 行级无效，记录原因；
- 同一档案号多次出现且字段（主题词/年份/密级）不一致 → 同组全部标记
  ``duplicate_conflict``，不进入倒排列表；
- 同一档案号完全相同的重复行视为重复副本，只保留一条合法记录。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .model import (
    CATALOG_FORMAT,
    YEAR_MAX,
    YEAR_MIN,
    Catalog,
    InvalidEntry,
    Record,
    TermStat,
    normalize_security,
)

FIELD_SEP = "|"
TERM_SPLIT_RE = re.compile(r"[,，;；、]+")
DIGITS_RE = re.compile(r"^[0-9]+$")
YEAR_RE = re.compile(r"^-?[0-9]+$")

#: 无效原因常量（同时用于报告分类与测试断言）。
REASON_MALFORMED_FIELDS = "malformed_fields"
REASON_MISSING_ARCHIVE_ID = "missing_archive_id"
REASON_BAD_ARCHIVE_ID = "bad_archive_id"
REASON_MISSING_TERMS = "missing_terms"
REASON_BAD_YEAR = "bad_open_year"
REASON_YEAR_OUT_OF_RANGE = "year_out_of_range"
REASON_INVALID_SECURITY = "invalid_security"
REASON_DUPLICATE_CONFLICT = "duplicate_conflict"


@dataclass
class _ParsedRow:
    line_no: int
    raw_line: str
    archive_no: str | None
    archive_id: int | None
    terms: tuple[str, ...]
    open_year: int | None
    security: str | None
    reasons: list[str] = field(default_factory=list)

    @property
    def structurally_valid(self) -> bool:
        return not self.reasons and self.archive_id is not None

    def signature(self) -> tuple[tuple[str, ...], int, str]:
        return (self.terms, self.open_year if self.open_year is not None else -1, self.security or "")


def _split_terms(raw: str) -> tuple[tuple[str, ...], bool]:
    parts = [part.strip() for part in TERM_SPLIT_RE.split(raw) if part.strip()]
    if not parts:
        return (), False
    unique = tuple(sorted(dict.fromkeys(parts)))
    return unique, True


def parse_catalog_text(
    text: str,
    *,
    path: str | None = None,
    year_min: int = YEAR_MIN,
    year_max: int = YEAR_MAX,
    sha256: str | None = None,
) -> Catalog:
    """解析目录文本并完成全部校验与归集。"""
    if year_min > year_max:
        raise ValueError(f"年份边界非法: year_min={year_min} > year_max={year_max}")

    header: dict[str, str] = {}
    rows: list[_ParsedRow] = []
    invalid: list[InvalidEntry] = []

    for line_index, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            meta = line[1:].strip()
            if ":" in meta:
                key, value = meta.split(":", 1)
                header[key.strip()] = value.strip()
            else:
                header.setdefault("format", meta)
            continue
        rows.append(_parse_data_line(line_index, raw.rstrip("\n"), line, year_min, year_max))

    reason_counts: dict[str, int] = {}
    invalid_term_refs: dict[str, dict[str, int]] = {}

    def mark_invalid(row: _ParsedRow, reasons: list[str]) -> None:
        merged = list(dict.fromkeys(row.reasons + reasons))
        entry = InvalidEntry(
            line_no=row.line_no,
            raw_line=row.raw_line,
            archive_no=row.archive_no,
            terms=row.terms,
            reasons=merged,
        )
        invalid.append(entry)
        for reason in merged:
            reason_counts[reason] = reason_counts.get(reason, 0) + 1
        for term in row.terms:
            bucket = invalid_term_refs.setdefault(term, {})
            for reason in merged:
                bucket[reason] = bucket.get(reason, 0) + 1

    # 行级无效先落账。
    candidate_groups: dict[int, list[_ParsedRow]] = {}
    for row in rows:
        if row.reasons:
            mark_invalid(row, [])
            continue
        assert row.archive_id is not None
        candidate_groups.setdefault(row.archive_id, []).append(row)

    # 同档案号重复裁决：字段不一致整组无效；完全相同去重保留一条。
    records_by_id: dict[int, Record] = {}
    duplicate_replicas = 0
    for archive_id in sorted(candidate_groups):
        group = candidate_groups[archive_id]
        signatures = {row.signature() for row in group}
        if len(group) > 1 and len(signatures) > 1:
            for row in group:
                mark_invalid(row, [REASON_DUPLICATE_CONFLICT])
            continue
        chosen = group[0]
        duplicate_replicas += len(group) - 1
        records_by_id[archive_id] = Record(
            archive_id=archive_id,
            archive_no=chosen.archive_no or str(archive_id),
            terms=chosen.terms,
            open_year=chosen.open_year,  # type: ignore[arg-type]
            security=chosen.security or "",
            line_no=chosen.line_no,
        )

    valid_records = [records_by_id[archive_id] for archive_id in sorted(records_by_id)]

    # 按主题词归集并按档案号数值升序去重（合法记录档案号唯一，去重为防御性步骤）。
    postings: dict[str, list[int]] = {}
    for record in valid_records:
        for term in record.terms:
            postings.setdefault(term, []).append(record.archive_id)
    for term in postings:
        postings[term] = sorted(set(postings[term]))

    term_stats: dict[str, TermStat] = {}
    for term, doc_ids in postings.items():
        term_stats[term] = TermStat(
            term=term,
            term_frequency=len(doc_ids),
            list_length=len(doc_ids),
            invalid_refs=dict(sorted(invalid_term_refs.get(term, {}).items())),
        )

    return Catalog(
        path=path,
        records=records_by_id,
        valid_records=valid_records,
        invalid=invalid,
        postings=postings,
        term_stats=term_stats,
        invalid_reason_counts=dict(sorted(reason_counts.items())),
        invalid_term_refs=invalid_term_refs,
        duplicate_replicas=duplicate_replicas,
        header=header,
        sha256=sha256,
    )


def _parse_data_line(
    line_no: int,
    raw_line: str,
    stripped: str,
    year_min: int,
    year_max: int,
) -> _ParsedRow:
    reasons: list[str] = []
    fields = stripped.split(FIELD_SEP)
    if len(fields) != 4:
        return _ParsedRow(
            line_no=line_no,
            raw_line=raw_line,
            archive_no=(fields[0].strip() if fields else None),
            archive_id=None,
            terms=(),
            open_year=None,
            security=None,
            reasons=[REASON_MALFORMED_FIELDS],
        )

    archive_no_raw = fields[0].strip()
    terms_raw = fields[1].strip()
    year_raw = fields[2].strip()
    security_raw = fields[3].strip()

    archive_id: int | None = None
    archive_no: str | None = archive_no_raw or None
    if not archive_no_raw:
        reasons.append(REASON_MISSING_ARCHIVE_ID)
    elif not DIGITS_RE.match(archive_no_raw):
        reasons.append(REASON_BAD_ARCHIVE_ID)
    else:
        archive_id = int(archive_no_raw)
        if archive_id <= 0:
            reasons.append(REASON_BAD_ARCHIVE_ID)
            archive_id = None

    terms, terms_ok = _split_terms(terms_raw)
    if not terms_ok:
        reasons.append(REASON_MISSING_TERMS)

    open_year: int | None = None
    if not year_raw:
        reasons.append(REASON_BAD_YEAR)
    elif not YEAR_RE.match(year_raw):
        reasons.append(REASON_BAD_YEAR)
    else:
        open_year = int(year_raw)
        if open_year < year_min or open_year > year_max:
            reasons.append(REASON_YEAR_OUT_OF_RANGE)
            open_year = None

    security: str | None = None
    if not security_raw:
        reasons.append(REASON_INVALID_SECURITY)
    else:
        try:
            security = normalize_security(security_raw)
        except ValueError:
            reasons.append(REASON_INVALID_SECURITY)

    return _ParsedRow(
        line_no=line_no,
        raw_line=raw_line,
        archive_no=archive_no,
        archive_id=archive_id,
        terms=terms,
        open_year=open_year,
        security=security,
        reasons=reasons,
    )


def parse_catalog(path: str | Path, *, year_min: int = YEAR_MIN, year_max: int = YEAR_MAX) -> Catalog:
    """从本地目录文件解析 Catalog，并计算文件 SHA256 供账目溯源。"""
    file_path = Path(path)
    data = file_path.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    text = data.decode("utf-8")
    return parse_catalog_text(
        text,
        path=str(file_path),
        year_min=year_min,
        year_max=year_max,
        sha256=sha,
    )


def catalog_stats_dict(catalog: Catalog) -> dict[str, Any]:
    """生成要求 1 的词项统计输出结构。"""
    return {
        "format": CATALOG_FORMAT,
        "source_catalog": catalog.path,
        "catalog_sha256": catalog.sha256,
        "header": catalog.header,
        "valid_record_count": len(catalog.valid_records),
        "invalid_entry_count": len(catalog.invalid),
        "duplicate_replicas": catalog.duplicate_replicas,
        "invalid_reason_counts": catalog.invalid_reason_counts,
        "term_count": len(catalog.postings),
        "terms": [
            {
                **catalog.term_stats[term].to_dict(),
                "doc_ids": catalog.postings[term],
            }
            for term in catalog.term_names
        ],
        "invalid_entries": [entry.to_dict() for entry in catalog.invalid],
    }
