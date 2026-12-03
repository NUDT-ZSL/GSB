"""命令行入口与交互式本地演示 REPL。

子命令：
    import   把样本快照整体导入 sqlite（可连续导入 v1/v2 形成版本序列）
    analyze  对学员 + 目标职位执行完整分析（文本报告或 JSON）
    compare  两个快照（两个样本目录或库中两个版本）的版本对比与归因
    inspect  查看职位/技能/依赖图/降权清单/快照列表
    demo     交互式演示：路径、逐技能证据与置信度因子、阈值切换、版本对比
    selftest 运行内置 unittest 验收套件

异常输入（未知职位 E_UNKNOWN_JOB=2、学员技能不在图中 E_UNKNOWN_SKILL=3、
成环不可打破 E_CYCLE_UNBREAKABLE=4 等）输出结构化业务错误并以对应整数退出码返回，
且不写出结果文件。
"""

from __future__ import annotations

import argparse
import json
import sys
import unittest
from pathlib import Path

from . import render
from .database import import_snapshot, list_snapshots, load_snapshot_from_db
from .engine import analyze_snapshot
from .errors import DataInvalidError, ExitCode, KernelError, UnknownJobError
from .model import load_snapshot, load_student, parse_student_spec
from .versiondiff import compare_versions

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SAMPLES = PROJECT_ROOT / "samples" / "v1"
DEFAULT_STUDENT = PROJECT_ROOT / "samples" / "student" / "student_demo.json"
DEFAULT_DB = PROJECT_ROOT / "var" / "skillpath.db"
DEFAULT_JOB = "JOB_DA"


def _load_student_arg(args, data):
    if getattr(args, "student_spec", None):
        return parse_student_spec(args.student_spec, data)
    student_file = getattr(args, "student", None) or DEFAULT_STUDENT
    return load_student(student_file, data)


def _load_data_args(args):
    """按命令参数加载快照数据：优先 --samples 目录，其次 --db 中的快照。"""
    samples = getattr(args, "samples", None)
    if samples:
        return load_snapshot(samples)
    db_path = getattr(args, "db", None) or str(DEFAULT_DB)
    seq = getattr(args, "seq", None)
    snapshot_id = getattr(args, "snapshot_id", None)
    if getattr(args, "db", None):
        return load_snapshot_from_db(db_path, seq=seq, snapshot_id=snapshot_id)
    # 未指定任何数据源时，开箱即用地分析仓库内固定 v1 样本。
    return load_snapshot(DEFAULT_SAMPLES)


