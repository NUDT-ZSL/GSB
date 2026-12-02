"""High-level workflow that runs one scenario and writes all artifacts."""

from __future__ import annotations

import hashlib
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .analytics import build_frequency_report
from .compliance import build_compliance_report
from .errors import InputError
from .model import (
    load_event_pool,
    load_guarantee_config,
    resolve_rare_policy,
)
from .reporting import (
    render_compliance_markdown,
    render_frequency_markdown,
    write_json,
    write_text,
)
from .simulator import simulate_draws
from .timeline import render_timeline


@dataclass
class RunRequest:
    seed: int
    events_path: str
    threshold: int
    draws: int
    output_dir: str
    guarantee_config_path: str | None = None
    rare_ids: list[int] | None = None
    rare_rarity: str | None = None
    tolerance: float | None = None
    tolerance_mode: str | None = None
    timeline_start: int | None = None
    timeline_end: int | None = None
    timeline_width: int | None = None


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def execute_run(request: RunRequest) -> dict[str, Any]:
    output_dir = Path(request.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    events = load_event_pool(request.events_path)
    config = load_guarantee_config(request.guarantee_config_path)

    rare_ids = (
        request.rare_ids
        if request.rare_ids is not None
        else config.get("rare_ids")
    )
    rare_rarity = request.rare_rarity or config.get("rare_rarity", "rare")
    tolerance = (
        request.tolerance
        if request.tolerance is not None
        else config.get("tolerance", 0.20)
    )
    if isinstance(tolerance, bool) or not isinstance(tolerance, (int, float)):
        raise ValueError("tolerance 必须是数字")
    tolerance_value = float(tolerance)
    if not math.isfinite(tolerance_value) or tolerance_value < 0:
        raise ValueError("tolerance 必须是非负有限数字")

    tolerance_mode_value = request.tolerance_mode or config.get(
        "tolerance_mode", "relative"
    )
    if tolerance_mode_value not in {"relative", "absolute_frequency"}:
        raise InputError(
            "tolerance_mode 只能是 relative 或 absolute_frequency"
        )

    timeline_width = request.timeline_width or int(config.get("timeline_width", 24))
    if timeline_width <= 0:
        raise ValueError("timeline_width 必须是正整数")

    policy = resolve_rare_policy(
        events,
        rare_ids=rare_ids,
        rare_rarity=rare_rarity,
    )
    event_pool_sha256 = sha256_file(request.events_path)

    simulation = simulate_draws(
        seed=request.seed,
        events=events,
        threshold=request.threshold,
        draws=request.draws,
        policy=policy,
    )
    frequency_report = build_frequency_report(
        simulation=simulation,
        events=events,
        policy=policy,
        tolerance=tolerance_value,
        event_pool_sha256=event_pool_sha256,
        tolerance_mode=tolerance_mode_value,
    )
    compliance_report = build_compliance_report(
        simulation=simulation,
        policy=policy,
    )
    timeline_text = render_timeline(
        simulation["records"],
        events,
        policy.rare_ids,
        start_round=1,
        end_round=request.draws,
        chunk_width=timeline_width,
    )

    records_path = write_json(output_dir / "draw_records.json", simulation["records"])
    frequency_json_path = write_json(
        output_dir / "frequency_deviation_report.json", frequency_report
    )
    frequency_md_path = write_text(
        output_dir / "frequency_deviation_report.md",
        render_frequency_markdown(frequency_report),
    )
    compliance_json_path = write_json(
        output_dir / "compliance_checklist.json", compliance_report
    )
    compliance_md_path = write_text(
        output_dir / "compliance_checklist.md",
        render_compliance_markdown(compliance_report),
    )
    timeline_path = write_text(output_dir / "timeline.txt", timeline_text)
    triggers_path = write_json(
        output_dir / "guarantee_triggers.json",
        {
            "threshold": request.threshold,
            "trigger_count": len(simulation["trigger_records"]),
            "triggers": simulation["trigger_records"],
        },
    )

    timeline_range_path: Path | None = None
    if request.timeline_start is not None or request.timeline_end is not None:
        range_text = render_timeline(
            simulation["records"],
            events,
            policy.rare_ids,
            start_round=request.timeline_start or 1,
            end_round=request.timeline_end,
            chunk_width=timeline_width,
        )
        timeline_range_path = write_text(output_dir / "timeline_range.txt", range_text)

    manifest = {
        "schema_version": "1.0",
        "request": asdict(request),
        "event_pool_sha256": event_pool_sha256,
        "events": [asdict(event) for event in events],
        "rare_policy": {
            "source": policy.source,
            "rare_event_ids": sorted(policy.rare_ids),
            "enabled": policy.enabled,
        },
        "warnings": simulation["warnings"],
        "outputs": {
            "draw_records": records_path.name,
            "frequency_report_json": frequency_json_path.name,
            "frequency_report_markdown": frequency_md_path.name,
            "compliance_json": compliance_json_path.name,
            "compliance_markdown": compliance_md_path.name,
            "timeline": timeline_path.name,
            "guarantee_triggers": triggers_path.name,
            "timeline_range": timeline_range_path.name if timeline_range_path else None,
        },
    }
    manifest_path = write_json(output_dir / "run_manifest.json", manifest)

    return {
        "request": request,
        "events": events,
        "policy": policy,
        "simulation": simulation,
        "frequency_report": frequency_report,
        "compliance_report": compliance_report,
        "timeline_text": timeline_text,
        "output_dir": output_dir,
        "paths": {
            "records": records_path,
            "frequency_json": frequency_json_path,
            "frequency_markdown": frequency_md_path,
            "compliance_json": compliance_json_path,
            "compliance_markdown": compliance_md_path,
            "timeline": timeline_path,
            "triggers": triggers_path,
            "timeline_range": timeline_range_path,
            "manifest": manifest_path,
        },
    }
