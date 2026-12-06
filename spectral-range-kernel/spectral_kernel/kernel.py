"""Range-read kernel: visibility filtering, block verification, selective decode."""

from __future__ import annotations

import hmac
import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .codec import read_fragments, sha256_file
from .errors import InputBundleError, SpectralKernelError
from .repository import (
    BlockLayout,
    ImageBundle,
    VersionRecord,
    normalize_request,
    RequestFile,
)
from . import SCHEMA_READ_REPORT


@dataclass(frozen=True)
class VersionSelection:
    requested_version: int | None
    selected_version: int | None
    source: str
    available_versions: tuple[int, ...]
    selected_tombstoned: bool
    reason: str


def select_version(
    bundle: ImageBundle, sample_id: str, requested_version: int | None
) -> VersionSelection:
    sample_records = [record for record in bundle.records if record.sample_id == sample_id]
    versions = tuple(sorted({record.version for record in sample_records}))

    if requested_version is not None:
        if requested_version not in versions:
            return VersionSelection(
                requested_version=requested_version,
                selected_version=requested_version,
                source="requested_version_absent",
                available_versions=versions,
                selected_tombstoned=False,
                reason=f"请求固定版本 {requested_version} 在样本 {sample_id} 上没有版本记录",
            )
        version_records = [r for r in sample_records if r.version == requested_version]
        tombstoned = bool(version_records) and all(r.tombstone for r in version_records)
        return VersionSelection(
            requested_version=requested_version,
            selected_version=requested_version,
            source="request_pin",
            available_versions=versions,
            selected_tombstoned=tombstoned,
            reason=(
                f"按请求固定版本 {requested_version} 做可见性筛选"
                + ("；该版本记录全部带墓碑标记" if tombstoned else "")
            ),
        )

    live_versions = sorted(
        {record.version for record in sample_records if not record.tombstone}
    )
    if live_versions:
        selected = max(live_versions)
        return VersionSelection(
            requested_version=None,
            selected_version=selected,
            source="latest_non_tombstoned",
            available_versions=versions,
            selected_tombstoned=False,
            reason=f"默认选择样本 {sample_id} 的最高非墓碑版本 v{selected}",
        )
    if versions:
        selected = max(versions)
        selected_records = [r for r in sample_records if r.version == selected]
        tombstoned = all(r.tombstone for r in selected_records)
        return VersionSelection(
            requested_version=None,
            selected_version=selected,
            source="latest_tombstoned",
            available_versions=versions,
            selected_tombstoned=tombstoned,
            reason=f"没有非墓碑版本，回退观察最高版本 v{selected} 的墓碑状态",
        )
    return VersionSelection(
        requested_version=None,
        selected_version=None,
        source="no_records",
        available_versions=(),
        selected_tombstoned=False,
        reason=f"样本 {sample_id} 没有任何键值版本记录",
    )


def verify_block(bundle: ImageBundle, block_id: str, layout: BlockLayout | None) -> dict[str, Any]:
    registered = bundle.checksums.get(block_id, {})
    account = {
        "block_id": block_id,
        "registered_sha256": registered.get("sha256"),
        "registered_size": registered.get("size"),
        "actual_sha256": None,
        "actual_size": None,
        "checksum_ok": False,
        "check_result": "REGISTERED_CHECKSUM_MISSING",
        "check_message": "校验清单中没有该块的登记摘要",
    }
    if layout is None:
        account["check_result"] = "BLOCK_LAYOUT_MISSING"
        account["check_message"] = "块卷布局中没有该块编号"
        return account
    if not layout.path.is_file():
        account["check_result"] = "BLOCK_FILE_MISSING"
        account["check_message"] = f"块文件不存在: {layout.relative_path}"
        return account

    try:
        actual_digest = sha256_file(layout.path)
        actual_size = layout.path.stat().st_size
    except OSError as exc:
        account["check_result"] = "BLOCK_READ_ERROR"
        account["check_message"] = str(exc)
        return account

    account["actual_sha256"] = actual_digest
    account["actual_size"] = actual_size
    registered_digest = registered.get("sha256")
    if not registered_digest:
        account["check_result"] = "REGISTERED_CHECKSUM_MISSING"
        account["check_message"] = "校验清单中没有登记 SHA-256"
        return account
    if hmac.compare_digest(actual_digest, str(registered_digest)):
        account["checksum_ok"] = True
        account["check_result"] = "CHECKSUM_OK"
        account["check_message"] = "重算摘要与登记摘要一致"
    else:
        account["check_result"] = "CHECKSUM_MISMATCH"
        account["check_message"] = "重算摘要与登记摘要不符，块已损坏或被改写"
    return account


