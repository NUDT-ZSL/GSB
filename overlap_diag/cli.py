from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .comparison import evaluate_schemes
from .errors import BusinessError
from .generator import generate_samples
from .incidents import inject_incidents
from .render import (
    render_comparison,
    render_diagnosis,
    render_history,
    render_injection,
    render_simulation,
    render_validation,
)
from .replay import verify_replay
from .simulator import simulate
from .storage import get_history, store_evaluation
from .util import (
    DEFAULT_DB_PATH,
    DEFAULT_SAMPLE_DIR,
    DEFAULT_SEED,
    default_events_path,
    default_replay_path,
    default_schemes_dir,
    read_json,
)
from .validation import validate_inputs


def _add_json(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--json",
        action="store_true",
        help="emit one machine-readable JSON document",
    )


def _add_event_scheme(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--events",
        default=None,
        help=f"event JSON (default: {default_events_path()})",
    )
    parser.add_argument(
        "--scheme",
        default=None,
        help="single bucket-scheme JSON (default: recommended scheme)",
    )
    parser.add_argument(
        "--db",
        default=str(DEFAULT_DB_PATH),
        help=f"SQLite history path (default: {DEFAULT_DB_PATH})",
    )
    parser.add_argument(
        "--startup-share-threshold",
        type=float,
        default=0.35,
        help="startup share at or above this value attributes GPU tail wait to launch overhead",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="graddiag",
        description=(
            "Deterministic event-driven gradient-bucket overlap simulator, "
            "recommender, incident analyzer, and SQLite history browser."
        ),
    )
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser(
        "generate", help="generate deterministic events, schemes, and replay inputs"
    )
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument("--steps", type=int, default=12)
    generate.add_argument("--out", default=str(DEFAULT_SAMPLE_DIR))
    generate.add_argument("--bandwidth-gbps", type=float, default=25.0)
    generate.add_argument("--startup-us", type=float, default=2800.0)
    _add_json(generate)
    generate.set_defaults(handler=_cmd_generate)

    validate = subparsers.add_parser(
        "validate", help="validate event and bucket partition consistency"
    )
    validate.add_argument("--events", default=None)
    validate.add_argument("--scheme", default=None)
    _add_json(validate)
    validate.set_defaults(handler=_cmd_validate)

    sim = subparsers.add_parser(
        "simulate", help="replay one bucket scheme and persist its evaluation"
    )
    _add_event_scheme(sim)
    sim.add_argument(
        "--scenario",
        choices=["baseline", "incidents"],
        default="baseline",
        help="baseline hardware or the seeded incident overlay",
    )
    sim.add_argument(
        "--no-store",
        action="store_true",
        help="do not append the evaluation to SQLite",
    )
    sim.add_argument(
        "--no-wait-details",
        action="store_true",
        help="hide individual wait records in text output",
    )
    _add_json(sim)
    sim.set_defaults(handler=_cmd_simulate)

    compare = subparsers.add_parser(
        "compare", help="evaluate all bucket schemes and recommend one"
    )
    compare.add_argument("--events", default=None)
    compare.add_argument(
        "--schemes-dir",
        default=None,
        help=f"directory of scheme JSON files (default: {default_schemes_dir()})",
    )
    compare.add_argument(
        "--scenario",
        choices=["baseline", "incidents"],
        default="baseline",
    )
    compare.add_argument(
        "--startup-share-threshold", type=float, default=0.35
    )
    compare.add_argument("--no-store", action="store_true")
    compare.add_argument("--db", default=str(DEFAULT_DB_PATH))
    _add_json(compare)
    compare.set_defaults(handler=_cmd_compare)

    inject = subparsers.add_parser(
        "inject", help="inject bandwidth/startup incidents into a recommended scheme"
    )
    _add_event_scheme(inject)
    inject.add_argument(
        "--bandwidth-step",
        action="append",
        default=[],
        help="step for a bandwidth drop; may be repeated or comma-separated",
    )
    inject.add_argument("--bandwidth-factor", type=float, default=0.32)
    inject.add_argument(
        "--startup-step",
        action="append",
        default=[],
        help="step for an all-reduce startup spike; may be repeated",
    )
    inject.add_argument("--startup-factor", type=float, default=3.5)
    inject.add_argument("--no-store", action="store_true")
    _add_json(inject)
    inject.set_defaults(handler=_cmd_inject)

    diagnose = subparsers.add_parser(
        "diagnose", help="render compute/communication/wait timeline bars"
    )
    _add_event_scheme(diagnose)
    diagnose.add_argument("--step", type=int, required=True)
    diagnose.add_argument("--bucket", type=int, default=None)
    diagnose.add_argument(
        "--scenario",
        choices=["baseline", "incidents"],
        default="baseline",
    )
    _add_json(diagnose)
    diagnose.set_defaults(handler=_cmd_diagnose)

    history = subparsers.add_parser(
        "history", help="show append-only SQLite evaluations for a scheme"
    )
    history.add_argument("--scheme-id", default=None)
    history.add_argument("--limit", type=int, default=20)
    history.add_argument("--db", default=str(DEFAULT_DB_PATH))
    _add_json(history)
    history.set_defaults(handler=_cmd_history)

    verify = subparsers.add_parser(
        "verify-replay", help="independently verify generated compute/readiness replay"
    )
    verify.add_argument("--events", default=None)
    verify.add_argument("--replay", default=None)
    verify.add_argument("--schemes-dir", default=None)
    _add_json(verify)
    verify.set_defaults(handler=_cmd_verify_replay)

    run = subparsers.add_parser(
        "run", help="generate samples, compare every scheme, and store results"
    )
    run.add_argument("--seed", type=int, default=DEFAULT_SEED)
    run.add_argument("--steps", type=int, default=12)
    run.add_argument("--out", default=str(DEFAULT_SAMPLE_DIR))
    run.add_argument("--bandwidth-gbps", type=float, default=25.0)
    run.add_argument("--startup-us", type=float, default=2800.0)
    run.add_argument("--db", default=str(DEFAULT_DB_PATH))
    run.add_argument(
        "--scenario",
        choices=["baseline", "incidents"],
        default="baseline",
    )
    run.add_argument("--no-store", action="store_true")
    _add_json(run)
    run.set_defaults(handler=_cmd_run)
    return parser


