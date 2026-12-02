"""Local stdin interactive entry point for the anatomy kernel."""

import argparse
import sys
from pathlib import Path
from typing import TextIO

from .engine import Session
from .errors import HierarchyError, KernelError, SnapshotError
from .hierarchy import load_hierarchy
from .report import build_report, format_step_stdout, write_json_report, write_markdown_report
from .snapshot import SnapshotStore

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_HIERARCHY = PROJECT_ROOT / "data" / "anatomy_hierarchy.json"
DEFAULT_REPORT = PROJECT_ROOT / "work" / "report.json"
DEFAULT_MARKDOWN = PROJECT_ROOT / "work" / "report.md"
DEFAULT_SNAPSHOT_DIR = PROJECT_ROOT / "work" / "snapshots"

EXIT_OK = 0
EXIT_OP_ERRORS = 1
EXIT_HIER = 2
EXIT_SNAPSHOT = 3

BANNER = (
    "anatomy-kernel 已就绪：逐行输入操作（JSONL 或文本语法），"
    "输入 help 查看语法，Ctrl-D 结束。"
)


def _write_error_report(path: str | None, error: KernelError, exit_code: int) -> None:
    if not path:
        return
    report = {
        "tool": "anatomy-hierarchy-interactive-kernel",
        "exit_code": exit_code,
        "fatal_error": error.to_dict(),
        "errors": [{"line": None, "version": 0, "error": error.to_dict()}],
        "steps": [],
    }
    try:
        write_json_report(path, report)
    except OSError:
        pass


def run(
    hierarchy_path: str,
    report_path: str = "work/report.json",
    markdown_path: str | None = "work/report.md",
    snapshot_dir: str | None = "work/snapshots",
    ops_file: str | None = None,
    restore_snapshot: str | None = None,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    stdout = stdout or sys.stdout
    stderr = stderr or sys.stderr
    stdin = stdin or sys.stdin

    try:
        hier = load_hierarchy(hierarchy_path)
    except HierarchyError as exc:
        print(f"{exc.code}: {exc.message} (node={exc.node})", file=stderr)
        for key, value in exc.details.items():
            print(f"  {key}: {value}", file=stderr)
        _write_error_report(report_path, exc, EXIT_HIER)
        return EXIT_HIER

    initial_snapshot = None
    if restore_snapshot:
        try:
            initial_snapshot = SnapshotStore().load_file(
                restore_snapshot, hier.hierarchy_version, hier.seed
            )
        except SnapshotError as exc:
            print(f"{exc.code}: {exc.message}", file=stderr)
            for key, value in exc.details.items():
                print(f"  {key}: {value}", file=stderr)
            _write_error_report(report_path, exc, EXIT_SNAPSHOT)
            return EXIT_SNAPSHOT

    session = Session(
        hier,
        snapshot_dir=snapshot_dir,
        initial_snapshot=initial_snapshot,
    )
    print(BANNER, file=stderr)
    print(
        f"层级版本 {hier.hierarchy_version} seed={hier.seed} 器官数={len(hier.organs)} "
        f"快照版本链 v0..v{session.version}",
        file=stderr,
    )

    if ops_file:
        lines = Path(ops_file).read_text(encoding="utf-8").splitlines()
    else:
        lines = sys.stdin.read().splitlines() if stdin is sys.stdin else stdin.read().splitlines()

    for raw_line in lines:
        if not raw_line.strip():
            continue
        record = session.handle_line(raw_line)
        if not record:
            continue
        print(format_step_stdout(record), file=stdout)
        stdout.flush()
        if not record.get("ok", True):
            error = record.get("error") or {}
            print(
                f"{error.get('code', 'E_OP')}: {error.get('message')} "
                f"(node={error.get('node')})",
                file=stderr,
            )

    report = build_report(session, exit_code=EXIT_OP_ERRORS if session.errors else EXIT_OK)
    write_json_report(report_path, report)
    if markdown_path:
        write_markdown_report(markdown_path, report)

    print(
        f"报告已写入 {report_path}"
        + (f" 与 {markdown_path}" if markdown_path else "")
        + f"；步骤 {len(session.records)}，业务错误 {len(session.errors)}。",
        file=stdout,
    )
    if session.errors:
        print(
            f"完成但有 {len(session.errors)} 条被拒绝操作（E_OP/E_SNAPSHOT），退出码 1。",
            file=stderr,
        )
        return EXIT_OP_ERRORS
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="anatomy_kernel.cli",
        description="解剖层级交互演示内核：逐行读取操作事件，逐操作输出状态/剖切/遮挡/建议",
    )
    parser.add_argument(
        "--hierarchy",
        default=str(DEFAULT_HIERARCHY),
        help=f"器官层级定义 JSON 路径（默认 {DEFAULT_HIERARCHY}）",
    )
    parser.add_argument("--report", default=str(DEFAULT_REPORT), help="机读报告输出路径")
    parser.add_argument(
        "--markdown", default=str(DEFAULT_MARKDOWN), help="Markdown 报告路径（置空可关闭）"
    )
    parser.add_argument("--snapshot-dir", default=str(DEFAULT_SNAPSHOT_DIR), help="版本快照目录")
    parser.add_argument("--ops-file", default=None, help="从文件读取操作行（默认读 stdin）")
    parser.add_argument("--restore-snapshot", default=None, help="启动时加载指定快照并校验层级版本")
    args = parser.parse_args(argv)
    markdown = args.markdown or None
    return run(
        hierarchy_path=args.hierarchy,
        report_path=args.report,
        markdown_path=markdown,
        snapshot_dir=args.snapshot_dir,
        ops_file=args.ops_file,
        restore_snapshot=args.restore_snapshot,
    )


if __name__ == "__main__":
    sys.exit(main())