def _base_block_account(bundle: ImageBundle, layout: BlockLayout, check: dict[str, Any]) -> dict[str, Any]:
    return {
        "block_id": layout.block_id,
        "path": layout.relative_path,
        "sample_id": layout.sample_id,
        "instrument_id": layout.instrument_id,
        "version": layout.version,
        "revision": layout.revision,
        "segment_id": layout.segment_id,
        "copy_role": layout.copy_role,
        "replica_of_layout": layout.replica_of,
        "key_start": layout.key_start,
        "key_end": layout.key_end,
        "entry_count": layout.entry_count,
        "registered_sha256": check["registered_sha256"],
        "registered_size": check["registered_size"],
        "actual_sha256": check["actual_sha256"],
        "actual_size": check["actual_size"],
        "checksum_ok": check["checksum_ok"],
        "check_result": check["check_result"],
        "check_message": check["check_message"],
        "status": "PENDING",
        "classification": "unevaluated",
        "selected": False,
        "replacement_block_id": None,
        "primary_block_id": None,
        "decoded_key_count": 0,
        "decoded_bytes": 0,
        "injection_point": bundle.corruption_for(layout.block_id),
    }


@dataclass
class BlockEvaluation:
    accounts: list[dict[str, Any]]
    selected_layout: BlockLayout | None
    selected_check: dict[str, Any] | None
    primary_account: dict[str, Any]


def evaluate_primary_block(bundle: ImageBundle, primary_id: str) -> BlockEvaluation:
    primary_layout = bundle.blocks.get(primary_id)
    primary_check = verify_block(bundle, primary_id, primary_layout)
    primary_account = (
        _base_block_account(bundle, primary_layout, primary_check)
        if primary_layout is not None
        else {
            "block_id": primary_id,
            "path": None,
            "sample_id": None,
            "instrument_id": None,
            "version": None,
            "revision": None,
            "segment_id": None,
            "copy_role": "primary",
            "replica_of_layout": None,
            "key_start": None,
            "key_end": None,
            "entry_count": 0,
            **primary_check,
            "status": "CORRUPT",
            "classification": "corrupt",
            "selected": False,
            "replacement_block_id": None,
            "primary_block_id": None,
            "decoded_key_count": 0,
            "decoded_bytes": 0,
            "injection_point": bundle.corruption_for(primary_id),
        }
    )
    accounts = [primary_account]

    if primary_check["checksum_ok"] and primary_layout is not None:
        primary_account["status"] = "USABLE"
        primary_account["classification"] = "usable"
        primary_account["selected"] = True
        return BlockEvaluation(
            accounts=accounts,
            selected_layout=primary_layout,
            selected_check=primary_check,
            primary_account=primary_account,
        )

    primary_account["status"] = "CORRUPT"
    primary_account["classification"] = "corrupt"

    replica_layouts: list[BlockLayout] = []
    for candidate in bundle.blocks.values():
        if candidate.block_id == primary_id or candidate.copy_role != "replica":
            continue
        same_direct_link = candidate.replica_of == primary_id
        same_segment = (
            primary_layout is not None
            and candidate.segment_id == primary_layout.segment_id
            and candidate.sample_id == primary_layout.sample_id
            and candidate.version == primary_layout.version
        )
        if same_direct_link or same_segment:
            replica_layouts.append(candidate)
    replica_layouts.sort(key=lambda block: block.block_id)

    selected_layout: BlockLayout | None = None
    selected_check: dict[str, Any] | None = None
    for replica_layout in replica_layouts:
        replica_check = verify_block(bundle, replica_layout.block_id, replica_layout)
        replica_account = _base_block_account(bundle, replica_layout, replica_check)
        replica_account["primary_block_id"] = primary_id
        replica_account["replacement_block_id"] = primary_id
        if replica_check["checksum_ok"]:
            replica_account["status"] = "REPLICA_USABLE"
            replica_account["classification"] = "replica_copy"
            replica_account["selected"] = True
            if selected_layout is None:
                selected_layout = replica_layout
                selected_check = replica_check
                primary_account["replacement_block_id"] = replica_layout.block_id
        else:
            replica_account["status"] = "REPLICA_UNAVAILABLE"
            replica_account["classification"] = "replacement_unavailable"
        accounts.append(replica_account)

    if selected_layout is None and not replica_layouts:
        primary_account["check_message"] = (
            primary_check["check_message"] + "；布局中没有同版本副本"
        )
    elif selected_layout is None:
        primary_account["check_message"] = (
            primary_check["check_message"] + "；所有同版本副本摘要校验均未通过"
        )

    return BlockEvaluation(
        accounts=accounts,
        selected_layout=selected_layout,
        selected_check=selected_check,
        primary_account=primary_account,
    )


