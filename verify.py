"""独立验收核对器。

本脚本刻意不导入 ``rescue_tunnel.matcher`` 或 ``rescue_tunnel.engine``，
使用标准库 ``ipaddress`` 与 SQLite 重算 LPM、冲突、逐跳时延和账目。

用法:
    python3 verify.py \
        --engineering data/rescue_tunnel_engineering.json \
        --truth data/parser_truth.json \
        --db artifacts/rescue_tunnel.sqlite3 \
        --report artifacts/verification_report.json
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any


def _normalize(value: str) -> dict[str, Any]:
    if "/" in value:
        address_text, prefix_text = value.rsplit("/", 1)
        prefix_length = int(prefix_text)
    else:
        address_text = value
        prefix_length = 128
    address = ipaddress.IPv6Address(address_text)
    network = ipaddress.IPv6Network((address, prefix_length), strict=False)
    return {
        "address": address,
        "normalized": f"{network.network_address.exploded}/{prefix_length}",
        "network": network,
        "prefix_length": prefix_length,
    }


def _reference_match(
    destination: str,
    policies: list[dict[str, Any]],
    priorities: dict[str, int],
    at_us: int,
) -> dict[str, Any]:
    address = ipaddress.IPv6Address(destination)
    active = [
        policy
        for policy in policies
        if policy["from_us"] <= at_us < policy["to_us"]
    ]
    matches = [
        policy for policy in active if address in policy["network"]
    ]
    if not matches:
        return {
            "matched": False,
            "winner_policy_id": None,
            "prefix_normalized": None,
            "prefix_length": None,
            "same_length_candidate_ids": [],
            "next_hop": None,
        }

    def sort_key(policy):
        return (
            -policy["prefix_length"],
            -priorities[policy["team"]],
            policy["sequence"],
            policy["policy_id"],
        )

    matches.sort(key=sort_key)
    longest = matches[0]["prefix_length"]
    same = [policy for policy in matches if policy["prefix_length"] == longest]
    winner = sorted(same, key=sort_key)[0]
    return {
        "matched": True,
        "winner_policy_id": winner["policy_id"],
        "prefix_normalized": winner["network"].network_address.exploded
        + f"/{winner['prefix_length']}",
        "prefix_length": longest,
        "same_length_candidate_ids": [
            policy["policy_id"] for policy in sorted(same, key=sort_key)
        ],
        "next_hop": (
            None
            if winner["route_state"] == "blackhole"
            else winner["ingress_gateway_id"]
        ),
    }


def _reference_conflicts(
    policies: list[dict[str, Any]], priorities: dict[str, int]
) -> list[dict[str, Any]]:
    bindings: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for policy in policies:
        for relay in policy["path_relays"]:
            bindings[relay].append(policy)
    conflicts = []
    for relay, entries in sorted(bindings.items()):
        for index, left in enumerate(entries):
            for right in entries[index + 1 :]:
                if left["team"] == right["team"]:
                    continue
                if left["encapsulation"] == right["encapsulation"]:
                    continue
                start = max(left["from_us"], right["from_us"])
                end = min(left["to_us"], right["to_us"])
                if start >= end:
                    continue
                conflicts.append(
                    {
                        "relay_id": relay,
                        "policy_ids": sorted(
                            [left["policy_id"], right["policy_id"]]
                        ),
                        "teams": sorted([left["team"], right["team"]]),
                        "encapsulations": sorted(
                            [left["encapsulation"], right["encapsulation"]]
                        ),
                        "effective_scope": {"from_us": start, "to_us": end},
                    }
                )
    return conflicts


class Checker:
    def __init__(self) -> None:
        self.checks = 0
        self.failures: list[dict[str, Any]] = []

    def check(self, condition: bool, name: str, detail: Any = None) -> None:
        self.checks += 1
        if not condition:
            self.failures.append({"check": name, "detail": detail})

    def equal(
        self, actual: Any, expected: Any, name: str, context: Any = None
    ) -> None:
        self.check(
            actual == expected,
            name,
            {"actual": actual, "expected": expected, "context": context},
        )


def _rows(connection: sqlite3.Connection, sql: str, params=()):
    previous = connection.row_factory
    connection.row_factory = sqlite3.Row
    rows = connection.execute(sql, params).fetchall()
    connection.row_factory = previous
    return rows


def _load_reference(
    engineering: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    priorities = {
        team["code"]: team["priority"] for team in engineering["teams"]
    }
    gateways = {
        gateway["gateway_id"] for gateway in engineering["topology"]["gateways"]
    }
    policies: list[dict[str, Any]] = []
    for raw in engineering["policies"]:
        normalized = _normalize(raw["prefix"])
        if raw.get("route_state", "route") != "blackhole":
            if raw.get("ingress_gateway_id") not in gateways:
                continue
        policies.append(
            {
                "policy_id": raw["policy_id"],
                "team": raw["team"],
                "sequence": raw["sequence"],
                "from_us": raw["effective_scope"]["from_us"],
                "to_us": raw["effective_scope"]["to_us"],
                "network": normalized["network"],
                "prefix_length": normalized["prefix_length"],
                "ingress_gateway_id": raw.get("ingress_gateway_id"),
                "path_relays": raw.get("path_relays", []),
                "encapsulation": raw["encapsulation"],
                "route_state": raw.get("route_state", "route"),
                "encap_us_per_fragment": raw["encap_us_per_fragment"],
                "retry_backoff_us": raw["retry_backoff_us"],
            }
        )
    return policies, priorities


def _cell_ceil(numerator: int, denominator: int) -> int:
    return (numerator + denominator - 1) // denominator


def _replay_request(
    checker: Checker,
    request_row: sqlite3.Row,
    fragment_rows: list[sqlite3.Row],
    hop_rows: list[sqlite3.Row],
    interval_rows: list[sqlite3.Row],
    policies: dict[str, dict[str, Any]],
    links: dict[str, dict[str, Any]],
) -> None:
    request_id = request_row["request_id"]
    if not hop_rows:
        checker.equal(request_row["total_us"], 0, f"{request_id}: 无逐跳记录时总时延为0")
        checker.equal(
            request_row["component_sum_us"],
            0,
            f"{request_id}: 无逐跳记录时分量和为0",
        )
        return
    policy = policies[request_row["matched_policy_id"]]
    payloads = json.loads(request_row["fragment_payloads_json"])
    cursor = request_row["requested_at_us"] + request_row["queue_us"]
    expected_encap = 0
    expected_latency = 0
    expected_wait = 0
    expected_rows = 0
    by_fragment: dict[int, list[sqlite3.Row]] = defaultdict(list)
    for row in hop_rows:
        by_fragment[row["fragment_index"]].append(row)
    for fragment_index in sorted(by_fragment):
        payload = payloads[fragment_index]
        expected_encap += policy["encap_us_per_fragment"]
        cursor += policy["encap_us_per_fragment"]
        for row in by_fragment[fragment_index]:
            expected_rows += 1
            link = links[row["link_id"]]
            nominal = link["base_latency_us"] + _cell_ceil(
                payload, link["bytes_per_us"]
            )
            if row["status"] == "outage":
                matches = [
                    interval
                    for interval in interval_rows
                    if interval["link_id"] == row["link_id"]
                    and interval["interval_type"] == "outage"
                    and interval["start_us"] < cursor + nominal
                    and interval["end_us"] > cursor
                ]
                checker.check(
                    bool(matches),
                    f"{request_id}: 瞬断记录能重放到事件区间",
                    {"cursor": cursor, "nominal": nominal, "hop": dict(row)},
                )
                if not matches:
                    continue
                interval = max(matches, key=lambda item: item["end_us"])
                expected_wait_here = (
                    interval["end_us"] - cursor + policy["retry_backoff_us"]
                )
                checker.equal(
                    row["outage_wait_us"],
                    expected_wait_here,
                    f"{request_id}: 瞬断后等待到恢复并加退避",
                    {"event": interval["event_id"], "cursor": cursor},
                )
                checker.equal(
                    row["event_id"],
                    interval["event_id"],
                    f"{request_id}: 瞬断事件标识",
                )
                checker.equal(
                    row["latency_us"],
                    0,
                    f"{request_id}: 瞬断记录不产生传输时延",
                )
                expected_wait += expected_wait_here
                cursor = interval["end_us"] + policy["retry_backoff_us"]
            else:
                degrade = [
                    interval
                    for interval in interval_rows
                    if interval["link_id"] == row["link_id"]
                    and interval["interval_type"] == "degrade"
                    and interval["start_us"] <= cursor < interval["end_us"]
                ]
                multiplier = (
                    max(degrade, key=lambda item: item["start_us"])[
                        "latency_multiplier"
                    ]
                    if degrade
                    else 1
                )
                expected_latency_here = nominal * multiplier
                checker.equal(
                    row["latency_us"],
                    expected_latency_here,
                    f"{request_id}: 逐跳传输时延可由事件重放",
                    {
                        "link": row["link_id"],
                        "cursor": cursor,
                        "multiplier": multiplier,
                    },
                )
                checker.equal(
                    bool(row["degraded"]),
                    bool(degrade),
                    f"{request_id}: 降级标志与事件重放一致",
                )
                expected_latency += expected_latency_here
                cursor += expected_latency_here
    checker.equal(
        len(hop_rows),
        expected_rows,
        f"{request_id}: 逐跳记录数可重放",
    )
    checker.equal(
        request_row["encapsulation_us"],
        expected_encap,
        f"{request_id}: 封装处理总量可重放",
    )
    checker.equal(
        request_row["hop_transmission_us"],
        expected_latency,
        f"{request_id}: 逐跳传输合计可重放",
    )
    checker.equal(
        request_row["retrans_wait_us"],
        expected_wait,
        f"{request_id}: 重传等待合计可重放",
    )
    component_sum = (
        request_row["queue_us"]
        + expected_encap
        + expected_latency
        + expected_wait
    )
    checker.equal(
        request_row["total_us"],
        component_sum,
        f"{request_id}: 四类时延之和还原总时延",
    )
    checker.equal(
        cursor - request_row["requested_at_us"],
        component_sum,
        f"{request_id}: 逻辑时刻推进与总时延一致",
        {"cursor": cursor, "component_sum": component_sum},
    )
    fragment_success = [row for row in fragment_rows if row["status"] == "success"]
    checker.equal(
        request_row["success_fragments"],
        len(fragment_success),
        f"{request_id}: 成功分片数可由明细分片勾稽",
    )
    checker.equal(
        request_row["transferred_bytes"],
        sum(row["payload_bytes"] for row in fragment_success),
        f"{request_id}: 传输字节可由成功分片勾稽",
    )
    checker.equal(
        request_row["retransmissions"],
        sum(1 for row in hop_rows if row["status"] == "outage"),
        f"{request_id}: 重传次数可由瞬断记录勾稽",
    )


def verify(
    engineering_path: str | Path,
    truth_path: str | Path,
    db_path: str | Path,
    report_path: str | Path | None = None,
) -> dict[str, Any]:
    checker = Checker()
    engineering = json.loads(Path(engineering_path).read_text(encoding="utf-8"))
    truth = json.loads(Path(truth_path).read_text(encoding="utf-8"))
    policies, priorities = _load_reference(engineering)
    policy_by_id = {policy["policy_id"]: policy for policy in policies}
    links = {
        link["link_id"]: link
        for link in engineering["topology"]["links"]
    }

    connection = sqlite3.connect(db_path)
    request_rows = _rows(connection, "SELECT * FROM requests")
    request_by_id = {row["request_id"]: row for row in request_rows}
    fragment_rows = _rows(connection, "SELECT * FROM request_fragments")
    hop_rows = _rows(connection, "SELECT * FROM request_hops ORDER BY id")
    interval_rows = _rows(connection, "SELECT * FROM link_intervals")
    fragment_by_request = defaultdict(list)
    for row in fragment_rows:
        fragment_by_request[row["request_id"]].append(row)
    hop_by_request = defaultdict(list)
    for row in hop_rows:
        hop_by_request[row["request_id"]].append(row)

    for expected in truth["requests"]:
        request_id = expected["request_id"]
        if expected.get("excluded_by_load_error"):
            checker.check(
                request_id not in request_by_id,
                f"{request_id}: E_LOAD 终端请求未进入运行期",
            )
            continue
        checker.check(
            request_id in request_by_id,
            f"{request_id}: 运行期请求已写入 SQLite",
        )
        if request_id not in request_by_id:
            continue
        actual = request_by_id[request_id]
        raw_request = next(
            item
            for item in engineering["requests"]
            if item["request_id"] == request_id
        )
        reference = _reference_match(
            raw_request["destination"],
            policies,
            priorities,
            raw_request["requested_at_us"],
        )
        checker.equal(
            expected["winner_policy_id"],
            reference["winner_policy_id"],
            f"{request_id}: 解析真值与独立LPM一致",
        )
        checker.equal(
            actual["matched_policy_id"],
            reference["winner_policy_id"],
            f"{request_id}: SQLite匹配策略与独立LPM一致",
        )
        checker.equal(
            actual["matched_prefix_normalized"],
            reference["prefix_normalized"],
            f"{request_id}: 归一命中前缀与独立LPM一致",
        )
        checker.equal(
            actual["prefix_length"],
            reference["prefix_length"],
            f"{request_id}: 最长前缀长度与独立LPM一致",
        )
        same_ids = sorted(
            candidate["policy_id"]
            for candidate in json.loads(
                actual["same_length_candidates_json"]
            )
        )
        checker.equal(
            same_ids,
            sorted(reference["same_length_candidate_ids"]),
            f"{request_id}: 等长候选集合与独立LPM一致",
        )
        checker.equal(
            actual["next_hop"],
            reference["next_hop"],
            f"{request_id}: 下一跳与独立LPM一致",
        )

    expected_diagnoses = truth["expected_runtime_diagnoses"]
    for request_id, expected_diagnosis in expected_diagnoses.items():
        checker.equal(
            request_by_id[request_id]["diagnosis"],
            expected_diagnosis,
            f"{request_id}: 运行期诊断类别",
        )

    reference_conflicts = _reference_conflicts(policies, priorities)
    db_conflicts = _rows(connection, "SELECT * FROM conflicts")
    checker.equal(
        sorted(conflict["relay_id"] for conflict in reference_conflicts),
        sorted(conflict["relay_id"] for conflict in db_conflicts),
        "封装互斥冲突中继集合",
    )
    conflict_by_relay = {
        conflict["relay_id"]: conflict for conflict in reference_conflicts
    }
    for row in db_conflicts:
        reference = conflict_by_relay.get(row["relay_id"])
        checker.check(
            reference is not None,
            f"{row['relay_id']}: 冲突中继可由独立检测重放",
        )
        if reference:
            source_a = json.loads(row["source_a_json"])
            source_b = json.loads(row["source_b_json"])
            checker.equal(
                sorted([source_a["policy_id"], source_b["policy_id"]]),
                reference["policy_ids"],
                f"{row['relay_id']}: 冲突两条策略来源",
            )
            checker.equal(
                [row["overlap_from_us"], row["overlap_to_us"]],
                [
                    reference["effective_scope"]["from_us"],
                    reference["effective_scope"]["to_us"],
                ],
                f"{row['relay_id']}: 冲突生效范围",
            )

    for request_id in truth.get("blackhole_requests", []):
        actual = request_by_id[request_id]
        checker.check(
            actual["matched_policy_id"] is not None
            and actual["next_hop"] is None,
            f"{request_id}: 黑洞前缀命中但无下一跳",
        )
        checker.equal(
            actual["diagnosis"],
            "PREFIX_NO_MATCH",
            f"{request_id}: 黑洞前缀归入前缀无匹配诊断",
        )
    for request_id, row in request_by_id.items():
        if json.loads(row["same_length_candidates_json"]):
            candidates = json.loads(row["same_length_candidates_json"])
            if len(candidates) > 1 and candidates[0]["prefix_length"] == candidates[1]["prefix_length"]:
                winner = candidates[0]
                others = candidates[1:]
                checker.check(
                    all(
                        winner["priority"] > other["priority"]
                        or (
                            winner["priority"] == other["priority"]
                            and winner["sequence"] < other["sequence"]
                        )
                        for other in others
                    ),
                    f"{request_id}: 等长候选按优先级与序号唯一裁定",
                    {"winner": winner, "candidates": candidates},
                )

    checker.equal(
        len(request_rows),
        sum(
            1
            for item in truth["requests"]
            if not item.get("excluded_by_load_error")
        ),
        "运行期请求数量",
    )
    load_errors = _rows(connection, "SELECT * FROM load_errors")
    checker.equal(
        len(load_errors),
        len(truth["expected_load_errors"]),
        "E_LOAD 错误数量",
    )
    for expected in truth["expected_load_errors"]:
        checker.check(
            any(
                row["terminal_id"] == expected["terminal_id"]
                and row["field_path"] == expected["field_path"]
                for row in load_errors
            ),
            f"{expected['terminal_id']}: E_LOAD 终端标识与字段路径",
            expected,
        )

    for request_row in request_rows:
        _replay_request(
            checker,
            request_row,
            fragment_by_request[request_row["request_id"]],
            hop_by_request[request_row["request_id"]],
            interval_rows,
            policy_by_id,
            links,
        )

    grouped: dict[tuple[str, str], list[sqlite3.Row]] = defaultdict(list)
    for row in request_rows:
        grouped[(row["terminal_id"], row["material_type"])].append(row)
    summaries = _rows(connection, "SELECT * FROM accounting_summary")
    summary_by_key = {
        (row["terminal_id"], row["material_type"]): row for row in summaries
    }
    bad_request_ids: set[str] = set()
    for key, rows in grouped.items():
        expected = {
            "request_count": len(rows),
            "success_requests": sum(
                1 for row in rows if row["status"] == "success"
            ),
            "failure_count": sum(
                1 for row in rows if row["status"] != "success"
            ),
            "success_fragments": sum(row["success_fragments"] for row in rows),
            "transferred_bytes": sum(row["transferred_bytes"] for row in rows),
            "retransmissions": sum(row["retransmissions"] for row in rows),
            "total_delay_us": sum(row["total_us"] for row in rows),
            "avg_delay_us": sum(row["total_us"] for row in rows) // len(rows),
        }
        stored = summary_by_key.get(key)
        checker.check(
            stored is not None,
            f"{key[0]}/{key[1]}: 账目汇总存在",
        )
        if stored is None:
            bad_request_ids.update(row["request_id"] for row in rows)
            continue
        mismatches = [
            field
            for field, value in expected.items()
            if stored[field] != value
        ]
        checker.check(
            not mismatches,
            f"{key[0]}/{key[1]}: 逐请求明细勾稽账目",
            {"mismatches": mismatches},
        )
        if mismatches:
            bad_request_ids.update(row["request_id"] for row in rows)

    for request_id, row in request_by_id.items():
        if row["total_us"] != row["component_sum_us"]:
            bad_request_ids.add(request_id)
            checker.check(
                False,
                f"{request_id}: 总时延与分量和标记",
            )
    connection.close()

    report = {
        "status": "ok" if not checker.failures else "failed",
        "check_count": checker.checks,
        "failure_count": len(checker.failures),
        "failures": checker.failures,
        "accounting_bad_request_ids": sorted(bad_request_ids),
        "request_count": len(request_rows),
        "load_error_count": len(load_errors),
        "conflict_count": len(db_conflicts),
        "reference_conflicts": reference_conflicts,
    }
    if report_path is not None:
        report_path = Path(report_path)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="救援隧道工程独立验收核对器")
    parser.add_argument(
        "--engineering",
        default="data/rescue_tunnel_engineering.json",
    )
    parser.add_argument("--truth", default="data/parser_truth.json")
    parser.add_argument(
        "--db", default="artifacts/rescue_tunnel.sqlite3"
    )
    parser.add_argument(
        "--report", default="artifacts/verification_report.json"
    )
    args = parser.parse_args()
    report = verify(args.engineering, args.truth, args.db, args.report)
    print(
        json.dumps(
            {
                "status": report["status"],
                "check_count": report["check_count"],
                "failure_count": report["failure_count"],
                "report": args.report,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    if report["failures"]:
        print(
            json.dumps(
                report["failures"][:5],
                ensure_ascii=False,
                indent=2,
            ),
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
