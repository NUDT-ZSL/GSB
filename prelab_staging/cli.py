"""Command-line entry points."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .config import ConfigError, load_policy_file
from .engine import Engine, EngineError
from .generator import generate_data
from .messages import MessageError, load_message_file
from .persistence import (
    PersistenceError,
    clear_generated_output,
    file_sha256,
    load_state,
    run_signature,
    state_path,
    write_json_atomic,
    write_state,
)
from .reports import export_reports


def _load_inputs(
    messages_path: str, policies_path: str
) -> tuple[dict[str, Any], dict[str, Any], str]:
    policy_model = load_policy_file(policies_path)
    message_model = load_message_file(messages_path)
    signature = run_signature(messages_path, policies_path)
    return policy_model, message_model, signature


def _manifest(
    messages_path: str,
    policies_path: str,
    signature: str,
    state: dict[str, Any],
) -> dict[str, Any]:
    return {
        "engine_version": __version__,
        "run_signature": signature,
        "messages_source": str(Path(messages_path).resolve()),
        "policies_source": str(Path(policies_path).resolve()),
        "messages_sha256": file_sha256(messages_path),
        "policies_sha256": file_sha256(policies_path),
        "step_count": state["step_count"],
        "application_count": state["message_model"]["application_count"],
        "completion_count": state["message_model"]["completion_count"],
        "normalized_policy_count": len(state["policy_model"]["policies"]),
    }


def _write_execution(run_dir: Path, state: dict[str, Any]) -> None:
    write_json_atomic(
        run_dir / "execution.json",
        {
            "status": state["status"],
            "next_step": state["next_step"],
            "step_count": state["step_count"],
        },
    )


def _print_run_summary(
    state: dict[str, Any], run_dir: Path, validation: dict[str, Any] | None
) -> None:
    counters = state["counters"]
    print(f"status={state['status']}")
    print(
        f"steps={state['next_step']}/{state['step_count']} "
        f"clock={state['clock']}"
    )
    print(
        "published={published} promoted={promoted} timeout={timeout} "
        "capacity={capacity} still_staged={staged}".format(
            published=len(state["ready"]),
            promoted=counters["promoted"],
            timeout=counters["timeout_evicted"],
            capacity=counters["capacity_evicted"],
            staged=sum(
                1
                for item in state["items"].values()
                if item["status"] == "STAGED"
            ),
        )
    )
    if validation is not None:
        print(
            "invariants=ok "
            f"positions_contiguous={validation['publication_positions_contiguous']}"
        )
    print(f"run_dir={run_dir.resolve()}")
    print(f"reports={ (run_dir / 'report').resolve() }")


def _run(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir)
    resume = bool(getattr(args, "resume", False))

    if resume:
        state = load_state(run_dir)
        engine = Engine(state)
    else:
        if state_path(run_dir).exists() and not args.fresh:
            raise PersistenceError(
                f"state already exists at {state_path(run_dir)}; "
                "use --fresh to replace it or --resume to continue"
            )
        if args.fresh:
            clear_generated_output(run_dir)
        policy_model, message_model, signature = _load_inputs(
            args.messages, args.policies
        )
        engine = Engine.start(policy_model, message_model, signature)
        run_dir.mkdir(parents=True, exist_ok=True)
        write_state(run_dir, engine.state)
        write_json_atomic(
            run_dir / "manifest.json",
            _manifest(
                args.messages, args.policies, signature, engine.state
            ),
        )

    stop_after = args.stop_after
    completed = engine.run(
        max_steps=stop_after,
        checkpoint=lambda current: write_state(run_dir, current),
    )
    write_state(run_dir, engine.state)
    _write_execution(run_dir, engine.state)
    validation = engine.validate() if completed else None
    export_reports(
        engine.state, run_dir / "report", validation=validation
    )
    _print_run_summary(engine.state, run_dir, validation)
    return 0


def _resume(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir)
    state = load_state(run_dir)
    engine = Engine(state)
    completed = engine.run(
        max_steps=args.stop_after,
        checkpoint=lambda current: write_state(run_dir, current),
    )
    write_state(run_dir, engine.state)
    _write_execution(run_dir, engine.state)
    validation = engine.validate() if completed else None
    export_reports(
        engine.state, run_dir / "report", validation=validation
    )
    _print_run_summary(engine.state, run_dir, validation)
    return 0


def _generate(args: argparse.Namespace) -> int:
    paths = generate_data(args.out, args.seed)
    print(f"seed={args.seed}")
    print(f"messages={Path(paths['messages']).resolve()}")
    print(f"policies={Path(paths['policies']).resolve()}")
    print(f"scenario={Path(paths['scenario']).resolve()}")
    return 0


def _diagnose(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir)
    state = load_state(run_dir)
    validation: dict[str, Any] | None = None
    if state["status"] == "COMPLETED":
        validation = Engine(state).validate()
    output_dir = Path(args.out) if args.out else run_dir / "report"
    bundle = export_reports(state, output_dir, validation=validation)
    summary = bundle["summary.json"]
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        outcomes = summary["outcomes"]
        print(f"status={summary['status']}")
        print(
            f"steps={summary['steps_applied']}/{summary['steps_total']} "
            f"clock={summary['clock']}"
        )
        print(
            "published={published} "
            "immediate={immediate} promoted={promoted} "
            "timeout={timeout} capacity={capacity} still_staged={staged}".format(
                published=summary["published_total"],
                immediate=outcomes["immediate_published"],
                promoted=outcomes["promoted"],
                timeout=outcomes["timeout_evicted"],
                capacity=outcomes["capacity_evicted"],
                staged=outcomes["still_staged"],
            )
        )
        print(
            "switch_changes="
            f"{summary['switch_changes']['kept_to_expired']} kept->expired, "
            f"{summary['switch_changes']['expired_to_kept']} expired->kept"
        )
        print(
            f"positions_contiguous={summary['publication_positions_contiguous']}"
        )
        print(f"reports={output_dir.resolve()}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m prelab_staging",
        description=(
            "Deterministic pre-laboratory application staging kernel"
        ),
    )
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate_parser = subparsers.add_parser(
        "generate", help="generate the deterministic sample data"
    )
    generate_parser.add_argument("--out", default="data")
    generate_parser.add_argument("--seed", type=int, default=20261130)
    generate_parser.set_defaults(handler=_generate)

    run_parser = subparsers.add_parser(
        "run", help="start a fresh run or continue with --resume"
    )
    run_parser.add_argument("--messages", required=True)
    run_parser.add_argument("--policies", required=True)
    run_parser.add_argument("--run-dir", default="artifacts/run")
    mode_group = run_parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--fresh", action="store_true", help="replace existing generated state"
    )
    mode_group.add_argument(
        "--resume",
        action="store_true",
        help="continue the state in --run-dir instead of reading inputs",
    )
    run_parser.add_argument(
        "--stop-after",
        type=int,
        default=None,
        metavar="N",
        help="checkpoint after N plan steps and mark the run interrupted",
    )
    run_parser.set_defaults(handler=_run)

    resume_parser = subparsers.add_parser(
        "resume", help="continue an interrupted run without re-reading inputs"
    )
    resume_parser.add_argument("--run-dir", default="artifacts/run")
    resume_parser.add_argument(
        "--stop-after",
        type=int,
        default=None,
        metavar="N",
        help="checkpoint after N additional plan steps",
    )
    resume_parser.set_defaults(handler=_resume)

    diagnose_parser = subparsers.add_parser(
        "diagnose", help="export diagnostic JSON/Markdown from persisted state"
    )
    diagnose_parser.add_argument("--run-dir", default="artifacts/run")
    diagnose_parser.add_argument(
        "--out", default=None, help="report output directory"
    )
    diagnose_parser.add_argument(
        "--json", action="store_true", help="print the summary as JSON"
    )
    diagnose_parser.set_defaults(handler=_diagnose)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "stop_after", None) is not None and args.stop_after < 0:
        parser.error("--stop-after must be >= 0")
    try:
        return args.handler(args)
    except (
        ConfigError,
        MessageError,
        EngineError,
        PersistenceError,
        OSError,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
