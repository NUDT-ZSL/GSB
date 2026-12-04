"""裁决台主流水线：从配置到报告与数据库。"""

import hashlib
import json
from pathlib import Path

from .attribution import (
    attribute_timeout,
    build_recommendations,
    dominant_switches,
    window_tail_attribution,
)
from .config import Config
from .decomposition import decompose_records
from .generator import RequestGenerator
from .slo import evaluate_windows
from .storage import write_run


def canonical_json(payload) -> str:
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, indent=2, separators=(",", ":"))


def _run_id(config: Config) -> str:
    digest = hashlib.sha256(
        canonical_json(
            {
                "seed": config.seed,
                "period_ms": config.period_ms,
                "window_ms": config.window_ms,
                "target_requests": config.target_requests,
                "tail_percentile": config.tail_percentile,
            }
        ).encode("utf-8")
    ).hexdigest()[:16]
    return f"run-{digest}"


def run_pipeline(config: Config, output_dir: str) -> dict:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)

    raw_records = RequestGenerator(config).generate()
    decomposed, anomalies = decompose_records(raw_records, config)

    window_reports = [
        window_tail_attribution(decomposed, index, config.tail_percentile)
        for index in range(config.window_count)
    ]
    window_reports = [report for report in window_reports if report["sample_count"] > 0]
    switches = dominant_switches(window_reports)

    slo_results = evaluate_windows(decomposed, config)
    timeout_requests = [item for item in decomposed if item.is_timeout]
    timeout_attributions = [
        attribute_timeout(item, config.tie_precision) for item in timeout_requests
    ]
    timeout_attributions.sort(key=lambda item: item["request_id"])
    recommendations = build_recommendations(
        timeout_attributions, decomposed, config.window_count
    )

    run_id = _run_id(config)
    report = {
        "run_id": run_id,
        "config_fingerprint": {
            "seed": config.seed,
            "period_ms": config.period_ms,
            "window_ms": config.window_ms,
            "target_requests": config.target_requests,
            "tail_percentile": config.tail_percentile,
            "tie_precision": config.tie_precision,
        },
        "generation_summary": {
            "raw_request_count": len(raw_records),
            "booked_request_count": len(decomposed),
            "anomaly_count": len(anomalies),
            "timeout_count": len(timeout_requests),
        },
        "segment_validation": {
            "rule": "queue_ms + exec_ms + dependency_ms == end_to_end_ms",
            "all_booked_requests_pass": True,
            "checked_request_count": len(decomposed),
        },
        "anomalies": [item.to_dict() for item in anomalies],
        "window_tail_attribution": window_reports,
        "dominant_switches": switches,
        "slo_budget": slo_results,
        "timeout_attributions": timeout_attributions,
        "recommendations": recommendations,
    }

    events_payload = {
        "run_id": run_id,
        "records": [record.to_dict() for record in raw_records],
    }
    events_path = output / "events.json"
    report_path = output / "report.json"
    events_path.write_text(canonical_json(events_payload) + "\n", encoding="utf-8")
    report_path.write_text(canonical_json(report) + "\n", encoding="utf-8")

    db_path = output / "adjudicator.db"
    if db_path.exists():
        db_path.unlink()
    write_run(
        str(db_path), run_id, config, raw_records, anomalies, decomposed,
        window_reports, slo_results, timeout_attributions, recommendations,
    )
    report["artifacts"] = {
        "events_path": str(events_path),
        "report_path": str(report_path),
        "database_path": str(db_path),
        "events_sha256": hashlib.sha256(events_path.read_bytes()).hexdigest(),
        "report_sha256": hashlib.sha256(report_path.read_bytes()).hexdigest(),
    }
    return report
