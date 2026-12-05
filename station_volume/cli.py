from __future__ import annotations

import argparse
import json
import shutil
import signal
import sys
import time
from pathlib import Path
from typing import Any

from .format import (
    ConfigError,
    VolumeConfig,
    load_config,
    sha256_bytes,
)
from .read import build_redirect_table_and_verification
from .reconstruction import rebuild_target
from .report import write_reports
from .sample import (
    SAMPLE_FILES,
    SampleError,
    generate_sample,
    load_manifest,
)
from .state import (
    blank_verification,
    build_state,
    load_state,
    state_fingerprint,
    state_match,
    write_state,
)
from .volume import analyze_volume


_SIGNAL_RECEIVED = 0


def _signal_handler(signum: int, _frame: Any) -> None:
    global _SIGNAL_RECEIVED
    _SIGNAL_RECEIVED = signum


def _fail(message: str) -> int:
    print(f"error: {message}", file=sys.stderr)
    return 2


def _sample_dir(work_dir: Path, sample_dir: str | None) -> Path:
    return Path(sample_dir).resolve() if sample_dir else work_dir / "sample"


def _clean_generated_outputs(work_dir: Path) -> None:
    shutil.rmtree(work_dir / "rebuilt", ignore_errors=True)
    shutil.rmtree(work_dir / "reports", ignore_errors=True)


def _read_sample(
    sample_dir: Path,
) -> tuple[VolumeConfig, bytes, bytes, dict[str, Any], str, list[str]]:
    config_path = sample_dir / SAMPLE_FILES["config"]
    manifest_path = sample_dir / SAMPLE_FILES["manifest"]
    healthy_path = sample_dir / SAMPLE_FILES["healthy"]
    damaged_path = sample_dir / SAMPLE_FILES["damaged"]
    missing = [
        str(path)
        for path in (config_path, manifest_path, healthy_path, damaged_path)
        if not path.exists()
    ]
    if missing:
        raise SampleError(
            "sample files are missing; run `generate` first: " + ", ".join(missing)
        )
    config = load_config(config_path)
    manifest = load_manifest(manifest_path)
    healthy = healthy_path.read_bytes()
    damaged = damaged_path.read_bytes()
    healthy_sha = sha256_bytes(healthy)
    damaged_sha = sha256_bytes(damaged)
    manifest_hashes = manifest.get("hashes", {})
    warnings: list[str] = []
    if manifest_hashes.get("healthy_volume_sha256") != healthy_sha:
        warnings.append("healthy_volume_sha256_does_not_match_manifest")
    if manifest_hashes.get("damaged_volume_sha256") != damaged_sha:
        warnings.append("damaged_volume_sha256_does_not_match_manifest")
    manifest_config = manifest.get("config", {})
    for field_name in ("stripe_count", "data_blocks", "parity_position", "body_length"):
        if manifest_config.get(field_name) != getattr(config, field_name):
            warnings.append(f"manifest_config_mismatch:{field_name}")
    if len(healthy) != config.volume_size or len(damaged) != config.volume_size:
        warnings.append("image_size_does_not_match_configured_volume_size")
    return (
        config,
        healthy,
        damaged,
        manifest,
        sha256_bytes(manifest_path.read_bytes()),
        warnings,
    )


