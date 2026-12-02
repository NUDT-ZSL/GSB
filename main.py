#!/usr/bin/env python3
"""CLI entry point for the font-preview stratified sampling analysis."""

import json
import os
import sqlite3
import sys

from font_preview_stats import (
    SnapshotError,
    ValidationError,
    _read_json_file,
    compare_snapshots,
    diagnostics_view,
    estimate_dataset,
    generate_dataset,
    list_snapshots,
    load_logs_and_config,
    read_snapshot,
    save_snapshot,
)


DEFAULT_DB = "font_preview_snapshots.sqlite3"


HELP_TEXT = """
字体预览分层采样统计链路

用法：
  python3 main.py generate --spec SPEC.json --out-dir DIR [选项]
  python3 main.py estimate --logs LOGS --config CONFIG.json [--db DB] [选项]
  python3 main.py snapshots --db DB
  python3 main.py compare --db DB --old VERSION --new VERSION
  python3 main.py diagnose --db DB [--version VERSION | --run-id ID]

generate 选项：
  --seed INT                   覆盖 spec 的固定随机种子
  --config-version TEXT        覆盖配置版本号
  --confidence-level FLOAT     覆盖置信水平
  --zero-sample-layer LAYER    强制该层所有 sampled=false（可重复）
  --all-miss-layer LAYER       强制该层缓存与复用均未命中（可重复）
  --omit-config-layer LAYER    在生成配置中故意省略该层（可重复）

estimate 选项：
  --confidence-level FLOAT     覆盖配置的置信水平
  --config-version TEXT        给快照指定版本号（配置变更重跑时使用）

输出均为 JSON，便于评审留档与逐字段复核。
""".strip()


class CommandLineError(Exception):
    pass


def _parse_options(arguments, value_options, multi_options=()):
    options = {}
    multi_options = set(multi_options)
    index = 0
    while index < len(arguments):
        token = arguments[index]
        if token in ("-h", "--help"):
            options["help"] = True
            index += 1
            continue
        if token in multi_options:
            if index + 1 >= len(arguments):
                raise CommandLineError("参数 %s 缺少值" % token)
            options.setdefault(token, []).append(arguments[index + 1])
            index += 2
            continue
        if token in value_options:
            if index + 1 >= len(arguments):
                raise CommandLineError("参数 %s 缺少值" % token)
            options[token] = arguments[index + 1]
            index += 2
            continue
        raise CommandLineError("未知参数：%s" % token)
    return options


def _require(options, key, description):
    value = options.get(key)
    if value is None or str(value).strip() == "":
        raise CommandLineError("缺少 %s（%s）" % (key, description))
    return value


def _float_option(options, key):
    if key not in options:
        return None
    try:
        return float(options[key])
    except ValueError:
        raise CommandLineError("%s 必须是数值" % key)


def _print_json(value):
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False))


def _command_generate(arguments):
    options = _parse_options(
        arguments,
        {
            "--spec",
            "--out-dir",
            "--seed",
            "--config-version",
            "--confidence-level",
        },
        {
            "--zero-sample-layer",
            "--all-miss-layer",
            "--omit-config-layer",
        },
    )
    if options.get("help"):
        print(HELP_TEXT)
        return 0

    spec_path = _require(options, "--spec", "生成器 spec JSON")
    spec = _read_json_file(spec_path)
    if not isinstance(spec, dict):
        raise CommandLineError("spec 顶层必须是 JSON 对象")

    if "--seed" in options:
        try:
            spec["seed"] = int(options["--seed"])
        except ValueError:
            raise CommandLineError("--seed 必须是整数")
    if "--config-version" in options:
        spec["config_version"] = options["--config-version"]
    if "--confidence-level" in options:
        spec["confidence_level"] = _float_option(options, "--confidence-level")

    mappings = {
        "--zero-sample-layer": "zero_sample_layers",
        "--all-miss-layer": "all_miss_layers",
        "--omit-config-layer": "omit_config_layers",
    }
    for option_name, spec_name in mappings.items():
        if option_name in options:
            existing = list(spec.get(spec_name, []))
            for value in options[option_name]:
                if value not in existing:
                    existing.append(value)
            spec[spec_name] = existing

    out_dir = options.get("--out-dir")
    if out_dir is None:
        out_dir = "samples/generated"
    summary = generate_dataset(spec, out_dir)
    summary["ok"] = True
    _print_json(summary)
    return 0