def _emit_json(value: Any) -> None:
    print(json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True))


def _emit(value: Any, json_mode: bool, text: str) -> None:
    if json_mode:
        _emit_json(value)
    else:
        print(text)


def _ensure_default_samples() -> None:
    default_events = default_events_path()
    default_schemes = default_schemes_dir()
    if not default_events.exists() or not default_schemes.exists():
        generate_samples(DEFAULT_SAMPLE_DIR)
    elif not any(default_schemes.glob("*.json")):
        generate_samples(DEFAULT_SAMPLE_DIR)


def _events_path(args: argparse.Namespace) -> Path:
    if args.events is None:
        _ensure_default_samples()
        return default_events_path()
    return Path(args.events)


def _load_schemes_from_dir(path: str | Path) -> list[dict[str, Any]]:
    directory = Path(path)
    if not directory.exists():
        raise BusinessError(
            "E_INPUT_NOT_FOUND",
            f"scheme directory not found: {directory}",
        )
    paths = sorted(directory.glob("*.json"))
    if not paths:
        raise BusinessError(
            "E_SCHEME",
            f"scheme directory has no JSON files: {directory}",
        )
    schemes = [read_json(path, f"bucket scheme {path.name}") for path in paths]
    ids = [scheme.get("scheme_id") for scheme in schemes]
    duplicates = sorted(
        {str(scheme_id) for scheme_id in ids if ids.count(scheme_id) > 1}
    )
    if duplicates:
        raise BusinessError(
            "E_SCHEME",
            f"duplicate scheme_id values in scheme directory: {duplicates}",
        )
    return schemes


def _all_schemes(args: argparse.Namespace) -> list[dict[str, Any]]:
    if args.schemes_dir is None:
        _ensure_default_samples()
        return _load_schemes_from_dir(default_schemes_dir())
    return _load_schemes_from_dir(args.schemes_dir)


