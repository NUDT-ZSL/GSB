from __future__ import annotations

import hashlib
import re
from pathlib import Path

from .config import ReviewConfig
from .extraction import classify_and_extract
from .models import Clause, Document
from .normalization import clause_number, normalize_date, normalize_text, normalize_version, slugify


_CLAUSE_HEADING_RE = re.compile(
    r"^\s{0,3}(?:#{1,6}\s*)?"
    r"(?:"
    r"第\s*(?P<cn>[零〇○一二三四五六七八九十百两0-9]+)\s*条"
    r"|"
    r"(?:(?P<num>\d+(?:\.\d+){0,3})\s*[、.．])"
    r")"
    r"\s*(?P<rest>.*?)\s*$"
)

_METADATA_KEYS = {
    "标题": "title",
    "合同名称": "title",
    "文件名称": "title",
    "文档名称": "title",
    "文档类型": "doc_type",
    "合同类型": "doc_type",
    "文件类型": "doc_type",
    "合同编号": "contract_no",
    "协议编号": "contract_no",
    "文件编号": "contract_no",
    "主合同编号": "parent_contract_no",
    "主合同号": "parent_contract_no",
    "版本号": "version",
    "版本": "version",
    "文档版本": "version",
    "签署日期": "signing_date",
    "签订日期": "signing_date",
    "签署日": "signing_date",
    "生效日期": "effective_date",
    "施行日期": "effective_date",
    "文档别名": "aliases",
    "别名": "aliases",
}


def discover_contract_files(contract_dir: Path) -> list[Path]:
    files = sorted(
        (
            path
            for path in contract_dir.rglob("*")
            if path.is_file() and path.suffix.lower() in {".txt", ".text"}
        ),
        key=lambda item: item.relative_to(contract_dir).as_posix(),
    )
    return files


def _read_text(path: Path) -> tuple[str, str]:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return normalize_text(raw.decode(encoding)), encoding
        except UnicodeDecodeError:
            continue
    return normalize_text(raw.decode("utf-8", errors="replace")), "utf-8-replace"


def _parse_metadata(lines: list[str]) -> tuple[dict[str, str], int]:
    metadata: dict[str, str] = {}
    consumed = 0
    for index, line in enumerate(lines[:80]):
        cleaned = line.strip()
        if not cleaned:
            consumed = index + 1
            continue
        if _CLAUSE_HEADING_RE.match(cleaned):
            break
        normalized_line = re.sub(r"^[-*]\s*", "", cleaned)
        normalized_line = normalized_line.strip("*_ ")
        match = re.match(r"^(?P<key>[^:：]{1,20})\s*[:：]\s*(?P<value>.+)$", normalized_line)
        if not match:
            if metadata:
                break
            continue
        key = match.group("key").strip()
        value = match.group("value").strip()
        canonical = _METADATA_KEYS.get(key)
        if canonical:
            metadata[canonical] = value
            consumed = index + 1
        elif metadata:
            break
    return metadata, consumed


def _split_heading(rest_value: str) -> tuple[str, str]:
    rest = rest_value.strip()
    if not rest:
        return "", ""
    if (
        (rest.startswith("【") and rest.endswith("】"))
        or (rest.startswith("[") and rest.endswith("]"))
        or (rest.startswith("（") and rest.endswith("）"))
    ):
        rest = rest[1:-1].strip()
    inline_body = ""
    colon = re.search(r"[:：]", rest)
    if colon:
        possible_title = rest[: colon.start()].strip()
        possible_body = rest[colon.end() :].strip()
        if possible_title and possible_body and len(possible_title) <= 40:
            return possible_title, possible_body
    rest = rest.strip(" \t:：-—")
    if rest.endswith("。"):
        rest = rest[:-1]
    return rest, inline_body


def _document_type(metadata: dict[str, str], path: Path) -> str:
    declared = metadata.get("doc_type", "")
    haystack = f"{declared} {path.stem}".lower()
    if "补充" in haystack or "supplement" in haystack or "amendment" in haystack:
        return "supplement"
    if "主合同" in haystack or "主协议" in haystack or "main" in haystack:
        return "main"
    return "contract"


def _make_aliases(
    metadata: dict[str, str],
    path: Path,
    title: str,
    doc_type: str,
    contract_no: str | None,
) -> list[str]:
    aliases: set[str] = set()
    for value in (path.stem, title, contract_no or ""):
        if value:
            aliases.add(value)
    configured = metadata.get("aliases", "")
    for value in re.split(r"[,，、;；/]", configured):
        if value.strip():
            aliases.add(value.strip())
    if doc_type == "main":
        aliases.update({"主合同", "原合同", "主协议", "本合同"})
    elif doc_type == "supplement":
        aliases.update({"补充协议", "本补充协议"})
        suffix_match = re.search(r"(?:补充协议|supplement)[-_（(]?([一二三四五六七八九十0-9]+)", path.stem, re.I)
        if suffix_match:
            suffix = suffix_match.group(1)
            aliases.add(f"补充协议{suffix}")
            aliases.add(f"补充协议（{suffix}）")
            aliases.add(f"补充协议({suffix})")
    return sorted(aliases, key=lambda value: (-len(value), value))


