"""逐查询诊断视图、分区摘要视图与摘要推算交叉核对。

诊断视图只读取 SQLite 中的持久化账目（query_account / decisions），不重新求值，
保证“视图内容与持久化账目对应”。`crosscheck` 则只用分区摘要登记表重新推算
命中分区与扫描行数，与账目记录比对，对应验收中的手工推算核对。
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from .config import GeneratorConfig
from .normalize import normalize_query_params
from .partitions import load_registry
from .prune import decide_partitions
from .accounting import list_accounts, list_decisions


def _json(raw: str | None, default: Any = None) -> Any:
    if raw is None:
        return default
    return json.loads(raw)


def render_table(headers: list[str], rows: list[list[Any]]) -> str:
    str_rows = [[("" if cell is None else str(cell)) for cell in row] for row in rows]
    widths = [len(h) for h in headers]
    for row in str_rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], _display_width(cell))
    line = "  ".join(h.ljust(widths[i]) for i, h in enumerate(headers)).rstrip()
    sep = "  ".join("-" * widths[i] for i in range(len(headers))).rstrip()
    body = ["  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip()
            for row in str_rows]
    return "\n".join([line, sep, *body])


def _display_width(text: str) -> int:
    width = 0
    for char in text:
        width += 2 if ord(char) > 0x2E7F else 1
    return width


def render_partitions(
    conn: sqlite3.Connection,
    *,
    as_json: bool = False,
    province: str | None = None,
    month: int | None = None,
) -> str:
    registry = load_registry(conn)
    if province:
        registry = [r for r in registry if r["level1_province_code"] == province.zfill(2)]
    if month is not None:
        registry = [r for r in registry if int(r["level2_stat_month"]) == int(month)]
    if as_json:
        return json.dumps(registry, ensure_ascii=False, indent=2)
    band_keys = sorted({b for r in registry for b in r["age_dist"]})
    headers = ["分区键 partition_id", "省份", "月份", "物理表", "行数", "人数合计"] + band_keys
    rows = []
    for r in registry:
        rows.append(
            [
                r["partition_id"],
                f"{r['level1_province_code']} {r['level1_province_name']}",
                r["level2_stat_month"],
                r["table_name"],
                r["row_count"],
                r["person_total"],
                *[r["age_dist"].get(b, 0) for b in band_keys],
            ]
        )
    total_row = [
        "合计", "", "", "",
        sum(r["row_count"] for r in registry),
        sum(r["person_total"] for r in registry),
        *[sum(r["age_dist"].get(b, 0) for r in registry) for b in band_keys],
    ]
    rows.append(total_row)
    return render_table(headers, rows)


def _format_hit_list(hit_partitions: list[dict[str, Any]], limit: int = 12) -> str:
    if not hit_partitions:
        return "（无命中分区）"
    parts = [f"{h['partition_id']}(行={h['scan_rows']})" for h in hit_partitions]
    if len(parts) <= limit:
        return ", ".join(parts)
    return ", ".join(parts[:limit]) + f" …… 共 {len(parts)} 个分区（用 report --decisions 查看全部）"


def render_diagnostic(
    conn: sqlite3.Connection,
    *,
    query_id: str | None = None,
    as_json: bool = False,
    show_decisions: bool = False,
    compact: bool = False,
) -> str:
    accounts = list_accounts(conn, query_id)
    if as_json:
        payload = []
        for account in accounts:
            item = dict(account)
            for key in (
                "raw_params_json", "norm_params_json", "norm_steps_json",
                "hit_partitions_json", "pruned_age_json", "baseline_age_json",
                "mismatch_json",
            ):
                item[key.removesuffix("_json")] = _json(item.pop(key))
            if show_decisions:
                item["decisions"] = [dict(r) for r in list_decisions(conn, account["query_id"])]
            payload.append(item)
        return json.dumps(payload, ensure_ascii=False, indent=2)

    if compact:
        headers = ["查询", "核对", "放行", "回退码", "命中分区", "扫描行数", "基准行数", "裁剪人数", "基准人数"]
        rows = []
        for account in accounts:
            rows.append([
                account["query_id"],
                account["check_verdict"],
                "是" if account["result_released"] else "否",
                account["fallback_code"] or "-",
                account["hit_partition_count"],
                account["scanned_rows"],
                account["baseline_scanned_rows"],
                account["pruned_people_total"],
                account["baseline_people_total"],
            ])
        return render_table(headers, rows)

    blocks: list[str] = []
    for account in accounts:
        raw_params = _json(account["raw_params_json"], {})
        norm_snapshot = _json(account["norm_params_json"], {})
        steps = _json(account["norm_steps_json"], [])
        hits = _json(account["hit_partitions_json"], [])
        pruned_age = _json(account["pruned_age_json"], {})
        baseline_age = _json(account["baseline_age_json"], {})
        mismatches = _json(account["mismatch_json"], [])
        verdict = account["check_verdict"]
        lines = [
            "=" * 78,
            f"[{account['query_id']}] {account['template_name'] or ''}  "
            f"核对结论={verdict}  裁剪结果{'已放行' if account['result_released'] else '已拒绝输出'}  "
            f"求值次数={account['attempts']}",
            "-" * 78,
            f"原始参数: {json.dumps(raw_params, ensure_ascii=False)}",
        ]
        prov = norm_snapshot.get("province_code")
        lines.append(
            f"归一省份: code={prov if prov is not None else 'None'} "
            f"分支={norm_snapshot.get('province_branch')}"
        )
        month = norm_snapshot.get("month", {})
        lines.append(
            "归一月份: "
            f"mode={month.get('mode')} ym={month.get('ym')} "
            f"lo={month.get('lo')} hi={month.get('hi')} 分支={month.get('branch')}"
        )
        lines.append(
            f"归一年龄段: band={norm_snapshot.get('age_band')} "
            f"分支={norm_snapshot.get('age_branch')}"
        )
        lines.append("归一过程账目:")
        for step in steps:
            status = "OK " if step["ok"] else "FAIL"
            extra = f" 业务码={step['code']} 原因={step['reason']}" if not step["ok"] else ""
            lines.append(
                f"  [{status}] {step['param']:<14} raw={json.dumps(step['raw'], ensure_ascii=False)} "
                f"-> normalized={json.dumps(step['normalized'], ensure_ascii=False)} "
                f"branch={step['branch']}{extra}"
            )
        lines.append(
            f"裁剪谓词表达式: {account['predicate_expr']}  "
            f"[类型={account['predicate_kind']}]"
        )
        if account["fallback_code"]:
            lines.append(
                f"回退业务码: {account['fallback_code']}（回退次数={account['fallback_count']}）"
            )
            lines.append(f"回退原因: {account['fallback_reason']}")
        else:
            lines.append("回退业务码: 无（谓词按归一参数正常裁剪）")
        lines.append(
            f"命中分区清单（{account['hit_partition_count']} 个）: "
            f"{_format_hit_list(hits)}"
        )
        lines.append(
            f"扫描行数: 裁剪路径={account['scanned_rows']} 行；"
            f"全量基准={account['baseline_scanned_rows']} 行；"
            f"年龄过滤后匹配行 裁剪={account['matched_rows_pruned']} "
            f"基准={account['matched_rows_baseline']}"
        )
        lines.append(
            f"人数汇总: 裁剪={account['pruned_people_total']} "
            f"基准={account['baseline_people_total']} "
            f"{'一致' if account['pruned_people_total'] == account['baseline_people_total'] else '不一致'}"
        )
        band_keys = sorted(set(pruned_age) | set(baseline_age))
        age_cells = "  ".join(
            f"{band}: 裁剪={pruned_age.get(band, 0)}/基准={baseline_age.get(band, 0)}"
            for band in band_keys
        )
        lines.append(f"年龄段分组核对: {age_cells}")
        if mismatches:
            lines.append("不一致定位（已拒绝该次裁剪结果）:")
            for item in mismatches:
                lines.append(
                    f"  ✗ 分区={item['partition_id']}({item['province_code']}/{item['stat_month']}) "
                    f"年龄段={item['age_band']} 裁剪人数={item['pruned_people']} "
                    f"基准人数={item['baseline_people']} 差值={item['delta']}"
                )
        else:
            lines.append("基准核对结论: MATCH —— 裁剪后汇总与年龄段分组与全量扫描完全一致")
        if show_decisions:
            lines.append("逐分区裁剪判定依据:")
            for decision in list_decisions(conn, account["query_id"]):
                flag = "HIT " if decision["hit"] else "CUT "
                lines.append(
                    f"  [{flag}] {decision['partition_id']:<12} 扫描行={decision['scan_rows']:<5} "
                    f"province_ok={decision['province_ok']} month_ok={decision['month_ok']} "
                    f"| {decision['decision_reason']}"
                )
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def crosscheck_accounts(
    conn: sqlite3.Connection, cfg: GeneratorConfig, query_id: str | None = None
) -> list[dict[str, Any]]:
    """用持久化分区摘要重新推算命中清单与扫描行数，与账目逐条比对。"""
    registry = load_registry(conn)
    accounts = list_accounts(conn, query_id)
    results: list[dict[str, Any]] = []
    for account in accounts:
        raw_params = _json(account["raw_params_json"], {})
        norm = normalize_query_params(raw_params, cfg)
        decisions = decide_partitions(registry, norm)
        expected_hits = {
            d.partition_id: d.scan_rows for d in decisions if d.hit
        }
        stored_hits = {
            item["partition_id"]: int(item["scan_rows"])
            for item in _json(account["hit_partitions_json"], [])
        }
        expected_scanned = sum(expected_hits.values())
        problems: list[str] = []
        if set(expected_hits) != set(stored_hits):
            missing = sorted(set(expected_hits) - set(stored_hits))
            extra = sorted(set(stored_hits) - set(expected_hits))
            if missing:
                problems.append(f"账目缺少命中分区 {missing}")
            if extra:
                problems.append(f"账目多出命中分区 {extra}")
        row_mismatch = [
            pid for pid in expected_hits
            if pid in stored_hits and expected_hits[pid] != stored_hits[pid]
        ]
        if row_mismatch:
            problems.append(f"分区扫描行数与摘要不符 {row_mismatch}")
        if expected_scanned != account["scanned_rows"]:
            problems.append(
                f"扫描行数合计不符：摘要推算={expected_scanned} 账目={account['scanned_rows']}"
            )
        verdict_ok = account["check_verdict"] == "MATCH"
        results.append(
            {
                "query_id": account["query_id"],
                "ok": not problems and verdict_ok,
                "summary_recompute_hits": len(expected_hits),
                "account_hits": account["hit_partition_count"],
                "summary_scanned_rows": expected_scanned,
                "account_scanned_rows": account["scanned_rows"],
                "account_verdict": account["check_verdict"],
                "problems": problems,
            }
        )
    return results


def render_crosscheck(results: list[dict[str, Any]]) -> str:
    headers = ["查询", "摘要推算命中数", "账目命中数", "摘要推算扫描行", "账目扫描行", "核对结论", "问题"]
    rows = []
    for item in results:
        rows.append([
            item["query_id"],
            item["summary_recompute_hits"],
            item["account_hits"],
            item["summary_scanned_rows"],
            item["account_scanned_rows"],
            item["account_verdict"],
            "；".join(item["problems"]) if item["problems"] else "一致",
        ])
    passed = sum(1 for item in results if item["ok"])
    table = render_table(headers, rows)
    return f"{table}\n\n交叉核对通过 {passed}/{len(results)} 条查询"