def _candidate_annotation(
    record: VersionRecord,
    request: dict[str, Any],
    selection: VersionSelection,
) -> dict[str, Any]:
    if record.tombstone:
        included = False
        code = "TOMBSTONED_RECORD"
        reason = f"版本 v{record.version} 的记录带墓碑标记，已作为删除版本排除"
    elif request["requested_version"] is not None and record.version != request["requested_version"]:
        included = False
        code = "PINNED_VERSION_MISMATCH"
        reason = (
            f"请求固定版本 v{request['requested_version']}，记录属于 v{record.version}，版本条件不匹配"
        )
    elif selection.selected_version is not None and record.version != selection.selected_version:
        included = False
        if record.version < selection.selected_version:
            code = "OLDER_VERSION_SUPERSEDED"
            reason = f"当前可见版本为 v{selection.selected_version}，旧版本 v{record.version} 被版本可见性筛选排除"
        else:
            code = "NEWER_VERSION_NOT_VISIBLE"
            reason = f"当前选择版本为 v{selection.selected_version}，更高版本 v{record.version} 不满足可见性条件"
    else:
        included = True
        code = "VISIBLE_RECORD"
        if selection.source == "request_pin":
            reason = f"记录属于请求固定可见版本 v{record.version} 且未被墓碑标记"
        else:
            reason = f"记录属于最高非墓碑可见版本 v{record.version} 且键在闭区间内"

    return {
        "record_id": record.record_id,
        "sample_id": record.sample_id,
        "wavelength_key": record.wavelength_key,
        "wavelength_nm": record.wavelength_key,
        "version": record.version,
        "block_id": record.block_id,
        "tombstone": record.tombstone,
        "revision": record.revision,
        "key_range_match": True,
        "included": included,
        "reason_code": code,
        "reason": reason,
    }


def _build_unreadable_intervals(key_issues: dict[int, dict[str, Any]], request_id: str) -> list[dict[str, Any]]:
    intervals: list[dict[str, Any]] = []
    interval_index = 0
    ordered_keys = sorted(key_issues)
    current_start: int | None = None
    current_end: int | None = None
    current_signature: tuple[Any, ...] | None = None
    current_issue: dict[str, Any] | None = None

    def flush() -> None:
        nonlocal interval_index, current_start, current_end, current_issue
        if current_start is None or current_end is None or current_issue is None:
            return
        interval_index += 1
        issue = current_issue
        intervals.append(
            {
                "interval_id": f"{request_id}:UNREAD-{interval_index:03d}",
                "interval_index": interval_index,
                "start_key": current_start,
                "end_key": current_end,
                "start_wavelength_nm": current_start,
                "end_wavelength_nm": current_end,
                "key_count": current_end - current_start + 1,
                "reason_code": issue["reason_code"],
                "reason": issue["reason"],
                "subreason": issue["subreason"],
                "selected_version": issue.get("selected_version"),
                "source_block_ids": issue.get("source_block_ids", []),
                "source_segment_id": issue.get("source_segment_id"),
            }
        )

    for key in ordered_keys:
        issue = key_issues[key]
        signature = (
            issue["reason_code"],
            issue["subreason"],
            tuple(issue.get("source_block_ids", [])),
            issue.get("source_segment_id"),
            issue.get("selected_version"),
        )
        if current_start is None:
            current_start = key
            current_end = key
            current_signature = signature
            current_issue = issue
        elif key == current_end + 1 and signature == current_signature:
            current_end = key
        else:
            flush()
            current_start = key
            current_end = key
            current_signature = signature
            current_issue = issue
    flush()
    return intervals


