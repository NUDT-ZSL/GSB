"""命令行入口：python -m irburst [--work-dir DIR] [--strict]"""

from __future__ import annotations

import argparse

from .pipeline import run_pipeline


def main() -> None:
    parser = argparse.ArgumentParser(
        description="红外夜间连拍平场/配准/去拖影处理台"
    )
    parser.add_argument("--work-dir", default="artifacts/run",
                        help="数据集、数据库与报告的工作目录")
    parser.add_argument("--strict", action="store_true",
                        help="遇到 E_FLAT/E_REG/E_SEQ 直接抛出异常")
    args = parser.parse_args()
    report = run_pipeline(args.work_dir, strict=args.strict)
    acceptance = report["acceptance"]
    print("处理完成，验收结果：")
    for key, value in acceptance.items():
        print(f"  {key}: {'PASS' if value else 'FAIL'}")
    print(f"  事件数: {len(report['events'])}")
    print(f"  片段数: {report['segments']['segment_count']}")
    print(f"  错误数: {len(report['errors'])}")


if __name__ == "__main__":
    main()
