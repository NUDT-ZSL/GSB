"""Offline table readers and ledger assembly."""

from __future__ import annotations

import hashlib
import json
import re
import zipfile
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd
from xml.etree import ElementTree as ET

from .schema import (
    CanonicalLedger,
    canonicalize_frame,
    deduplicate_well_records,
    extract_true_changes,
    quarter_sort_key,
)


class InputFormatError(RuntimeError):
    """Raised when a local ledger file cannot be interpreted."""


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _column_index(reference: str) -> int:
    match = re.match(r"([A-Z]+)", reference.upper())
    if not match:
        return 0
    value = 0
    for char in match.group(1):
        value = value * 26 + (ord(char) - ord("A") + 1)
    return value - 1


def _xlsx_shared_strings(archive: zipfile.ZipFile) -> list[str]:
    name = "xl/sharedStrings.xml"
    if name not in archive.namelist():
        return []
    root = ET.fromstring(archive.read(name))
    strings: list[str] = []
    for item in root.iter():
        if _local_name(item.tag) != "si":
            continue
        pieces = [
            node.text or ""
            for node in item.iter()
            if _local_name(node.tag) == "t"
        ]
        strings.append("".join(pieces))
    return strings


def _xlsx_sheet_paths(archive: zipfile.ZipFile) -> list[tuple[str, str]]:
    workbook = ET.fromstring(archive.read("xl/workbook.xml"))
    rels_name = "xl/_rels/workbook.xml.rels"
    rels = ET.fromstring(archive.read(rels_name)) if rels_name in archive.namelist() else None
    rel_map: dict[str, str] = {}
    if rels is not None:
        for node in rels.iter():
            if _local_name(node.tag) != "Relationship":
                continue
            rel_id = node.attrib.get("Id", "")
            target = node.attrib.get("Target", "")
            if rel_id and target:
                target = target.lstrip("/")
                rel_map[rel_id] = target if target.startswith("xl/") else f"xl/{target}"

    sheets: list[tuple[str, str]] = []
    for node in workbook.iter():
        if _local_name(node.tag) != "sheet":
            continue
        title = node.attrib.get("name", f"sheet-{len(sheets) + 1}")
        rel_id = node.attrib.get(
            "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id",
            "",
        )
        target = rel_map.get(rel_id)
        if target and target in archive.namelist():
            sheets.append((title, target))
    if not sheets:
        candidates = sorted(
            name
            for name in archive.namelist()
            if name.startswith("xl/worksheets/sheet") and name.endswith(".xml")
        )
        sheets = [(Path(name).stem, name) for name in candidates]
    return sheets


def _parse_xlsx_sheet(
    archive: zipfile.ZipFile, path: str, shared: list[str]
) -> pd.DataFrame:
    rows: list[list[object]] = []
    root = ET.fromstring(archive.read(path))
    for row_node in root.iter():
        if _local_name(row_node.tag) != "row":
            continue
        values: dict[int, object] = {}
        for cell in row_node.iter():
            if _local_name(cell.tag) != "c":
                continue
            index = _column_index(cell.attrib.get("r", "A1"))
            cell_type = cell.attrib.get("t", "")
            text = None
            for child in cell.iter():
                local = _local_name(child.tag)
                if local == "v":
                    text = child.text
                elif local == "t" and cell_type == "inlineStr":
                    text = child.text
            if text is None:
                value: object = None
            elif cell_type == "s":
                try:
                    value = shared[int(text)]
                except (ValueError, IndexError):
                    value = text
            elif cell_type == "b":
                value = 1 if str(text).strip() == "1" else 0
            elif cell_type in {"str", "inlineStr"}:
                value = text
            else:
                try:
                    value = float(text)
                except (TypeError, ValueError):
                    value = text
            values[index] = value
        width = max(values) + 1 if values else 0
        rows.append([values.get(index) for index in range(width)])

    # Drop leading empty rows but preserve the first non-empty row as header.
    while rows and all(value is None or str(value).strip() == "" for value in rows[0]):
        rows.pop(0)
    if not rows:
        return pd.DataFrame()
    width = max(len(row) for row in rows)
    padded = [row + [None] * (width - len(row)) for row in rows]
    header = [
        str(value).strip() if value is not None and str(value).strip() else f"col_{i}"
        for i, value in enumerate(padded[0])
    ]
    return pd.DataFrame(padded[1:], columns=header)


