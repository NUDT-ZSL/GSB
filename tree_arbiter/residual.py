from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .model import EngineResult, LedgerEntry, SessionState


ACTIVE_OWNER_STATES = {SessionState.ACTIVE, SessionState.EXPIRING}


@dataclass
class ResidualFinding:
    scope: str
    resource_id: str
    category: str
    observed_status: str
    owner_session_id: str | None
    owner_state: str | None
    last_change_event_seq: int | None
    last_change_event_type: str | None
    kernel_status: str | None
    kernel_outcome: str | None
    latest_release_record_id: str | None
    explanation: str
    note: str = ""


@dataclass
class ResidualReport:
    findings: list[ResidualFinding] = field(default_factory=list)
    legitimate_occupied: list[ResidualFinding] = field(default_factory=list)
    observed_released: list[dict[str, Any]] = field(default_factory=list)
    runtime_resource_count: int = 0
    ledger_entry_count: int = 0

    @property
    def residual_count(self) -> int:
        return len(self.findings)


def load_ledger(path: str | Path) -> list[LedgerEntry]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    raw_entries = payload.get("entries", payload if isinstance(payload, list) else [])
    entries: list[LedgerEntry] = []
    for raw in raw_entries:
        entries.append(
            LedgerEntry(
                resource_id=str(raw["resource_id"]),
                observed_status=str(raw.get("observed_status", "OCCUPIED")),
                owner_session_id=raw.get("owner_session_id"),
                last_change_event_seq=raw.get("last_change_event_seq"),
                last_change_event_type=raw.get("last_change_event_type"),
                note=str(raw.get("note", "")),
            )
        )
    return entries


def _latest_release(result: EngineResult, resource_id: str):
    matching = [record for record in result.release_records if record.resource_id == resource_id]
    return matching[-1] if matching else None


def scan_residuals(
    result: EngineResult, ledger_entries: list[LedgerEntry] | None = None
) -> ResidualReport:
    report = ResidualReport(
        runtime_resource_count=len(result.resources),
        ledger_entry_count=len(ledger_entries or []),
    )

    for resource_id in sorted(result.resources):
        resource = result.resources[resource_id]
        valid_owners = [
            owner
            for owner in resource.active_owners()
            if owner in result.sessions
            and result.sessions[owner].state in ACTIVE_OWNER_STATES
        ]
        if resource.status == "OCCUPIED" and not valid_owners:
            latest = _latest_release(result, resource_id)
            report.findings.append(
                ResidualFinding(
                    scope="KERNEL_RUNTIME",
                    resource_id=resource_id,
                    category=resource.category.value,
                    observed_status=resource.status,
                    owner_session_id=resource.last_owner_session,
                    owner_state=(
                        result.sessions[resource.last_owner_session].state.value
                        if resource.last_owner_session in result.sessions
                        else None
                    ),
                    last_change_event_seq=resource.last_change_seq,
                    last_change_event_type="release_or_reference_change",
                    kernel_status=resource.status,
                    kernel_outcome=latest.outcome if latest else None,
                    latest_release_record_id=latest.record_id if latest else None,
                    explanation="内核资源台账仍为占用，但没有活跃或临期会话归属",
                )
            )

    for entry in sorted(ledger_entries or [], key=lambda item: item.resource_id):
        resource = result.resources.get(entry.resource_id)
        category = resource.category.value if resource else "UNKNOWN"
        owner_state = None
        if entry.owner_session_id and entry.owner_session_id in result.sessions:
            owner_state = result.sessions[entry.owner_session_id].state.value
        latest = _latest_release(result, entry.resource_id)
        if entry.observed_status == "RELEASED":
            report.observed_released.append(
                {
                    "resource_id": entry.resource_id,
                    "owner_session_id": entry.owner_session_id,
                    "last_change_event_seq": entry.last_change_event_seq,
                    "note": entry.note,
                }
            )
            continue
        if owner_state in {state.value for state in ACTIVE_OWNER_STATES}:
            report.legitimate_occupied.append(
                ResidualFinding(
                    scope="OBSERVED_LEDGER",
                    resource_id=entry.resource_id,
                    category=category,
                    observed_status=entry.observed_status,
                    owner_session_id=entry.owner_session_id,
                    owner_state=owner_state,
                    last_change_event_seq=entry.last_change_event_seq,
                    last_change_event_type=entry.last_change_event_type,
                    kernel_status=resource.status if resource else None,
                    kernel_outcome=latest.outcome if latest else None,
                    latest_release_record_id=latest.record_id if latest else None,
                    explanation="协调侧台账占用且归属会话仍处于活跃或临期",
                    note=entry.note,
                )
            )
            continue
        explanation = (
            "协调侧观测台账仍标记占用，但归属会话已超时/已释放或不存在活跃临期状态"
        )
        if latest is not None and latest.outcome == "ACTUAL_RELEASE":
            explanation += "；裁决内核已记录最后引用实际释放，属于协调侧释放滞后残留"
        elif latest is not None and latest.outcome == "REFERENCE_DECREMENTED":
            explanation += "；内核最后一条记录为引用递减，需检查后续共享引用"
        report.findings.append(
            ResidualFinding(
                scope="OBSERVED_LEDGER",
                resource_id=entry.resource_id,
                category=category,
                observed_status=entry.observed_status,
                owner_session_id=entry.owner_session_id,
                owner_state=owner_state,
                last_change_event_seq=entry.last_change_event_seq,
                last_change_event_type=entry.last_change_event_type,
                kernel_status=resource.status if resource else None,
                kernel_outcome=latest.outcome if latest else None,
                latest_release_record_id=latest.record_id if latest else None,
                explanation=explanation,
                note=entry.note,
            )
        )

    return report
