"""Record recovery assessment, page rebuilding and incremental comparison."""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from typing import Any

from .checksum import checksum_display
from .constants import (
    RECORD_DATA_FIELDS,
    RECOVERY_FULL,
    RECOVERY_NONE,
    RECOVERY_PARTIAL,
    STATUS_OK,
)
from .page_codec import build_page
from .page_defs import DefinitionSet, PageLayout
from .pages import PageResult, SlotResult, parse_page
from .replay import ReplayIndex


def _slot_key(slot: SlotResult, page_no: int) -> tuple[str, str]:
    if slot.key_valid and slot.key:
        return slot.key, "slot_key"
    return f"SLOT:{page_no}:{slot.slot_no}", "placeholder"


def assess_affected_records(
    pages: list[PageResult],
    replay: ReplayIndex,
) -> list[dict[str, Any]]:
    affected: list[dict[str, Any]] = []
    for page in pages:
        for slot in page.affected_slots:
            key, key_source = _slot_key(slot, page.page_no)
            lookup = replay.lookup(key) if slot.key_valid else {}
            missing = [
                field_name
                for field_name in RECORD_DATA_FIELDS
                if field_name not in lookup
            ]
            if not slot.key_valid:
                recovery = RECOVERY_NONE
                basis = "槽位内键字段已损坏，无法定位快照/日志段中的键"
            elif not missing:
                recovery = RECOVERY_FULL
                basis = "槽位键可识别，快照与日志段按逻辑时刻可提供全部字段"
            elif lookup:
                recovery = RECOVERY_PARTIAL
                basis = (
                    "槽位键可识别，但重放缺少字段: " + ",".join(missing)
                )
            else:
                recovery = RECOVERY_NONE
                basis = "槽位键可识别，但快照与日志段均无该键的重放值"
            slot.recoverability = recovery
            slot.recoverability_basis = basis
            affected.append(
                {
                    "page_no": page.page_no,
                    "page_status": page.status,
                    "key": key if slot.key_valid else None,
                    "placeholder_key": None if slot.key_valid else key,
                    "key_source": key_source,
                    "slot_no": slot.slot_no,
                    "byte_range": slot.byte_range,
                    "recoverability": recovery,
                    "basis": basis,
                    "missing_fields": missing,
                    "record_crc_ok": slot.record_crc_ok,
                    "key_valid": slot.key_valid,
                }
            )
    affected.sort(key=lambda item: (item["page_no"], item["slot_no"]))
    return affected


def _fill_metrics(
    raw: bytes,
    layout: PageLayout | None,
    slot_count: int,
) -> dict[str, Any]:
    if layout is None:
        return {
            "fill_ratio": None,
            "free_bytes": None,
            "header_bytes": None,
            "slot_bytes": None,
            "record_bytes": None,
        }
    try:
        header = layout.read_header(raw)
        free_start = header.get("free_start")
        free_end = header.get("free_end")
    except ValueError:
        free_start = None
        free_end = None
    header_bytes = layout.header_length + slot_count * layout.slot_entry_length
    if isinstance(free_start, int) and isinstance(free_end, int):
        record_bytes = max(0, layout.page_size - free_end)
        free_bytes = max(0, free_end - free_start)
        used = header_bytes + record_bytes
    else:
        record_bytes = None
        free_bytes = None
        used = header_bytes + slot_count * layout.record_length
    return {
        "fill_ratio": round(min(1.0, used / layout.page_size), 6),
        "fill_percent": round(min(100.0, used * 100 / layout.page_size), 3),
        "free_bytes": free_bytes,
        "header_and_slots_bytes": header_bytes,
        "record_bytes": record_bytes,
    }