def read_workbook(path: str | Path) -> list[tuple[str, pd.DataFrame]]:
    """Read CSV/TSV/JSON/XLSX without requiring optional Excel packages."""

    source = Path(path)
    if not source.exists():
        raise InputFormatError(f"input file does not exist: {source}")

    lower_name = source.name.lower()
    inner_suffix = Path(lower_name[:-3]).suffix if lower_name.endswith(".gz") else source.suffix.lower()

    if inner_suffix in {".xlsx", ".xlsm", ".xltx"}:
        try:
            with zipfile.ZipFile(source) as archive:
                shared = _xlsx_shared_strings(archive)
                return [
                    (title, _parse_xlsx_sheet(archive, sheet_path, shared))
                    for title, sheet_path in _xlsx_sheet_paths(archive)
                ]
        except zipfile.BadZipFile as exc:
            raise InputFormatError(f"invalid XLSX file: {source}") from exc

    if inner_suffix in {".csv", ".tsv", ".txt"}:
        if inner_suffix == ".tsv":
            separator: str | None = "\t"
            engine = "c"
        elif inner_suffix == ".csv":
            separator = ","
            engine = "c"
        else:
            separator = None
            engine = "python"
        errors: list[str] = []
        for encoding in ("utf-8-sig", "gb18030"):
            try:
                frame = pd.read_csv(
                    source,
                    sep=separator,
                    engine=engine,
                    encoding=encoding,
                    low_memory=False if engine == "c" else True,
                )
                return [(source.stem, frame)]
            except Exception as exc:  # pragma: no cover - fallback path
                errors.append(f"{encoding}: {exc}")
        raise InputFormatError(f"cannot read delimited file {source}: {errors}")

    if inner_suffix in {".json"}:
        try:
            frame = pd.read_json(source, lines=lower_name.endswith(".jsonl"))
            return [(source.stem, frame)]
        except Exception as exc:
            raise InputFormatError(f"cannot read JSON file {source}: {exc}") from exc

    if inner_suffix in {".jsonl", ".ndjson"}:
        return [(source.stem, pd.read_json(source, lines=True))]

    if inner_suffix in {".parquet", ".feather"}:
        try:
            frame = pd.read_parquet(source) if inner_suffix == ".parquet" else pd.read_feather(source)
            return [(source.stem, frame)]
        except Exception as exc:
            raise InputFormatError(
                f"cannot read {inner_suffix} file {source}; install the matching pandas engine"
            ) from exc

    if inner_suffix == ".xls":
        try:
            sheets = pd.read_excel(source, sheet_name=None)
            return list(sheets.items())
        except Exception as exc:
            raise InputFormatError(
                f"cannot read legacy XLS file {source}; convert it to XLSX or CSV"
            ) from exc

    raise InputFormatError(f"unsupported input format: {source}")


def _read_extra_aliases(path: str | Path | None) -> dict[str, Iterable[str]]:
    if path is None:
        return {}
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("alias file must contain an object mapping canonical roles to aliases")
    return payload


def _sheet_score(frame: pd.DataFrame) -> int:
    from .schema import resolve_columns

    try:
        columns = resolve_columns(frame)
    except Exception:
        return -1
    score = 0
    for role, weight in (
        ("quarter", 5),
        ("stratum", 5),
        ("well_id", 2),
        ("population_size", 2),
        ("exceed", 3),
        ("exceed_count", 2),
        ("full_inspection", 2),
        ("true_change_quarter", 1),
    ):
        if role in columns:
            score += weight
    return score