def _reuse_rebuilt_entries(
    old_state: dict[str, Any] | None,
    work_dir: Path,
    config: VolumeConfig,
    analysis: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, bytes]]:
    if not old_state:
        return [], {}
    attempts: list[dict[str, Any]] = []
    bodies: dict[str, bytes] = {}
    rebuilt_root = (work_dir / "rebuilt").resolve()
    target_positions = {
        (stripe["stripe_no"], position)
        for stripe in analysis["stripes"]
        if stripe["recovery_status"] == "repairable"
        for position in stripe["target_block_positions"]
    }
    block_index = analysis["block_index"]
    for entry in old_state.get("rebuilt_blocks", []):
        try:
            stripe_no = int(entry["stripe_no"])
            block_no = int(entry["block_no"])
        except (KeyError, TypeError, ValueError):
            continue
        if (stripe_no, block_no) not in target_positions:
            continue
        target = block_index.get(f"{stripe_no}:{block_no}")
        if target is None or target["status"] != "silent_corruption":
            continue
        if entry.get("registered_digest") != target["registered_digest"]:
            continue
        body_file = entry.get("body_file")
        if not isinstance(body_file, str):
            continue
        candidate = (work_dir / body_file).resolve()
        if rebuilt_root not in candidate.parents:
            continue
        if not candidate.exists():
            continue
        body = candidate.read_bytes()
        if len(body) != config.body_length:
            candidate.unlink(missing_ok=True)
            continue
        if sha256_bytes(body) != entry.get("body_sha256"):
            candidate.unlink(missing_ok=True)
            continue
        if sha256_bytes(body) != target["registered_digest"]:
            candidate.unlink(missing_ok=True)
            continue
        attempts.append(dict(entry))
        bodies[f"{stripe_no}:{block_no}"] = body
    return attempts, bodies


def _pending_repair_stripes(
    analysis: dict[str, Any],
    attempts: list[dict[str, Any]],
) -> list[int]:
    rebuilt_keys = {
        (entry["stripe_no"], entry["block_no"])
        for entry in attempts
        if entry.get("status") == "rebuilt"
    }
    pending: list[int] = []
    for stripe in analysis["stripes"]:
        if stripe["recovery_status"] != "repairable":
            continue
        targets = [
            (stripe["stripe_no"], position)
            for position in stripe["target_block_positions"]
        ]
        if any(target not in rebuilt_keys for target in targets):
            pending.append(stripe["stripe_no"])
    return pending


def _partial_state(
    config: VolumeConfig,
    fingerprint: dict[str, Any],
    analysis: dict[str, Any],
    attempts: list[dict[str, Any]],
    checked_stripe_numbers: list[int],
) -> dict[str, Any]:
    pending = _pending_repair_stripes(analysis, attempts)
    return build_state(
        config,
        fingerprint,
        analysis,
        attempts,
        [],
        blank_verification(),
        complete=False,
        checked_stripe_numbers=checked_stripe_numbers,
        pending_repair_stripe_numbers=pending,
    )


def command_generate(args: argparse.Namespace) -> int:
    work_dir = Path(args.work_dir).resolve()
    sample_dir = _sample_dir(work_dir, args.sample_dir)
    config = VolumeConfig(
        stripe_count=args.stripes,
        data_blocks=args.data_blocks,
        parity_position=args.parity_position,
        body_length=args.body_length,
    )
    built = generate_sample(args.seed, sample_dir, config)
    print(f"sample_dir={sample_dir}")
    print(f"seed={args.seed}")
    print(f"healthy_volume={sample_dir / SAMPLE_FILES['healthy']}")
    print(f"damaged_volume={sample_dir / SAMPLE_FILES['damaged']}")
    print(f"manifest={sample_dir / SAMPLE_FILES['manifest']}")
    print(f"healthy_sha256={built.manifest['hashes']['healthy_volume_sha256']}")
    print(f"damaged_sha256={built.manifest['hashes']['damaged_volume_sha256']}")
    return 0


