from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .config import RunConfig
from .errors import FieldLMError
from .generator import SCALES, generate_fixture
from .pipeline import run_pipeline
from .stability import merge_acceptance_report, run_stability
from .versioning import VersionRegistry


def _add_common_data_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--data-dir", "--input-dir", dest="data_dir", required=True, help="directory with corpus, vocab, new words, split and base model")
    parser.add_argument("--output-dir", "--output", dest="output_dir", required=True, help="directory for reports, logs and adapted weights")


def _config_from_args(args: argparse.Namespace) -> RunConfig | None:
    if getattr(args, "config", None):
        return RunConfig.from_json(args.config)
    overrides = {}
    for field_name in ("max_steps", "pack_length", "torch_threads", "batch_windows", "lr", "seed"):
        value = getattr(args, field_name, None)
        if value is not None:
            overrides[field_name] = value
    return RunConfig(**overrides) if overrides else None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="field-lm", description="Field language adaptation acceptance kernel")
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="generate a deterministic local fixture")
    generate.add_argument("--data-dir", "--out", dest="output_dir", required=True)
    generate.add_argument("--scale", choices=sorted(SCALES), default="full")
    generate.add_argument("--seed", type=int, default=20261212)

    run = subparsers.add_parser("run", help="load inputs, adapt and emit acceptance report")
    _add_common_data_argument(run)
    run.add_argument("--config", help="optional RunConfig JSON; otherwise model_config.json in data dir is used")
    run.add_argument("--max-steps", type=int)
    run.add_argument("--pack-length", type=int)
    run.add_argument("--torch-threads", type=int)
    run.add_argument("--batch-windows", type=int)
    run.add_argument("--lr", type=float)
    run.add_argument("--seed", type=int)
    run.add_argument("--publish", action=argparse.BooleanOptionalAction, default=True)
    run.add_argument("--version-root", help="version registry root; defaults to output directory")
    run.add_argument("--skip-loss-audit", action="store_true", help="run only core adaptation/metrics; audits are separate stages")
    run.add_argument("--skip-oov-audit", action="store_true", help="run only core adaptation/metrics; OOV audit is a separate stage")

    stability = subparsers.add_parser("stability", help="rerun order and packing perturbations")
    _add_common_data_argument(stability)
    stability.add_argument("--config", help="optional RunConfig JSON")

    acceptance = subparsers.add_parser("acceptance", help="run canonical adaptation plus stability and publish one version")
    _add_common_data_argument(acceptance)
    acceptance.add_argument("--config", help="optional RunConfig JSON")
    acceptance.add_argument("--version-root", help="version registry root; defaults to output/versions")

    verify = subparsers.add_parser("verify-report", help="print key verdict from a report JSON")
    verify.add_argument("--report", required=True)

    publish = subparsers.add_parser("publish-report", help="publish an existing run report to the version registry")
    publish.add_argument("--data-dir", "--input-dir", dest="data_dir", required=True)
    publish.add_argument("--output-dir", "--output", dest="output_dir", required=True)
    publish.add_argument("--version-root")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            manifest = generate_fixture(args.output_dir, scale=args.scale, seed=args.seed)
            print(json.dumps({"ok": True, **manifest}, ensure_ascii=False, indent=2))
            return 0

        if args.command == "run":
            report = run_pipeline(
                args.data_dir,
                args.output_dir,
                _config_from_args(args),
                publish=args.publish,
                version_root=args.version_root,
                run_loss_audit=not args.skip_loss_audit,
                run_oov_audit=not args.skip_oov_audit,
            )
            print(json.dumps({
                "ok": report["verdict"]["usable"],
                "output_dir": report["paths"]["output_dir"],
                "new_word_accuracy": report["metrics"]["new_word_accuracy"],
                "old_accuracy_drop": report["metrics"]["old_accuracy_drop"],
                "resource_ok": report["resource"]["resource_ok"],
                "failure_reasons": report["verdict"]["failure_reasons"],
            }, ensure_ascii=False, indent=2))
            return 0 if report["verdict"]["usable"] else 2

        if args.command == "stability":
            result = run_stability(args.data_dir, args.output_dir, _config_from_args(args))
            print(json.dumps({"ok": result["passes"], "report": str(Path(args.output_dir) / "stability_report.json")}, ensure_ascii=False, indent=2))
            return 0 if result["passes"] else 2

        if args.command == "acceptance":
            config = _config_from_args(args)
            report = run_pipeline(args.data_dir, args.output_dir, config, publish=False)
            stability = run_stability(args.data_dir, args.output_dir, config, canonical_report=report)
            merged = merge_acceptance_report(report, stability, args.output_dir)
            version_root = args.version_root or args.output_dir
            if merged["verdict"]["usable"]:
                from .discovery import discover_inputs

                bundle = discover_inputs(args.data_dir)
                registry = VersionRegistry(version_root)
                registry.publish(
                    config=RunConfig(**merged["config"]),
                    weights_path=merged["paths"]["weights"],
                    tokenizer_path=merged["paths"]["tokenizer"],
                    report=merged,
                    input_hashes=bundle.hashes(),
                )
                merged["verdict"]["checks"]["requirement_8_versioning"] = True
                Path(args.output_dir, "acceptance_report.json").write_text(
                    json.dumps(merged, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
                )
            print(json.dumps({
                "ok": merged["verdict"]["usable"],
                "report": str(Path(args.output_dir) / "acceptance_report.json"),
                "new_word_accuracy": merged["metrics"]["new_word_accuracy"],
                "old_accuracy_drop": merged["metrics"]["old_accuracy_drop"],
                "stability_ok": stability["passes"],
                "resource_ok": merged["resource"]["resource_ok"],
                "failure_reasons": merged["verdict"]["failure_reasons"],
            }, ensure_ascii=False, indent=2))
            return 0 if merged["verdict"]["usable"] else 2

        if args.command == "verify-report":
            report = json.loads(Path(args.report).read_text(encoding="utf-8"))
            print(json.dumps({"usable": report.get("verdict", {}).get("usable"), "checks": report.get("verdict", {}).get("checks")}, ensure_ascii=False, indent=2))
            return 0 if report.get("verdict", {}).get("usable") else 2

        if args.command == "publish-report":
            from .discovery import discover_inputs

            output_dir = Path(args.output_dir)
            report = json.loads((output_dir / "run_report.json").read_text(encoding="utf-8"))
            config = RunConfig(**{k: v for k, v in report["config"].items() if k in RunConfig.__dataclass_fields__})
            bundle = discover_inputs(args.data_dir)
            registry = VersionRegistry(args.version_root or str(output_dir))
            manifest = registry.publish(
                config=config,
                weights_path=report["paths"]["weights"],
                tokenizer_path=report["paths"]["tokenizer"],
                report=report,
                input_hashes=bundle.hashes(),
            )
            manifest_path = output_dir / "versions" / manifest["identity_key"] / "manifest.json"
            print(json.dumps({"ok": True, "version": manifest["identity_key"], "manifest": str(manifest_path)}, ensure_ascii=False, indent=2))
            return 0

        parser.error(f"unknown command {args.command}")
        return 2
    except FieldLMError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
