"""End-to-end diagnostics orchestration and report writing."""

from __future__ import annotations

import json
import shutil
from collections import Counter
from pathlib import Path
from typing import Any

from .constants import (
    FORMAT_VERSION,
    RECOVERY_FULL,
    RECOVERY_NONE,
    RECOVERY_PARTIAL,
    STATUS_OK,
)
from .errors import BusinessError
from .page_defs import load_definitions
from .pages import parse_pages
from .replay import expected_flat, replay_database
from .repair import (
    assess_affected_records,
    build_consistency,
    compare_full_incremental,
    compile_before_records,
    compile_repaired_records,
    derive_affected_pages,
    write_repair,
)


def _load_json_optional(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _repair_public(repair: dict[str, Any]) -> dict[str, Any]:
    return {
        "mode": repair["mode"],
        "output_dir": repair["output_dir"],
        "affected_pages": repair["affected_pages"],
        "rebuilt_pages": repair["rebuilt_pages"],
        "unrecoverable_pages": repair["unrecoverable_pages"],
        "pages": repair["pages"],
    }


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _render_summary(report: dict[str, Any]) -> str:
    summary = report["summary"]
    lines = [
        "林区巡护通信基站页诊断摘要",
        f"输入: {report['input']}",
        f"样本种子: {report.get('seed')}",
        f"页定义状态: {report['page_definitions']['validation']['ok']}",
        f"页数量: {summary.get('page_count', 0)}",
        f"页状态统计: {summary.get('status_counts', {})}",
        f"损坏页: {summary.get('damaged_pages', [])}",
        f"页头回退页: {summary.get('fallback_pages', [])}",
        f"受影响记录: {summary.get('affected_record_count', 0)}",
        f"恢复程度统计: {summary.get('recoverability_counts', {})}",
        f"全量重建页: {summary.get('full_rebuilt_pages', [])}",
        f"增量重建页: {summary.get('incremental_rebuilt_pages', [])}",
        f"增量受影响页: {summary.get('incremental_affected_pages', [])}",
        f"增量复用校验结论页: {summary.get('reused_checksum_pages', [])}",
        f"全量/增量逐页逐记录一致: {summary.get('incremental_consistent', False)}",
        f"首个不一致页号: {summary.get('first_inconsistent_page')}",
        f"重建后与期望键值一致: {summary.get('consistency_ok', False)}",
        f"不可恢复键: {summary.get('unrecoverable_keys', [])}",
        f"业务错误码: {summary.get('business_codes', [])}",
        f"退出码: {summary.get('exit_code', 2)}",
    ]
    errors = report.get("business_errors", [])
    if errors:
        lines.append("业务错误:")
        for error in errors:
            lines.append(
                f"- {error['code']} page={error.get('page_no')} "
                f"field={error.get('field')} offset={error.get('offset')} "
                f"{error['message']}"
            )
    if report.get("affected_records"):
        lines.append("受影响记录清单:")
        for item in report["affected_records"]:
            lines.append(
                f"- page={item['page_no']} slot={item['slot_no']} "
                f"key={item['key'] or item['placeholder_key']} "
                f"range={item['byte_range']} 程度={item['recoverability']} "
                f"依据={item['basis']}"
            )
    page_results = report.get("page_validation", [])
    if page_results:
        lines.append("逐页校验结论:")
        for page in page_results:
            detail = page.get("fallback_basis") or ""
            lines.append(
                f"- page={page['page_no']} schema=v{page['schema_version']} "
                f"status={page['status']} anomaly_offset={page['first_anomaly_offset']} "
                f"calc={page['checksum_calculated_hex']} stored={page['checksum_stored_hex']} "
                f"{detail}"
            )
    if "rebuild" in report:
        lines.append(
            "重建来源: 快照/日志段逐字段来源见 diagnosis.json 的 "
            "rebuild.full.pages[].field_sources"
        )
        lines.append(
            f"增量比对: {report['rebuild']['compare']['conclusion']}"
        )
        bases = report["rebuild"]["compare"].get("unaffected_reuse_basis", [])
        if bases:
            lines.append("未受影响页校验结论复用依据:")
            for item in bases:
                lines.append(
                    f"- page={item['page_no']} status={item['before_status']} "
                    f"{item['basis']}"
                )
    return "\n".join(lines) + "\n"


def _write_report(output: Path, report: dict[str, Any]) -> None:
    output.mkdir(parents=True, exist_ok=True)
    _write_json(output / "diagnosis.json", report)
    _write_json(output / "summary.json", report["summary"])
    (output / "summary.txt").write_text(_render_summary(report), encoding="utf-8")


def diagnose(
    input_dir: str | Path,
    output_dir: str | Path | None = None,
    *,
    definitions_path: str | Path | None = None,
    database_path: str | Path | None = None,
    pages_dir: str | Path | None = None,
) -> tuple[dict[str, Any], int]:
    input_path = Path(input_dir)
    output = Path(output_dir) if output_dir else input_path / "diagnosis"
    output.mkdir(parents=True, exist_ok=True)
    manifest = _load_json_optional(input_path / "sample_manifest.json")
    truth = _load_json_optional(input_path / "truth.json")
    seed = manifest.get("seed", truth.get("seed"))
    definitions_source = (
        Path(definitions_path)
        if definitions_path is not None
        else input_path / "page_defs"
    )
    definitions = load_definitions(definitions_source)
    base_report: dict[str, Any] = {
        "format": FORMAT_VERSION,
        "input": str(input_path),
        "output": str(output),
        "seed": seed,
        "page_definitions": definitions.to_dict(),
        "business_errors": [error.to_dict() for error in definitions.errors],
    }
    if not definitions.ok:
        report = {
            **base_report,
            "status": "page_definition_error",
            "page_validation": [],
            "affected_records": [],
            "summary": {
                "page_count": 0,
                "status_counts": {},
                "damaged_pages": [],
                "fallback_pages": [],
                "affected_record_count": 0,
                "recoverability_counts": {},
                "full_rebuilt_pages": [],
                "incremental_rebuilt_pages": [],
                "incremental_affected_pages": [],
                "reused_checksum_pages": [],
                "incremental_consistent": False,
                "first_inconsistent_page": None,
                "consistency_ok": False,
                "unrecoverable_keys": [],
                "business_codes": [
                    error["code"] for error in base_report["business_errors"]
                ],
                "exit_code": 3,
                "message": "页定义校验失败，未进入逐页校验",
            },
        }
        _write_report(output, report)
        return report, 3

    page_dir = Path(pages_dir) if pages_dir is not None else input_path / "data_pages"
    pages = parse_pages(page_dir, definitions)
    if not pages:
        report = {
            **base_report,
            "status": "input_error",
            "page_validation": [],
            "affected_records": [],
            "business_errors": [
                *base_report["business_errors"],
                BusinessError(
                    "E_INPUT",
                    0,
                    "data_pages",
                    None,
                    f"未找到数据页二进制: {page_dir}",
                ).to_dict(),
            ],
            "summary": {
                "page_count": 0,
                "status_counts": {},
                "business_codes": ["E_INPUT"],
                "exit_code": 2,
            },
        }
        _write_report(output, report)
        return report, 2

    db_path = Path(database_path) if database_path is not None else input_path / "forest_state.sqlite3"
    replay = replay_database(db_path)
    affected_records = assess_affected_records(pages, replay.index)
    affected_pages = derive_affected_pages(pages)

    full_dir = output / "repair_full"
    incremental_dir = output / "repair_incremental"
    if full_dir.exists():
        shutil.rmtree(full_dir)
    if incremental_dir.exists():
        shutil.rmtree(incremental_dir)
    full = write_repair(
        mode="full",
        output_dir=full_dir,
        pages=pages,
        replay=replay.index,
        definitions=definitions,
        affected_pages=affected_pages,
    )
    incremental = write_repair(
        mode="incremental",
        output_dir=incremental_dir,
        pages=pages,
        replay=replay.index,
        definitions=definitions,
        affected_pages=affected_pages,
    )
    comparison = compare_full_incremental(full, incremental)
    expected = expected_flat(replay)
    consistency = build_consistency(
        expected=expected,
        before=compile_before_records(pages),
        after=compile_repaired_records(full),
        unrecoverable_pages=full["unrecoverable_pages"],
        forced_unrecoverable_keys={
            item["key"] or item["placeholder_key"]
            for item in affected_records
            if item["recoverability"] == RECOVERY_NONE
            and (item["key"] or item["placeholder_key"])
        },
    )

    status_counts = Counter(page.status for page in pages)
    recovery_counts = Counter(item["recoverability"] for item in affected_records)
    unrecoverable_keys = sorted(set(consistency["unrecoverable_keys"]))
    page_unrecoverable = bool(full["unrecoverable_pages"]) or any(
        item["recoverability"] == RECOVERY_NONE for item in affected_records
    )
    exit_code = 0
    if replay.connection_error or replay.index.errors:
        exit_code = 7
    elif page_unrecoverable:
        exit_code = 4
    elif not comparison["consistent"]:
        exit_code = 5
    elif not consistency["all_rebuilt_match_expected"]:
        exit_code = 6
    business_errors = [error.to_dict() for error in definitions.errors]
    if replay.connection_error:
        business_errors.append(
            BusinessError(
                "E_REPLAY",
                None,
                "forest_state.sqlite3",
                None,
                f"重放数据库不可用: {replay.connection_error}",
            ).to_dict()
        )
    if page_unrecoverable:
        business_errors.append(
            BusinessError(
                "E_UNRECOVERABLE",
                full["unrecoverable_pages"][0]["page_no"]
                if full["unrecoverable_pages"]
                else None,
                None,
                None,
                "存在不可恢复巡护日志键或页",
            ).to_dict()
        )
    if not comparison["consistent"]:
        business_errors.append(
            BusinessError(
                "E_INCREMENTAL_MISMATCH",
                comparison["first_mismatch"]["page_no"]
                if comparison["first_mismatch"]
                else None,
                None,
                None,
                comparison["conclusion"],
            ).to_dict()
        )
    if not consistency["all_rebuilt_match_expected"]:
        business_errors.append(
            BusinessError(
                "E_CONSISTENCY",
                None,
                None,
                None,
                "重建后键值与期望巡护/通信日志不一致",
            ).to_dict()
        )

    summary = {
        "page_count": len(pages),
        "status_counts": dict(sorted(status_counts.items())),
        "damaged_pages": [
            page.page_no for page in pages if page.status != STATUS_OK
        ],
        "fallback_pages": [
            page.page_no for page in pages if page.fallback_used
        ],
        "affected_record_count": len(affected_records),
        "recoverability_counts": {
            RECOVERY_FULL: recovery_counts.get(RECOVERY_FULL, 0),
            RECOVERY_PARTIAL: recovery_counts.get(RECOVERY_PARTIAL, 0),
            RECOVERY_NONE: recovery_counts.get(RECOVERY_NONE, 0),
        },
        "full_rebuilt_pages": full["rebuilt_pages"],
        "incremental_rebuilt_pages": incremental["rebuilt_pages"],
        "incremental_affected_pages": incremental["affected_pages"],
        "reused_checksum_pages": comparison["unaffected_pages"],
        "incremental_consistent": comparison["consistent"],
        "first_inconsistent_page": (
            comparison["first_mismatch"]["page_no"]
            if comparison["first_mismatch"]
            else None
        ),
        "consistency_ok": consistency["all_rebuilt_match_expected"],
        "unrecoverable_keys": unrecoverable_keys,
        "business_codes": [item["code"] for item in business_errors],
        "exit_code": exit_code,
        "message": (
            "诊断完成，全量/增量修复一致"
            if exit_code == 0
            else "诊断完成，但存在需值班员关注的问题"
        ),
    }
    report = {
        **base_report,
        "status": "ok" if exit_code == 0 else "attention",
        "business_errors": business_errors,
        "page_validation": [page.to_dict() for page in pages],
        "affected_records": affected_records,
        "replay": replay.to_dict(),
        "rebuild": {
            "full": _repair_public(full),
            "incremental": _repair_public(incremental),
            "compare": comparison,
        },
        "consistency": consistency,
        "summary": summary,
    }
    _write_report(output, report)
    return report, exit_code

