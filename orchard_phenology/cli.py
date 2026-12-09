"""命令行入口：生成审计报告、按地块/周次回看、模拟地块修订与复跑校验。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .dataset import load_dataset
from .persistence import lookup_plot_week, mark_plot_revision, write_json
from .runner import run_all


def _print_json(payload) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="orchard-phenology",
        description="果园物候序列训练检查点恢复计权审计",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    report_p = sub.add_parser("report", help="构建数据集并运行全组合审计")
    report_p.add_argument("--out", default="artifacts/runs")

    lookup_p = sub.add_parser("lookup", help="按地块/周次回看恢复归并口径")
    lookup_p.add_argument("--out", default="artifacts/runs")
    lookup_p.add_argument("--combo", required=True)
    lookup_p.add_argument("--plot", type=int, required=True)
    lookup_p.add_argument("--week", type=int, default=None)

    revise_p = sub.add_parser("revise", help="模拟某地块观测数据训练后修订")
    revise_p.add_argument("--out", default="artifacts/runs")
    revise_p.add_argument("--combo", required=True)
    revise_p.add_argument("--plot", type=int, required=True)
    revise_p.add_argument("--week", type=int, default=None)

    verify_p = sub.add_parser("verify", help="跨会话重新加载数据集并复算判定")
    verify_p.add_argument("--out", default="artifacts/runs")

    args = parser.parse_args(argv)

    if args.command == "report":
        report = run_all(args.out)
        _print_json({
            "overall_model_usable": report["overall_model_usable"],
            "decision": report["decision"],
            "num_combos": report["num_combos"],
            "all_combos_pass": report["all_combos_pass"],
            "performance": report["performance"],
            "determinism": report["determinism"],
            "naive_fault_injection": report["naive_fault_injection"],
        })
        return 0 if report["overall_model_usable"] else 2

    data_dir = Path(args.out) / "dataset"
    ds = load_dataset(data_dir)

    if args.command == "lookup":
        result = lookup_plot_week(args.out, ds, args.combo, args.plot, args.week)
        _print_json(result)
        return 0

    if args.command == "revise":
        before = lookup_plot_week(args.out, ds, args.combo, args.plot, args.week)
        mark_plot_revision(ds, args.plot)
        after = lookup_plot_week(args.out, ds, args.combo, args.plot, args.week)
        payload = {"before_revision": before, "after_revision": after}
        write_json(
            Path(args.out) / f"revision_check_plot{args.plot}.json", payload
        )
        _print_json(payload)
        return 0

    if args.command == "verify":
        report_path = Path(args.out) / "audit_report.json"
        with report_path.open("r", encoding="utf-8") as fh:
            report = json.load(fh)
        check = {
            "stored_data_version": report["data_version"],
            "loaded_data_version": ds.data_version,
            "version_match": report["data_version"] == ds.data_version,
            "overall_model_usable": report["overall_model_usable"],
            "num_combos": report["num_combos"],
        }
        _print_json(check)
        return 0 if check["version_match"] else 3

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
