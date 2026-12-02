"""Command line entry point for the local rescue finalizer kernel."""

import json
import sys
from pathlib import Path

from rescue_kernel import KernelEngine


def _usage():
    return """\
Usage: python3 main.py [options]

Options:
  --resources PATH       Manifest directory (default: ./resources)
  --events PATH          Event stream JSON (default: ./events.json)
  --state PATH           State/output directory (default: ./state)
  --reset                Discard the previous local checkpoint
  --compare-full         Run a fresh full-scan reference and compare it
  --full-scan            Advance all pending objects every round
  --fail-before OID:FIN  Fail before one finalizer callback
  --fail-after N         Fail after N successful callbacks in this invocation
  --quiet                Suppress the stdout summary
  -h, --help             Show this help
"""


def _parse_args(argv):
    root = Path(__file__).resolve().parent
    options = {
        "resources": root / "resources",
        "events": root / "events.json",
        "state": root / "state",
        "reset": False,
        "compare_full": False,
        "scan_mode": "incremental",
        "fail_before": None,
        "fail_after": None,
        "quiet": False,
    }
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg in ("-h", "--help"):
            print(_usage(), end="")
            raise SystemExit(0)
        if arg == "--reset":
            options["reset"] = True
            index += 1
            continue
        if arg == "--compare-full":
            options["compare_full"] = True
            index += 1
            continue
        if arg == "--full-scan":
            options["scan_mode"] = "full"
            index += 1
            continue
        if arg == "--quiet":
            options["quiet"] = True
            index += 1
            continue
        if arg in ("--resources", "--events", "--state", "--fail-before",
                   "--fail-after"):
            if index + 1 >= len(argv):
                raise SystemExit("%s requires a value" % arg)
            value = argv[index + 1]
            if arg == "--resources":
                options["resources"] = Path(value)
            elif arg == "--events":
                options["events"] = Path(value)
            elif arg == "--state":
                options["state"] = Path(value)
            elif arg == "--fail-before":
                options["fail_before"] = value
            else:
                try:
                    options["fail_after"] = int(value)
                except ValueError:
                    raise SystemExit("--fail-after requires an integer")
            index += 2
            continue
        raise SystemExit("unknown option: %s\n%s" % (arg, _usage()))
    return options


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    options = _parse_args(argv)
    engine = KernelEngine(
        resources_dir=options["resources"],
        events_path=options["events"],
        state_dir=options["state"],
        reset=options["reset"],
        scan_mode=options["scan_mode"],
        fail_after_callbacks=options["fail_after"],
        fail_before_finalizer=options["fail_before"],
    )
    result = engine.run()

    benchmark = None
    if options["compare_full"] and result["status"] == "COMPLETE":
        benchmark = engine.compare_with_full_reference()

    summary = {
        "status": result["status"],
        "state_dir": str(options["state"]),
        "report": str(options["state"] / "report.json"),
        "events": str(options["state"] / "events.jsonl"),
        "failure": result.get("failure"),
    }
    report = result.get("report") or {}
    summary["counts"] = report.get("summary", {})
    if benchmark is not None:
        summary["benchmark"] = benchmark
    if not options["quiet"]:
        print(json.dumps(summary, ensure_ascii=False, indent=2,
                         sort_keys=True))

    exit_code = int(result.get("exit_code", 0))
    if benchmark is not None and not benchmark.get("all_equal"):
        exit_code = 1
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())

