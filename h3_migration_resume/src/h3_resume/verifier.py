from __future__ import annotations

from pathlib import Path
from typing import Any

from .accounting import build_accounts
from .loader import load_bundle
from .pipeline import analyze_bundle
from .reference import check_embedded_truth, check_manual_case, compare_analysis
from .util import read_json, write_json


def verify_output_dir(input_dir: str | Path, output_dir: str | Path) -> dict[str, Any]:
    input_path = Path(input_dir)
    output_path = Path(output_dir)
    bundle = load_bundle(input_path)
    trajectory = read_json(output_path / "migration_trajectory.json")
    decisions = read_json(output_path / "stream_decisions.json")
    accounts = read_json(output_path / "artifact_accounts.json")
    analysis = {"trajectory": trajectory, "decisions": decisions, "accounts": accounts}

    reference_report = compare_analysis(bundle, analysis)
    truth_report = check_embedded_truth(bundle, analysis)
    recomputed_accounts = build_accounts(bundle, [{"stream_decisions": decisions["streams"]}])
    accounting_ok = recomputed_accounts == accounts

    manual_report = verify_manual_root(input_path / "manual_cases") if (input_path / "manual_cases").is_dir() else None

    manual_ok = None if manual_report is None else bool(manual_report["ok"])
    ok = bool(
        reference_report["ok"]
        and truth_report["ok"]
        and accounting_ok
        and (manual_ok is None or manual_ok)
    )
    report = {
        "ok": ok,
        "input_dir": str(input_path),
        "output_dir": str(output_path),
        "reference_check": reference_report,
        "embedded_truth_check": truth_report,
        "accounting_recompute_ok": accounting_ok,
        "manual_cases_check": manual_report,
    }
    write_json(output_path / "verification_report.json", report)
    return report


def verify_manual_root(manual_root: str | Path) -> dict[str, Any]:
    root = Path(manual_root)
    case_reports: list[dict[str, Any]] = []
    if root.is_dir():
        for case_dir in sorted(path for path in root.iterdir() if path.is_dir()):
            if not (case_dir / "expected.json").exists():
                continue
            bundle = load_bundle(case_dir)
            analysis = analyze_bundle(bundle)
            reference_report = compare_analysis(bundle, analysis)
            manual_report = check_manual_case(bundle, analysis)
            case_reports.append(
                {
                    "case_dir": str(case_dir),
                    "ok": bool(reference_report["ok"] and manual_report["ok"]),
                    "reference_check": {
                        "ok": reference_report["ok"],
                        "first_mismatch": reference_report["first_mismatch"],
                        "mismatch_count": reference_report["mismatch_count"],
                    },
                    "manual_classification": manual_report,
                }
            )
    report = {
        "root": str(root),
        "case_count": len(case_reports),
        "ok": all(case["ok"] for case in case_reports) and len(case_reports) >= 3,
        "cases": case_reports,
    }
    write_json(root / "manual_verification.json", report)
    return report


def render_verification(report: dict[str, Any]) -> str:
    lines = [f"验收结果: {'PASS' if report['ok'] else 'FAIL'}"]
    ref = report["reference_check"]
    lines.append(
        f"参考状态机: 连接 {ref['checked_connections']}，迁移 {ref['checked_migrations']}，流 {ref['checked_streams']}；"
        f"不一致 {ref['mismatch_count']}"
    )
    if ref.get("first_mismatch"):
        mismatch = ref["first_mismatch"]
        lines.append(
            "首个不一致: "
            f"conn={mismatch.get('connection_id')} "
            f"migration={mismatch.get('migration_id')} "
            f"stream={mismatch.get('stream_id')} "
            f"field={mismatch.get('field_path')}；依据: {mismatch.get('basis')}"
        )
    truth = report["embedded_truth_check"]
    lines.append(f"生成器内嵌真值: 核对流 {truth['checked_truth_streams']}，不一致 {len(truth['mismatches'])}")
    lines.append(f"产物账目复算: {'一致' if report['accounting_recompute_ok'] else '不一致'}")
    manual = report.get("manual_cases_check")
    if manual:
        lines.append(f"三类人工样本: {manual['case_count']} 组，结果 {'全部正确' if manual['ok'] else '存在错误'}")
        for case in manual["cases"]:
            classification = case["manual_classification"]
            labels = []
            for check in classification["stream_checks"]:
                labels.append(f"{check['stream_id']}={check['actual']['decision']}/{check['actual']['reason_code']}")
            lines.append(f"  - {classification['case_id']} ({classification['category']}): {'; '.join(labels)}")
    return "\n".join(lines)