def _command_estimate(arguments):
    options = _parse_options(
        arguments,
        {
            "--logs",
            "--config",
            "--db",
            "--confidence-level",
            "--config-version",
        },
    )
    if options.get("help"):
        print(HELP_TEXT)
        return 0

    logs_path = _require(options, "--logs", "JSONL/JSON 日志")
    config_path = _require(options, "--config", "采样率配置 JSON")
    db_path = options.get("--db", DEFAULT_DB)
    confidence = _float_option(options, "--confidence-level")
    version_override = options.get("--config-version")

    rows, config, _ = load_logs_and_config(logs_path, config_path)
    result = estimate_dataset(
        rows,
        config,
        confidence_level=confidence,
        config_version=version_override,
    )
    result["input_summary"]["source"] = {
        "logs_path": os.path.abspath(logs_path),
        "config_path": os.path.abspath(config_path),
    }
    config_for_snapshot = dict(config)
    if version_override is not None:
        config_for_snapshot = dict(config)
        config_for_snapshot["config_version"] = version_override
    run_id = save_snapshot(db_path, result, config_for_snapshot)
    result["snapshot"] = {
        "database": db_path,
        "run_id": run_id,
        "config_version": result["config_version"],
    }
    result["ok"] = True
    _print_json(result)
    return 0


def _snapshot_conclusions(snapshot):
    return {
        sli: {
            "verdict": item["verdict"],
            "point_estimate": item["point_estimate"],
            "ci_low": item["confidence_interval"]["lower"],
            "ci_high": item["confidence_interval"]["upper"],
            "threshold": item["threshold"],
        }
        for sli, item in snapshot["slis"].items()
    }


def _command_snapshots(arguments):
    options = _parse_options(arguments, {"--db", "--version"})
    if options.get("help"):
        print(HELP_TEXT)
        return 0
    db_path = options.get("--db", DEFAULT_DB)
    versions = list_snapshots(db_path, options.get("--version"))
    for item in versions:
        snapshot = read_snapshot(db_path, run_id=item["run_id"])
        item["conclusions"] = _snapshot_conclusions(snapshot)
    _print_json({"ok": True, "snapshots": versions})
    return 0


def _command_compare(arguments):
    options = _parse_options(
        arguments,
        {"--db", "--old", "--new", "--old-version", "--new-version"},
    )
    if options.get("help"):
        print(HELP_TEXT)
        return 0
    db_path = options.get("--db", DEFAULT_DB)
    old_version = options.get("--old", options.get("--old-version"))
    new_version = options.get("--new", options.get("--new-version"))
    if old_version is None or new_version is None:
        raise CommandLineError("compare 需要 --old 与 --new（或各自 -version 形式）")
    comparison = compare_snapshots(db_path, old_version, new_version)
    comparison["ok"] = True
    _print_json(comparison)
    return 0


def _command_diagnose(arguments):
    options = _parse_options(arguments, {"--db", "--version", "--run-id"})
    if options.get("help"):
        print(HELP_TEXT)
        return 0
    db_path = options.get("--db", DEFAULT_DB)
    run_id = None
    if "--run-id" in options:
        try:
            run_id = int(options["--run-id"])
        except ValueError:
            raise CommandLineError("--run-id 必须是整数")
    view = diagnostics_view(
        db_path,
        config_version=options.get("--version"),
        run_id=run_id,
    )
    view["ok"] = True
    _print_json(view)
    return 0


COMMANDS = {
    "generate": _command_generate,
    "estimate": _command_estimate,
    "snapshots": _command_snapshots,
    "compare": _command_compare,
    "diagnose": _command_diagnose,
}


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(HELP_TEXT)
        return 0

    command = argv[0]
    handler = COMMANDS.get(command)
    if handler is None:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": {
                        "code": "E_COMMAND",
                        "message": "未知命令：%s" % command,
                    },
                },
                ensure_ascii=False,
            )
        )
        return 2

    try:
        return handler(argv[1:])
    except ValidationError as exc:
        _print_json({"ok": False, "error": exc.as_dict()})
        return 2
    except (CommandLineError, SnapshotError, OSError, sqlite3.Error) as exc:
        _print_json(
            {
                "ok": False,
                "error": {
                    "code": "E_RUNTIME",
                    "message": str(exc),
                },
            }
        )
        return 2
if __name__ == "__main__":
    raise SystemExit(main())
