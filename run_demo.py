#!/usr/bin/env python3
"""一键运行端到端演示：生成目录 -> 建索引 -> 查询电池 -> 一致性核对
-> 跳块手算核对 -> 损坏注入演练 -> 导出报告。

用法：python run_demo.py [工作目录]  （默认 data/demo）
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from archive_index.demo import run_demo  # noqa: E402


def main() -> int:
    workdir = sys.argv[1] if len(sys.argv) > 1 else "data/demo"
    result = run_demo(workdir)
    print("=" * 72)
    print(f"演示完成，工作目录: {result['workdir']}")
    print(f"目录逐字节复现: {result['reproducible_byte_identical']}")
    print(
        f"索引: {result['index']['term_count']} 词 / {result['index']['block_count']} 块 / "
        f"压缩 {result['index']['comp_total_bytes']} B / 原始 {result['index']['raw_total_bytes']} B"
    )
    print(f"查询电池全部一致: {all(q['consistent'] for q in result['queries'])}")
    print(f"跳块手算核对全部匹配: {result['handcheck']['all_match']}")
    print(
        "损坏演练通过: "
        f"jump={result['drills']['jump_corruption']['passed']} "
        f"decode={result['drills']['decode_corruption']['passed']}"
    )
    print(f"总结报告: {Path(result['workdir']) / 'demo_summary.md'}")
    print(f"查询报告: {result['reports']['query_report_md']}")
    print(f"主题词报告: {result['reports']['term_summary_csv']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