def command_analyze(args: argparse.Namespace) -> int:
    global _SIGNAL_RECEIVED
    _SIGNAL_RECEIVED = 0
    work_dir = Path(args.work_dir).resolve()
    sample_dir = _sample_dir(work_dir, args.sample_dir)
    state_path = (
        Path(args.state_file).resolve()
        if args.state_file
        else work_dir / "state.json"
    )
    work_dir.mkdir(parents=True, exist_ok=True)
    try:
        (
            config,
            healthy,
            damaged,
            manifest,
            manifest_sha,
            sample_warnings,
        ) = _read_sample(sample_dir)
    except (OSError, ConfigError, SampleError) as exc:
        return _fail(str(exc))
    for warning in sample_warnings:
        print(f"sample_warning={warning}", file=sys.stderr)

    analysis = analyze_volume(damaged, config)
    fingerprint = state_fingerprint(
        config,
        sha256_bytes(damaged),
        sha256_bytes(healthy),
        manifest_sha,
        len(damaged),
    )
    existing = None if args.reset else load_state(state_path)
    resumed = state_match(existing, fingerprint)
    if existing is not None and not resumed:
        print(
            "state_mismatch=1 action=discard_old_rebuilt_results",
            file=sys.stderr,
        )
    if not resumed:
        existing = None
        _clean_generated_outputs(work_dir)
    if resumed:
        print("resume=1 existing_state_fingerprint_matches=1", file=sys.stderr)
    else:
        print("resume=0 fresh_run=1", file=sys.stderr)

    attempts, rebuilt_bodies = _reuse_rebuilt_entries(
        existing,
        work_dir,
        config,
        analysis,
    )
    reused_count = len(rebuilt_bodies)
    checked = [
        stripe["stripe_no"]
        for stripe in analysis["stripes"]
        if stripe["recovery_status"] != "repairable"
    ]
    new_rebuilt_count = 0
    interrupted = False
    signal_handlers_installed = False
    old_sigint = None
    old_sigterm = None
    if hasattr(signal, "SIGINT"):
        old_sigint = signal.getsignal(signal.SIGINT)
        signal.signal(signal.SIGINT, _signal_handler)
        signal_handlers_installed = True
    if hasattr(signal, "SIGTERM"):
        old_sigterm = signal.getsignal(signal.SIGTERM)
        signal.signal(signal.SIGTERM, _signal_handler)
        signal_handlers_installed = True

    state_path.parent.mkdir(parents=True, exist_ok=True)
    initial_state = _partial_state(
        config,
        fingerprint,
        analysis,
        attempts,
        checked,
    )
    write_state(state_path, initial_state)

    try:
        if args.interrupt_after_rebuilds is not None and args.interrupt_after_rebuilds <= 0:
            interrupted = True
        for stripe in analysis["stripes"]:
            if interrupted:
                break
            if stripe["recovery_status"] != "repairable":
                continue
            stripe_no = stripe["stripe_no"]
            for target_position in stripe["target_block_positions"]:
                key = f"{stripe_no}:{target_position}"
                if key in rebuilt_bodies:
                    continue
                target = analysis["block_index"][key]
                entry = rebuild_target(
                    stripe,
                    target,
                    analysis["block_index"],
                    damaged,
                    config,
                    work_dir / "rebuilt",
                )
                attempts.append(entry)
                if entry["status"] == "rebuilt":
                    body_path = work_dir / entry["body_file"]
                    rebuilt_bodies[key] = body_path.read_bytes()
                    new_rebuilt_count += 1
                    if args.delay_after_rebuild_ms > 0:
                        time.sleep(args.delay_after_rebuild_ms / 1000.0)
                write_state(
                    state_path,
                    _partial_state(
                        config,
                        fingerprint,
                        analysis,
                        attempts,
                        checked,
                    ),
                )
                if _SIGNAL_RECEIVED:
                    interrupted = True
                    break
                if (
                    args.interrupt_after_rebuilds is not None
                    and new_rebuilt_count >= args.interrupt_after_rebuilds
                ):
                    interrupted = True
                    break
            if stripe_no not in checked:
                checked.append(stripe_no)
            if not interrupted:
                write_state(
                    state_path,
                    _partial_state(
                        config,
                        fingerprint,
                        analysis,
                        attempts,
                        checked,
                    ),
                )
    finally:
        if signal_handlers_installed:
            if old_sigint is not None:
                signal.signal(signal.SIGINT, old_sigint)
            if old_sigterm is not None:
                signal.signal(signal.SIGTERM, old_sigterm)

    if interrupted or _SIGNAL_RECEIVED:
        partial = _partial_state(
            config,
            fingerprint,
            analysis,
            attempts,
            checked,
        )
        write_state(state_path, partial)
        signum = _SIGNAL_RECEIVED
        print(
            f"interrupted=1 state={state_path} rebuilt_so_far={len(rebuilt_bodies)} "
            f"pending_stripes={partial['progress']['pending_repair_stripe_numbers']}"
        )
        if signum:
            return 128 + signum
        return 130

    redirect_table, verification = build_redirect_table_and_verification(
        manifest.get("read_requests", []),
        damaged,
        healthy,
        config,
        analysis,
        rebuilt_bodies,
        {
            f"{entry['stripe_no']}:{entry['block_no']}": entry
            for entry in attempts
        },
    )
    final_state = build_state(
        config,
        fingerprint,
        analysis,
        attempts,
        redirect_table,
        verification,
        complete=True,
        checked_stripe_numbers=list(range(config.stripe_count)),
        pending_repair_stripe_numbers=[],
    )
    write_state(state_path, final_state)
    reports = write_reports(work_dir, final_state)
    stats = final_state["stats"]
    print(f"state={state_path}")
    for report in reports:
        print(f"report={work_dir / report}")
    print(f"reused_rebuild_blocks_this_run={reused_count}")
    print(f"new_rebuild_blocks_this_run={new_rebuilt_count}")
    print(f"rebuilt_block_count={stats['rebuilt_block_count']}")
    print(f"damage_list_count={stats['damage_list_count']}")
    print(
        "read_verification="
        + json.dumps(
            {
                "request_count": verification["request_count"],
                "matched": verification["result_counts"]["matched"],
                "expected_degraded_failure": verification[
                    "expected_degraded_failure_count"
                ],
                "unexpected_degraded_failure": verification[
                    "unexpected_degraded_failure_count"
                ],
                "content_mismatch": verification[
                    "successful_content_mismatch_count"
                ],
                "mapping_boundary_checks_ok": verification[
                    "mapping_boundary_checks_ok"
                ],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    print(
        f"read_amplification={stats['read_amplification']} "
        f"write_amplification={stats['write_amplification']}"
    )
    return 0


def command_inspect(args: argparse.Namespace) -> int:
    work_dir = Path(args.work_dir).resolve()
    state_path = (
        Path(args.state_file).resolve()
        if args.state_file
        else work_dir / "state.json"
    )
    state = load_state(state_path)
    if state is None:
        return _fail(f"no readable state file at {state_path}")
    print(
        json.dumps(
            {
                "schema": state["schema"],
                "progress": state["progress"],
                "summary": state["summary"],
                "stats": state["stats"],
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="station-volume",
        description="野外测点块卷损坏定位、XOR 重建与降级读重定向工具",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="按固定种子生成样本卷")
    generate.add_argument("--work-dir", default="runtime")
    generate.add_argument("--sample-dir")
    generate.add_argument("--seed", type=int, default=20261206)
    generate.add_argument("--stripes", type=int, default=12)
    generate.add_argument("--data-blocks", type=int, default=4)
    generate.add_argument("--parity-position", type=int, default=4)
    generate.add_argument("--body-length", type=int, default=1024)
    generate.set_defaults(func=command_generate)

    analyze = subparsers.add_parser("analyze", help="分析、重建、降级读取并验证")
    analyze.add_argument("--work-dir", default="runtime")
    analyze.add_argument("--sample-dir")
    analyze.add_argument("--state-file")
    analyze.add_argument("--reset", action="store_true", help="忽略旧状态并从头重建")
    analyze.add_argument(
        "--interrupt-after-rebuilds",
        type=int,
        default=None,
        help="确定性模拟中断：完成 N 个新重建块后保存状态并退出",
    )
    analyze.add_argument(
        "--delay-after-rebuild-ms",
        type=float,
        default=0.0,
        help="每个新重建块后暂停毫秒数，便于测试 SIGINT/SIGTERM",
    )
    analyze.set_defaults(func=command_analyze)

    inspect_parser = subparsers.add_parser("inspect", help="查看持久化状态摘要")
    inspect_parser.add_argument("--work-dir", default="runtime")
    inspect_parser.add_argument("--state-file")
    inspect_parser.set_defaults(func=command_inspect)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (ConfigError, SampleError, OSError, ValueError) as exc:
        return _fail(str(exc))

