from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .crosscheck import VersionRun, compare_versions
from .edgecases import EdgeCaseResult, run_builtin_edge_cases
from .engine import AdjudicationEngine
from .events import load_events, write_json_deterministic
from .generator import DEFAULT_SEED, generate_fixtures
from .normalize import load_configs
from .referee import ReferenceJudge, compare_engine_to_reference
from .report import (
    render_attribution,
    render_cross_version_report,
    render_normalization_report,
    render_reference_report,
    render_release_records,
    render_residual_report,
    render_trajectory,
)
from .residual import load_ledger, scan_residuals


@dataclass
class PipelineOutcome:
    ok: bool
    runs: list[VersionRun]
    cross_report: Any
    edge_results: list[EdgeCaseResult]
    output_dir: Path
    report_hashes: dict[str, str]


def write_text_file(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _combined_sections(title: str, runs: list[VersionRun], renderer) -> str:
    sections = [f"# {title}"]
    for run in runs:
        sections.append("\n" + "#" * 88)
        sections.append(f"# VERSION {run.label} | {run.config.schema_id} {run.config.schema_version}")
        sections.append("#" * 88 + "\n")
        sections.append(renderer(run))
    return "\n".join(sections).rstrip() + "\n"


def _mismatch_dict(mismatch: Any) -> dict[str, Any] | None:
    return asdict(mismatch) if mismatch is not None else None


def _build_results_json(outcome_inputs: dict[str, Any]) -> dict[str, Any]:
    runs: list[VersionRun] = outcome_inputs["runs"]
    cross_report = outcome_inputs["cross_report"]
    edge_results = outcome_inputs["edge_results"]
    seed = outcome_inputs["seed"]
    event_count = outcome_inputs["event_count"]
    return {
        "tool": "tree-arbiter",
        "deterministic": True,
        "seed": seed,
        "clock": "logical_millisecond",
        "event_count": event_count,
        "configs": [
            {
                "label": run.label,
                "schema_id": run.config.schema_id,
                "schema_version": run.config.schema_version,
                "source_path": f"configs/{Path(run.config.source_path).name}",
                "session_count": len(run.config.sessions),
            }
            for run in runs
        ],
        "versions": [
            {
                "label": run.label,
                "reference_check_ok": run.comparison.ok,
                "first_mismatch": _mismatch_dict(run.comparison.first_mismatch),
                "checked_sessions": run.comparison.checked_sessions,
                "checked_events": run.comparison.checked_events,
                "checked_releases": run.comparison.checked_releases,
                "residual_count": run.residual.residual_count,
                "session_final_states": {
                    sid: runtime.state.value for sid, runtime in run.result.sessions.items()
                },
                "attributions": {
                    sid: asdict(runtime.attribution) if runtime.attribution else None
                    for sid, runtime in run.result.sessions.items()
                },
                "release_records": [asdict(record) for record in run.result.release_records],
                "resources": {
                    rid: {
                        "category": resource.category.value,
                        "status": resource.status,
                        "active_owners": resource.active_owners(),
                        "last_owner_session": resource.last_owner_session,
                        "last_change_seq": resource.last_change_seq,
                        "release_record_ids": resource.release_record_ids,
                    }
                    for rid, resource in run.result.resources.items()
                },
                "residual_findings": [asdict(finding) for finding in run.residual.findings],
            }
            for run in runs
        ],
        "cross_version": {
            "consistent": cross_report.consistent,
            "semantic_mismatch_count": cross_report.semantic_mismatch_count,
            "explainable_surface_count": cross_report.explainable_surface_count,
            "normalized_match_count": cross_report.normalized_match_count,
            "rows": [asdict(row) for row in cross_report.rows],
        },
        "edge_cases": [
            {"name": edge.name, "ok": edge.ok, "detail": edge.detail}
            for edge in edge_results
        ],
        "overall_ok": outcome_inputs["overall_ok"],
    }


def run_pipeline(root: str | Path, seed: int = DEFAULT_SEED) -> PipelineOutcome:
    root_path = Path(root)
    config_dir = root_path / "configs"
    data_dir = root_path / "data"
    output_dir = root_path / "output"
    output_dir.mkdir(parents=True, exist_ok=True)

    events_path = data_dir / "events.json"
    ledger_path = data_dir / "coordinator_occupancy_ledger.json"
    if not events_path.exists():
        generate_fixtures(data_dir, seed)

    event_document = json.loads(events_path.read_text(encoding="utf-8"))
    effective_seed = int(event_document.get("seed", seed))
    events = load_events(events_path)
    configs = load_configs(config_dir)
    ledger_entries = load_ledger(ledger_path) if ledger_path.exists() else []
    labels = ("v1", "v2", "v3")

    runs: list[VersionRun] = []
    normalization_text = render_normalization_report(configs)
    write_text_file(output_dir / "01_normalization_report.txt", normalization_text)

    for label, config in zip(labels, configs):
        result = AdjudicationEngine(config).run(events)
        reference = ReferenceJudge().replay(config, events)
        comparison = compare_engine_to_reference(result, reference)
        residual = scan_residuals(result, ledger_entries)
        runs.append(
            VersionRun(
                label=label,
                config=config,
                result=result,
                reference=reference,
                comparison=comparison,
                residual=residual,
            )
        )

    write_text_file(
        output_dir / "02_state_trajectory.txt",
        _combined_sections(
            "全部 Schema 版本会话状态轨迹", runs, lambda run: render_trajectory(run.result)
        ),
    )
    write_text_file(
        output_dir / "03_timeout_attribution.txt",
        _combined_sections(
            "全部 Schema 版本超时归属与释放清单", runs, lambda run: render_attribution(run.result)
        ),
    )
    write_text_file(
        output_dir / "04_release_records.txt",
        _combined_sections(
            "全部 Schema 版本资源释放记录", runs, lambda run: render_release_records(run.result)
        ),
    )
    write_text_file(
        output_dir / "05_residual_report.txt",
        _combined_sections(
            "全部 Schema 版本残留资源检测报告",
            runs,
            lambda run: render_residual_report(run.residual, run.label),
        ),
    )

    cross_report = compare_versions(runs)
    write_text_file(
        output_dir / "06_cross_version_diff.txt",
        render_cross_version_report(cross_report),
    )

    edge_results = run_builtin_edge_cases()
    reference_text = render_reference_report(
        [(run.label, run.comparison) for run in runs], edge_results
    )
    write_text_file(output_dir / "07_reference_comparison.txt", reference_text)

    overall_ok = (
        all(run.comparison.ok for run in runs)
        and cross_report.consistent
        and all(edge.ok for edge in edge_results)
    )
    results_payload = _build_results_json(
        {
            "runs": runs,
            "cross_report": cross_report,
            "edge_results": edge_results,
            "seed": effective_seed,
            "event_count": len(events),
            "overall_ok": overall_ok,
        }
    )
    write_json_deterministic(output_dir / "results.json", results_payload)

    report_names = [
        "01_normalization_report.txt",
        "02_state_trajectory.txt",
        "03_timeout_attribution.txt",
        "04_release_records.txt",
        "05_residual_report.txt",
        "06_cross_version_diff.txt",
        "07_reference_comparison.txt",
        "results.json",
    ]
    report_hashes = {
        name: hashlib.sha256((output_dir / name).read_bytes()).hexdigest()
        for name in report_names
    }
    summary_lines = [
        "=" * 88,
        "Tree Arbiter 确定性裁决运行摘要",
        "=" * 88,
        f"种子: {effective_seed}",
        f"事件数: {len(events)}",
        f"配置版本: {', '.join(run.label for run in runs)}",
        f"协调台账条目: {len(ledger_entries)}",
        "",
        "逐版本参考判定:",
    ]
    for run in runs:
        first = run.comparison.first_mismatch
        first_text = "NONE" if first is None else (
            f"session={first.session_id} seq={first.event_seq} field={first.field}"
        )
        summary_lines.extend(
            [
                f"  {run.label}: reference={'PASS' if run.comparison.ok else 'FAIL'} "
                f"sessions={run.comparison.checked_sessions} events={run.comparison.checked_events} "
                f"releases={run.comparison.checked_releases} residual={run.residual.residual_count}",
                f"    first_mismatch={first_text}",
            ]
        )
    summary_lines.extend(
        [
            "",
            "跨版本对照:",
            f"  consistent={cross_report.consistent} semantic_mismatches={cross_report.semantic_mismatch_count} "
            f"explainable_surface_differences={cross_report.explainable_surface_count} "
            f"normalized_matches={cross_report.normalized_match_count}",
            "",
            "人工边界样本:",
        ]
    )
    for edge in edge_results:
        summary_lines.append(f"  [{'PASS' if edge.ok else 'FAIL'}] {edge.name}")
    summary_lines.extend(
        [
            "",
            f"总体验收: {'PASS' if overall_ok else 'FAIL'}",
            "",
            "确定性输出 SHA-256:",
        ]
    )
    for name, digest in report_hashes.items():
        summary_lines.append(f"  {digest}  {name}")
    write_text_file(output_dir / "08_run_summary.txt", "\n".join(summary_lines).rstrip() + "\n")

    return PipelineOutcome(
        ok=overall_ok,
        runs=runs,
        cross_report=cross_report,
        edge_results=edge_results,
        output_dir=output_dir,
        report_hashes=report_hashes,
    )