def process_request(
    bundle: ImageBundle,
    raw_request: dict[str, Any],
    ordinal: int = 1,
) -> dict[str, Any]:
    request = normalize_request(raw_request, ordinal)
    request_id = request["request_id"]
    sample_id = request["sample_id"]
    start_key = request["start_key"]
    end_key = request["end_key"]
    requested_version = request["requested_version"]

    selection = select_version(bundle, sample_id, requested_version)
    candidates = [
        record
        for record in bundle.records
        if record.sample_id == sample_id and start_key <= record.wavelength_key <= end_key
    ]
    candidates.sort(key=lambda record: (record.wavelength_key, record.version, record.block_id, record.record_id or ""))

    candidate_records = [
        _candidate_annotation(record, request, selection) for record in candidates
    ]
    visible_records = [record for record, annotation in zip(candidates, candidate_records) if annotation["included"]]

    target_keys_by_block: dict[str, set[int]] = {}
    for record in visible_records:
        target_keys_by_block.setdefault(record.block_id, set()).add(record.wavelength_key)

    layout_range_mappings: list[dict[str, Any]] = []
    for block in bundle.blocks.values():
        if block.sample_id != sample_id:
            continue
        overlap_start = max(start_key, block.key_start)
        overlap_end = min(end_key, block.key_end)
        if overlap_start <= overlap_end:
            layout_range_mappings.append(
                {
                    "block_id": block.block_id,
                    "segment_id": block.segment_id,
                    "version": block.version,
                    "copy_role": block.copy_role,
                    "key_start": block.key_start,
                    "key_end": block.key_end,
                    "request_overlap_start": overlap_start,
                    "request_overlap_end": overlap_end,
                    "mapping_basis": "LAYOUT_KEY_INTERVAL_OVERLAP",
                }
            )
    layout_range_mappings.sort(key=lambda item: (item["request_overlap_start"], item["block_id"]))

    block_accounts: list[dict[str, Any]] = []
    results_by_key: dict[int, dict[str, Any]] = {}
    decoded_block_count = 0
    decoded_bytes = 0

    for primary_id in sorted(target_keys_by_block):
        evaluation = evaluate_primary_block(bundle, primary_id)
        block_accounts.extend(evaluation.accounts)
        selected_layout = evaluation.selected_layout
        target_keys = target_keys_by_block[primary_id]
        if selected_layout is None:
            continue

        try:
            fragments = read_fragments(
                selected_layout.path,
                start_key=start_key,
                end_key=end_key,
                keys=target_keys,
            )
        except InputBundleError as exc:
            for account in block_accounts:
                if account["block_id"] == selected_layout.block_id and account.get("selected"):
                    account["status"] = "DECODE_ERROR"
                    account["classification"] = "corrupt"
                    account["selected"] = False
                    account["check_message"] = f"摘要校验通过但片段解码失败: {exc.code} {exc}"
            continue

        selected_account = next(
            account
            for account in block_accounts
            if account["block_id"] == selected_layout.block_id and account.get("selected")
        )
        fragment_bytes = 0
        for fragment in fragments:
            fragment_bytes += fragment.frame_bytes
            results_by_key[fragment.wavelength_key] = {
                "wavelength_key": fragment.wavelength_key,
                "wavelength_nm": fragment.wavelength_key,
                "sample_id": sample_id,
                "version": selection.selected_version,
                "value": fragment.value,
                "primary_block_id": primary_id,
                "source_block_id": selected_layout.block_id,
                "replica_used": selected_layout.block_id != primary_id,
                "encoded_fragment_bytes": fragment.frame_bytes,
            }
        selected_account["decoded_key_count"] = len(fragments)
        selected_account["decoded_bytes"] = fragment_bytes
        if fragments:
            decoded_block_count += 1
            decoded_bytes += fragment_bytes

    results = [results_by_key[key] for key in sorted(results_by_key)]
    candidate_by_key: dict[int, list[VersionRecord]] = {}
    for record in candidates:
        candidate_by_key.setdefault(record.wavelength_key, []).append(record)
    visible_by_key: dict[int, list[VersionRecord]] = {}
    for record in visible_records:
        visible_by_key.setdefault(record.wavelength_key, []).append(record)

    key_issues: dict[int, dict[str, Any]] = {}
    for key in range(start_key, end_key + 1):
        if key in results_by_key:
            continue
        key_candidates = candidate_by_key.get(key, [])
        key_visible = visible_by_key.get(key, [])
        if key_visible:
            source_ids = sorted({record.block_id for record in key_visible})
            segment_ids = sorted(
                {
                    bundle.blocks[block_id].segment_id
                    for block_id in source_ids
                    if block_id in bundle.blocks
                }
            )
            key_issues[key] = {
                "reason_code": "BLOCK_CORRUPT",
                "reason": f"可见版本 v{selection.selected_version} 的命中块校验或解码失败，且没有可用同版本副本覆盖",
                "subreason": "UNRECOVERABLE_BLOCK",
                "selected_version": selection.selected_version,
                "source_block_ids": source_ids,
                "source_segment_id": segment_ids[0] if segment_ids else None,
            }
            continue

        if not key_candidates:
            selected_version = selection.selected_version
            inside_selected_layout = any(
                block.sample_id == sample_id
                and block.version == selected_version
                and block.key_start <= key <= block.key_end
                for block in bundle.blocks.values()
            )
            if inside_selected_layout:
                subreason = "SELECTED_VERSION_GAP"
                reason = (
                    f"所选版本 v{selected_version} 的块卷区间覆盖该键，但索引中没有可用键值片段，"
                    "属于版本内整键缺失"
                )
            elif selection.available_versions:
                subreason = "SELECTED_VERSION_GAP"
                reason = f"所选可见版本 v{selected_version} 未覆盖该波长键，属于版本覆盖缺口"
            else:
                subreason = "NO_VERSION_RECORD"
                reason = f"样品 {sample_id} 没有任何版本记录或块布局覆盖该波长键"
        else:
            selected_version = selection.selected_version
            selected_key_records = [
                record for record in key_candidates if record.version == selected_version
            ]
            if selected_key_records and all(record.tombstone for record in selected_key_records):
                subreason = "TOMBSTONE_COVERED"
                reason = f"所选版本 v{selected_version} 在该波长键上的记录带墓碑标记，属于墓碑覆盖"
            else:
                inside_selected_layout = any(
                    block.sample_id == sample_id
                    and block.version == selected_version
                    and block.key_start <= key <= block.key_end
                    for block in bundle.blocks.values()
                )
                if inside_selected_layout:
                    subreason = "SELECTED_VERSION_GAP"
                    reason = (
                        f"所选版本 v{selected_version} 的块区间包含该键，但版本记录没有活键值，"
                        "属于版本覆盖缺口"
                    )
                elif requested_version is not None and selection.source == "request_pin":
                    if selection.selected_tombstoned:
                        subreason = "TOMBSTONE_COVERED"
                        reason = f"请求固定版本 v{requested_version} 已被整体墓碑标记，该区间不可读取"
                    else:
                        subreason = "PINNED_VERSION_NOT_COVERED"
                        reason = f"请求固定版本 v{requested_version} 未覆盖该波长键"
                else:
                    subreason = "SELECTED_VERSION_GAP"
                    reason = f"当前可见版本 v{selected_version} 未覆盖该波长键，属于版本覆盖缺口"
        key_issues[key] = {
            "reason_code": "VERSION_NOT_COVERED",
            "reason": reason,
            "subreason": subreason,
            "selected_version": selection.selected_version,
            "source_block_ids": [],
            "source_segment_id": None,
        }

    unreadable_intervals = _build_unreadable_intervals(key_issues, request_id)
    unreadable_key_count = sum(interval["key_count"] for interval in unreadable_intervals)
    block_unreadable = any(
        interval["reason_code"] == "BLOCK_CORRUPT" for interval in unreadable_intervals
    )
    version_unreadable = any(
        interval["reason_code"] == "VERSION_NOT_COVERED" for interval in unreadable_intervals
    )
    if not unreadable_intervals:
        conclusion_code = "OK"
        conclusion = "区间内全部整数波长键均由可见版本块成功解码"
    elif block_unreadable and version_unreadable:
        conclusion_code = "DEGRADED_MIXED"
        conclusion = "降级读：同时存在版本覆盖/墓碑缺口与不可恢复块损坏，已分别列出归属区间"
    elif block_unreadable:
        conclusion_code = "DEGRADED_BLOCK_CORRUPTION"
        conclusion = "降级读：部分波长键命中损坏且无可用同版本副本，已列入块损坏不可读区间"
    else:
        conclusion_code = "DEGRADED_VERSION_GAP"
        conclusion = "降级读：数据块可用，但所选可见版本未覆盖或被墓碑覆盖部分波长键"

    hit_block_ids = sorted(target_keys_by_block)
    replacement_block_ids = sorted(
        account["block_id"]
        for account in block_accounts
        if account["classification"] == "replica_copy" and account.get("selected")
    )
    corrupt_block_ids = sorted(
        account["block_id"] for account in block_accounts if account["classification"] == "corrupt"
    )

    return {
        "request_id": request_id,
        "ordinal": ordinal,
        "request": request,
        "parsed_range": {
            "sample_id": sample_id,
            "start_key": start_key,
            "end_key": end_key,
            "closed_interval": f"[{start_key}, {end_key}]",
            "key_condition": f"sample_id = {sample_id!r} AND {start_key} <= wavelength_key <= {end_key}",
            "version_condition": selection.reason,
            "requested_version": requested_version,
            "selected_version": selection.selected_version,
            "version_selection_source": selection.source,
            "available_versions": list(selection.available_versions),
            "selected_version_tombstoned": selection.selected_tombstoned,
        },
        "candidate_records": candidate_records,
        "layout_range_mappings": layout_range_mappings,
        "hit_block_ids": hit_block_ids,
        "replacement_block_ids": replacement_block_ids,
        "corrupt_block_ids": corrupt_block_ids,
        "block_accounts": block_accounts,
        "results": results,
        "unreadable_intervals": unreadable_intervals,
        "summary": {
            "requested_key_count": end_key - start_key + 1,
            "candidate_record_count": len(candidate_records),
            "visible_record_count": len(visible_records),
            "result_count": len(results),
            "readable_key_count": len(results),
            "unreadable_interval_count": len(unreadable_intervals),
            "unreadable_key_count": unreadable_key_count,
            "accounted_key_count": len(results) + unreadable_key_count,
            "decoded_block_count": decoded_block_count,
            "decoded_bytes": decoded_bytes,
            "hit_block_count": len(hit_block_ids),
            "block_account_count": len(block_accounts),
            "replacement_block_count": len(replacement_block_ids),
            "corrupt_block_count": len(corrupt_block_ids),
        },
        "status": "SUCCESS",
        "conclusion_code": conclusion_code,
        "conclusion": conclusion,
        "error": None,
    }


