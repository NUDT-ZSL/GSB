from __future__ import annotations

from pathlib import Path
from typing import Any

from .config import RunConfig
from .pipeline import VariantOptions, run_pipeline
from .resources import write_json
from .reporting import render_markdown


def run_stability(
    data_dir: str | Path,
    output_dir: str | Path,
    config: RunConfig | None = None,
    *,
    canonical_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    if canonical_report is None:
        canonical_path = output_dir / "run_report.json"
        if not canonical_path.exists():
            raise FileNotFoundError(f"canonical report not found: {canonical_path}")
        import json

        canonical_report = json.loads(canonical_path.read_text(encoding="utf-8"))
    if config is None:
        config = RunConfig(**{k: v for k, v in canonical_report["config"].items() if k in RunConfig.__dataclass_fields__})

    variants = [
        VariantOptions(name="order_changed", shuffle_order=True, rotate_segments=0, seed_offset=101),
        VariantOptions(name="packing_position_changed", shuffle_order=False, rotate_segments=41, holdout_rotate_segments=53, seed_offset=202),
    ]
    variant_reports: dict[str, dict[str, Any]] = {}
    comparisons: list[dict[str, Any]] = []
    for variant in variants:
        variant_dir = output_dir / "stability" / variant.name
        report = run_pipeline(
            data_dir,
            variant_dir,
            config,
            publish=False,
            variant=variant,
            run_loss_audit=False,
            run_oov_audit=True,
        )
        variant_reports[variant.name] = report
        canonical_metrics = canonical_report["metrics"]
        variant_metrics = report["metrics"]
        new_delta = abs(float(variant_metrics["new_word_accuracy"]) - float(canonical_metrics["new_word_accuracy"]))
        old_delta = abs(float(variant_metrics["old_word_accuracy_adapted"]) - float(canonical_metrics["old_word_accuracy_adapted"]))
        coverage_delta = abs(
            float(variant_metrics["new_update_min_coverage"]) - float(canonical_metrics["new_update_min_coverage"])
        )
        oov_inconsistent = int(report["checks"]["oov"]["inconsistent_fragment_count"])
        oov_boundary = int(report["checks"]["oov"]["boundary_truncation_changed_count"])
        canonical_oov = canonical_report["checks"]["oov"]
        variant_oov = report["checks"]["oov"]
        canonical_update = canonical_report["checks"]["update"]
        variant_update = report["checks"]["update"]
        variant_quality = bool(
            report["checks"]["quality"]["new_acc_pass"] and report["checks"]["quality"]["old_drop_pass"]
        )
        passed = (
            new_delta <= config.stability_delta_max
            and old_delta <= config.stability_delta_max
            and coverage_delta <= config.stability_delta_max
            and bool(canonical_update.get("passes") and variant_update.get("passes"))
            and oov_inconsistent == 0
            and oov_boundary == 0
            and int(canonical_oov["inconsistent_fragment_count"]) == 0
            and int(canonical_oov["boundary_truncation_changed_count"]) == 0
            and int(variant_oov.get("oov_fragment_count", -1)) == int(canonical_oov.get("oov_fragment_count", -2))
            and variant_quality
        )
        comparison = {
            "variant": variant.name,
            "new_accuracy_canonical": canonical_metrics["new_word_accuracy"],
            "new_accuracy_variant": variant_metrics["new_word_accuracy"],
            "new_accuracy_abs_delta": new_delta,
            "old_accuracy_canonical": canonical_metrics["old_word_accuracy_adapted"],
            "old_accuracy_variant": variant_metrics["old_word_accuracy_adapted"],
            "old_accuracy_abs_delta": old_delta,
            "new_update_coverage_canonical": canonical_metrics["new_update_min_coverage"],
            "new_update_coverage_variant": variant_metrics["new_update_min_coverage"],
            "coverage_abs_delta": coverage_delta,
            "coverage_delta_within_tolerance": coverage_delta <= config.stability_delta_max,
            "canonical_update_pass": bool(canonical_update.get("passes")),
            "variant_update_pass": bool(variant_update.get("passes")),
            "oov_inconsistent_count": oov_inconsistent,
            "oov_boundary_changed_count": oov_boundary,
            "canonical_oov_fragment_count": canonical_oov.get("oov_fragment_count"),
            "variant_oov_fragment_count": variant_oov.get("oov_fragment_count"),
            "variant_quality_pass": variant_quality,
            "tolerance": config.stability_delta_max,
            "passes": bool(passed),
        }
        comparisons.append(comparison)

    passes = all(item["passes"] for item in comparisons)
    result = {
        "schema": "field-lm-stability-report-v1",
        "passes": passes,
        "tolerance_accuracy_delta": config.stability_delta_max,
        "comparisons": comparisons,
        "variant_reports": {name: {"run_report": str(Path(report["paths"]["output_dir"]) / "run_report.json")} for name, report in variant_reports.items()},
        "note": "Order perturbation canonicalizes input sequence before deterministic packing; packing perturbation rotates segment boundaries and shifts holdout packing.",
    }
    write_json(output_dir / "stability_report.json", result)
    lines = ["# 顺序与打包位置稳定性报告", ""]
    for item in comparisons:
        lines.extend(
            [
                f"## {item['variant']}",
                f"- 新词准确率变化：{item['new_accuracy_abs_delta']:.6f}（界限 {config.stability_delta_max}）",
                f"- 旧词准确率变化：{item['old_accuracy_abs_delta']:.6f}（界限 {config.stability_delta_max}）",
                f"- 新词覆盖比例变化：{item['coverage_abs_delta']:.12f}",
                f"- OOV 不一致片段：{item['oov_inconsistent_count']}；边界改变结论：{item['oov_boundary_changed_count']}",
                f"- 同配置质量仍达标：{item['variant_quality_pass']}",
                f"- 判定：{'PASS' if item['passes'] else 'FAIL'}",
                "",
            ]
        )
    (output_dir / "stability_report.md").write_text("\n".join(lines), encoding="utf-8")
    return result


def merge_acceptance_report(
    canonical_report: dict[str, Any],
    stability: dict[str, Any],
    output_dir: str | Path,
) -> dict[str, Any]:
    output_dir = Path(output_dir)
    canonical_report["checks"]["stability"] = stability
    core_pass = canonical_report["verdict"]["core_pass"]
    canonical_report["verdict"]["stability_pass"] = bool(stability.get("passes"))
    canonical_report["verdict"]["usable"] = bool(core_pass and stability.get("passes"))
    canonical_report["verdict"]["checks"]["requirement_6_stability"] = bool(stability.get("passes"))
    if not canonical_report["verdict"]["usable"]:
        if not stability.get("passes"):
            canonical_report["verdict"]["failure_reasons"].append("order/packing stability check failed")
    write_json(output_dir / "acceptance_report.json", canonical_report)
    (output_dir / "acceptance_report.md").write_text(render_markdown(canonical_report), encoding="utf-8")
    return canonical_report