def _load_single_scheme(args: argparse.Namespace) -> tuple[dict[str, Any], dict[str, Any] | None]:
    events = read_json(_events_path(args), "training-step events")
    if args.scheme is not None:
        scheme = read_json(args.scheme, "bucket scheme")
        return scheme, None
    _ensure_default_samples()
    comparison = evaluate_schemes(
        events,
        _load_schemes_from_dir(default_schemes_dir()),
        scenario="baseline",
        startup_share_threshold=args.startup_share_threshold,
    )
    recommended_id = comparison["recommendation"]["scheme_id"]
    scheme = next(
        scheme
        for scheme in _load_schemes_from_dir(default_schemes_dir())
        if scheme.get("scheme_id") == recommended_id
    )
    return scheme, comparison["recommendation"]


def _validate_or_report(
    events: dict[str, Any],
    scheme: dict[str, Any],
    *,
    json_mode: bool,
) -> tuple[Any | None, int]:
    result = validate_inputs(events, scheme)
    if result.ok:
        return result.prepared, 0
    _emit(result.as_dict(), json_mode, render_validation(result))
    return None, result.business_code or 1


def _cmd_generate(args: argparse.Namespace) -> int:
    if args.steps < 1:
        raise BusinessError("E_INVALID_NUMBER", "steps must be at least 1")
    if args.bandwidth_gbps <= 0 or args.startup_us < 0:
        raise BusinessError(
            "E_INVALID_NUMBER",
            "bandwidth_gbps must be positive and startup_us non-negative",
        )
    result = generate_samples(
        args.out,
        seed=args.seed,
        steps=args.steps,
        bandwidth_gbps=args.bandwidth_gbps,
        startup_us=args.startup_us,
    )
    text = (
        f"GENERATED seed={args.seed} steps={args.steps}\n"
        f"events: {result['events_path']} sha256={result['events_sha256']}\n"
        f"replay: {result['replay_path']} sha256={result['replay_sha256']}\n"
        f"schemes: {len(result['schemes'])}\n"
        f"invalid samples: {len(result['invalid_samples'])}\n"
        "incidents: "
        + ", ".join(
            f"step {item['step']} {item['kind']} factor={item['factor']}"
            for item in result["incidents"]
        )
    )
    _emit(result, args.json, text)
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    events = read_json(_events_path(args), "training-step events")
    if args.scheme is not None:
        scheme = read_json(args.scheme, "bucket scheme")
    else:
        _ensure_default_samples()
        scheme = read_json(
            default_schemes_dir() / "balanced_4.json",
            "bucket scheme",
        )
    result = validate_inputs(events, scheme)
    _emit(result.as_dict(), args.json, render_validation(result))
    return 0 if result.ok else (result.business_code or 1)


def _cmd_simulate(args: argparse.Namespace) -> int:
    events = read_json(_events_path(args), "training-step events")
    scheme, recommendation = _load_single_scheme(args)
    prepared, status = _validate_or_report(events, scheme, json_mode=args.json)
    if prepared is None:
        return status
    simulation = simulate(
        prepared,
        scenario=args.scenario,
        startup_share_threshold=args.startup_share_threshold,
    )
    history_record = None
    if not args.no_store:
        scenario_context = (
            events.get("incidents", []) if args.scenario == "incidents" else []
        )
        stored_recommendation = recommendation or {
            "scheme_id": prepared.scheme_id,
            "criteria": "explicit single-scheme replay",
            "reason": "the caller selected this bucket partition for diagnosis",
        }
        history_record = store_evaluation(
            args.db,
            events=events,
            scheme=scheme,
            simulation=simulation,
            recommendation=stored_recommendation,
            scenario_context=scenario_context,
        )
    payload = dict(simulation)
    payload["history_record"] = history_record
    _emit(
        payload,
        args.json,
        render_simulation(simulation, wait_details=not args.no_wait_details),
    )
    return 0


