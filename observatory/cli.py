"""Command-line entry point."""

import json
import os
import sys

from .generator import DEFAULT_SEED, generate_scenario
from .incremental import (
    apply_modification,
    build_incremental_report,
    dependency_closure,
)
from .reporting import build_text_report, write_json, write_text
from .simulator import simulate


HELP_TEXT = """\
用法: python3 main.py [选项]

选项:
  --seed N              固定随机种子，默认 {}
  --out DIR             输出目录，默认 outputs/seed_<seed>
  --input FILE          读取已有场景 JSON，而不是生成新样本
  --modify-station ID   覆盖策划修改站点
  --modify-field FIELD  修改字段，如 base_azimuth_deg / open_minute / close_minute
  --modify-delta N      字段增量；角度用度，时段用分钟
  --quiet               仅输出简短摘要
  -h, --help            显示帮助
""".format(DEFAULT_SEED)


def _next_value(argv, index, option):
    if index + 1 >= len(argv):
        raise ValueError("{} 缺少参数".format(option))
    return argv[index + 1]


def _parse_args(argv):
    options = {
        "seed": DEFAULT_SEED,
        "out": None,
        "input": None,
        "modify_station": None,
        "modify_field": None,
        "modify_delta": None,
        "quiet": False,
        "help": False,
    }
    index = 0
    while index < len(argv):
        token = argv[index]
        if token in ("-h", "--help"):
            options["help"] = True
            index += 1
        elif token == "--quiet":
            options["quiet"] = True
            index += 1
        elif token == "--seed" or token.startswith("--seed="):
            if token.startswith("--seed="):
                value = token.split("=", 1)[1]
            else:
                value = _next_value(argv, index, token)
                index += 1
            options["seed"] = int(value)
            index += 1
        elif token == "--out" or token.startswith("--out="):
            if token.startswith("--out="):
                value = token.split("=", 1)[1]
            else:
                value = _next_value(argv, index, token)
                index += 1
            options["out"] = value
            index += 1
        elif token == "--input" or token.startswith("--input="):
            if token.startswith("--input="):
                value = token.split("=", 1)[1]
            else:
                value = _next_value(argv, index, token)
                index += 1
            options["input"] = value
            index += 1
        elif token == "--modify-station" or token.startswith("--modify-station="):
            if token.startswith("--modify-station="):
                value = token.split("=", 1)[1]
            else:
                value = _next_value(argv, index, token)
                index += 1
            options["modify_station"] = value
            index += 1
        elif token == "--modify-field" or token.startswith("--modify-field="):
            if token.startswith("--modify-field="):
                value = token.split("=", 1)[1]
            else:
                value = _next_value(argv, index, token)
                index += 1
            options["modify_field"] = value
            index += 1
        elif token == "--modify-delta" or token.startswith("--modify-delta="):
            if token.startswith("--modify-delta="):
                value = token.split("=", 1)[1]
            else:
                value = _next_value(argv, index, token)
                index += 1
            options["modify_delta"] = float(value)
            index += 1
        elif token.startswith("-"):
            raise ValueError("未知选项: {}".format(token))
        else:
            options["seed"] = int(token)
            index += 1
    return options


def _load_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _apply_cli_modification(config, options):
    if not (
        options["modify_station"]
        or options["modify_field"]
        or options["modify_delta"] is not None
    ):
        return config
    modification = dict(config.get("modification") or {})
    if options["modify_station"]:
        modification["station_id"] = options["modify_station"]
    if options["modify_field"]:
        modification["field"] = options["modify_field"]
        if options["modify_field"] in ("open_minute", "close_minute"):
            modification["kind"] = "schedule"
        else:
            modification["kind"] = "orientation"
    if options["modify_delta"] is not None:
        modification["delta"] = options["modify_delta"]
        if modification.get("field") in ("open_minute", "close_minute"):
            modification["delta_minutes"] = options["modify_delta"]
        else:
            modification["delta_deg"] = options["modify_delta"]
    modification.setdefault("kind", "curator-change")
    modification.setdefault("reason", "命令行覆盖的策划修改")
    modification.pop("new_value", None)
    config["modification"] = modification
    return config


def _empty_closure(config):
    return {
        "changed_station": None,
        "strategy": "no_modification",
        "affected_stations": [],
        "unaffected_stations": [
            str(station.get("station_id"))
            for station in config.get("stations", [])
            if station.get("station_id") is not None
        ],
        "dependency_edges_used": [],
    }