def _write_json(path: str | None, payload: dict) -> None:
    if path:
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(out.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(out)


def cmd_import(args) -> int:
    data = load_snapshot(args.samples)
    record = import_snapshot(args.db or str(DEFAULT_DB), data)
    if args.json:
        print(json.dumps({"ok": True, "import": record}, ensure_ascii=False, indent=2))
    else:
        print(f"已导入快照 {record['snapshot_id']}（{record['version_label']}）"
              f"→ {args.db or DEFAULT_DB}")
        print(f"  seq={record['seq']} sha256={record['content_sha256'][:16]}…")
        print(f"  计数：{json.dumps(record['counts'], ensure_ascii=False)}")
        gr = record["graph_report"]
        if gr["cycles"]:
            print(f"  依赖环：{gr['cycle_count']} 个；"
                  f"破环停用边：{[b['edge_id'] for b in gr['broken_edges']]}")
            for cycle in gr["cycles"]:
                print(f"    环路成员：{' → '.join(cycle['members'])}")
        else:
            print("  依赖图无环。")
    return ExitCode.OK


def cmd_analyze(args) -> int:
    data = _load_data_args(args)
    student = _load_student_arg(args, data)
    threshold = args.threshold
    result = analyze_snapshot(data, student, args.job or DEFAULT_JOB, threshold)
    payload = result.to_dict()
    _write_json(args.out, payload)
    if args.format == "json":
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        text = render.render_full_report(payload)
        if args.brief:
            analysis = payload["analysis"]
            sections = render.render_graph_section(analysis["graph"])
            sections += [""] + render.render_path_overview(analysis["path"])
            text = "\n".join(sections)
        print(text)
        if args.out:
            print(f"\n[结构化结果已写入] {args.out}", file=sys.stderr)
    return ExitCode.OK


def _load_compare_sides(args):
    if args.old and args.new:
        return load_snapshot(args.old), load_snapshot(args.new)
    db_path = args.db or str(DEFAULT_DB)
    snaps = list_snapshots(db_path)
    if args.from_seq and args.to_seq:
        old = load_snapshot_from_db(db_path, seq=args.from_seq)
        new = load_snapshot_from_db(db_path, seq=args.to_seq)
        return old, new
    if len(snaps) < 2:
        from .errors import SnapshotMissingError
        raise SnapshotMissingError(
            "对比需要库中至少两个版本快照；请先用 `import` 分别导入 samples/v1 与 samples/v2。",
            {"db_path": db_path, "snapshots": snaps},
        )
    old = load_snapshot_from_db(db_path, seq=snaps[-2]["seq"])
    new = load_snapshot_from_db(db_path, seq=snaps[-1]["seq"])
    return old, new


def cmd_compare(args) -> int:
    old_data, new_data = _load_compare_sides(args)
    student = _load_student_arg(args, new_data)
    payload = compare_versions(old_data, new_data, student, args.job or DEFAULT_JOB,
                              args.threshold)
    _write_json(args.out, payload)
    if args.format == "json":
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(render.render_compare(payload))
        if args.out:
            print(f"\n[对比结果已写入] {args.out}", file=sys.stderr)
    return ExitCode.OK


def cmd_inspect(args) -> int:
    if args.what == "snapshots":
        snaps = list_snapshots(args.db or str(DEFAULT_DB))
        print(json.dumps(snaps, ensure_ascii=False, indent=2) if args.json
              else "\n".join(f"#{s['seq']} {s['snapshot_id']} {s['version_label']} "
                             f"current={s['is_current']} {s['imported_at']}" for s in snaps))
        return ExitCode.OK
    if args.samples:
        data = load_snapshot(args.samples)
    elif args.db:
        data = load_snapshot_from_db(args.db)
    else:
        data = load_snapshot(DEFAULT_SAMPLES)
    if args.what == "jobs":
        for job in data.jobs:
            print(f"{job.id}\t{job.name}\t{job.family}")
    elif args.what == "skills":
        for skill in data.skills:
            print(f"{skill.id}\t{skill.name}\t{skill.category}")
    elif args.what == "graph":
        from .graph import build_graph
        gr = build_graph(data.skill_ids, data.dep_edges, data.config)
        print("\n".join(render.render_graph_section(gr.to_dict())))
        print("\n全部依赖边（原始，含被停用边）：")
        for e in data.dep_edges:
            active = e.id in gr.dag.active_ids
            print(f"  {e.id} {e.prerequisite} → {e.successor} [{e.source}] "
                  f"{'DAG活跃' if active else '破环停用'}")
    elif args.what == "downgrades":
        from .demand import build_demand_matrix
        matrix = build_demand_matrix(data)
        print("\n".join(render.render_downgrade_section(matrix.to_dict())))
    return ExitCode.OK


def cmd_selftest(args) -> int:
    tests_dir = PROJECT_ROOT / "tests"
    loader = unittest.TestLoader()
    suite = loader.discover(str(tests_dir), pattern="test_*.py")
    result = unittest.TextTestRunner(verbosity=args.verbosity).run(suite)
    return 0 if result.wasSuccessful() else ExitCode.INTERNAL


class DemoSession:
    """交互式演示会话状态。"""

    def __init__(self, data, student, job_id, threshold):
        self.data = data
        self.student = student
        self.job_id = job_id
        self.threshold = threshold
        self.result = analyze_snapshot(data, student, job_id, threshold)
        self.last_diff = None

    def rerun(self) -> None:
        self.result = analyze_snapshot(self.data, self.student, self.job_id, self.threshold)

    def analysis_dict(self) -> dict:
        return self.result.to_dict()

    def resolve_item(self, token: str):
        items = self.result.plan.items
        if token.isdigit():
            pos = int(token)
            for item in items:
                if item.position == pos:
                    return item
        for item in items:
            if item.skill_id == token or item.skill_id.lower() == token.lower():
                return item
        return None

    def handle(self, raw_line: str) -> str:
        line = raw_line.strip()
        if not line or line.startswith("#"):
            return ""
        parts = line.split()
        cmd = parts[0].lower()
        arg = parts[1] if len(parts) > 1 else ""
        analysis = self.analysis_dict()["analysis"]

        if cmd in ("quit", "exit", "q"):
            return "__QUIT__"
        if cmd in ("help", "?"):
            return HELP_TEXT
        if cmd == "path":
            return "\n".join(render.render_path_overview(analysis["path"]))
        if cmd == "gaps":
            return "\n".join(render.render_gaps_section(analysis["gaps"]))
        if cmd == "graph":
            return "\n".join(render.render_graph_section(analysis["graph"]))
        if cmd == "downgrades":
            return "\n".join(render.render_downgrade_section(analysis["demand_matrix"]))
        if cmd == "evidence":
            if not arg:
                return "\n".join(render.render_item_detail(it.to_dict())
                                 for it in self.result.plan.items)
            item = self.resolve_item(arg)
            if item is None:
                raise KernelError(f"路径中找不到技能/位置：{arg}",
                                  {"available": [f"{i.position}:{i.skill_id}" for i in self.result.plan.items]})
            return "\n".join(render.render_item_detail(item.to_dict()))
        if cmd == "confidence":
            if not arg:
                rows = [[it.position, it.skill_id, f"{it.confidence.score:.4f}",
                         "需人工复核" if it.confidence.needs_review else "达标"]
                        for it in self.result.plan.items]
                return render._table(["位置", "技能", "置信度", "标记"], rows)
            item = self.resolve_item(arg)
            if item is None:
                raise KernelError(f"路径中找不到技能/位置：{arg}", {})
            flag_label = "需人工复核" if item.confidence.needs_review else "置信度达标"
            out = [f"{item.skill_id} {item.skill_name} 置信度 {item.confidence.score:.4f}"
                   f"（阈值 {self.threshold}）→ {flag_label}"]
            for f in item.confidence.factors:
                out.append(f"  {f.label}: 值={f.value:.4f} 权重={f.weight:.2f} "
                           f"加权={f.weighted_score:.4f} 拉低={f.shortfall:.4f}")
            out += [f"  ! {r}" for r in item.confidence.review_reasons]
            return "\n".join(out)
        if cmd == "review":
            flagged = [it for it in self.result.plan.items if it.confidence.needs_review]
            if not flagged:
                return f"当前阈值 {self.threshold} 下没有需要人工复核的推荐技能。"
            out = [f"阈值 {self.threshold} 下需人工复核 {len(flagged)} 项："]
            for it in flagged:
                out.append(f"\n第 {it.position} 位 {it.skill_id} {it.skill_name} "
                           f"置信度 {it.confidence.score:.4f}")
                out += [f"  - {reason}" for reason in it.confidence.review_reasons]
            return "\n".join(out)
        if cmd == "threshold":
            try:
                self.threshold = float(arg)
                if not 0.0 <= self.threshold <= 1.0:
                    raise ValueError
            except ValueError:
                raise DataInvalidError(f"阈值必须是 0..1 的数字，收到 {arg!r}", {"arg": arg})
            self.rerun()
            return f"已将置信度阈值切换为 {self.threshold} 并重算：\n" + \
                "\n".join(render.render_path_overview(self.analysis_dict()["analysis"]["path"]))
        if cmd == "job":
            if not arg:
                return "当前职位：" + self.job_id
            if arg not in self.data.job_ids:
                raise UnknownJobError(
                    f"未知职位标识：{arg}",
                    {"job_id": arg, "known_jobs": self.data.job_ids},
                )
            self.job_id = arg
            self.rerun()
            return f"已切换目标职位为 {arg} {self.data.job_name(arg)} 并重算路径。\n" + \
                "\n".join(render.render_path_overview(self.analysis_dict()["analysis"]["path"]))
        if cmd == "student-spec":
            self.student = parse_student_spec(arg, self.data)
            self.rerun()
            return f"已切换学员清单：{arg}\n" + \
                "\n".join(render.render_path_overview(self.analysis_dict()["analysis"]["path"]))
        if cmd == "jobs":
            return "\n".join(f"{j.id}\t{j.name}" for j in self.data.jobs)
        if cmd == "skills":
            return "\n".join(f"{s.id}\t{s.name}" for s in self.data.skills)
        if cmd == "diff":
            old_dir = arg or str(PROJECT_ROOT / "samples" / "v1")
            new_dir = parts[2] if len(parts) > 2 else str(PROJECT_ROOT / "samples" / "v2")
            old_data = load_snapshot(old_dir)
            new_data = load_snapshot(new_dir)
            self.last_diff = compare_versions(old_data, new_data, self.student,
                                               self.job_id, self.threshold)
            return render.render_compare(self.last_diff)
        if cmd == "diff-reasons":
            if self.last_diff is None:
                return "尚未运行 diff；请先执行 `diff [旧目录] [新目录]`。"
            c = self.last_diff["comparison"]
            out = ["版本变化归因摘要："]
            for e in c["recommendation_diff"]["added_recommendations"]:
                refs = "、".join(r["change_id"] for r in e["causal_edge_changes"])
                out.append(f"  + 新增 {e['skill_id']} ← 边变化 {refs}")
            for e in c["recommendation_diff"]["removed_recommendations"]:
                refs = "、".join(r["change_id"] for r in e["causal_edge_changes"])
                out.append(f"  - 退出 {e['skill_id']}（{e['cause_type']}）← 边变化 {refs}")
            for o in c["recommendation_diff"]["order_changes"]:
                refs = "、".join(r["change_id"] for r in o["causal_edge_changes"])
                out.append(f"  ~ 顺序 {o['skill_id']} {o['old_position']}→{o['new_position']} ← 边变化 {refs}")
            return "\n".join(out)
        if cmd == "export-json":
            target = arg or str(PROJECT_ROOT / "artifacts" / "demo_session_result.json")
            _write_json(target, self.analysis_dict())
            return f"当前分析 JSON 已写入 {target}"
        raise KernelError(f"未知命令：{cmd}（输入 help 查看可用命令）", {"command": cmd})


HELP_TEXT = """可用命令：
  path                      查看带前置约束的学习路径序列与置信度标记
  gaps                      查看缺口排序与严重度构成项数值
  graph                     查看依赖环、环路成员与破环边
  downgrades                查看低支持降权清单与降权原因
  evidence [位置|技能ID]     展开某条推荐技能的完整路径证据（不带参数展开全部）
  confidence [位置|技能ID]   查看置信度三因子数值与降分原因
  review                    列出低于阈值、需人工复核的推荐及具体因子
  threshold <0..1>          切换置信度阈值并重算
  job <职位ID>              切换目标职位并重算（未知职位返回业务错误码）
  student-spec <S:level,..> 切换学员技能清单并重算（未知技能返回业务错误码）
  jobs / skills             列出图中职位 / 技能标识
  diff [旧快照目录] [新快照目录]  切换到版本对比视图（默认 samples/v1 vs samples/v2）
  diff-reasons              查看最近一次版本对比的边变化归因摘要
  export-json [路径]         导出当前分析 JSON
  help                      显示本帮助；quit 退出""".strip()


def cmd_demo(args) -> int:
    data = load_snapshot(args.samples) if args.samples else load_snapshot(DEFAULT_SAMPLES)
    job_id = args.job or DEFAULT_JOB
    threshold = args.threshold if args.threshold is not None \
        else data.config.confidence_threshold_default
    student_file = args.student
    student_spec = args.student_spec

    if sys.stdin.isatty() and not args.script and not (args.student or args.student_spec
                                                        or args.job or args.threshold is not None):
        print("交互式演示引导（直接回车使用默认值；任何时候可在 REPL 内用 job/threshold/student-spec 切换）")
        ans = input(f"  目标职位 ID [{DEFAULT_JOB}]：").strip()
        if ans:
            job_id = ans
        ans = input(f"  置信度复核阈值 [0.6]：").strip()
        if ans:
            try:
                threshold = float(ans)
            except ValueError:
                print(f"  阈值无效，沿用 {threshold}")
        ans = input("  学员技能清单 JSON 路径（回车使用内置演示学员；也可稍后用 student-spec）：").strip()
        if ans:
            student_file = ans

    if student_spec:
        student = parse_student_spec(student_spec, data)
    else:
        student = load_student(student_file or str(DEFAULT_STUDENT), data)
    session = DemoSession(data, student, job_id, threshold)
    print("=" * 78)
    print("职业转型路径内核 · 离线交互演示")
    print(f"快照 {data.config.snapshot_id}（{data.config.version_label}）｜"
          f"学员 {student.student_id}｜目标职位 {session.job_id} {data.job_name(session.job_id)}｜"
          f"阈值 {session.threshold}")
    print("输入 help 查看命令；输入 path 查看路径，evidence 1 展开首条证据，diff 查看版本对比。")
    print("=" * 78)

    if args.script:
        for raw in Path(args.script).read_text(encoding="utf-8").splitlines():
            if not raw.strip() or raw.strip().startswith("#"):
                continue
            print(f"\ncareerpath> {raw}")
            try:
                output = session.handle(raw)
            except KernelError as exc:
                print(f"[业务错误 {exc.code} / 退出码 {exc.exit_code}] {exc.message}")
                if exc.details:
                    print(json.dumps(exc.details, ensure_ascii=False, indent=2))
                continue
            if output == "__QUIT__":
                break
            if output:
                print(output)
        return ExitCode.OK

    while True:
        try:
            raw = input("careerpath> ")
        except (EOFError, KeyboardInterrupt):
            print()
            break
        try:
            output = session.handle(raw)
        except KernelError as exc:
            print(f"[业务错误 {exc.code} / 退出码 {exc.exit_code}] {exc.message}")
            if exc.details:
                print(json.dumps(exc.details, ensure_ascii=False, indent=2))
            continue
        if output == "__QUIT__":
            break
        if output:
            print(output)
    return ExitCode.OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m careerpath",
        description="离线技能-职位转型学习路径内核（前置约束路径 / 证据 / 置信度 / 版本对比）",
    )
    parser.add_argument("--debug", action="store_true", help="内部异常打印完整堆栈")
    sub = parser.add_subparsers(dest="command", required=True)

    p_import = sub.add_parser("import", help="导入样本快照到 sqlite")
    p_import.add_argument("--samples", required=True, help="样本快照目录（含 config.json 等）")
    p_import.add_argument("--db", default=str(DEFAULT_DB), help="sqlite 数据库路径")
    p_import.add_argument("--json", action="store_true", help="以 JSON 输出导入记录")
    p_import.set_defaults(func=cmd_import)

    p_analyze = sub.add_parser("analyze", help="分析学员 → 目标职位的学习路径与证据")
    p_analyze.add_argument("--samples", help="样本快照目录（默认 samples/v1）")
    p_analyze.add_argument("--db", help="sqlite 数据库路径（默认 var/skillpath.db）")
    p_analyze.add_argument("--seq", type=int, help="库中快照序号")
    p_analyze.add_argument("--snapshot-id", help="库中快照 ID")
    p_analyze.add_argument("--student", help="学员技能清单 JSON 文件（默认演示学员）")
    p_analyze.add_argument("--student-spec", help='内联学员清单，如 "S_PY:4,S_SQL:2"')
    p_analyze.add_argument("--job", help=f"目标职位 ID（默认 {DEFAULT_JOB}）")
    p_analyze.add_argument("--threshold", type=float, help="置信度复核阈值（默认取样本配置 0.6）")
    p_analyze.add_argument("--format", choices=["text", "json"], default="text")
    p_analyze.add_argument("--brief", action="store_true", help="文本模式只输出图/路径概览")
    p_analyze.add_argument("--out", help="把结构化 JSON 结果写入该文件（先算完再写）")
    p_analyze.set_defaults(func=cmd_analyze)

    p_compare = sub.add_parser("compare", help="两个版本快照的推荐差异与边变化归因")
    p_compare.add_argument("--old", help="旧版本样本目录")
    p_compare.add_argument("--new", help="新版本样本目录")
    p_compare.add_argument("--db", help="sqlite 数据库路径（对比库中最近两个快照）")
    p_compare.add_argument("--from-seq", type=int, dest="from_seq")
    p_compare.add_argument("--to-seq", type=int, dest="to_seq")
    p_compare.add_argument("--student", help="学员技能清单 JSON 文件")
    p_compare.add_argument("--student-spec", help="内联学员清单")
    p_compare.add_argument("--job", help=f"目标职位 ID（默认 {DEFAULT_JOB}）")
    p_compare.add_argument("--threshold", type=float)
    p_compare.add_argument("--format", choices=["text", "json"], default="text")
    p_compare.add_argument("--out", help="把对比 JSON 写入该文件")
    p_compare.set_defaults(func=cmd_compare)

    p_inspect = sub.add_parser("inspect", help="查看材料与中间产物")
    p_inspect.add_argument("--what", choices=["jobs", "skills", "graph", "downgrades", "snapshots"],
                          default="graph")
    p_inspect.add_argument("--samples", help="样本目录（默认 samples/v1）")
    p_inspect.add_argument("--db", help="sqlite 数据库路径（仅 --what snapshots 或显式指定时使用）")
    p_inspect.add_argument("--json", action="store_true")
    p_inspect.set_defaults(func=cmd_inspect)

    p_demo = sub.add_parser("demo", help="交互式本地演示入口（REPL / 脚本）")
    p_demo.add_argument("--samples", help="样本快照目录（默认 samples/v1）")
    p_demo.add_argument("--student", help="学员 JSON 文件（默认演示学员）")
    p_demo.add_argument("--student-spec", help="内联学员清单")
    p_demo.add_argument("--job", help="目标职位 ID")
    p_demo.add_argument("--threshold", type=float)
    p_demo.add_argument("--script", help="从脚本文件逐行执行演示命令")
    p_demo.set_defaults(func=cmd_demo)

    p_selftest = sub.add_parser("selftest", help="运行 tests/ 下的 unittest 验收套件")
    p_selftest.add_argument("-v", "--verbosity", type=int, default=2)
    p_selftest.set_defaults(func=cmd_selftest)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except KernelError as exc:
        print(json.dumps(exc.to_dict(), ensure_ascii=False, indent=2), file=sys.stderr)
        print(f"[业务错误 {exc.code}｜退出码 {exc.exit_code}] {exc.message}", file=sys.stderr)
        return exc.exit_code
    except BrokenPipeError:
        return ExitCode.OK
    except Exception as exc:  # noqa: BLE001 - 顶层兜底，保证结构化错误与退出码
        if getattr(args, "debug", False):
            raise
        payload = {
            "ok": False,
            "error": {"code": "E_INTERNAL", "exit_code": ExitCode.INTERNAL,
                      "message": f"内核内部错误：{type(exc).__name__}: {exc}", "details": {}},
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2), file=sys.stderr)
        return ExitCode.INTERNAL


if __name__ == "__main__":
    sys.exit(main())
