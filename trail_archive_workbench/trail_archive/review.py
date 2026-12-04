"""人工复核裁决：jsonl 留痕、按 page_id 稳定排序的台账、检索库准入。"""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import (
    LEDGER_MD,
    REVIEW_DIR,
    SEARCH_LIBRARY,
    SEARCH_MANIFEST,
    VERDICTS_JSONL,
    VERDICTS_SORTED_JSON,
)
from .errors import E_SCHEMA, WorkbenchError
from .imaging import read_json, write_json
from .store import current_version, page_dir

DECISIONS = ("accept", "reject")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_verdicts() -> list[dict[str, Any]]:
    if not VERDICTS_JSONL.exists():
        return []
    verdicts = []
    for line in VERDICTS_JSONL.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            verdicts.append(json.loads(line))
    return verdicts


def sorted_verdicts() -> list[dict[str, Any]]:
    """按页面标识稳定排序，同页按裁决时间/编号保持追加顺序。"""
    return sorted(
        read_verdicts(),
        key=lambda v: (str(v.get("page_id", "")), str(v.get("created_at", "")), int(v.get("verdict_seq", 0))),
    )


def add_verdict(
    page_id: str,
    decision: str,
    reviewer: str,
    reason: str,
    *,
    version: int | None = None,
) -> dict[str, Any]:
    if decision not in DECISIONS:
        raise WorkbenchError(E_SCHEMA, f"裁决结果必须是 {DECISIONS} 之一",
                             page_id=page_id, field_path="decision")
    if not reviewer.strip():
        raise WorkbenchError(E_SCHEMA, "复核人不能为空", page_id=page_id, field_path="reviewer")
    if not reason.strip():
        raise WorkbenchError(E_SCHEMA, "裁决理由不能为空", page_id=page_id, field_path="reason")
    if not page_dir(page_id).exists():
        raise WorkbenchError(E_SCHEMA, f"页面 {page_id} 尚无处理产物",
                             page_id=page_id, field_path="page_id")
    n = current_version(page_id) if version is None else int(version)
    seal_mask = page_dir(page_id) / "masks" / f"seal_mask_v{n}.png"
    text_mask = page_dir(page_id) / "masks" / f"text_mask_v{n}.png"
    if not seal_mask.exists() or not text_mask.exists():
        raise WorkbenchError(
            E_SCHEMA,
            f"绑定的掩膜版本 v{n} 不存在（缺少 {seal_mask.name} 或 {text_mask.name}）",
            page_id=page_id, field_path=f"mask_version=v{n}",
        )
    verdicts = read_verdicts()
    seq = len(verdicts) + 1
    report_files = sorted((page_dir(page_id) / "reports").glob("error_report_v*.json"))
    report_ref = report_files[-1].name if report_files else None
    verdict = {
        "verdict_id": f"V-{seq:04d}",
        "verdict_seq": seq,
        "page_id": page_id,
        "mask_version": f"v{n}",
        "mask_version_num": n,
        "decision": decision,
        "reviewer": reviewer,
        "reason": reason,
        "report_ref": report_ref,
        "created_at": _now(),
    }
    REVIEW_DIR.mkdir(parents=True, exist_ok=True)
    with VERDICTS_JSONL.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(verdict, ensure_ascii=False) + "\n")
    rebuild_ledger()
    build_search_manifest()
    return verdict


def rebuild_ledger() -> dict[str, Any]:
    ordered = sorted_verdicts()
    write_json(VERDICTS_SORTED_JSON, {
        "schema": "review_ledger/v1",
        "sort_key": ["page_id", "created_at", "verdict_seq"],
        "count": len(ordered),
        "verdicts": ordered,
    })
    lines = [
        "# 人工复核裁决台账（按页面标识稳定排序）",
        "",
        f"生成时间：{_now()}　裁决记录数：{len(ordered)}",
        "",
        "| 裁决号 | 页面标识 | 绑定掩膜版本 | 裁决 | 复核人 | 时间(UTC) | 依据报告 | 理由 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for v in ordered:
        reason = str(v.get("reason", "")).replace("|", "／").replace("\n", " ")
        lines.append(
            f"| {v['verdict_id']} | `{v['page_id']}` | {v['mask_version']} | "
            f"{'采信(accept)' if v['decision'] == 'accept' else '不采信(reject)'} | "
            f"{v['reviewer']} | {v['created_at']} | {v.get('report_ref') or ''} | {reason} |"
        )
    if not ordered:
        lines.append("| - | - | - | - | - | - | - | 暂无裁决记录 |")
    LEDGER_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"count": len(ordered), "path": str(LEDGER_MD)}


