"""运行入口（仅标准库）。

用法：
  python3 src/main.py run        # 从干净状态依次运行 phase1..phase4
  python3 src/main.py invalid    # 校验三份非法卷样本，输出 E_xxx 定位
  python3 src/main.py restart    # 演示阶段间重启续跑
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cowv.engine import Engine  # noqa: E402
from cowv.errors import CowError  # noqa: E402
from cowv.loader import load_volume  # noqa: E402

DATA = ROOT / "data"
RUNTIME = ROOT / "runtime"
VOLUME = DATA / "volume.json"
PHASES = ["phase1", "phase2", "phase3", "phase4"]


def _print_header(title: str) -> None:
    print("\n" + "=" * 72)
    print(title)
    print("=" * 72)


def _summarize(report: dict) -> None:
    totals = report["accounts"]["totals"]
    print(f"阶段: {report['phase_summary']['phase']}")
    for result in report["phase_summary"]["requests"]:
        print(f"  读取 {result['request_id']} 视图={result['view']} -> {result['code']}")
    for adj in report["phase_summary"]["delete_orders"]:
        print(f"  删除 {adj['order_id']} 快照={adj['sid']} -> "
              f"{adj['code']} 释放={adj['reclaimed_bytes']}B")
    cross = report["cross_check"]
    print(f"  独立遍历比对不一致块: {cross['mismatch_count']} "
          f"(请求覆盖 {sum(c['blocks_compared'] for c in cross['request_coverage'])} 块, "
          f"全视图审计 {cross['full_view_blocks_compared']} 块)")
    print(f"  已回收块: {totals['reclaimed_block_count']} / "
          f"物理块: {totals['physical_block_count']}，"
          f"已回收字节: {totals['reclaimed_bytes']}，"
          f"账目恒等式: {totals['space_invariant_ok']}")


def cmd_run() -> int:
    if RUNTIME.exists():
        shutil.rmtree(RUNTIME)
    engine = Engine(RUNTIME)
    final_report = None
    for phase in PHASES:
        report = engine.run_phase(DATA / phase, VOLUME)
        _print_header(f"运行 {phase}")
        _summarize(report)
        final_report = report
    final_report["phase_summary"] = {"phase": "final"}
    engine.store.write_report("report-final.json", final_report)
    _print_header("最终卷空间账目")
    print(json.dumps(final_report["accounts"], ensure_ascii=False, indent=2))
    return 0


def cmd_invalid() -> int:
    _print_header("非法卷样本校验（卷映像源文件不被修改）")
    rc = 0
    for path in sorted((DATA / "invalid").glob("*.json")):
        digest_before = path.read_bytes()
        try:
            load_volume(path)
            print(f"{path.name}: 未检出非法（异常！）")
            rc = 1
        except CowError as exc:
            print(f"{path.name}: {exc}")
        assert path.read_bytes() == digest_before, "源文件被修改"
    print("全部非法卷均被稳定业务码拦截，且源文件字节未变化。")
    return rc


def cmd_restart() -> int:
    if RUNTIME.exists():
        shutil.rmtree(RUNTIME)
    _print_header("重启演示：先只运行 phase1，然后重建 Engine 续跑")
    engine = Engine(RUNTIME)
    report = engine.run_phase(DATA / "phase1", VOLUME)
    _summarize(report)

    print("\n-- 模拟进程退出并重新启动（重新构造 Engine，读取 state.json）--")
    engine2 = Engine(RUNTIME)
    report_again = engine2.run_phase(DATA / "phase1", VOLUME)
    print(f"重复运行 phase1 -> skipped={report_again['skipped']} "
          f"({report_again['reason']})")
    for phase in PHASES[1:]:
        report = engine2.run_phase(DATA / phase, VOLUME)
        _print_header(f"重启后续跑 {phase}")
        _summarize(report)
    final = engine2.build_report()
    engine2.store.write_report("report-final.json", final)
    blocked = [a for a in final["adjudications"] if not a["allowed"]]
    print("\n阻断记录在重启后仍然保留：")
    for adj in blocked:
        print(f"  {adj['order_id']} {adj['sid']} -> {adj['code']} {adj['reason']}")
    print(f"最终已回收块数: {len(final['reclaimed_blocks'])}，"
          f"账目恒等式: {final['accounts']['totals']['space_invariant_ok']}")
    return 0


def main(argv: list[str]) -> int:
    command = argv[1] if len(argv) > 1 else "run"
    if command == "run":
        return cmd_run()
    if command == "invalid":
        return cmd_invalid()
    if command == "restart":
        return cmd_restart()
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
