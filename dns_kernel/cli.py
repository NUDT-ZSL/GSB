"""Command-line interface using only the Python standard library."""

import json
import sys

from .compare import compare_reports
from .engine import (
    SnapshotError,
    _open,
    run_sample,
    status_database,
    verify_database,
)
from .generator import generate_sample, write_json
from .reference import reference_report


def parse_options(arguments):
    options = {}
    index = 0
    while index < len(arguments):
        token = arguments[index]
        if not token.startswith("--"):
            raise ValueError("unexpected argument: %s" % token)
        key = token[2:].replace("-", "_")
        if index + 1 < len(arguments) and not arguments[index + 1].startswith("--"):
            options[key] = arguments[index + 1]
            index += 2
        else:
            options[key] = True
            index += 1
    return options


def read_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def print_json(value):
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def require(options, key):
    value = options.get(key)
    if value is None or value is True:
        raise ValueError("--%s is required" % key.replace("_", "-"))
    return value


def command_generate(options):
    seed = int(options.get("seed", 1011))
    sample = generate_sample(seed)
    output = require(options, "out")
    write_json(output, sample)
    print_json(
        {
            "sample": output,
            "seed": seed,
            "sample_digest": sample["meta"]["sample_digest"],
            "queries": len(sample["queries"]),
            "soa_records": len(sample["soa_records"]),
            "health_samples": len(sample["health_samples"]),
        }
    )


def command_reference(options):
    sample = read_json(require(options, "input"))
    report = reference_report(sample)
    output = require(options, "out")
    write_json(output, report)
    print_json(
        {
            "reference": output,
            "ok": True,
            "queries": len(report["queries"]),
            "entries": len(report["cache_entries"]),
        }
    )


def command_run(options):
    sample = read_json(require(options, "input"))
    db_path = require(options, "db")
    query_limit = options.get("query_limit")
    if query_limit is not None and query_limit is not True:
        query_limit = int(query_limit)
    else:
        query_limit = None
    report = run_sample(
        sample,
        db_path,
        query_limit=query_limit,
        fresh=bool(options.get("fresh", False)),
        expected_digest=options.get("expect_digest"),
    )
    output = require(options, "out")
    write_json(output, report)
    print_json(
        {
            "report": output,
            "snapshot_digest": report["state_digest"],
            "dataset_id": report["dataset_id"],
            "query_limit_reached": report["query_limit_reached"],
            "totals": report["totals"],
        }
    )


def command_compare(options):
    main_report = read_json(require(options, "main"))
    ref_report = read_json(require(options, "reference"))
    result = compare_reports(main_report, ref_report)
    output = require(options, "out")
    write_json(output, result)
    print_json(
        {
            "comparison": output,
            "ok": result["ok"],
            "difference_count": result["difference_count"],
            "checked": result["checked"],
        }
    )


def command_verify(options):
    db_path = require(options, "db")
    conn = _open(db_path)
    try:
        result = verify_database(conn, options.get("expect_digest"))
    finally:
        conn.close()
    print_json(result)


def command_status(options):
    print_json(status_database(require(options, "db")))


COMMANDS = {
    "generate": command_generate,
    "reference": command_reference,
    "run": command_run,
    "compare": command_compare,
    "verify": command_verify,
    "status": command_status,
}


def main(argv=None):
    arguments = list(sys.argv[1:] if argv is None else argv)
    if not arguments or arguments[0] in ("-h", "--help", "help"):
        print(
            "usage: python3 -m dns_kernel "
            "{generate|reference|run|compare|verify|status} [options]"
        )
        return 0
    command = arguments.pop(0)
    handler = COMMANDS.get(command)
    if handler is None:
        print("unknown command: %s" % command, file=sys.stderr)
        return 2
    try:
        handler(parse_options(arguments))
        return 0
    except (SnapshotError, ValueError, OSError, json.JSONDecodeError) as error:
        print("error: %s" % error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