def _metadata(page: PageResult, layout: PageLayout) -> tuple[dict[str, Any], bytes]:
    generation_field = layout.fields.get("generation_id")
    generation_id = b""
    if generation_field is not None:
        generation_id = page.raw[
            generation_field.offset : generation_field.offset + generation_field.length
        ]
    page_type = page.page_type
    if page_type not in layout.page_types:
        page_type = 1 if page.slots else 2
    return (
        {
            "page_no": page.page_no,
            "page_type": page_type,
            "flags": page.flags if page.flags is not None else 0,
            "parent_page": page.parent_page if page.parent_page is not None else 0,
            "left_leaf": page.left_leaf if page.left_leaf is not None else 0,
            "right_leaf": page.right_leaf if page.right_leaf is not None else 0,
            "first_child": page.first_child if page.first_child is not None else 0,
            "next_sibling": page.next_sibling if page.next_sibling is not None else 0,
            "generation_id": generation_id,
        },
        generation_id,
    )


def plan_rebuild(
    page: PageResult,
    replay: ReplayIndex,
) -> tuple[bytes | None, list[dict[str, Any]], list[str]]:
    """Return rebuilt bytes, per-field sources and unrecoverable reasons."""

    errors: list[str] = []
    layout = page.observed_layout
    if layout is None:
        return None, [], ["无法确定页布局，不能重建"]
    if any(
        error.get("field") == "slot_count" for error in page.header_errors
    ):
        return None, [], ["槽位数量字段损坏，无法可靠枚举页内记录"]
    keys: list[str] = []
    sources: list[dict[str, Any]] = []
    for slot in page.slots:
        if not slot.key_valid or not slot.key:
            errors.append(f"槽位 {slot.slot_no} 的键不可识别")
            continue
        if slot.key in keys:
            errors.append(f"槽位 {slot.slot_no} 的键 {slot.key} 重复")
            continue
        complete = replay.complete_record(slot.key)
        if complete is None:
            errors.append(f"键 {slot.key} 的重放字段不完整")
            continue
        keys.append(slot.key)
        sources.append(
            {
                "slot_no": slot.slot_no,
                "key": slot.key,
                "page_key_source": "slot_key",
                "fields": replay.source_map(slot.key),
            }
        )
    if errors:
        return None, sources, errors
    rebuilt_slot_numbers = {
        key: index for index, key in enumerate(sorted(keys))
    }
    for source in sources:
        source["original_slot_no"] = source["slot_no"]
        source["rebuilt_slot_no"] = rebuilt_slot_numbers[source["key"]]
    records = [
        {"key": key, **replay.complete_record(key)}
        for key in sorted(keys)
    ]
    metadata, _ = _metadata(page, layout)
    try:
        rebuilt = build_page(
            layout,
            page_no=metadata["page_no"],
            page_type=metadata["page_type"],
            flags=metadata["flags"],
            parent_page=metadata["parent_page"],
            left_leaf=metadata["left_leaf"],
            right_leaf=metadata["right_leaf"],
            records=records,
            generation_id=metadata["generation_id"],
            first_child=metadata["first_child"],
            next_sibling=metadata["next_sibling"],
        )
    except (ValueError, OverflowError) as exc:
        return None, sources, [f"页重组失败: {exc}"]
    return rebuilt, sources, []


def derive_affected_pages(pages: list[PageResult]) -> list[int]:
    """Derive the connected parent/child and leaf-neighbour affected set."""

    by_no = {page.page_no: page for page in pages}
    adjacency: dict[int, set[int]] = {page_no: set() for page_no in by_no}

    def link(left: int | None, right: int | None) -> None:
        if (
            isinstance(left, int)
            and isinstance(right, int)
            and left in by_no
            and right in by_no
            and left != right
        ):
            adjacency[left].add(right)
            adjacency[right].add(left)

    for page in pages:
        link(page.parent_page, page.page_no)
        link(page.first_child, page.page_no)
        link(page.next_sibling, page.page_no)
        link(page.left_leaf, page.page_no)
        link(page.right_leaf, page.page_no)

    damaged = {
        page.page_no for page in pages if page.status != STATUS_OK
    }
    affected: set[int] = set()
    queue = sorted(damaged)
    while queue:
        page_no = queue.pop(0)
        if page_no in affected:
            continue
        affected.add(page_no)
        for neighbor in sorted(adjacency.get(page_no, set())):
            if neighbor not in affected:
                queue.append(neighbor)
    return sorted(affected)