def error_report(
    *,
    request_id: str,
    ordinal: int,
    line_number: int | None,
    error_code: str,
    message: str,
    raw_request: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "request_id": request_id,
        "ordinal": ordinal,
        "line_number": line_number,
        "request": raw_request,
        "parsed_range": None,
        "candidate_records": [],
        "layout_range_mappings": [],
        "hit_block_ids": [],
        "replacement_block_ids": [],
        "corrupt_block_ids": [],
        "block_accounts": [],
        "results": [],
        "unreadable_intervals": [],
        "summary": {
            "requested_key_count": 0,
            "candidate_record_count": 0,
            "visible_record_count": 0,
            "result_count": 0,
            "readable_key_count": 0,
            "unreadable_interval_count": 0,
            "unreadable_key_count": 0,
            "accounted_key_count": 0,
            "decoded_block_count": 0,
            "decoded_bytes": 0,
            "hit_block_count": 0,
            "block_account_count": 0,
            "replacement_block_count": 0,
            "corrupt_block_count": 0,
        },
        "status": "ERROR",
        "conclusion_code": "REQUEST_FAILED",
        "conclusion": "请求处理异常并已隔离",
        "error": {"code": error_code, "message": message},
    }


def deterministic_run_id(image_dir: Path | str, requests_path: Path | str) -> str:
    """Derive a stable run id from all image bytes and the request file bytes."""

    root = Path(image_dir).resolve()
    request_path = Path(requests_path).resolve()
    hasher = hashlib.sha256(request_path.read_bytes())
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        relative = path.relative_to(root).as_posix()
        hasher.update(relative.encode("utf-8"))
        hasher.update(b"\0")
        hasher.update(path.read_bytes())
        hasher.update(b"\0")
    return f"run-{hasher.hexdigest()[:16]}"


