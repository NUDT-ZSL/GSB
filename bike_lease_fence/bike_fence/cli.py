"""本地运行入口：生成/加载事件流 → 状态机与令牌裁决 → SQLite → 独立审计 → 报告。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import DEFAULT_SEED
from .audit import AuditReport, run_audit
from .engine import EngineResult, run_engine
from .generator import generate_stream
from .model import ScenarioBundle
from .report import acceptance_checks, build_audit_report, build_dispatch_report
from .storage import Storage

PROJECT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB = PROJECT_DIR / "data" / "bike_fence.db"
DEFAULT_STREAM = PROJECT_DIR / "data" / "stream.json"
DEFAULT_REPORT_DIR = PROJECT_DIR / "reports"


def execute_pipeline(
    bundle: ScenarioBundle,
    db_path: str | Path,
    report_dir: str | Path,
    write_reports: bool = True,
) -> tuple[EngineResult, AuditReport, list[dict[str, Any]]]:
    result = run_engine(bundle)
    storage = Storage(db_path)
    try:
        storage.init_schema()
        storage.persist(bundle, result)
        audit = run_audit(bundle, storage)
        storage.save_audit(audit)
    finally:
        storage.close()
    checks = acceptance_checks(bundle, result, audit)
    if write_reports:
        report_path = Path(report_dir)
        report_path.mkdir(parents=True, exist_ok=True)
        (report_path / "dispatch_report.md").write_text(
            build_dispatch_report(bundle, result, audit), encoding="utf-8"
        )
        (report_path / "audit_report.md").write_text(
            build_audit_report(audit, bundle, result), encoding="utf-8"
        )
    return result, audit, checks


def _print_summary(
    bundle: ScenarioBundle,
    result: EngineResult,
    audit: AuditReport,
    checks: list[dict[str, Any]],
    db_path: Path,
    report_dir: Path,
    stream_path: Path | None,
) -> int:
    anchors = bundle.meta.get("anchors", {})
    print("=" * 72)
    print("公共自行车站点租约主属协调 / 栅栏令牌系统")
    print("=" * 72)
    print(f"种子 seed={bundle.seed}  事件={len(bundle.events)}  "
          f"声明={len(bundle.declarations)}  站点={len(bundle.site_ids())}")
    print(f"请求裁决={len(result.adjudications)}  "
          f"放行={sum(1 for a in result.adjudications if a['verdict'] == 'ALLOW')}  "
          f"拒绝={sum(1 for a in result.adjudications if a['verdict'] == 'REJECT')}  "
          f"移交={len(result.handovers)}")
    print("-" * 72)
    for check in checks:
        mark = "[PASS]" if check["passed"] else "[FAIL]"
        print(f"{mark} {check['id']} {check['title']}")
        print(f"       {check['detail']}")
    print("-" * 72)
    stale_seq = anchors.get("s02_stale_write")
    anchor_seq = anchors.get("s02_new_anchor_write")
    cross_seq = anchors.get("s02_first_crossing")
    adj = result.adjudication_by_seq()
    if stale_seq and anchor_seq:
        stale = adj[stale_seq]
        anchor_event = next(e for e in bundle.events if e.seq == anchor_seq)
        print("核心争议 S02：")
        print(f"  新主锚点请求 #{anchor_seq} 写入车辆数 "
              f"{anchor_event.payload['bike_count']}（令牌 "
              f"{adj[anchor_seq]['carried_token']}，放行）")
        print(f"  旧主迟写请求 #{stale_seq} 携带令牌 "
              f"{stale['carried_token']} < 当前令牌 {stale['current_token']} "
              f"→ {stale['verdict']}/{stale['reason_code']}；"
              f"裁决后车辆数保持 {stale['count_after']}")
        if cross_seq:
            cross = adj[cross_seq]
            print(f"  首个越界放行请求 #{cross_seq} 携带令牌 "
                  f"{cross['carried_token']} == 当前令牌 "
                  f"{cross['current_token']} → {cross['verdict']}")
    print("-" * 72)
    print(f"独立审计：{audit.summary.get('audit_status')}  "
          f"偏差={audit.summary.get('finding_count')}  "
          f"单调性={audit.summary.get('monotonicity_pass')}")
    print(f"SQLite 库：{db_path}")
    print(f"复盘报告：{Path(report_dir) / 'dispatch_report.md'}")
    print(f"核对报告：{Path(report_dir) / 'audit_report.md'}")
    if stream_path is not None:
        print(f"事件流样本（可重放）：{stream_path}")
    print("=" * 72)
    return 0 if audit.ok and all(c["passed"] for c in checks) else 1


def _cmd_run(args: argparse.Namespace) -> int:
    bundle = generate_stream(args.seed)
    db_path = Path(args.db or DEFAULT_DB)
    report_dir = Path(args.report_dir or DEFAULT_REPORT_DIR)
    stream_path = Path(args.stream or DEFAULT_STREAM)
    stream_path.parent.mkdir(parents=True, exist_ok=True)
    bundle.write_json(str(stream_path))
    result, audit, checks = execute_pipeline(bundle, db_path, report_dir)
    return _print_summary(
        bundle, result, audit, checks, db_path, report_dir, stream_path
    )


def _cmd_replay(args: argparse.Namespace) -> int:
    stream_path = Path(args.stream)
    bundle = ScenarioBundle.read_json(str(stream_path))
    db_path = Path(args.db or DEFAULT_DB)
    report_dir = Path(args.report_dir or DEFAULT_REPORT_DIR)
    result, audit, checks = execute_pipeline(bundle, db_path, report_dir)
    return _print_summary(
        bundle, result, audit, checks, db_path, report_dir, stream_path
    )


def _cmd_generate(args: argparse.Namespace) -> int:
    bundle = generate_stream(args.seed)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    bundle.write_json(str(out))
    print(f"已生成种子 {bundle.seed} 的事件流：{out}")
    print(f"事件 {len(bundle.events)} 条，声明 {len(bundle.declarations)} 条")
    return 0


def _print_query_table(title: str, headers: list[str], rows: list[list[Any]]) -> None:
    print(f"\n### {title}")
    if not rows:
        print("  （无记录）")
        return
    str_rows = [[("" if value is None else str(value)) for value in row] for row in rows]
    widths = [len(h) for h in headers]
    for row in str_rows:
        for i, value in enumerate(row):
            widths[i] = max(widths[i], min(len(value), 60))
    header_line = "  ".join(h.ljust(widths[i]) for i, h in enumerate(headers))
    print(header_line)
    print("  " + "  ".join("-" * widths[i] for i in range(len(headers))))
    for row in str_rows:
        cells = []
        for i, value in enumerate(row):
            text = value if len(value) <= 60 else value[:57] + "..."
            cells.append(text.ljust(widths[i]))
        print("  " + "  ".join(cells))


def _cmd_query(args: argparse.Namespace) -> int:
    db_path = Path(args.db)
    if not db_path.exists():
        print(f"数据库不存在：{db_path}；请先运行 run/replay。", file=sys.stderr)
        return 2
    storage = Storage(db_path)
    try:
        sections = args.section
        site = args.site
        site_ids = [r["site_id"] for r in storage.query(
            "SELECT DISTINCT site_id FROM ownership_version ORDER BY site_id")]
        if sections in ("all", "ownership"):
            for sid in ([site] if site else site_ids):
                versions = storage.ownership_versions(sid)
                _print_query_table(
                    f"归属版本 {sid}",
                    ["版本", "终端", "令牌", "授予", "到期", "失效", "移交来源", "原因"],
                    [[v["version"], v["terminal_id"], v["latest_token"],
                      v["granted_at"], v["expires_at"],
                      v["superseded_at"] if v["superseded_at"] is not None else "在任",
                      v["handover_from"] or "-", v["handover_reason"]]
                     for v in versions],
                )
        if sections in ("all", "handovers"):
            for h in storage.handovers(site):
                _print_query_table(
                    f"移交 {h['site_id']} v{h['version']} @t{h['time']}",
                    ["旧主", "旧令牌", "BARRIER", "新主", "新令牌", "原因",
                     "在途被拦", "随新主生效"],
                    [[h["from_terminal"], h["from_token"], h["barrier_token"],
                      h["to_terminal"], h["to_token"], h["reason"],
                      ",".join(str(b["request_seq"]) for b in
                               json.loads(h["inflight_blocked"])) or "-",
                      ",".join(str(e["request_seq"]) for e in
                               json.loads(h["effective_after"])) or "-"]],
                )
        if sections in ("all", "tokens"):
            rows = storage.token_sequence(site) if site else storage.query(
                "SELECT * FROM token_ledger ORDER BY site_id, ledger_order")
            if args.terminal:
                rows = [r for r in rows if r["holder_terminal"] == args.terminal]
            _print_query_table(
                "令牌台账",
                ["站点", "序", "令牌", "类型", "持有者", "时刻", "事件序号"],
                [[r["site_id"], r["ledger_order"], r["token"], r["kind"],
                  r["holder_terminal"] or "-", r["time"],
                  r["event_seq"] if r["event_seq"] is not None else "-"]
                 for r in rows],
            )
        if sections in ("all", "rejected"):
            rejected = storage.rejected(site)
            if args.terminal:
                rejected = [r for r in rejected
                            if r["old_owner_terminal"] == args.terminal]
            _print_query_table(
                "被栅栏拒绝清单",
                ["请求#", "站点", "时刻", "旧主终端", "携带令牌", "当前主属",
                 "当前令牌", "原因"],
                [[r["request_seq"], r["site_id"], r["time"],
                  r["old_owner_terminal"], r["carried_token"],
                  r["current_owner"] or "无主",
                  r["current_token"] if r["current_token"] is not None else "-",
                  r["reason_code"]] for r in rejected],
            )
        if sections in ("all", "trace"):
            trace = storage.trace(site or "S02", args.terminal) if site else storage.query(
                "SELECT * FROM terminal_trace ORDER BY site_id, time, id")
            _print_query_table(
                "终端轨迹",
                ["站点", "终端", "时刻", "事件#", "类", "迁移", "状态", "令牌"],
                [[t["site_id"], t["terminal_id"], t["time"],
                  t["event_seq"] if t["event_seq"] is not None else "timer",
                  t["trace_kind"], t["transition"],
                  f"{t['from_state']}->{t['to_state']}",
                  t["token"] if t["token"] is not None else "-"]
                 for t in trace],
            )
        if sections == "audit":
            summary = storage.audit_summary()
            _print_query_table("审计汇总", ["键", "值"], list(summary.items()))
            findings = storage.audit_findings()
            _print_query_table(
                "审计偏差",
                ["站点", "范围", "定位", "来源", "说明"],
                [[f["site_id"] or "-", f["scope"], f["ref_key"], f["source"],
                  f["message"]] for f in findings],
            )
    finally:
        storage.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bike_fence",
        description="公共自行车站点租约主属协调与栅栏令牌核对（标准库 + SQLite）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="固定种子生成并执行完整流水线")
    p_run.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p_run.add_argument("--db", default=None, help=f"SQLite 路径（默认 {DEFAULT_DB}）")
    p_run.add_argument("--report-dir", default=None)
    p_run.add_argument("--stream", default=None, help="事件流 JSON 写出路径")
    p_run.set_defaults(func=_cmd_run)

    p_replay = sub.add_parser("replay", help="重放已生成的事件流 JSON")
    p_replay.add_argument("--stream", required=True)
    p_replay.add_argument("--db", default=None)
    p_replay.add_argument("--report-dir", default=None)
    p_replay.set_defaults(func=_cmd_replay)

    p_gen = sub.add_parser("generate", help="仅生成事件流 JSON")
    p_gen.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p_gen.add_argument("--out", required=True)
    p_gen.set_defaults(func=_cmd_generate)

    p_query = sub.add_parser("query", help="查询 SQLite 中的复盘产物")
    p_query.add_argument("--db", default=str(DEFAULT_DB))
    p_query.add_argument("--site", default=None)
    p_query.add_argument("--terminal", default=None)
    p_query.add_argument(
        "--section",
        choices=["all", "ownership", "handovers", "tokens", "rejected",
                 "trace", "audit"],
        default="all",
    )
    p_query.set_defaults(func=_cmd_query)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