def _clean_dir(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)


def write_repair(
    *,
    mode: str,
    output_dir: str | Path,
    pages: list[PageResult],
    replay: ReplayIndex,
    definitions: DefinitionSet,
    affected_pages: list[int],
) -> dict[str, Any]:
    output = Path(output_dir)
    _clean_dir(output)
    affected_set = set(affected_pages)
    manifest_pages: list[dict[str, Any]] = []
    rebuilt_numbers: list[int] = []
    unrecoverable: list[dict[str, Any]] = []
    outputs: dict[int, bytes] = {}
    after_pages: dict[int, PageResult] = {}
    for page in sorted(pages, key=lambda item: item.page_no):
        damaged = page.status != STATUS_OK
        rebuild_allowed = damaged and (mode == "full" or page.page_no in affected_set)
        rebuilt_bytes: bytes | None = None
        sources: list[dict[str, Any]] = []
        reasons: list[str] = []
        if rebuild_allowed:
            rebuilt_bytes, sources, reasons = plan_rebuild(page, replay)
        if rebuilt_bytes is not None:
            page_bytes = rebuilt_bytes
            rebuilt_numbers.append(page.page_no)
        else:
            page_bytes = page.raw
        output_path = output / f"page_{page.page_no:04d}.bin"
        output_path.write_bytes(page_bytes)
        outputs[page.page_no] = page_bytes
        if page.page_no in affected_set or rebuilt_bytes is not None:
            after = parse_page(
                output_path,
                definitions,
                file_page_no=page.page_no,
            )
        else:
            after = page
        after_pages[page.page_no] = after
        if rebuild_allowed:
            final_reasons = list(reasons)
            if rebuilt_bytes is not None and after.status != STATUS_OK:
                final_reasons.append(
                    f"重建后页状态仍为 {after.status}，校验结论未恢复"
                )
            if rebuilt_bytes is None or after.status != STATUS_OK:
                unrecoverable.append(
                    {
                        "page_no": page.page_no,
                        "status": page.status,
                        "after_status": after.status,
                        "reasons": final_reasons,
                    }
                )
        before_metrics = _fill_metrics(
            page.raw,
            page.observed_layout,
            len(page.slots),
        )
        after_metrics = _fill_metrics(
            after.raw,
            after.observed_layout,
            len(after.slots),
        )
        reused = not (mode == "full" and damaged) and not (
            mode == "incremental" and page.page_no in affected_set
        )
        if mode == "full":
            reuse_basis = (
                "原页状态为完好，直接复制原件与校验结论"
                if not damaged
                else "本页状态异常，已进入全量重建集合"
            )
        else:
            if page.page_no not in affected_set:
                reuse_basis = (
                    "未命中损坏页沿父/子指针及叶子双向链表求得的连通集合；"
                    f"复用原校验结论 {page.status}，源内容 SHA-256={page.raw_sha256}"
                )
            elif damaged:
                reuse_basis = "损坏页位于增量受影响集合，已重算"
            else:
                reuse_basis = (
                    "页位于增量集合但本身完好；沿用原校验结论并复制原件，未重写记录"
                )
        manifest_pages.append(
            {
                "page_no": page.page_no,
                "schema_version": page.schema_version,
                "source_file": page.file,
                "output_file": str(output_path),
                "before_status": page.status,
                "after_status": after.status,
                "before_checksum_calculated": page.checksum_calculated,
                "before_checksum_calculated_hex": (
                    checksum_display(page.checksum_calculated)
                    if page.checksum_calculated is not None
                    else None
                ),
                "before_checksum_stored": page.checksum_stored,
                "rebuilt_checksum": after.checksum_calculated,
                "rebuilt_checksum_hex": (
                    checksum_display(after.checksum_calculated)
                    if after.checksum_calculated is not None
                    else None
                ),
                "rebuilt": rebuilt_bytes is not None,
                "rebuild_succeeded": (
                    rebuilt_bytes is not None and after.status == STATUS_OK
                ),
                "copied_unchanged": rebuilt_bytes is None,
                "checksum_conclusion_reused": reused,
                "reuse_basis": reuse_basis,
                "fill": {
                    "before": before_metrics,
                    "after": after_metrics,
                    "fill_ratio_delta": (
                        round(
                            (after_metrics["fill_ratio"] or 0)
                            - (before_metrics["fill_ratio"] or 0),
                            6,
                        )
                        if after_metrics["fill_ratio"] is not None
                        and before_metrics["fill_ratio"] is not None
                        else None
                    ),
                    "slot_count_before": len(page.slots),
                    "slot_count_after": len(after.slots),
                    "slot_count_delta": len(after.slots) - len(page.slots),
                },
                "field_sources": sources,
                "recover_errors": reasons,
            }
        )
    return {
        "mode": mode,
        "output_dir": str(output),
        "affected_pages": sorted(affected_set),
        "rebuilt_pages": sorted(rebuilt_numbers),
        "unrecoverable_pages": unrecoverable,
        "pages": manifest_pages,
        "outputs": outputs,
        "parsed_pages": after_pages,
    }