def load_ledger(
    path: str | Path,
    *,
    sheet: str | None = None,
    reference_sheet: str | None = None,
    aliases_file: str | Path | None = None,
    target_quarter: str | None = None,
) -> CanonicalLedger:
    """Load a local workbook and normalize it into a long canonical ledger."""

    from .schema import normalize_quarter

    sheets = read_workbook(path)
    if not sheets:
        raise InputFormatError(f"no readable sheets in {path}")

    by_name = {name: frame for name, frame in sheets}
    if sheet is not None:
        if sheet not in by_name:
            raise InputFormatError(
                f"sheet {sheet!r} not found; available={list(by_name)}"
            )
        main_name = sheet
    else:
        ranked = sorted(
            ((_sheet_score(frame), len(frame), name) for name, frame in sheets),
            reverse=True,
        )
        if not ranked or ranked[0][0] < 0:
            raise InputFormatError("could not identify a ledger sheet")
        main_name = ranked[0][2]

    extra_aliases = _read_extra_aliases(aliases_file)
    main_frame = by_name[main_name]
    canonical = canonicalize_frame(
        main_frame,
        source_sheet=main_name,
        extra_aliases=extra_aliases,
    )

    if reference_sheet is not None and reference_sheet in by_name:
        ref_frame = by_name[reference_sheet]
    elif reference_sheet is None:
        ref_frame = None
    else:
        raise InputFormatError(
            f"reference sheet {reference_sheet!r} not found; available={list(by_name)}"
        )

    if ref_frame is not None and ref_frame is not main_frame:
        ref_canonical = canonicalize_frame(
            ref_frame,
            source_sheet=reference_sheet or "reference",
            forced_full_inspection=True,
            extra_aliases=extra_aliases,
        )
        canonical = pd.concat([canonical, ref_canonical], ignore_index=True, sort=False)

    canonical = deduplicate_well_records(canonical)
    if canonical.empty:
        raise InputFormatError("ledger contains no usable rows")

    quarter_order = sorted(canonical["quarter"].unique().tolist(), key=quarter_sort_key)
    sampled_quarters = sorted(
        canonical.loc[canonical["sampled"], "quarter"].unique().tolist(),
        key=quarter_sort_key,
    )
    if not sampled_quarters:
        raise InputFormatError("ledger has no sampled records")

    if target_quarter is None:
        chosen_target = sampled_quarters[-1]
    else:
        chosen_target = normalize_quarter(target_quarter)
        if chosen_target not in set(quarter_order):
            raise InputFormatError(
                f"target quarter {target_quarter!r} not found in ledger"
            )

    true_changes = extract_true_changes(canonical)
    return CanonicalLedger(
        records=canonical,
        quarter_order=quarter_order,
        target_quarter=chosen_target,
        true_change_by_stratum=true_changes,
    )


def file_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_frame_sha256(frame: pd.DataFrame) -> str:
    """Semantic fingerprint independent of whitespace and menu of columns."""

    columns = [
        "quarter",
        "stratum",
        "well_id",
        "population_size",
        "sampled",
        "full_inspection",
        "exceed",
        "metric",
        "threshold",
        "sample_count",
        "exceed_count",
        "reference_proportion",
        "reference_n",
        "true_change_quarter",
    ]
    available = [column for column in columns if column in frame.columns]
    stable = frame[available].copy()
    stable = stable.sort_values(
        ["quarter", "stratum", "sampled", "full_inspection", "well_id"],
        kind="stable",
    )
    digest = hashlib.sha256()
    digest.update("|".join(available).encode("utf-8"))
    digest.update(b"\n")
    for row in stable.itertuples(index=False, name=None):
        pieces = []
        for value in row:
            if pd.isna(value):
                pieces.append("")
            elif isinstance(value, (bool, np.bool_)):
                pieces.append("1" if value else "0")
            elif isinstance(value, (float, np.floating)):
                pieces.append(f"{float(value):.12g}")
            else:
                pieces.append(str(value))
        digest.update("\x1f".join(pieces).encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()