def build_run_report(
    bundle: ImageBundle, request_file: RequestFile, run_id: str
) -> dict[str, Any]:
    events: list[tuple[int, str, Any]] = []
    for loaded in request_file.requests:
        events.append((loaded.ordinal, "request", loaded))
    for parse_error in request_file.parse_errors:
        events.append((parse_error.ordinal, "parse_error", parse_error))
    events.sort(key=lambda event: (event[0], 0 if event[1] == "request" else 1))

    reports: list[dict[str, Any]] = []
    for ordinal, event_type, event in events:
        if event_type == "parse_error":
            reports.append(
                error_report(
                    request_id=f"LINE-{event.line_number}",
                    ordinal=ordinal,
                    line_number=event.line_number,
                    error_code="E_REQUEST_PARSE",
                    message=f"第 {event.line_number} 行请求 JSON 无法解析: {event.message}",
                )
            )
            continue

        loaded = event
        try:
            report = process_request(bundle, loaded.data, loaded.ordinal)
            report["line_number"] = loaded.line_number
            reports.append(report)
        except SpectralKernelError as exc:
            request_id = "UNKNOWN_REQUEST"
            if isinstance(loaded.data, dict):
                request_id = str(loaded.data.get("request_id") or loaded.data.get("id") or request_id)
            reports.append(
                error_report(
                    request_id=request_id,
                    ordinal=loaded.ordinal,
                    line_number=loaded.line_number,
                    error_code=exc.code,
                    message=str(exc),
                    raw_request=loaded.data if isinstance(loaded.data, dict) else None,
                )
            )
        except Exception as exc:  # isolate one request from all remaining requests
            request_id = "UNKNOWN_REQUEST"
            if isinstance(loaded.data, dict):
                request_id = str(loaded.data.get("request_id") or loaded.data.get("id") or request_id)
            reports.append(
                error_report(
                    request_id=request_id,
                    ordinal=loaded.ordinal,
                    line_number=loaded.line_number,
                    error_code="E_REQUEST_FAILED",
                    message=f"未预期的请求处理异常: {type(exc).__name__}: {exc}",
                    raw_request=loaded.data if isinstance(loaded.data, dict) else None,
                )
            )

    summary = {
        "request_count": len(reports),
        "success_count": sum(1 for report in reports if report["status"] == "SUCCESS"),
        "error_count": sum(1 for report in reports if report["status"] == "ERROR"),
        "degraded_count": sum(1 for report in reports if report["conclusion_code"].startswith("DEGRADED")),
        "result_count": sum(report["summary"]["result_count"] for report in reports),
        "unreadable_key_count": sum(
            report["summary"]["unreadable_key_count"] for report in reports
        ),
        "decoded_block_count": sum(report["summary"]["decoded_block_count"] for report in reports),
        "decoded_bytes": sum(report["summary"]["decoded_bytes"] for report in reports),
    }
    return {
        "schema": SCHEMA_READ_REPORT,
        "run_id": run_id,
        "image_dir": str(bundle.root),
        "requests_path": str(request_file.path),
        "seed": bundle.layout.get("seed"),
        "summary": summary,
        "corruption_injection_points": bundle.corruption_points,
        "requests": reports,
    }