def parse_document(path: Path, contract_dir: Path, ordinal: int = 0) -> tuple[Document, list[Clause], list[str]]:
    text, _encoding = _read_text(path)
    lines = text.split("\n")
    metadata, _consumed = _parse_metadata(lines)
    relative_path = path.relative_to(contract_dir).as_posix()
    title = metadata.get("title") or next((line.strip() for line in lines if line.strip()), path.stem)
    doc_type = _document_type(metadata, path)
    contract_no = metadata.get("contract_no")
    version_label, version_parts, version_error = normalize_version(metadata.get("version"))
    signing_date = normalize_date(metadata.get("signing_date"))
    effective_date = normalize_date(metadata.get("effective_date")) or signing_date

    missing_metadata: list[dict[str, str]] = []
    if not metadata.get("signing_date"):
        missing_metadata.append({"field": "signing_date", "reason": "文档缺少签署日期，无法确定条款生效起点"})
    elif signing_date is None:
        missing_metadata.append(
            {"field": "signing_date", "reason": f"无法解析签署日期原文: {metadata.get('signing_date')}"}
        )
    if metadata.get("effective_date") and effective_date is None:
        missing_metadata.append(
            {"field": "effective_date", "reason": f"无法解析生效日期原文: {metadata.get('effective_date')}"}
        )
    if version_error:
        missing_metadata.append({"field": "version", "reason": version_error})
    if not contract_no:
        missing_metadata.append({"field": "contract_no", "reason": "文档未提供合同编号"})

    base_doc_id = slugify(path.stem, fallback=f"document-{ordinal + 1}")
    doc_id = base_doc_id
    aliases = _make_aliases(metadata, path, title, doc_type, contract_no)
    content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    document = Document(
        doc_id=doc_id,
        relative_path=relative_path,
        title=title,
        doc_type=doc_type,
        contract_no=contract_no,
        parent_contract_no=metadata.get("parent_contract_no"),
        version_label=version_label,
        version_parts=version_parts,
        signing_date=signing_date,
        effective_date=effective_date,
        aliases=aliases,
        metadata=metadata,
        missing_metadata=missing_metadata,
        content_hash=content_hash,
        raw_text=text,
    )

    heading_matches: list[tuple[int, str, int, str, str, bool]] = []
    for index, line in enumerate(lines):
        match = _CLAUSE_HEADING_RE.match(line)
        if not match:
            continue
        cn = match.group("cn")
        number = clause_number(cn or match.group("num") or "")
        if number is None:
            continue
        clause_no = f"第{cn}条" if cn else f"第{number}条"
        title_text, inline_body = _split_heading(match.group("rest") or "")
        heading_matches.append(
            (index, clause_no, number, title_text, inline_body, cn is not None)
        )

    headings: list[tuple[int, str, int, str, str]]
    if any(match[5] for match in heading_matches):
        headings = [match[:5] for match in heading_matches if match[5]]
    else:
        headings = [match[:5] for match in heading_matches]

    warnings: list[str] = []
    if not headings:
        warnings.append(f"{relative_path}: 未识别到条款标题")

    clauses: list[Clause] = []
    seen_numbers: dict[int, int] = {}
    for position, (index, clause_no, number, clause_title, inline_body) in enumerate(headings):
        next_index = headings[position + 1][0] if position + 1 < len(headings) else len(lines)
        body_lines = [inline_body] if inline_body else []
        body_lines.extend(lines[index + 1 : next_index])
        body = "\n".join(body_lines).strip()
        line_end = next_index
        while line_end > index + 1 and not lines[line_end - 1].strip():
            line_end -= 1
        occurrence = seen_numbers.get(number, 0) + 1
        seen_numbers[number] = occurrence
        clause_id = f"{doc_id}:c{number:03d}"
        if occurrence > 1:
            clause_id += f"-{occurrence}"
        if not clause_title:
            clause_title = ""
        clauses.append(
            Clause(
                clause_id=clause_id,
                doc_id=doc_id,
                clause_no=clause_no,
                ordinal=number,
                title=clause_title,
                body=body,
                line_start=index + 1,
                line_end=line_end,
                clause_type="unclassified",
                type_label="未分类",
                topic="unclassified",
                type_score=0,
                matched_keywords=[],
                elements={},
                missing_elements=[],
                quote=body,
            )
        )

    return document, clauses, warnings


def parse_contracts(
    contract_dir: Path, config: ReviewConfig
) -> tuple[list[Document], list[Clause], list[str]]:
    files = discover_contract_files(contract_dir)
    if not files:
        raise ValueError(f"合同目录中没有找到 .txt 合同文件: {contract_dir}")
    documents: list[Document] = []
    clauses: list[Clause] = []
    warnings: list[str] = []
    used_doc_ids: set[str] = set()
    for index, path in enumerate(files):
        document, document_clauses, document_warnings = parse_document(path, contract_dir, index)
        base_id = document.doc_id
        suffix = 2
        while document.doc_id in used_doc_ids:
            document.doc_id = f"{base_id}-{suffix}"
            for clause in document_clauses:
                old_prefix = f"{base_id}:"
                if clause.clause_id.startswith(old_prefix):
                    clause.clause_id = document.doc_id + clause.clause_id[len(base_id) :]
                    clause.doc_id = document.doc_id
            suffix += 1
        used_doc_ids.add(document.doc_id)
        for clause in document_clauses:
            classified = classify_and_extract(
                title=clause.title,
                body=clause.body,
                clause_id=clause.clause_id,
                config=config.clause_types,
            )
            clause.clause_type = classified["clause_type"]
            clause.type_label = classified["type_label"]
            clause.topic = classified["topic"]
            clause.type_score = classified["type_score"]
            clause.matched_keywords = classified["matched_keywords"]
            clause.elements = classified["elements"]
            clause.missing_elements = classified["missing_elements"]
            clause.quote = classified["quote"]
            clause.effective_start = document.effective_date
        documents.append(document)
        clauses.extend(document_clauses)
        warnings.extend(document_warnings)
    return documents, clauses, warnings
