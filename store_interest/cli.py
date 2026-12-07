"""本机命令行入口：

    python -m store_interest.cli generate  --config configs/sample_config.json
    python -m store_interest.cli run       --config configs/sample_config.json [--store ID] [--batch ID] [--json]
    python -m store_interest.cli append-events --config ... --session S001 --topic T_FRESH --count 3
    python -m store_interest.cli evidence  --session-id S001 --product-id P-FRESH-003
    python -m store_interest.cli snapshots --session-id S001
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .codes import (
    BIZ_CODES,
    BusinessDiagnostic,
    ConfigError,
    DataNotFoundError,
    EXIT_NOT_FOUND,
    EXIT_USAGE,
)
from .config import DEFAULT_CONFIG_PATH, load_config
from .generator import append_session_events, generate_dataset
from .loader import load_dataset
from .pipeline import PipelineResult, run_pipeline
from . import storage


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="store_interest",
        description="连锁门店会话兴趣推荐求解器（固定种子合成样本 / 全离线 / 可复算）",
    )
    parser.add_argument("--version", action="version", version=f"store-interest {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", default=DEFAULT_CONFIG_PATH, help="样本配置 JSON 路径")
    common.add_argument("--store", default=None, help="覆盖配置中的门店标识")
    common.add_argument("--batch", default=None, help="覆盖配置中的巡检批次标识")
    common.add_argument("--data-dir", default=None, help="覆盖样本数据目录")
    common.add_argument("--db", default=None, help="覆盖 SQLite 数据库路径")
    common.add_argument("--report-dir", default=None, help="覆盖报告输出目录")

    sub.add_parser("generate", parents=[common], help="按固定种子生成整套样本数据与真值标注")

    p_run = sub.add_parser("run", parents=[common], help="装载、兴趣计算、召回重排并持久化")
    p_run.add_argument("--json", action="store_true", help="以 JSON 输出完整核对报告")
    p_run.add_argument("--no-db", action="store_true", help="只计算与出报告，不写 SQLite")

    p_append = sub.add_parser("append-events", parents=[common],
                              help="向指定会话追加确定性新事件（验证快照版本演进）")
    p_append.add_argument("--session", required=True, help="会话标识，如 S001")
    p_append.add_argument("--topic", required=True, help="追加事件商品的主主题标识，如 T_FRESH")
    p_append.add_argument("--count", type=int, default=3, help="追加事件条数")

    p_ev = sub.add_parser("evidence", parents=[common], help="查询单个推荐项按贡献降序的证据列表")
    p_ev.add_argument("--session-id", required=True)
    p_ev.add_argument("--product-id", required=True)
    p_ev.add_argument("--version", type=int, default=None, help="快照版本（默认当前版本）")
    p_ev.add_argument("--limit", type=int, default=None)

    p_sn = sub.add_parser("snapshots", parents=[common], help="列出会话快照版本")
    p_sn.add_argument("--session-id", default=None)

    sub.add_parser("positions", parents=[common],
                   help="列出陈列位几何约束清单（层高/眼高/邻接品类/容量/占用）")

    return parser


def _apply_overrides(cfg, args: argparse.Namespace):
    if args.store:
        cfg.store_id = args.store
    if args.batch:
        cfg.batch_id = args.batch
    if getattr(args, "data_dir", None):
        cfg.data_dir = Path(args.data_dir)
        if not cfg.data_dir.is_absolute():
            cfg.data_dir = Path.cwd() / cfg.data_dir
    if getattr(args, "db", None):
        cfg.db_path = Path(args.db)
        if not cfg.db_path.is_absolute():
            cfg.db_path = Path.cwd() / cfg.db_path
    if getattr(args, "report_dir", None):
        cfg.report_dir = Path(args.report_dir)
        if not cfg.report_dir.is_absolute():
            cfg.report_dir = Path.cwd() / cfg.report_dir
    return cfg


def _topic_name(session_report: dict[str, Any], topic_id: str) -> str:
    return session_report.get("topic_names", {}).get(topic_id, topic_id)


def _compress_dominant(sequence: list[dict[str, Any]]) -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = []
    for point in sequence:
        topic = point["dominant_topic"]
        if runs and runs[-1]["topic"] == topic:
            runs[-1]["end_seq"] = point["seq"]
        else:
            runs.append(
                {"topic": topic, "start_seq": point["seq"], "end_seq": point["seq"],
                 "switch_seq": point["seq"] if point["switched"] else None}
            )
    return runs


def render_run_text(result: PipelineResult, report: dict[str, Any]) -> str:
    out: list[str] = []
    bar = "=" * 78
    thin = "-" * 78
    out.append(bar)
    out.append(
        f"会话兴趣推荐求解器 | store={result.cfg.store_id} batch={result.cfg.batch_id} "
        f"seed={result.cfg.seed} config={result.cfg.config_hash} v{__version__}"
    )
    out.append(f"数据目录: {result.cfg.data_dir}")
    out.append(f"SQLite : {result.cfg.db_path}")
    out.append(f"报告文件: {result.report_path}")
    load = report["load"]
    out.append(
        f"装载: 活动商品 {load['products_active']} 个, 陈列位 {load['positions']} 个, "
        f"事件 {load['events_total']} 条, 装载错误 {len(load['load_errors'])} 条"
    )
    if load["load_errors"]:
        for err in load["load_errors"]:
            out.append(f"  [错误条目] {err['code']} record={err['record_id']} | {err['message']}")
    out.append(bar)

    for session_report in report["sessions"]:
        sid = session_report["session_id"]
        interest = session_report["interest"]
        snap = session_report.get("snapshot") or {}
        out.append(
            f"会话 {sid} | 设计师={session_report['designer'] or '-'} "
            f"开始={session_report['start_time'] or '-'} | 事件数={interest['event_count']} "
            f"最大停留={interest['dwell_max_seconds']}s"
        )
        out.append(
            f"快照: {snap.get('snapshot_id')} version=v{snap.get('version')} "
            f"状态={snap.get('status')}"
        )
        out.append(thin)
        out.append("主题兴趣分布（按得分降序）:")
        for row in interest["topic_distribution"]:
            name = _topic_name(session_report, row["topic_id"])
            out.append(
                f"  {row['topic_id']:<9} {name:<8} score={row['score']:8.4f} "
                f"share={row['share'] * 100:6.2f}%"
            )
        out.append("主导主题转移序列（括号为事件序号区间，@ 为切换事件序号）:")
        for run in _compress_dominant(interest["dominant_sequence"]):
            name = _topic_name(session_report, run["topic"])
            span = (
                f"seq {run['start_seq']}"
                if run["start_seq"] == run["end_seq"]
                else f"seq {run['start_seq']}-{run['end_seq']}"
            )
            switch = f"  <<< 主导切换 @事件{run['switch_seq']}" if run["switch_seq"] else ""
            out.append(f"  {span:<14} {run['topic']}({name}){switch}")
        if interest["switch_seqs"]:
            out.append(f"  切换事件序号集合: {interest['switch_seqs']}")
        else:
            out.append("  全程主导主题未发生切换")

        out.append("相邻事件图像余弦边（* 为流内主题边界边，即主题转移桥）:")
        for edge in session_report["edges"]:
            marker = " *" if edge["is_topic_boundary"] else "  "
            pair = edge["event_seq_pair"]
            topics = edge["topic_pair"]
            out.append(
                f"  e{edge['edge_index'] + 1:<2} 事件{pair[0]:>2}->{pair[1]:<2} "
                f"cos={edge['edge_cos']:+.4f} [{topics[0]}->{topics[1]}]{marker}"
            )

        out.append("召回候选去重列表（前 %d，完整来源见报告/DB）:" % result.cfg.solver.recall_top_n)
        for cand in session_report["candidates"][: result.cfg.solver.recall_top_n]:
            sources = cand["sources"]
            edge_refs = sorted({tuple(s["event_seq_pair"]) for s in sources})
            out.append(
                f"  #{cand['rec_rank']:>2} {cand['product_id']} {cand['product_name']} "
                f"[{cand['category']}] score={cand['recall_score']:.4f} "
                f"贡献主题={cand['contributing_topics']} 召回边={edge_refs[:4]}"
                f"{'...' if len(edge_refs) > 4 else ''}"
            )

        out.append("约束重排推荐清单（兴趣×规则可行度综合排序）:")
        if not session_report["recommendations"]:
            out.append("  （无通过全部硬约束的推荐项）")
        for rec in session_report["recommendations"]:
            out.append(
                f"  R{rec['final_rank']:>2} {rec['product_id']} {rec['product_name']} "
                f"-> 陈列位 {rec['assigned_position_id']} "
                f"({rec['position_zone_topic']}/{rec['position_primary_category']}, "
                f"层高{rec['layer_height_cm']:g}cm/眼高{rec['eye_height_cm']:g}cm, "
                f"眼分{rec['eye_score']:.2f}, 余位{rec['remaining_slots']}/"
                f"{rec['capacity_max']})"
            )
            out.append(
                f"       兴趣={rec['interest_score']:.4f}(norm {rec['interest_norm']:.3f}) "
                f"可行度={rec['feasibility_score']:.3f} 综合={rec['final_score']:.4f} "
                f"动作={rec['action']}"
            )
            out.append(f"       排序依据: {rec['rank_basis']}")

        if session_report["excluded"]:
            out.append("被排除候选（规则名 + 冲突对象）:")
            for ex in session_report["excluded"]:
                out.append(
                    f"  X {ex['product_id']} {ex['product_name']} "
                    f"rules={ex['excluded_rules']} objects={ex['conflict_objects']}"
                )
                out.append(f"       {ex['reason_summary']}")
        if session_report["constraint_violation_counts"]:
            out.append(
                "约束检查拦截计数(候选×位配对): "
                + ", ".join(f"{k}={v}" for k, v in session_report["constraint_violation_counts"].items())
            )

        if session_report["recommendations"]:
            top_rec = session_report["recommendations"][0]
            out.append(f"首位推荐 {top_rec['product_id']} 的序列证据（按贡献降序，"
                       f"前 {result.cfg.solver.evidence_limit} 条；完整可用 evidence 子命令查询）:")
            out.append(
                "  rank seq 类型    停留s  停留权重  主题      候选相似 邻边cos 转移贡献  总贡献  标记"
            )
            for ev in top_rec["evidence"][: result.cfg.solver.evidence_limit]:
                flags = []
                if ev["is_dominant_switch"]:
                    flags.append("主导切换")
                if ev["is_transition_entry"]:
                    flags.append("主题转入事件")
                if ev["is_stream_boundary"]:
                    flags.append("边界边端点")
                out.append(
                    f"  {ev['evidence_rank']:>3} {ev['event_seq']:>3} {ev['event_type']:<6} "
                    f"{ev['dwell_seconds']:>6.0f} {ev['dwell_weight']:>8.4f} "
                    f"{ev['topic_id']:<9} {ev['similarity']:>8.4f} "
                    f"{ev['incident_edge_cos']:>8.4f} {ev['transition_contribution']:>8.4f} "
                    f"{ev['contribution']:>8.4f}  {','.join(flags)}"
                )
            out.append(
                f"  查询任一推荐项完整证据: python -m store_interest.cli evidence "
                f"--config {result.cfg.config_path} --session-id {sid} "
                f"--product-id <PRODUCT_ID>"
            )
        out.append(bar)
    return "\n".join(out)


def _cmd_generate(args: argparse.Namespace) -> int:
    cfg = load_config(
        args.config, store_id=args.store, batch_id=args.batch,
        data_dir=args.data_dir, db_path=args.db, report_dir=args.report_dir,
    )
    _apply_overrides(cfg, args)
    payloads = generate_dataset(cfg)
    gt = payloads["ground_truth.json"]
    print(f"[generate] 种子={cfg.seed} 门店={cfg.store_id} 批次={cfg.batch_id}")
    print(f"[generate] 样本目录: {cfg.data_dir}")
    for name in ["products.json", "positions.json", "events.json", "sessions.json",
                 "ground_truth.json", "manifest.json"]:
        print(f"  - {name}")
    for sid, session_gt in gt["sessions"].items():
        print(
            f"  会话 {sid}: 计划切换序号={session_gt['planned_switch_seqs']} "
            f"真实主导切换序号={session_gt['true_switch_seqs']} "
            f"主导序列="
            + ">".join(
                f"#{p['seq']}:{p['dominant_topic'].replace('T_', '')}"
                + ("!" if p["switched"] else "")
                for p in session_gt["true_dominant_sequence"]
            )
        )
    return 0


def _cmd_append(args: argparse.Namespace) -> int:
    cfg = load_config(args.config, store_id=args.store, batch_id=args.batch,
                      data_dir=args.data_dir, db_path=args.db, report_dir=args.report_dir)
    _apply_overrides(cfg, args)
    appended = append_session_events(
        cfg.data_dir, args.session, args.topic, args.count, seed=cfg.seed
    )
    print(f"[append-events] 会话 {args.session} 追加 {len(appended)} 条事件:")
    for event in appended:
        print(f"  seq={event['seq']} {event['event_id']} product={event['product_id']} "
              f"type={event['event_type']} dwell={event['dwell_seconds']}s at={event['timestamp']}")
    print("重新执行 run 即可生成新版本快照（旧版本保留）。")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    cfg = load_config(args.config, store_id=args.store, batch_id=args.batch,
                      data_dir=args.data_dir, db_path=args.db, report_dir=args.report_dir)
    _apply_overrides(cfg, args)
    required = ["products.json", "positions.json", "events.json"]
    if not all((cfg.data_dir / name).exists() for name in required):
        print(f"[run] 未发现样本数据于 {cfg.data_dir}，先按固定种子生成…")
        generate_dataset(cfg)
    try:
        result = run_pipeline(cfg, persist=not args.no_db)
    except BusinessDiagnostic as exc:
        for diag in exc.diagnostics:
            print(diag.format(), file=sys.stderr)
        print(f"[DIAG] 命中业务码，退出码 {exc.exit_code}；"
              f"码表见 store_interest/codes.py", file=sys.stderr)
        return exc.exit_code

    report = json.loads(result.report_path.read_text(encoding="utf-8"))
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(render_run_text(result, report))
        print(f"[run] 完整核对报告已写入: {result.report_path}")
        if not args.no_db:
            print(f"[run] 快照与明细已写入 SQLite: {cfg.db_path}")
    return 0


def _cmd_evidence(args: argparse.Namespace) -> int:
    cfg = load_config(args.config, store_id=args.store, batch_id=args.batch,
                      data_dir=args.data_dir, db_path=args.db, report_dir=args.report_dir)
    _apply_overrides(cfg, args)
    conn = storage.connect(cfg.db_path)
    try:
        storage.init_schema(conn)
        snap = storage.get_snapshot(
            conn, args.session_id, batch_id=cfg.batch_id, store_id=cfg.store_id,
            version=args.version,
        )
        if snap is None:
            print(
                f"[{BIZ_CODES['E2001_SNAPSHOT_NOT_FOUND']}] "
                f"session={args.session_id} batch={cfg.batch_id} "
                f"version={args.version or 'current'} 无快照",
                file=sys.stderr,
            )
            return EXIT_NOT_FOUND
        rec_rows = storage.fetch_recommendations(conn, snap["snapshot_id"])
        target = next((r for r in rec_rows if r["product_id"] == args.product_id), None)
        if target is None:
            print(
                f"[E2001] 产品 {args.product_id} 不在快照 {snap['snapshot_id']} 的推荐清单中；"
                f"该快照推荐项: {[r['product_id'] for r in rec_rows]}",
                file=sys.stderr,
            )
            return EXIT_NOT_FOUND
        rows = storage.fetch_evidence(conn, snap["snapshot_id"], args.product_id, args.limit)
    finally:
        conn.close()

    print(f"证据列表 | 会话={args.session_id} 产品={args.product_id} "
          f"快照={snap['snapshot_id']} v{snap['version']}")
    print(f"推荐综合分={target['final_score']:.6f} 位置={target['assigned_position_id']} "
          f"排序依据: {target['rank_basis']}")
    print("rank seq 事件ID        类型   停留s  停留权重  主题      相似   邻边cos "
          "转移贡献  贡献   标记/主题域")
    for row in rows:
        flags = []
        if row["is_dominant_switch"]:
            flags.append("主导切换")
        if row["is_transition_entry"]:
            flags.append("主题转入")
        scopes = json.loads(row["topic_scopes_json"] or "[]")
        print(
            f"{row['evidence_rank']:>4} {row['event_seq']:>3} {row['event_id']:<14} "
            f"{row['event_type']:<6} {row['dwell_seconds']:>6.0f} "
            f"{row['dwell_weight']:>8.4f} {row['topic_id']:<9} "
            f"{row['similarity']:>6.3f} {row['incident_edge_cos']:>8.4f} "
            f"{row['transition_contribution']:>8.4f} {row['contribution']:>8.4f} "
            f" {','.join(flags)} scopes={scopes}"
        )
    total = sum(r["contribution"] for r in rows)
    print(f"证据贡献合计(显示范围)={total:.9f}；推荐召回得分={target['interest_score']:.9f}")
    return 0


def _cmd_snapshots(args: argparse.Namespace) -> int:
    cfg = load_config(args.config, store_id=args.store, batch_id=args.batch,
                      data_dir=args.data_dir, db_path=args.db, report_dir=args.report_dir)
    _apply_overrides(cfg, args)
    if not cfg.db_path.exists():
        print(f"[E0002] 数据库不存在: {cfg.db_path}，请先执行 run", file=sys.stderr)
        return EXIT_USAGE
    conn = storage.connect(cfg.db_path)
    try:
        storage.init_schema(conn)
        rows = storage.list_snapshots(
            conn, session_id=args.session_id, batch_id=cfg.batch_id, store_id=cfg.store_id
        )
    finally:
        conn.close()
    if not rows:
        print("没有找到快照。")
        return 0
    print(f"{'snapshot_id':<42} {'session':<8} {'ver':>3} {'cur':>3} {'events':>6} "
          f"{'batch':<22} created_at")
    for row in rows:
        print(
            f"{row['snapshot_id']:<42} {row['session_id']:<8} v{row['version']:<2} "
            f"{row['is_current']:>3} {row['event_count']:>6} {row['batch_id']:<22} "
            f"{row['created_at']}"
        )
    return 0


def _cmd_positions(args: argparse.Namespace) -> int:
    cfg = load_config(args.config, store_id=args.store, batch_id=args.batch,
                      data_dir=args.data_dir, db_path=args.db, report_dir=args.report_dir)
    _apply_overrides(cfg, args)
    dataset = load_dataset(cfg.data_dir, expected_dim=cfg.solver.feature_dim)
    occupancy = dataset.occupancy()
    topic_names = {
        t["topic_id"]: t.get("name", t["topic_id"])
        for t in cfg.generator.get("topic_layout", [])
    }
    print(f"陈列位约束清单 | store={cfg.store_id} | 目录={cfg.data_dir} | 共 {len(dataset.positions)} 位")
    print(f"{'position_id':<16} {'主题区':<10} {'主品类':<10} {'层高cm':>6} {'眼高cm':>6} "
          f"{'容量':>4} {'占用':>4} {'余量':>4}  左右邻接品类")
    for pos in dataset.positions.values():
        used = occupancy.get(pos.position_id, 0)
        adjacent = " / ".join(pos.adjacent_categories) if pos.adjacent_categories else "-"
        print(
            f"{pos.position_id:<16} {pos.zone_topic}({topic_names.get(pos.zone_topic, '')}) "
            f"{pos.primary_category:<10} {pos.layer_height_cm:>6g} {pos.eye_height_cm:>6g} "
            f"{pos.capacity_max:>4} {used:>4} {max(pos.capacity_max - used, 0):>4}  {adjacent}"
        )
    zero = [pid for pid, p in dataset.positions.items() if p.capacity_max == 0]
    if zero:
        print(f"[DIAG] 容量为零陈列位: {zero}（run 将以 E1002 退出码 3 终止）", file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            return _cmd_generate(args)
        if args.command == "run":
            return _cmd_run(args)
        if args.command == "append-events":
            return _cmd_append(args)
        if args.command == "evidence":
            return _cmd_evidence(args)
        if args.command == "snapshots":
            return _cmd_snapshots(args)
        if args.command == "positions":
            return _cmd_positions(args)
    except ConfigError as exc:
        print(f"[E0001_CONFIG_NOT_FOUND] {exc}", file=sys.stderr)
        return EXIT_USAGE
    except DataNotFoundError as exc:
        print(f"[E0002_DATA_NOT_FOUND] {exc}；请先执行: python -m store_interest.cli generate",
              file=sys.stderr)
        return EXIT_USAGE
    except FileNotFoundError as exc:
        print(f"[E0002_DATA_NOT_FOUND] 文件缺失: {exc}", file=sys.stderr)
        return EXIT_USAGE
    return EXIT_USAGE


if __name__ == "__main__":
    raise SystemExit(main())