def _canonical_page_records(page: PageResult) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    for slot in page.slots:
        if not slot.key_valid or not slot.key:
            continue
        records[slot.key] = {
            field_name: slot.fields.get(field_name)
            for field_name in RECORD_DATA_FIELDS
        }
    return records


def compare_full_incremental(
    full: dict[str, Any],
    incremental: dict[str, Any],
) -> dict[str, Any]:
    full_pages = full["outputs"]
    inc_pages = incremental["outputs"]
    page_numbers = sorted(set(full_pages) | set(inc_pages))
    first_mismatch: dict[str, Any] | None = None
    compared_records = 0
    for page_no in page_numbers:
        full_bytes = full_pages.get(page_no)
        inc_bytes = inc_pages.get(page_no)
        if full_bytes != inc_bytes:
            first_mismatch = {
                "page_no": page_no,
                "kind": "page_bytes",
                "full_sha256": (
                    hashlib.sha256(full_bytes).hexdigest()
                    if full_bytes is not None
                    else None
                ),
                "incremental_sha256": (
                    hashlib.sha256(inc_bytes).hexdigest()
                    if inc_bytes is not None
                    else None
                ),
            }
            break
        full_records = _canonical_page_records(full["parsed_pages"][page_no])
        inc_records = _canonical_page_records(incremental["parsed_pages"][page_no])
        compared_records += len(full_records)
        if full_records != inc_records:
            changed_key = next(
                (
                    key
                    for key in sorted(set(full_records) | set(inc_records))
                    if full_records.get(key) != inc_records.get(key)
                ),
                None,
            )
            first_mismatch = {
                "page_no": page_no,
                "kind": "records",
                "key": changed_key,
                "full": full_records.get(changed_key),
                "incremental": inc_records.get(changed_key),
            }
            break
    reused = [
        {
            "page_no": item["page_no"],
            "basis": item["reuse_basis"],
            "before_status": item["before_status"],
        }
        for item in incremental["pages"]
        if item["checksum_conclusion_reused"]
    ]
    return {
        "consistent": first_mismatch is None,
        "first_mismatch": first_mismatch,
        "page_count": len(page_numbers),
        "record_comparisons": compared_records,
        "unaffected_pages": [item["page_no"] for item in reused],
        "unaffected_reuse_basis": reused,
        "conclusion": (
            "全量修复与增量修复逐页逐记录一致"
            if first_mismatch is None
            else f"首个不一致页号: {first_mismatch['page_no']}"
        ),
    }


