from __future__ import annotations

import argparse
import ctypes
import json
import os
import sys
from pathlib import Path

from road_inspection.io import load_sample
from road_inspection.pipeline import InspectionEngine
from road_inspection.report import ReportWriter
from road_inspection.sample import SEED, generate_sample


PROJECT_ROOT = Path(__file__).resolve().parent


def _configure_local_tk() -> None:
    tk_root = PROJECT_ROOT / ".vendor" / "tkroot"
    library_dir = tk_root / "usr" / "lib" / "x86_64-linux-gnu"
    tcl_dir = tk_root / "usr" / "share" / "tcltk" / "tcl8.6"
    tk_dir = tk_root / "usr" / "share" / "tcltk" / "tk8.6"
    if not library_dir.exists():
        return
    existing = os.environ.get("LD_LIBRARY_PATH", "")
    os.environ["LD_LIBRARY_PATH"] = (
        f"{library_dir}:{existing}" if existing else str(library_dir)
    )
    os.environ.setdefault("TCL_LIBRARY", str(tcl_dir))
    os.environ.setdefault("TK_LIBRARY", str(tk_dir))
    for library_name in ("libXft.so.2", "libtcl8.6.so", "libtk8.6.so"):
        library = library_dir / library_name
        if library.exists():
            ctypes.CDLL(str(library), mode=ctypes.RTLD_GLOBAL)


def _has_display() -> bool:
    if sys.platform == "win32" or sys.platform == "darwin":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def generate_headless_report(
    sample_dir: Path,
    output_root: Path,
    rebuild_sample: bool,
    verify_recompute: bool,
) -> dict[str, object]:
    generate_sample(sample_dir, seed=SEED, force=rebuild_sample)
    sample = load_sample(sample_dir)
    engine = InspectionEngine(sample)
    result = engine.run_full()
    writer = ReportWriter(PROJECT_ROOT, output_root)
    report = writer.write(result, verify_recompute=verify_recompute)
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    print(f"report: {output_root / 'report.json'}")
    print(f"validation: {'PASS' if report['validation']['passed'] else 'FAIL'}")
    return report


def launch_gui_mode(
    sample_dir: Path,
    output_root: Path,
    rebuild_sample: bool,
) -> int:
    generate_sample(sample_dir, seed=SEED, force=rebuild_sample)
    if not _has_display():
        print("未检测到本地显示环境，回退到无界面报告生成路径。", file=sys.stderr)
        generate_headless_report(sample_dir, output_root, False, True)
        return 0
    try:
        _configure_local_tk()
        from road_inspection.gui import launch_gui

        launch_gui(sample_dir, output_root, PROJECT_ROOT)
        return 0
    except Exception as error:
        print(f"GUI 启动失败：{error}", file=sys.stderr)
        print("回退到无界面报告生成路径。", file=sys.stderr)
        generate_headless_report(sample_dir, output_root, False, True)
        return 0


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="道路连续带缺损修复与纹理连续性复核工作台"
    )
    parser.add_argument(
        "--sample-dir",
        type=Path,
        default=PROJECT_ROOT / "data" / "sample",
        help="固定种子样本目录",
    )
    parser.add_argument(
        "--outputs",
        type=Path,
        default=PROJECT_ROOT / "outputs",
        help="报告与图像输出目录",
    )
    parser.add_argument(
        "--rebuild-sample",
        action="store_true",
        help="强制重建固定种子样本",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="仅生成报告，不启动 Tkinter",
    )
    parser.add_argument(
        "--gui",
        action="store_true",
        help="强制启动桌面工作台",
    )
    parser.add_argument(
        "--skip-recompute-check",
        action="store_true",
        help="跳过报告中的局部/全量重算哈希验收",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_arguments()
    sample_dir = args.sample_dir.resolve()
    output_root = args.outputs.resolve()
    if args.headless:
        generate_headless_report(
            sample_dir,
            output_root,
            args.rebuild_sample,
            not args.skip_recompute_check,
        )
        return 0
    if args.gui or _has_display():
        return launch_gui_mode(sample_dir, output_root, args.rebuild_sample)
    generate_headless_report(
        sample_dir,
        output_root,
        args.rebuild_sample,
        not args.skip_recompute_check,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
