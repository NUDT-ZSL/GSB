"""Shared record models and deterministic record preparation."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Mapping


CENT_FACTOR = Decimal("100")


@dataclass(frozen=True)
class Record:
    source_order: int
    batch_id: str
    record_id: Any
    case_no: Any
    document_type: Any
    insurance_type: Any
    institution: Any
    amount_cents: int | None
    issues: tuple[str, ...]
    raw: Mapping[str, Any]

    @property
    def accepted(self) -> bool:
        return not self.issues

    @property
    def disposition(self) -> str:
        return "ACCEPTED" if self.accepted else "REJECTED"

    @property
    def display_id(self) -> str:
        if isinstance(self.record_id, str) and self.record_id:
            return self.record_id
        return f"<missing-record-id:{self.source_order}>"

    @property
    def display_case_no(self) -> str:
        if isinstance(self.case_no, str) and self.case_no:
            return self.case_no
        return f"<missing-case-no:{self.source_order}>"


def is_missing(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _amount_in_cents(raw: Mapping[str, Any]) -> tuple[int | None, str | None]:
    if "loss_amount_cents" in raw:
        value = raw.get("loss_amount_cents")
        if is_missing(value):
            return None, "MISSING_REQUIRED_FIELD"
        if isinstance(value, bool) or not isinstance(value, int):
            return None, "INVALID_LOSS_AMOUNT"
        return value, None
    if "loss_amount" in raw:
        value = raw.get("loss_amount")
        if is_missing(value):
            return None, "MISSING_REQUIRED_FIELD"
        try:
            amount = Decimal(str(value))
        except (InvalidOperation, ValueError):
            return None, "INVALID_LOSS_AMOUNT"
        if not amount.is_finite():
            return None, "INVALID_LOSS_AMOUNT"
        cents = amount * CENT_FACTOR
        if cents != cents.to_integral_value():
            return None, "INVALID_LOSS_AMOUNT"
        return int(cents), None
    return None, "MISSING_REQUIRED_FIELD"


def prepare_records(raw_records: Iterable[Mapping[str, Any]]) -> list[Record]:
    """Validate records without dropping any input.

    Duplicate IDs are resolved by manifest order: the first occurrence is kept
    as the canonical candidate and later occurrences are marked rejected.
    """

    prepared: list[Record] = []
    seen_record_ids: set[str] = set()

    for source_order, raw in enumerate(raw_records):
        issues: list[str] = []
        missing_fields: list[str] = []
        for field in (
            "record_id",
            "case_no",
            "document_type",
            "insurance_type",
            "institution",
        ):
            if is_missing(raw.get(field)):
                missing_fields.append(field)

        amount_cents, amount_issue = _amount_in_cents(raw)
        if amount_issue == "MISSING_REQUIRED_FIELD":
            missing_fields.append("loss_amount")

        if missing_fields:
            issues.append(
                "MISSING_REQUIRED_FIELD:" + ",".join(sorted(set(missing_fields)))
            )
        if amount_issue and amount_issue != "MISSING_REQUIRED_FIELD":
            issues.append(amount_issue)

        record_id = raw.get("record_id")
        if not is_missing(record_id):
            normalized_id = str(record_id)
            if normalized_id in seen_record_ids:
                issues.append("DUPLICATE_RECORD_KEY")
            else:
                seen_record_ids.add(normalized_id)

        if amount_cents is not None and amount_cents < 0:
            issues.append("NEGATIVE_LOSS_AMOUNT")

        batch_id = raw.get("batch_id", "base-001")
        if not isinstance(batch_id, str) or not batch_id:
            batch_id = "base-001"

        prepared.append(
            Record(
                source_order=source_order,
                batch_id=batch_id,
                record_id=raw.get("record_id"),
                case_no=raw.get("case_no"),
                document_type=raw.get("document_type"),
                insurance_type=raw.get("insurance_type"),
                institution=raw.get("institution"),
                amount_cents=amount_cents,
                issues=tuple(issues),
                raw=dict(raw),
            )
        )

    return prepared


def disposition_rows(records: Iterable[Record]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for record in records:
        if record.accepted:
            continue
        rows.append(
            {
                "source_order": record.source_order,
                "batch_id": record.batch_id,
                "record_id": record.display_id,
                "case_no": record.display_case_no,
                "disposition": record.disposition,
                "issues": list(record.issues),
            }
        )
    return rows


def disposition_summary(records: Iterable[Record]) -> dict[str, Any]:
    rows = list(records)
    counts: dict[str, int] = {}
    accepted = 0
    for record in rows:
        if record.accepted:
            accepted += 1
            continue
        for issue in record.issues:
            counts[issue] = counts.get(issue, 0) + 1
    rejected = len(rows) - accepted
    return {
        "input_record_count": len(rows),
        "accepted_record_count": accepted,
        "rejected_record_count": rejected,
        "issue_counts": dict(sorted(counts.items())),
        "accepted_plus_rejected_equals_input": accepted + rejected == len(rows),
    }