def compile_repaired_records(repair: dict[str, Any]) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    for page in repair["parsed_pages"].values():
        for key, values in _canonical_page_records(page).items():
            records[key] = values
    return records


def compile_before_records(pages: list[PageResult]) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    for page in pages:
        for key, values in _canonical_page_records(page).items():
            records[key] = values
    return records


def build_consistency(
    *,
    expected: dict[str, dict[str, dict[str, Any]]],
    before: dict[str, dict[str, Any]],
    after: dict[str, dict[str, Any]],
    unrecoverable_pages: list[dict[str, Any]],
    forced_unrecoverable_keys: set[str] | None = None,
) -> dict[str, Any]:
    keys = sorted(
        set(expected)
        | set(before)
        | set(after)
        | set(forced_unrecoverable_keys or set())
    )
    key_results: list[dict[str, Any]] = []
    consistent_keys: list[str] = []
    post_difference_keys: list[str] = []
    unrecoverable_keys: list[str] = []
    repaired_keys: list[str] = []
    for key in keys:
        expected_fields = expected.get(key, {})
        before_fields = before.get(key, {})
        after_fields = after.get(key, {})
        kind = "patrol" if key.startswith("P") else "comm" if key.startswith("C") else "unknown"
        before_differences: list[dict[str, Any]] = []
        post_differences: list[dict[str, Any]] = []
        field_names = sorted(
            set(RECORD_DATA_FIELDS) | set(expected_fields) | set(before_fields) | set(after_fields)
        )
        for field_name in field_names:
            expected_value = expected_fields.get(field_name, {}).get("value")
            before_value = before_fields.get(field_name)
            after_value = after_fields.get(field_name)
            if (
                field_name in expected_fields
                and before_value != expected_value
            ):
                before_differences.append(
                    {
                        "field": field_name,
                        "before": before_value,
                        "expected": expected_value,
                        "rebuilt": after_value,
                    }
                )
            if after_value != expected_value:
                post_differences.append(
                    {
                        "field": field_name,
                        "expected": expected_value,
                        "rebuilt": after_value,
                    }
                )
        forced = key in (forced_unrecoverable_keys or set())
        if forced or (not after_fields and expected_fields):
            status = RECOVERY_NONE
            unrecoverable_keys.append(key)
        elif post_differences:
            status = "修复后字段差异"
            post_difference_keys.append(key)
        elif before_differences:
            status = "修复后一致"
            repaired_keys.append(key)
        else:
            status = "逐键一致"
            consistent_keys.append(key)
        key_results.append(
            {
                "key": key,
                "kind": kind,
                "status": status,
                "before_fields": before_fields,
                "expected_fields": {
                    field_name: value.get("value")
                    for field_name, value in expected_fields.items()
                },
                "rebuilt_fields": after_fields,
                "before_differences": before_differences,
                "post_differences": post_differences,
            }
        )
    return {
        "key_results": key_results,
        "consistent_keys": consistent_keys,
        "repaired_keys": repaired_keys,
        "post_difference_keys": post_difference_keys,
        "unrecoverable_keys": unrecoverable_keys,
        "unrecoverable_pages": unrecoverable_pages,
        "all_rebuilt_match_expected": not post_difference_keys and not unrecoverable_keys,
        "counts": {
            "keys": len(keys),
            "consistent": len(consistent_keys),
            "repaired_before_difference": len(repaired_keys),
            "post_difference": len(post_difference_keys),
            "unrecoverable": len(unrecoverable_keys),
            "patrol_keys": sum(1 for key in keys if key.startswith("P")),
            "comm_keys": sum(1 for key in keys if key.startswith("C")),
        },
    }

