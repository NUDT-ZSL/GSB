"""固定种子重跑一致性校验：两次独立运行流水线，逐字段对比清单并写差异报告。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

from . import config as cfg
from .utils import write_json

COMPARED_FILES = [
    "anomalies.json",
    "dataset_summary.json",
    "feature_engineering.json",
    "model_metrics.json",
    "predictions.json",
    "counterfactuals.json",
    "attribution_list.json",
    "run_summary.json",
]

MAX_REPORT_DIFFERENCES = 500


def diff_values(a: Any, b: Any, path: str = "$") -> List[Dict[str, Any]]:
    """递归比较两个 JSON 原生对象，返回带 JSON Pointer 位置的差异列表。"""
    differences: List[Dict[str, Any]] = []
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(set(a.keys()) | set(b.keys())):
            child_path = f"{path}.{key}"
            if key not in a:
                differences.append({"path": child_path, "kind": "missing_in_run_a", "run_a": None, "run_b": b[key]})
            elif key not in b:
                differences.append({"path": child_path, "kind": "missing_in_run_b", "run_a": a[key], "run_b": None})
            else:
                differences.extend(diff_values(a[key], b[key], child_path))
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            differences.append({
                "path": path, "kind": "list_length_mismatch",
                "run_a_length": len(a), "run_b_length": len(b),
                "run_a": None, "run_b": None,
            })
        for index in range(min(len(a), len(b))):
            differences.extend(diff_values(a[index], b[index], f"{path}[{index}]"))
    else:
        if isinstance(a, float) and isinstance(b, float):
            equal = abs(a - b) <= 1e-12 * max(1.0, abs(a), abs(b))
        else:
            equal = a == b and type(a) is type(b) or (
                isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool) and a == b
            )
        if not equal:
            differences.append({"path": path, "kind": "value_mismatch", "run_a": a, "run_b": b})
    return differences


def compare_run_directories(dir_a: Path, dir_b: Path) -> Dict[str, Any]:
    file_reports = []
    total = 0
    for filename in COMPARED_FILES:
        path_a = dir_a / filename
        path_b = dir_b / filename
        if not path_a.exists() or not path_b.exists():
            file_reports.append({
                "file": filename,
                "status": "missing",
                "exists_in_a": path_a.exists(),
                "exists_in_b": path_b.exists(),
                "differences": [],
                "difference_count": -1,
            })
            total += 1
            continue
        with open(path_a, "r", encoding="utf-8") as handle:
            payload_a = json.load(handle)
        with open(path_b, "r", encoding="utf-8") as handle:
            payload_b = json.load(handle)
        differences = diff_values(payload_a, payload_b)
        total += len(differences)
        file_reports.append({
            "file": filename,
            "status": "identical" if not differences else "different",
            "difference_count": len(differences),
            "differences": differences[:MAX_REPORT_DIFFERENCES],
            "differences_truncated": len(differences) > MAX_REPORT_DIFFERENCES,
        })
    return {
        "run_a_dir": str(dir_a),
        "run_b_dir": str(dir_b),
        "compared_files": COMPARED_FILES,
        "total_differences": total,
        "identical": total == 0,
        "files": file_reports,
    }


def _render_markdown(report: Dict[str, Any]) -> str:
    lines = [
        "# 固定种子重跑差异报告",
        "",
        f"- 运行 A 产物目录：`{report['run_a_dir']}`",
        f"- 运行 B 产物目录：`{report['run_b_dir']}`",
        f"- 对比清单文件：{', '.join(f'`{name}`' for name in report['compared_files'])}",
        f"- 差异位置总数：**{report['total_differences']}**",
        f"- 结论：{'两次运行输出清单逐字段一致 ✅' if report['identical'] else '存在字段差异 ❌'}",
        "",
        "## 分文件结果",
        "",
        "| 文件 | 状态 | 差异数 |",
        "| --- | --- | --- |",
    ]
    for item in report["files"]:
        status = {"identical": "一致", "different": "有差异", "missing": "缺失"}[item["status"]]
        lines.append(f"| `{item['file']}` | {status} | {item['difference_count']} |")

    if report["total_differences"] > 0:
        lines.extend(["", "## 差异位置明细（前 %d 条）" % MAX_REPORT_DIFFERENCES, ""])
        for item in report["files"]:
            if not item["differences"]:
                continue
            lines.append(f"### `{item['file']}`（{item['difference_count']} 处）")
            lines.append("")
            lines.append("| 差异位置 (JSON Pointer) | 类型 | 运行 A | 运行 B |")
            lines.append("| --- | --- | --- | --- |")
            for diff in item["differences"]:
                a_value = json.dumps(diff.get("run_a"), ensure_ascii=False)
                b_value = json.dumps(diff.get("run_b"), ensure_ascii=False)
                if len(a_value) > 120:
                    a_value = a_value[:117] + "..."
                if len(b_value) > 120:
                    b_value = b_value[:117] + "..."
                lines.append(f"| `{diff['path']}` | {diff['kind']} | `{a_value}` | `{b_value}` |")
            lines.append("")
    else:
        lines.extend(["", "## 差异明细", "", "所有对比文件在两次独立运行中逐字段相同（含预测概率、反事实改动、约束判定与评分）。", ""])
    return "\n".join(lines)


def run_rerun_check() -> Dict[str, Any]:
    root = cfg.PROJECT_ROOT
    dir_a = cfg.OUTPUT_DIR / "rerun_a"
    dir_b = cfg.OUTPUT_DIR / "rerun_b"
    for directory in (dir_a, dir_b):
        directory.mkdir(parents=True, exist_ok=True)

    env = dict(__import__("os").environ)
    env["PYTHONPATH"] = str(root) + (__import__("os").pathsep + env.get("PYTHONPATH", "") if env.get("PYTHONPATH") else "")

    for tag, directory in (("A", dir_a), ("B", dir_b)):
        print(f"[rerun_check] 第 {tag} 次运行流水线 -> {directory}")
        completed = subprocess.run(
            [sys.executable, "-m", "spectra_lab.pipeline", "--output-dir", str(directory)],
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if completed.returncode != 0:
            print(completed.stdout)
            print(completed.stderr)
            raise RuntimeError(f"第 {tag} 次流水线运行失败（returncode={completed.returncode}）")
        print(completed.stdout.strip().splitlines()[-1] if completed.stdout.strip() else "")

    report = compare_run_directories(dir_a, dir_b)
    write_json(cfg.DIFF_REPORT_JSON, report)
    cfg.DIFF_REPORT_MD.write_text(_render_markdown(report), encoding="utf-8")
    print(f"[rerun_check] 差异总数={report['total_differences']}；报告：{cfg.DIFF_REPORT_MD}")
    return report


def main() -> int:
    report = run_rerun_check()
    return 0 if report["identical"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