def _store_comparison(
    args: argparse.Namespace,
    events: dict[str, Any],
    schemes: list[dict[str, Any]],
    comparison: dict[str, Any],
) -> list[dict[str, Any]]:
    records = []
    for scheme in schemes:
        simulation = comparison["simulations"][scheme["scheme_id"]]
        context = (
            events.get("incidents", []) if comparison["scenario"] == "incidents" else []
        )
        records.append(
            store_evaluation(
                args.db,
                events=events,
                scheme=scheme,
                simulation=simulation,
                recommendation=comparison["recommendation"],
                scenario_context=context,
            )
        )
    return records


def _cmd_compare(args: argparse.Namespace) -> int:
    events = read_json(_events_path(args), "training-step events")
    schemes = _all_schemes(args)
    for scheme in schemes:
        validation = validate_inputs(events, scheme)
        if not validation.ok:
            _emit(validation.as_dict(), args.json, render_validation(validation))
            return validation.business_code or 1
    comparison = evaluate_schemes(
        events,
        schemes,
        scenario=args.scenario,
        startup_share_threshold=args.startup_share_threshold,
    )
    records = []
    if not args.no_store:
        records = _store_comparison(args, events, schemes, comparison)
    payload = dict(comparison)
    payload["history_records"] = records
    _emit(payload, args.json, render_comparison(comparison))
    return 0


def _parse_step_values(values: list[str]) -> list[int]:
    parsed = []
    for value in values:
        for token in value.split(","):
            token = token.strip()
            if not token:
                continue
            try:
                number = int(token)
            except ValueError as exc:
                raise BusinessError(
                    "E_INVALID_NUMBER",
                    f"invalid step in injection: {token}",
                ) from exc
            parsed.append(number)
    return sorted(set(parsed))


def _cmd_inject(args: argparse.Namespace) -> int:
    bandwidth_steps = _parse_step_values(args.bandwidth_step)
    startup_steps = _parse_step_values(args.startup_step)
    if not bandwidth_steps and not startup_steps:
        raise BusinessError(
            "E_INVALID_NUMBER",
            "inject requires --bandwidth-step and/or --startup-step",
        )
    events = read_json(_events_path(args), "training-step events")
    scheme, recommendation = _load_single_scheme(args)
    prepared, status = _validate_or_report(events, scheme, json_mode=args.json)
    if prepared is None:
        return status
    result = inject_incidents(
        prepared,
        bandwidth_steps=bandwidth_steps,
        bandwidth_factor=args.bandwidth_factor,
        startup_steps=startup_steps,
        startup_factor=args.startup_factor,
        startup_share_threshold=args.startup_share_threshold,
    )
    history_record = None
    if not args.no_store:
        injected_simulation = {
            "ok": True,
            "scheme_id": prepared.scheme_id,
            "events_digest": prepared.events_digest,
            "scheme_digest": prepared.scheme_digest,
            "scenario": "injected",
            "startup_share_threshold": args.startup_share_threshold,
            "bucket_count": len(prepared.buckets),
            "steps": result["injected"]["steps"],
            "summary": result["injected"]["summary"],
        }
        history_record = store_evaluation(
            args.db,
            events=events,
            scheme=scheme,
            simulation=injected_simulation,
            recommendation=(
                recommendation
                or {
                    "scheme_id": prepared.scheme_id,
                    "criteria": "selected by caller",
                }
            ),
            scenario_context=result["incidents"],
        )
    payload = dict(result)
    payload["history_record"] = history_record
    _emit(payload, args.json, render_injection(result))
    return 0


def _cmd_diagnose(args: argparse.Namespace) -> int:
    events = read_json(_events_path(args), "training-step events")
    scheme, _recommendation = _load_single_scheme(args)
    prepared, status = _validate_or_report(events, scheme, json_mode=args.json)
    if prepared is None:
        return status
    simulation = simulate(
        prepared,
        scenario=args.scenario,
        startup_share_threshold=args.startup_share_threshold,
    )
    target = next(
        (step for step in simulation["steps"] if int(step["step"]) == args.step),
        None,
    )
    if target is None:
        raise BusinessError(
            "E_INVALID_NUMBER",
            f"step {args.step} is not present in the event sequence",
            affected_steps=[args.step],
        )
    if args.bucket is not None and not any(
        int(job["bucket_id"]) == args.bucket for job in target["jobs"]
    ):
        raise BusinessError(
            "E_SCHEME",
            f"bucket {args.bucket} is not present in the selected scheme",
            affected_buckets=[args.bucket],
            affected_steps=[args.step],
        )
    text = render_diagnosis(
        simulation,
        args.step,
        bucket_id=args.bucket,
    )
    payload = {
        "ok": True,
        "scheme_id": simulation["scheme_id"],
        "scenario": simulation["scenario"],
        "step": target,
    }
    if args.bucket is not None:
        payload["bucket_id"] = args.bucket
        payload["wait_records"] = [
            record
            for record in target["wait_records"]
            if int(record["bucket_id"]) == args.bucket
        ]
    _emit(payload, args.json, text)
    return 0


