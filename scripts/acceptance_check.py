#!/usr/bin/env python3
"""样本账目的独立验收核对脚本（仅标准库）。

用法:
    python3 scripts/acceptance_check.py [--input data/sample] [--output output/sample]

不调用内核引擎，直接重读输入与输出 JSON 做交叉核对，覆盖验收要点：
匹配/拒绝行号、批次容量与排序、每事件每班组唯一投递、缺口与回执期限、
去重归因主因时序、插队位移、订阅变更差异与排队保留。全部通过退出码 0。
"""

from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from gsb_kernel.io_utils import load_records  # noqa: E402


class Checker:
    def __init__(self, input_dir: str, output_dir: str):
        self.input_dir = input_dir
        self.output_dir = output_dir
        self.failures: list[str] = []
        self.passes = 0

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        if ok:
            self.passes += 1
            print(f"  PASS  {name} {detail}")
        else:
            self.failures.append(f"{name}: {detail}")
            print(f"  FAIL  {name} {detail}")

    def load_output(self, filename: str):
        with open(os.path.join(self.output_dir, filename), encoding="utf-8") as handle:
            return json.load(handle)

    def run(self) -> int:
        print(f"[acceptance] input={self.input_dir} output={self.output_dir}")
        result = self.load_output("result.json")
        self.check("result.error_code == 0", result.get("error_code") == 0, f"error_code={result.get('error_code')}")

        with open(os.path.join(self.input_dir, "catalog.json"), encoding="utf-8") as handle:
            catalog = json.load(handle)
        with open(os.path.join(self.input_dir, "teams.json"), encoding="utf-8") as handle:
            teams_doc = json.load(handle)
        teams = {t["team_id"]: t for t in teams_doc["teams"]}
        with open(os.path.join(self.input_dir, "config.json"), encoding="utf-8") as handle:
            config = json.load(handle)
        events = load_records(os.path.join(self.input_dir, "events.jsonl"), "event_id")
        rules = load_records(os.path.join(self.input_dir, "subscriptions.jsonl"), "rule_id")
        receipts = load_records(os.path.join(self.input_dir, "receipts.jsonl"), "receipt_id") \
            if os.path.exists(os.path.join(self.input_dir, "receipts.jsonl")) else []

        batches_doc = self.load_output("delivery_batches.json")
        gaps_doc = self.load_output("confirmation_gaps.json")
        dup_doc = self.load_output("duplicate_attribution.json")
        changes_doc = self.load_output("subscription_changes.json")
        rej_doc = self.load_output("rejections.json")
        audit = self.load_output("audit_summary.json")

        event_ids = {e["event_id"] for e in events}
        rule_ids = {r["rule_id"] for r in rules}
        for ch in changes_doc["changes"]:
            for r in ch.get("rules_after", []):
                rule_ids.add(r["rule_id"])
            if ch.get("rule"):
                rule_ids.add(ch["rule"]["rule_id"])

        # 1. 拒绝行号与源文件一致
        line_by_id = {e["event_id"]: int(e["_source_line"]) for e in events}
        for rej in rej_doc["rejections"]:
            src_line = rej["source_line"]
            with open(rej["source_file"], encoding="utf-8") as handle:
                physical = handle.read().splitlines()[src_line - 1]
            self.check(
                f"rejection-line-{rej['event_id']}",
                json.loads(physical)["event_id"] == rej["event_id"],
                f"line={src_line} code={rej['reason_code']}",
            )
        rejected_ids = {r["event_id"] for r in rej_doc["rejections"]}
        self.check("rejection-count", len(rej_doc["rejections"]) == 3, f"n={len(rej_doc['rejections'])}")

        # 2. 批次容量、位点连续、批内按紧急度排序
        all_deliveries = batches_doc["deliveries"]
        pair_set: set[tuple[str, str]] = set()
        for batch in batches_doc["batches"]:
            cap = teams[batch["team_id"]]["capacity"]
            items = batch["items"]
            self.check(
                f"capacity-{batch['batch_id']}",
                len(items) <= cap,
                f"delivered={len(items)} cap={cap}",
            )
            positions = [it["delivery_position"] for it in items]
            self.check(f"positions-{batch['batch_id']}", positions == list(range(1, len(items) + 1)), str(positions))
            urg = [it["urgency"] for it in items]
            ordered = all(
                (urg[i] > urg[i + 1])
                or (urg[i] == urg[i + 1] and (items[i]["occur_time"] < items[i + 1]["occur_time"]
                                            or (items[i]["occur_time"] == items[i + 1]["occur_time"]
                                                and items[i]["event_id"] <= items[i + 1]["event_id"])))
                for i in range(len(items) - 1)
            )
            self.check(f"batch-order-{batch['batch_id']}", ordered, f"urgencies={[round(u, 1) for u in urg]}")
            for it in items:
                pair = (it["team_id"], it["event_id"])
                self.check(f"trace-{it['delivery_id']}", it["event_id"] in event_ids and not it["event_id"] in rejected_ids
                           and all(rid in rule_ids for rid in it["matched_rule_ids"]),
                           f"{pair} rules={it['matched_rule_ids']}")
                pair_set.add(pair)

        self.check("unique-team-event-deliveries", len(pair_set) == len(all_deliveries),
                    f"deliveries={len(all_deliveries)} unique_pairs={len(pair_set)}")

        # 3. 回执期限 -> 缺口独立重算
        earliest_receipt: dict[tuple[str, str], dict] = {}
        for rc in receipts:
            key = (rc["team_id"], rc["event_id"])
            if key not in earliest_receipt or rc["ack_time"] < earliest_receipt[key]["ack_time"]:
                earliest_receipt[key] = rc
        expected_gap_delivery_ids: set[str] = set()
        for d in all_deliveries:
            timeout = teams[d["team_id"]].get("ack_timeout_minutes") or config["ack_timeout_minutes"]
            deadline = d["dispatch_time"] + timeout
            rc = earliest_receipt.get((d["team_id"], d["event_id"]))
            if rc is None or rc["ack_time"] > deadline:
                expected_gap_delivery_ids.add(d["delivery_id"])
        actual_delivered_gaps = {g["delivery_id"] for g in gaps_doc["gaps"] if g["gap_type"] == "DELIVERED_UNACKED"}
        self.check("gap-recompute-delivered-unacked",
                   expected_gap_delivery_ids == actual_delivered_gaps,
                   f"expected={len(expected_gap_delivery_ids)} actual={len(actual_delivered_gaps)} "
                   f"missing={sorted(expected_gap_delivery_ids - actual_delivered_gaps)} extra={sorted(actual_delivered_gaps - expected_gap_delivery_ids)}")
        for g in gaps_doc["gaps"]:
            if g["gap_type"] == "DELIVERED_UNACKED":
                self.check(f"gap-has-delivery-{g['gap_id']}", g["delivery_id"] is not None)
            else:
                self.check(f"deferred-not-counted-{g['gap_id']}", g["counts_as_confirmation_gap"] is False and g["delivery_id"] is None)
        deferred_gaps = [g for g in gaps_doc["gaps"] if g["gap_type"] == "DEFERRED_UNDELIVERED"]
        delivered_pairs = pair_set
        for g in deferred_gaps:
            self.check(f"deferred-pair-not-delivered-{g['gap_id']}",
                       (g["team_id"], g["event_id"]) not in delivered_pairs,
                       f"{g['team_id']}/{g['event_id']} delay={g['delay_windows']}")

        # 4. 去重归因：每对一条 canonical；主因为最早来源
        attr_pairs = set()
        for a in dup_doc["attributions"]:
            key = (a["team_id"], a["event_id"])
            attr_pairs.add(key)
            self.check(f"attr-canonical-{a['attribution_id']}",
                       a["canonical_delivery_count"] == 1 and a["delivery_id"]
                       and (a["team_id"], a["event_id"]) in delivered_pairs)
            src_times = [s["trigger_time"] for s in a["sources"]]
            self.check(f"attr-primary-earliest-{a['attribution_id']}",
                       a["primary_attribution"] == a["sources"][0]["source_kind"]
                       and src_times == sorted(src_times),
                       f"primary={a['primary_attribution']} sources={[(s['source_kind'], s['trigger_time']) for s in a['sources']]}")
        # 去重后每事件每班组在批次中仅剩一条（已由 unique 检查覆盖），归因对均为重复对
        self.check("attr-count-consistency",
                   dup_doc["summary"]["attribution_pair_count"] == len(dup_doc["attributions"]))

        # 5. 插队重排：before/after 排序与位移集合
        for p in batches_doc["preemption_reorders"]:
            cap = p["capacity"]
            before_ids = [x["event_id"] for x in p["before_order"]]
            after_ids = [x["event_id"] for x in p["after_order"]]
            before_sorted = all(
                p["before_order"][i]["urgency"] >= p["before_order"][i + 1]["urgency"]
                for i in range(len(p["before_order"]) - 1)
            )
            after_sorted = all(
                p["after_order"][i]["urgency"] >= p["after_order"][i + 1]["urgency"]
                for i in range(len(p["after_order"]) - 1)
            )
            expected_displaced = [eid for eid in before_ids[:cap] if eid not in after_ids[:cap]]
            actual_displaced = [x["event_id"] for x in p["deferred_by_preemption"]]
            self.check(f"preempt-order-{p['preemption_id']}", before_sorted and after_sorted,
                       f"{p['trigger_event_id']}/{p['team_id']}")
            self.check(f"preempt-displaced-{p['preemption_id']}",
                       expected_displaced == actual_displaced,
                       f"expected={expected_displaced} actual={actual_displaced}")
            self.check(f"preempt-capacity-{p['preemption_id']}", p["capacity_check"]["within_capacity"])

        # 6. 订阅变更差异与排队保留
        delivery_by_pair = {(d["team_id"], d["event_id"]): d for d in all_deliveries}
        for ch in changes_doc["changes"]:
            self.check(f"change-diff-keys-{ch['change_id']}",
                       "added_rule_hits" in ch["match_diff"] and "removed_rule_hits" in ch["match_diff"])
            for aff in ch["affected_queued_events"]:
                d = delivery_by_pair.get((aff["team_id"], aff["event_id"]))
                if d is not None:
                    self.check(
                        f"change-retention-{ch['change_id']}-{aff['event_id']}",
                        sorted(d["matched_rule_ids"]) == sorted(aff["locked_rule_ids"]),
                        f"locked={aff['locked_rule_ids']} delivered={d['matched_rule_ids']} window={d['window_index']}",
                    )

        # 7. 内核自报不变量
        for chk in audit["invariant_checks"]:
            self.check(f"invariant-{chk['check']}", chk["ok"], chk["detail"])

        print(f"\n[acceptance] PASS={self.passes} FAIL={len(self.failures)}")
        if self.failures:
            print("失败项:")
            for failure in self.failures:
                print(" -", failure)
            return 1
        print("[acceptance] 全部验收核对通过")
        return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    default_input = os.path.join(ROOT, "data", "sample")
    default_output = os.path.join(ROOT, "output", "sample")
    parser.add_argument("--input", default=default_input)
    parser.add_argument("--output", default=default_output)
    args = parser.parse_args()
    return Checker(args.input, args.output).run()


if __name__ == "__main__":
    raise SystemExit(main())
