"""把归档/回取/验收产物汇总为分析师可读的 Markdown 运行报告。"""
from __future__ import annotations
from pathlib import Path
from typing import Any

from . import paths
from .model import load_json


def _mb(num_bytes: int) -> str:
    return f"{num_bytes / 1024:.1f} KiB"


def write_run_report(
    run_dir: Path | str = paths.DEFAULT_RUN_DIR,
    verify_report: dict[str, Any] | None = None,
) -> Path:
    run_dir = Path(run_dir)
    load_report = load_json(paths.reports_dir(run_dir) / paths.LOAD_REPORT_NAME)
    compression = load_json(paths.reports_dir(run_dir) / paths.COMPRESSION_REPORT_NAME)
    query_results = load_json(paths.outputs_dir(run_dir) / paths.QUERY_RESULTS_NAME)
    baseline = load_json(paths.baseline_dir(run_dir) / paths.BASELINE_ACCOUNT_NAME)
    verify_path = paths.reports_dir(run_dir) / paths.VERIFY_REPORT_NAME
    if verify_report is None and verify_path.exists():
        verify_report = load_json(verify_path)

    lines: list[str] = []
    lines.append("# GSB 地震波形归档与区间回取运行报告")
    lines.append("")
    lines.append(f"- 运行目录：`{run_dir}`")
    if verify_report:
        lines.append(
            f"- 验收结论：**{'全部通过 ✅' if verify_report.get('all_passed') else '存在失败 ❌'}**"
        )
        summary = verify_report.get("summary", {})
        lines.append(
            f"- 核对规模：顶层检查 {summary.get('top_level_checks')} 项"
            f"（失败 {summary.get('top_level_failed')}），"
            f"查询 {summary.get('queries_passed')}/{summary.get('queries')} 通过，"
            f"查询细项 {summary.get('query_checks') - summary.get('query_checks_failed')}/"
            f"{summary.get('query_checks')} 通过"
        )
    lines.append("")

    lines.append("## 1. 装载校验")
    lines.append("")
    lines.append(
        f"记录总数 {load_report['total_records']}，有效 {load_report['valid_records']}，"
        f"装载错误条目 {load_report['load_error_count']}。"
    )
    lines.append("")
    lines.append("| 记录标识 | 字段路径 | 错误码 | 说明 |")
    lines.append("| --- | --- | --- | --- |")
    for err in load_report["errors"]:
        lines.append(
            f"| `{err['record_id']}` | `{err['field_path']}` | `{err['code']}` | {err['message']} |"
        )
    lines.append("")

    lines.append("## 2. 压缩块账目")
    lines.append("")
    overall = compression["overall"]
    lines.append(
        f"- 块总数 {overall['block_count']}；原始采样字节 {overall['raw_bytes']} "
        f"（{_mb(overall['raw_bytes'])}）；编码载荷 {overall['encoded_payload_bytes']} "
        f"（{_mb(overall['encoded_payload_bytes'])}）"
    )
    lines.append(
        f"- 整体压缩比 `{overall['compression_ratio']:.3f}x`，"
        f"体积节省 {overall['space_saved_pct']:.2f}%；"
        f"编码选择计数 {overall['codec_counts']}"
    )
    lines.append("")
    lines.append("| 台站 | 通道 | 块数 | 原始字节 | 编码字节 | 压缩比 | 节省% | delta/bitpack |")
    lines.append("| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |")
    for ch in compression["channels"]:
        cc = ch["codec_counts"]
        lines.append(
            f"| {ch['station']} | {ch['channel']} | {ch['block_count']} | "
            f"{ch['raw_bytes']} | {ch['encoded_bytes']} | {ch['compression_ratio']:.3f} | "
            f"{ch['space_saved_pct']:.2f} | {cc['delta']}/{cc['bitpack']} |"
        )
    lines.append("")
    lines.append("逐块清单见 `reports/compression_report.json`，块文件见 `blocks/`。")
    lines.append("")

    lines.append("## 3. 全量顺序解码基准")
    lines.append("")
    bo = baseline["overall"]
    lines.append(
        f"- 全量解码块数 {bo['total_blocks']}（正常 {bo['ok_blocks']} / 异常 {bo['bad_blocks']}）；"
        f"载荷总字节 {bo['total_compressed_bytes']}；原始字节 {bo['total_raw_bytes']}；"
        f"整体压缩比 `{bo['compression_ratio']:.3f}x`。"
    )
    lines.append("")

    lines.append("## 4. 区间回取账目")
    lines.append("")
    lines.append(
        "| 查询 | 场景 | 序号窗 | 命中块 | 解码字节 | 有效/修复/缺口 | 可信度 | "
        "相对全量节省% |"
    )
    lines.append("| --- | --- | --- | ---: | ---: | --- | --- | ---: |")
    for row in query_results["queries"]:
        detail_path = paths.outputs_dir(run_dir) / f"retrieval_{row['query_id']}.json"
        saving = ""
        if detail_path.exists():
            detail = load_json(detail_path)
            bc = detail.get("baseline_comparison", {})
            saving = f"{bc.get('savings_vs_archive_pct') if bc.get('savings_vs_archive_pct') is not None else '-'}"
        lines.append(
            f"| `{row['query_id']}` | {row['scenario']} | "
            f"[{row['idx_start']},{row['idx_end']}) | {row['hit_blocks']} | "
            f"{row['decoded_compressed_bytes']} | "
            f"{row['valid_samples']}/{row['repaired_samples']}/{row['gap_samples']} | "
            f"{row['credibility']} | {saving} |"
        )
    lines.append("")
    lines.append("- 每查询完整命中块/偏移/重叠裁决/缺口/修复来源见 "
                 "`outputs/retrieval_<query_id>.json` 与 `outputs/fragments/<query_id>.npz`。")
    lines.append("- 全部账目已写入 `ledger.sqlite3`（`query_runs / block_hits / "
                 "provenance_intervals / adjudications / decode_account`）。")
    lines.append("")

    if verify_report:
        lines.append("## 5. 验收明细（失败项）")
        lines.append("")
        failed = [c for c in verify_report.get("checks", []) if not c["passed"]]
        query_failed = [
            c
            for qr in verify_report.get("queries", [])
            for c in qr.get("checks", [])
            if not c["passed"]
        ]
        if not failed and not query_failed:
            lines.append("所有顶层检查与逐查询细项均通过；三类人工构造场景"
                         "（跨块边界、块校验失败、相邻块重叠）及修复/缺口分支核对一致。")
        else:
            for check in failed + query_failed:
                lines.append(f"- ❌ `{check['id']}` {check['title']}：{check.get('detail', '')}")
        lines.append("")

    report_path = run_dir / paths.RUN_REPORT_NAME
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report_path