def _cmd_history(args: argparse.Namespace) -> int:
    history = get_history(args.db, scheme_id=args.scheme_id, limit=args.limit)
    _emit(history, args.json, render_history(history))
    return 0


def _cmd_verify_replay(args: argparse.Namespace) -> int:
    if args.events is None or args.replay is None or args.schemes_dir is None:
        _ensure_default_samples()
    events_path = Path(args.events) if args.events else default_events_path()
    replay_path = Path(args.replay) if args.replay else default_replay_path()
    events = read_json(events_path, "training-step events")
    replay = read_json(replay_path, "replay input")
    schemes = (
        _load_schemes_from_dir(args.schemes_dir)
        if args.schemes_dir
        else _load_schemes_from_dir(default_schemes_dir())
    )
    result = verify_replay(events, replay, schemes)
    text_lines = [
        f"REPLAY VERIFY checks={result['checks']} ok={result['ok']}",
    ]
    for mismatch in result["mismatches"]:
        text_lines.append(f"- {mismatch}")
    _emit(result, args.json, "\n".join(text_lines))
    return 0 if result["ok"] else 30


def _cmd_run(args: argparse.Namespace) -> int:
    if args.steps < 1:
        raise BusinessError("E_INVALID_NUMBER", "steps must be at least 1")
    if args.bandwidth_gbps <= 0 or args.startup_us < 0:
        raise BusinessError(
            "E_INVALID_NUMBER",
            "bandwidth_gbps must be positive and startup_us non-negative",
        )
    generated = generate_samples(
        args.out,
        seed=args.seed,
        steps=args.steps,
        bandwidth_gbps=args.bandwidth_gbps,
        startup_us=args.startup_us,
    )
    events = read_json(generated["events_path"], "training-step events")
    schemes = _load_schemes_from_dir(Path(args.out) / "buckets")
    comparison = evaluate_schemes(
        events,
        schemes,
        scenario=args.scenario,
        startup_share_threshold=0.35,
    )
    records = []
    if not args.no_store:
        records = _store_comparison(args, events, schemes, comparison)
    payload = {
        "ok": True,
        "generated": generated,
        "comparison": comparison,
        "history_records": records,
    }
    text = (
        f"GENERATED events={generated['events_path']} "
        f"replay={generated['replay_path']}\n\n"
        + render_comparison(comparison)
    )
    _emit(payload, args.json, text)
    return 0


def _render_business_error(error: BusinessError) -> str:
    issue = error.issue
    lines = [
        f"ERROR [{issue.business_code}] {issue.code}: {issue.message}",
    ]
    if issue.affected_buckets:
        lines.append(f"affected buckets: {issue.affected_buckets}")
    if issue.affected_steps:
        lines.append(f"affected steps: {issue.affected_steps}")
    failures = issue.details.get("validation_failures")
    if isinstance(failures, list):
        for failure in failures:
            errors = failure.get("errors", [])
            if errors:
                first = errors[0]
                lines.append(
                    f"- scheme={failure.get('scheme_id', '?')} "
                    f"[{first.get('business_code')}] "
                    f"{first.get('code')}: {first.get('message')}"
                )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except BusinessError as exc:
        if getattr(args, "json", False):
            _emit_json({"ok": False, **exc.issue.as_dict()})
        else:
            print(_render_business_error(exc))
        return exc.business_code


if __name__ == "__main__":
    raise SystemExit(main())