def latest_verdict_for(page_id: str) -> dict[str, Any] | None:
    page_vs = [v for v in read_verdicts() if v["page_id"] == page_id]
    if not page_vs:
        return None
    return sorted(page_vs, key=lambda v: (v["created_at"], v["verdict_seq"]))[-1]


def build_search_manifest() -> dict[str, Any]:
    """根据误差清单与裁决生成检索库准入清单，并同步采信页的文字底稿副本。"""
    from .store import iter_page_reports

    reports = {r["page_id"]: r for r in iter_page_reports()}
    entries = []
    admitted_ids: list[str] = []
    for page_id in sorted(reports):
        report = reports[page_id]
        cur = current_version(page_id)
        verdict = latest_verdict_for(page_id)
        status = "auto_admitted"
        basis = "误差清单无触发指标，文字底稿自动列为候选"
        if verdict is not None:
            bound_current = int(verdict.get("mask_version_num", -1)) == cur
            if not bound_current:
                status = "stale_verdict"
                basis = f"裁决绑定 {verdict['mask_version']}，当前掩膜为 v{cur}，需重新复核"
            elif verdict["decision"] == "reject":
                status = "excluded_rejected"
                basis = f"人工裁决不采信（{verdict['verdict_id']}，{verdict['reviewer']}）：{verdict['reason']}"
            else:
                status = "admitted_manual"
                basis = f"人工裁决采信（{verdict['verdict_id']}，{verdict['reviewer']}）"
        elif report.get("review_required"):
            status = "pending_review"
            triggers = ";".join(t["code"] for t in report.get("review_triggers", []))
            basis = f"误差清单标记需复核（{triggers}），尚未裁决"
        admitted = status in ("auto_admitted", "admitted_manual")
        if admitted:
            admitted_ids.append(page_id)
        entries.append({
            "page_id": page_id,
            "scenario": report.get("scenario"),
            "current_mask_version": f"v{cur}",
            "search_admitted": admitted,
            "admission_status": status,
            "admission_basis": basis,
            "review_required": bool(report.get("review_required")),
            "latest_verdict": verdict["verdict_id"] if verdict else None,
            "text_draft": f"pages/{page_id}/layers/text_reconstructed_v{cur}.png",
        })

    if SEARCH_LIBRARY.exists():
        shutil.rmtree(SEARCH_LIBRARY)
    SEARCH_LIBRARY.mkdir(parents=True, exist_ok=True)
    for page_id in admitted_ids:
        cur = current_version(page_id)
        src = page_dir(page_id) / "layers" / f"text_reconstructed_v{cur}.png"
        dst_dir = SEARCH_LIBRARY / page_id
        dst_dir.mkdir(parents=True, exist_ok=True)
        if src.exists():
            shutil.copy2(src, dst_dir / "text_reconstructed.png")
        report = reports[page_id]
        write_json(dst_dir / "index.json", {
            "page_id": page_id,
            "mask_version": f"v{cur}",
            "scenario": report.get("scenario"),
            "source_report": f"pages/{page_id}/reports/error_report_v{cur}.json",
            "admission": next(e["admission_status"] for e in entries if e["page_id"] == page_id),
        })

    manifest = {
        "schema": "search_manifest/v1",
        "updated_at": _now(),
        "rule": "裁决 reject 且绑定当前掩膜版本的页面禁止进入检索库；标记待复核页面在裁决前不入库",
        "admitted_page_ids": admitted_ids,
        "excluded_or_pending": [e["page_id"] for e in entries if not e["search_admitted"]],
        "pages": entries,
    }
    write_json(SEARCH_MANIFEST, manifest)
    return manifest
