"""Independent replay baseline and recovery/segment integrity checks."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

from .core import DocumentStore, SegmentMeta, _hash_file, scan_segment_file
from .model import WriteRecord, compute_content_digest


def independent_reference_replay(
    writes: Iterable[WriteRecord],
) -> dict[str, Any]:
    """Reference version resolver written independently from the live index.

    Records are consumed in their original source order.  The reference keeps
    one winner per key, advances only on a higher version, and resolves equal
    versions by content digest and then by the lower write sequence.
    """

    visible: dict[str, WriteRecord] = {}
    version_advances = 0
    duplicate_reports = 0
    digest_conflicts = 0
    version_regressions = 0
    previous_seq: int | None = None
    input_sequence_is_strictly_increasing = True

    for write in writes:
        if previous_seq is not None and write.write_seq <= previous_seq:
            input_sequence_is_strictly_increasing = False
        previous_seq = write.write_seq

        current = visible.get(write.doc_key)
        if current is None:
            visible[write.doc_key] = write
            continue
        if write.document_version > current.document_version:
            visible[write.doc_key] = write
            version_advances += 1
            continue
        if write.document_version < current.document_version:
            version_regressions += 1
            continue
        if write.content_digest == current.content_digest:
            duplicate_reports += 1
            if write.write_seq < current.write_seq:
                visible[write.doc_key] = write
            continue

        digest_conflicts += 1
        if write.write_seq < current.write_seq:
            visible[write.doc_key] = write

    baseline = {
        key: record.reference_dict()
        for key, record in sorted(visible.items())
    }
    return {
        "baseline": baseline,
        "baseline_document_count": len(baseline),
        "input_sequence_is_strictly_increasing": input_sequence_is_strictly_increasing,
        "version_advances": version_advances,
        "duplicate_reports": duplicate_reports,
        "digest_conflicts": digest_conflicts,
        "version_regressions_rejected": version_regressions,
    }


def _visible_map(value: Any) -> dict[str, dict[str, Any]]:
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        return {item["doc_key"]: item for item in value}
    raise TypeError("visible documents must be a mapping or a list")


_COMPARED_FIELDS = (
    "document_version",
    "write_seq",
    "temperature",
    "flow",
    "alarm_level",
    "collected_at",
    "content_digest",
)


def _fields_differ(
    expected: dict[str, Any] | None, actual: dict[str, Any] | None
) -> list[str]:
    if expected is None or actual is None:
        return ["document_presence"]
    differences = [
        name
        for name in _COMPARED_FIELDS
        if expected.get(name) != actual.get(name)
    ]
    return differences


def compare_recovered_with_reference(
    recovered_visible: dict[str, dict[str, Any]],
    reference_baseline: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Compare recovered readings and alarm levels key by key."""

    recovered = _visible_map(recovered_visible)
    reference = _visible_map(reference_baseline)
    all_keys = sorted(set(recovered) | set(reference))
    differences: list[dict[str, Any]] = []
    for key in all_keys:
        expected = reference.get(key)
        actual = recovered.get(key)
        fields = _fields_differ(expected, actual)
        if fields:
            differences.append(
                {
                    "doc_key": key,
                    "fields": fields,
                    "expected_version": (
                        expected.get("document_version") if expected else None
                    ),
                    "actual_version": (
                        actual.get("document_version") if actual else None
                    ),
                    "expected": expected,
                    "actual": actual,
                }
            )

    differences.sort(
        key=lambda item: (
            item["expected"]["write_seq"]
            if item["expected"] and item["expected"].get("write_seq") is not None
            else 10**30,
            item["doc_key"],
        )
    )
    first = differences[0] if differences else None
    return {
        "reference_document_count": len(reference),
        "recovered_document_count": len(recovered),
        "different_keys": [item["doc_key"] for item in differences],
        "difference_count": len(differences),
        "matches": not differences,
        "first_difference": (
            {
                "doc_key": first["doc_key"],
                "expected_version": first["expected_version"],
                "actual_version": first["actual_version"],
                "fields": first["fields"],
                "expected": first["expected"],
                "actual": first["actual"],
            }
            if first
            else None
        ),
        "details": differences,
    }


def _segments_from_input(value: Any) -> list[SegmentMeta]:
    if isinstance(value, DocumentStore):
        return value.segments
    return list(value)


def verify_segment_digests(
    segments_or_store: DocumentStore | Iterable[SegmentMeta],
    *,
    data_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Check manifest record digests and, optionally, segment file digests."""

    segments = _segments_from_input(segments_or_store)
    content_mismatches: list[dict[str, Any]] = []
    file_mismatches: list[dict[str, Any]] = []
    scan_errors: list[dict[str, Any]] = []
    checked_records = 0

    for segment in segments:
        for record in segment.records:
            checked_records += 1
            actual = compute_content_digest(
                record.doc_key, record.document_version, record.content
            )
            if actual != record.content_digest:
                content_mismatches.append(
                    {
                        "segment_id": segment.segment_id,
                        "offset": record.offset,
                        "doc_key": record.doc_key,
                        "write_seq": record.write_seq,
                        "manifest_digest": record.content_digest,
                        "computed_digest": actual,
                    }
                )
        if data_dir is not None:
            path = Path(data_dir) / segment.filename
            if not path.exists():
                file_mismatches.append(
                    {
                        "segment_id": segment.segment_id,
                        "filename": segment.filename,
                        "reason": "missing",
                    }
                )
                continue
            actual_file_digest = _hash_file(path)
            if actual_file_digest != segment.digest:
                file_mismatches.append(
                    {
                        "segment_id": segment.segment_id,
                        "filename": segment.filename,
                        "manifest_digest": segment.digest,
                        "actual_digest": actual_file_digest,
                    }
                )
            rescanned, errors = scan_segment_file(
                path, expected_segment_id=segment.segment_id
            )
            scan_errors.extend(errors)
            if len(rescanned.records) != len(segment.records):
                file_mismatches.append(
                    {
                        "segment_id": segment.segment_id,
                        "filename": segment.filename,
                        "reason": "record_count_mismatch",
                        "manifest_record_count": len(segment.records),
                        "scanned_record_count": len(rescanned.records),
                    }
                )

    visible_counts: dict[str, int] = {}
    for segment in segments:
        for record in segment.records:
            if record.visible:
                visible_counts[record.doc_key] = (
                    visible_counts.get(record.doc_key, 0) + 1
                )
    duplicate_visible = {
        key: count for key, count in visible_counts.items() if count > 1
    }

    return {
        "checked_segment_ids": [segment.segment_id for segment in segments],
        "checked_record_count": checked_records,
        "content_digest_mismatches": content_mismatches,
        "file_digest_mismatches": file_mismatches,
        "scan_errors": scan_errors,
        "all_record_content_digests_match": not content_mismatches,
        "all_segment_file_digests_match": not file_mismatches,
        "unique_visible_version_per_key": not duplicate_visible,
        "duplicate_visible_keys": duplicate_visible,
    }
