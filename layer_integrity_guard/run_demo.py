#!/usr/bin/env python3
"""Generate samples, run the full case twice in separate processes, and diff."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from layer_guard.consistency import compare_report_files
from layer_guard.utils import dump_json


PROJECT_ROOT = Path(__file__).resolve().parent
DATA_DIR = PROJECT_ROOT / "generated_data" / "seed-20261206"
OUTPUT_DIR = PROJECT_ROOT / "outputs"
RUN_A = OUTPUT_DIR / "run_1.json"
RUN_B = OUTPUT_DIR / "run_2.json"
CONSISTENCY = OUTPUT_DIR / "consistency_report.json"
DIFF_MARKDOWN = OUTPUT_DIR / "difference_list.md"


def run_command(command: list[str]) -> None:
    print("+", " ".join(command))
    completed = subprocess.run(command, cwd=PROJECT_ROOT, check=False)
    if completed.returncode != 0:
        raise SystemExit(f"命令失败，退出码 {completed.returncode}: {' '.join(command)}")


def main() -> int:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    python = sys.executable

    run_command([python, str(PROJECT_ROOT / "generate_samples.py")])
    run_command(
        [
            python,
            str(PROJECT_ROOT / "run_check.py"),
            "case",
            "--case-dir",
            str(DATA_DIR),
            "--output",
            str(RUN_A),
        ]
    )
    run_command(
        [
            python,
            str(PROJECT_ROOT / "run_check.py"),
            "case",
            "--case-dir",
            str(DATA_DIR),
            "--output",
            str(RUN_B),
        ]
    )

    consistency = compare_report_files(RUN_A, RUN_B)
    consistency["run_a"] = str(RUN_A.relative_to(PROJECT_ROOT))
    consistency["run_b"] = str(RUN_B.relative_to(PROJECT_ROOT))
    dump_json(CONSISTENCY, consistency)

    markdown_lines = [
        "# 固定种子重复运行差异清单",
        "",
        f"- 运行 A：`{RUN_A.relative_to(PROJECT_ROOT)}`",
        f"- 运行 B：`{RUN_B.relative_to(PROJECT_ROOT)}`",
        f"- 四项关键结果一致：`{consistency['consistent']}`",
        f"- 关键差异数：`{consistency['required_difference_count']}`",
        f"- 忽略计时字段后的完整业务差异数：`{consistency['full_business_difference_count']}`",
        "",
        "## 逐项核对",
        "",
        "| 核对项 | 终端 | 是否一致 | 差异数 |",
        "| --- | --- | --- | ---: |",
    ]
    for section_name, section_result in consistency["required_checks"].items():
        for terminal_id, terminal_result in section_result["terminals"].items():
            markdown_lines.append(
                f"| `{section_name}` | `{terminal_id}` | "
                f"{'是' if terminal_result['match'] else '否'} | "
                f"{terminal_result['difference_count']} |"
            )
    markdown_lines.extend(
        [
            "",
            "## 差异明细",
            "",
        ]
    )
    if consistency["differences"]:
        for difference in consistency["differences"]:
            markdown_lines.append(
                f"- `{difference.get('path')}`: {difference.get('kind')} "
                f"expected={difference.get('expected')!r} actual={difference.get('actual')!r}"
            )
    else:
        markdown_lines.append("无差异：逐层结果、首个失败层、回退候选与准入裁决逐项一致。")
    DIFF_MARKDOWN.write_text("\n".join(markdown_lines) + "\n", encoding="utf-8")

    summary = {
        "demo": "layer-integrity-guard",
        "data_dir": str(DATA_DIR.relative_to(PROJECT_ROOT)),
        "run_reports": [str(RUN_A.relative_to(PROJECT_ROOT)), str(RUN_B.relative_to(PROJECT_ROOT))],
        "consistency_report": str(CONSISTENCY.relative_to(PROJECT_ROOT)),
        "difference_markdown": str(DIFF_MARKDOWN.relative_to(PROJECT_ROOT)),
        "consistent": consistency["consistent"],
        "required_difference_count": consistency["required_difference_count"],
        "full_business_difference_count": consistency["full_business_difference_count"],
    }
    dump_json(OUTPUT_DIR / "demo_summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if not consistency["consistent"]:
        print("两次运行存在业务差异，详见 consistency_report.json", file=sys.stderr)
        return 1
    print("固定种子两次运行的逐层结果、首个失败层、回退候选与准入裁决完全一致。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
