"""命令行入口：generate / run / verify / recompute / serve。"""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np

from .catalog import load_catalog
from .engine import load_and_run, run_full, run_incremental
from .generator import build_ground_truth, generate_events, write_inputs


def _dump(payload, out=None):
    text = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
    if out:
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(text)
        print("已写出 %s" % out)
    else:
        print(text)


def cmd_generate(args):
    with open(args.config, "r", encoding="utf-8") as fh:
        config = json.load(fh)
    generated = generate_events(config)
    write_inputs(generated, args.data)
    truth_path = os.path.join(args.data, "ground_truth.json")
    truth = build_ground_truth(args.data, truth_path)
    print("已生成确定性输入到 %s（种子 %s），真值写入 %s，窗口数 %d"
          % (args.data, config["seed"], truth_path, len(truth["windows"])))


def cmd_run(args):
    _dump(load_and_run(args.data), args.out)


def cmd_recompute(args):
    with open(args.changes, "r", encoding="utf-8") as fh:
        changes = json.load(fh)
    catalog, errors, _ = load_catalog(args.data)
    out = run_incremental(catalog, changes.get("sessions", []), changes.get("nodes", []))
    out["load_errors"] = errors
    _dump(out, args.out)


def cmd_verify(args):
    """验收：逐会话核对约束、逐节点占用不超上限且可累加复现、真值一致。"""
    catalog, errors, _ = load_catalog(args.data)
    result = run_full(catalog)
    nodes = {n["node_id"]: n for n in catalog["nodes"]}
    sessions = {s["session_id"]: s for s in catalog["sessions"]}
    failures = []
    for w in result["windows"]:
        win = w["window"]
        link_used = 0
        for m in w["matches"]:
            sess, node = sessions[m["session_id"]], nodes[m["node_id"]]
            link_used += sess["bitrate_kbps"]
            if sess["codec"] not in node["codecs"]:
                failures.append("%s/%s: 编解码不满足" % (win["window_id"], m["session_id"]))
            if sess["encryption_required"] and not node["encryption_supported"]:
                failures.append("%s/%s: 加密要求不满足" % (win["window_id"], m["session_id"]))
        if link_used > win["available_bandwidth_kbps"]:
            failures.append("%s: 链路带宽超限" % win["window_id"])
        for row in w["ledger"]:
            node = nodes[row["node_id"]]
            bitrates = np.array([sessions[sid]["bitrate_kbps"]
                                 for sid in row["matched_sessions"]], dtype=np.int64)
            if int(bitrates.sum()) != row["used_bandwidth_kbps"]:
                failures.append("%s/%s: 带宽账目不可复现" % (win["window_id"], row["node_id"]))
            if int(bitrates.size) != row["session_count"]:
                failures.append("%s/%s: 并发账目不可复现" % (win["window_id"], row["node_id"]))
            if row["used_bandwidth_kbps"] > node["uplink_bandwidth_kbps"]:
                failures.append("%s/%s: 上行带宽超限" % (win["window_id"], row["node_id"]))
            if row["session_count"] > node["max_sessions"]:
                failures.append("%s/%s: 并发超限" % (win["window_id"], row["node_id"]))
    truth_path = os.path.join(args.data, "ground_truth.json")
    if os.path.exists(truth_path):
        with open(truth_path, "r", encoding="utf-8") as fh:
            truth = json.load(fh)
        truth_by_id = {w["window_id"]: w for w in truth["windows"]}
        for w in result["windows"]:
            tw = truth_by_id.get(w["window"]["window_id"])
            if not tw:
                continue
            got = {m["session_id"]: m["node_id"] for m in w["matches"]}
            if got != tw["matches"]:
                failures.append("%s: 匹配状态与真值不一致" % w["window"]["window_id"])
            got_occ = {r["node_id"]: {"session_count": r["session_count"],
                                      "used_bandwidth_kbps": r["used_bandwidth_kbps"]}
                       for r in w["ledger"]}
            if got_occ != tw["node_occupancy"]:
                failures.append("%s: 节点占用与真值不一致" % w["window"]["window_id"])
    summary = {
        "load_error_count": len(errors),
        "check_failures": failures,
        "passed": not failures,
    }
    _dump(summary, args.out)
    sys.exit(0 if not failures else 1)


def cmd_serve(args):
    from .server import create_app
    create_app(args.data).run(host=args.host, port=args.port)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="gsb", description="媒体会话转发匹配与占用诊断")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("generate", help="按固定种子生成确定性输入与真值")
    p.add_argument("--config", default="config/seed_config.json")
    p.add_argument("--data", default="data")
    p.set_defaults(func=cmd_generate)
    p = sub.add_parser("run", help="全量匹配并输出结构化 JSON")
    p.add_argument("--data", default="data")
    p.add_argument("--out", default=None)
    p.set_defaults(func=cmd_run)
    p = sub.add_parser("recompute", help="仅重算受影响窗口并与全量比对")
    p.add_argument("--data", default="data")
    p.add_argument("--changes", required=True, help='JSON: {"sessions":[id],"nodes":[id]}')
    p.add_argument("--out", default=None)
    p.set_defaults(func=cmd_recompute)
    p = sub.add_parser("verify", help="验收校验：约束、账目复现与真值一致性")
    p.add_argument("--data", default="data")
    p.add_argument("--out", default=None)
    p.set_defaults(func=cmd_verify)
    p = sub.add_parser("serve", help="启动占用诊断视图")
    p.add_argument("--data", default="data")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=5000)
    p.set_defaults(func=cmd_serve)
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