def _write_artifacts(
    output_dir,
    config,
    modified_config,
    baseline_result,
    full_result,
    incremental_result,
    incremental_report,
):
    os.makedirs(output_dir, exist_ok=True)
    write_json(os.path.join(output_dir, "input.json"), config)
    write_json(os.path.join(output_dir, "stations.json"), config.get("stations", []))
    write_json(os.path.join(output_dir, "catalog.json"), config.get("catalog", []))
    write_json(os.path.join(output_dir, "timetable.json"), config.get("timetable", {}))
    write_json(
        os.path.join(output_dir, "walk_times.json"),
        config.get("walk_times", []),
    )
    write_json(
        os.path.join(output_dir, "operations.json"),
        config.get("actions", config.get("operation_sequence", [])),
    )
    write_json(
        os.path.join(output_dir, "modified_input.json"),
        modified_config,
    )
    write_json(
        os.path.join(output_dir, "trajectory.json"),
        baseline_result.get("steps", []),
    )
    write_json(
        os.path.join(output_dir, "summary.json"),
        {
            "overall": baseline_result.get("overall"),
            "station_results": baseline_result.get("station_results"),
            "errors": baseline_result.get("errors"),
            "failures": baseline_result.get("failures"),
        },
    )
    write_json(
        os.path.join(output_dir, "attribution.json"),
        {
            "priority": ["time_conflict", "invisible", "field_miss"],
            "failures": baseline_result.get("failures"),
            "station_results": baseline_result.get("station_results"),
            "overall": baseline_result.get("overall"),
        },
    )
    write_json(
        os.path.join(output_dir, "incremental_report.json"),
        incremental_report,
    )
    write_json(
        os.path.join(output_dir, "modified_full_trajectory.json"),
        full_result.get("steps", []),
    )
    write_json(
        os.path.join(output_dir, "modified_incremental_trajectory.json"),
        incremental_result.get("steps", []),
    )
    combined = {
        "seed": config.get("seed"),
        "metadata": config.get("metadata"),
        "overall": baseline_result.get("overall"),
        "steps": baseline_result.get("steps"),
        "failures": baseline_result.get("failures"),
        "errors": baseline_result.get("errors"),
        "station_results": baseline_result.get("station_results"),
        "baseline_result": baseline_result,
        "modified_input": modified_config,
        "modified_full_result": full_result,
        "modified_incremental_result": incremental_result,
        "incremental_report": incremental_report,
        "incremental_matches_full": incremental_report.get(
            "incremental_matches_full"
        ),
        "first_inconsistent_station": incremental_report.get("comparison", {}).get(
            "first_inconsistent_station"
        ),
    }
    write_json(os.path.join(output_dir, "result.json"), combined)
    report_text = build_text_report(
        config,
        baseline_result,
        full_result,
        incremental_result,
        incremental_report,
        output_dir,
    )
    write_text(os.path.join(output_dir, "report.txt"), report_text)


def run(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    options = _parse_args(argv)
    if options["help"]:
        print(HELP_TEXT)
        return 0

    if options["input"]:
        config = _load_json(options["input"])
        seed = config.get("seed", options["seed"])
    else:
        seed = options["seed"]
        config = generate_scenario(seed)
    config = _apply_cli_modification(config, options)

    output_dir = options["out"] or os.path.join(
        "outputs",
        "seed_{}".format(seed),
    )
    baseline_result = simulate(config)
    modified_config = apply_modification(config)
    modification = modified_config.get("modification")
    if modification and modification.get("station_id"):
        closure = dependency_closure(
            modified_config,
            modification["station_id"],
            modification,
        )
    else:
        closure = _empty_closure(modified_config)

    full_result = simulate(modified_config)
    incremental_result = simulate(
        modified_config,
        reuse_steps=baseline_result.get("steps", []),
        recompute_stations=closure["affected_stations"],
    )
    incremental_report = build_incremental_report(
        modified_config,
        baseline_result,
        full_result,
        incremental_result,
        closure,
    )
    _write_artifacts(
        output_dir,
        config,
        modified_config,
        baseline_result,
        full_result,
        incremental_result,
        incremental_report,
    )

    if not options["quiet"]:
        overall = baseline_result["overall"]
        comparison = incremental_report["comparison"]
        print("seed={}".format(seed))
        print(
            "baseline: complete={} blocked={} failures={} errors={}".format(
                overall["complete"],
                ",".join(overall["blocked_stations"]) or "-",
                overall["failure_count"],
                overall["error_count"],
            )
        )
        print(
            "incremental: affected={} reused_steps={} recomputed_steps={}".format(
                ",".join(closure["affected_stations"]) or "-",
                incremental_result["execution"]["reused_steps"],
                incremental_result["execution"]["recomputed_steps"],
            )
        )
        print(
            "audit: match={} first_inconsistency={}".format(
                incremental_report["incremental_matches_full"],
                comparison["first_inconsistent_station"] or "none",
            )
        )
        print("output: {}".format(os.path.abspath(output_dir)))
    return 0


def main():
    try:
        return run()
    except Exception as exc:
        print("ERROR: {}: {}".format(type(exc).__name__, exc), file=sys.stderr)
        return 1
