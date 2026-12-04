"""Deterministic arrival-order replay and per-site event high-water marks."""

from __future__ import annotations
from typing import Any

from .config import PipelineConfig


def apply_arrival_watermark(reports: list[dict[str, Any]], config: PipelineConfig) -> None:
    """Classify disordered reports using each site's arrival replay.

    Reports are replayed by ``(arrival_time, report_id)``.  The site watermark
    is the largest event time already observed.  A report older than that
    watermark is late; its span is the watermark minus its event time.  Spans
    at or below ``late_water_span_seconds`` are accepted for backfill and a
    full recomputation; larger spans are late-discarded.
    """

    global_order = sorted(
        reports, key=lambda report: (int(report["arrival_epoch"]), report["report_id"])
    )
    for sequence, report in enumerate(global_order, start=1):
        report["arrival_sequence_global"] = sequence

    by_site: dict[str, list[dict[str, Any]]] = {}
    for report in reports:
        by_site.setdefault(report["site_id"], []).append(report)

    for site_reports in by_site.values():
        site_reports.sort(key=lambda report: (int(report["arrival_epoch"]), report["report_id"]))
        watermark: int | None = None
        for site_sequence, report in enumerate(site_reports, start=1):
            report["site_arrival_sequence"] = site_sequence
            event_epoch = int(report["event_epoch"])

            if watermark is not None and event_epoch < watermark:
                late_span = watermark - event_epoch
                report["late_span_seconds"] = late_span
                if late_span <= config.late_water_span_seconds:
                    report["late_status"] = "late_backfill"
                    report["late_accepted"] = True
                else:
                    report["late_status"] = "late_discarded"
                    report["late_accepted"] = False
            else:
                report["late_span_seconds"] = 0
                report["late_status"] = "on_time"
                report["late_accepted"] = False
                if watermark is None or event_epoch > watermark:
                    watermark = event_epoch
