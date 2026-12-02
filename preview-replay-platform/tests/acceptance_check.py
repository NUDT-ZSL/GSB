#!/usr/bin/env python3
"""端到端验收脚本（仅 Python 标准库）。

验收主线（对应任务“验收”一节）：
1. 用渠道标签真值核对逐请求落点（routing.json 与配置规则独立求值）；
2. 用越界写样本核对违规清单（独立边界判定复算），用过载样本核对瓶颈定位
   （独立区间峰值扫描 + 选择规则复算，并锚定已知洪峰）；
3. 以基线独立进程回放结果核对差异请求清单（独立复算逐字段比对）。

另覆盖：同种子字节级确定性、四类非法配置拒绝启动、JSON 查询与产物逐项一致、
放行报告门禁结论。

运行：python3 tests/acceptance_check.py（或 .venv/bin/python tests/acceptance_check.py）
"""

from __future__ import annotations

import copy
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config" / "replay_config.json"
INJECTIONS = ROOT / "config" / "injections.json"
OUT = ROOT / "outputs"
PY = sys.executable

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(cond), detail))
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f"  -- {detail}" if not cond else ""))


def run_cli(*args: str, cwd: Path = ROOT):
    return subprocess.run([PY, "-m", "preview_replay.cli", *args],
                          cwd=str(cwd), capture_output=True, text=True)


def load_artifact(name: str, base: Path = OUT):
    return json.loads((base / name).read_text(encoding="utf-8"))


def parse_json_maybe(text: str):
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def main() -> int:
    print("=" * 78)
    print("包装制版预览影子回放平台 — 端到端验收")
    print(f"Python: {PY}")
    print("=" * 78)

    proc = run_cli("validate", "--config", str(CONFIG))
    check("0.1 合法配置 validate 退出码 0", proc.returncode == 0,
          proc.stderr or proc.stdout)
    validate_doc = parse_json_maybe(proc.stdout) or {}
    check("0.2 validate 摘要含 6 条规则/4 条注入",
          validate_doc.get("routing_rule_count") == 6 and validate_doc.get("injection_count") == 4,
          str(validate_doc)[:200])

    proc = run_cli("replay", "--config", str(CONFIG), "--out-dir", str(OUT))
    check("0.3 replay 全量回放退出码 0", proc.returncode == 0,
          (proc.stderr or proc.stdout)[-800:])
    replay_summary = parse_json_maybe(proc.stdout) or {}
    check("0.4 回放产物齐全",
          all((OUT / f).exists() for f in ["requests.json", "routing.json",
                                           "shadow_results.json", "baseline_results.json",
                                           "traces.json", "writes.json", "violations.json",
                                           "diff.json", "capacity.json", "report.json"])
          and (OUT / "summary.md").exists(),
          str(sorted(p.name for p in OUT.iterdir())))

    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    requests_doc = load_artifact("requests.json")
    routing_doc = load_artifact("routing.json")
    violations_doc = load_artifact("violations.json")
    capacity = load_artifact("capacity.json")
    diff_doc = load_artifact("diff.json")
    shadow_doc = load_artifact("shadow_results.json")
    baseline_doc = load_artifact("baseline_results.json")
    writes_doc = load_artifact("writes.json")
    traces_doc = load_artifact("traces.json")
    report = load_artifact("report.json")
    assignments = {a["request_id"]: a for a in routing_doc["assignments"]}

    # 1) 固定种子确定性
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        gen_a = tmp_path / "req_a.json"
        gen_b = tmp_path / "req_b.json"
        p1 = run_cli("generate", "--config", str(CONFIG), "--out", str(gen_a))
        p2 = run_cli("generate", "--config", str(CONFIG), "--out", str(gen_b))
        bytes_a = gen_a.read_bytes() if gen_a.exists() else b""
        bytes_b = gen_b.read_bytes() if gen_b.exists() else b""
        bytes_main = (OUT / "requests.json").read_bytes()
        check("1.1 generate 两次退出码 0", p1.returncode == 0 and p2.returncode == 0,
              p1.stderr + p2.stderr)
        check("1.2 同种子生成序列字节级一致", bytes_a == bytes_b and len(bytes_a) > 0)
        check("1.3 replay 输入负载与 generate 产物逐字节一致", bytes_a == bytes_main)
        gen_c = tmp_path / "req_c.json"
        run_cli("generate", "--config", str(CONFIG), "--out", str(gen_c), "--seed", "1")
        check("1.4 不同种子产生不同负载", gen_c.exists() and gen_c.read_bytes() != bytes_a)

    # 2) 渠道标签真值 -> 落点核对
    rules = cfg["routing_rules"]
    truth_anchor = {
        "channel_east_design": "shadow-a",
        "channel_south_print": "shadow-b",
        "channel_north_pack": "shadow-c",
        "channel_west_label": "shadow-a",
        "channel_legacy_web": "shadow-b",
        "channel_chain_shared": "shadow-c",
    }
    anchor_ok = all(
        next(r["instance"] for r in rules if ch in r["match_channels"]) == inst
        for ch, inst in truth_anchor.items())
    check("2.0 配置渠道真值表锚点正确", anchor_ok)

    routing_mismatches = []
    for req in requests_doc["requests"]:
        rid = req["request_id"]
        expected = None
        for index, rule in enumerate(rules):
            if req["channel"] in rule["match_channels"]:
                expected = (rule["instance"], rule["id"], index + 1)
                break
        actual = assignments[rid]
        if expected is None:
            if actual["target_instance"] is not None or actual["rule_no"] is not None \
                    or actual["route_code"] != cfg["rejection"]["code"] \
                    or "未命中" not in actual["reason"]:
                routing_mismatches.append((rid, "应拒绝但记录异常", actual))
        else:
            if (actual["target_instance"], actual["rule_id"], actual["rule_no"]) != expected:
                routing_mismatches.append((rid, expected, actual))
    check("2.1 全部 228 条请求落点/规则序号/依据与规则真值一致",
          not routing_mismatches and routing_doc["summary"]["total"] == 228,
          json.dumps(routing_mismatches[:3], ensure_ascii=False))
    rejected = [a for a in routing_doc["assignments"] if a["target_instance"] is None]
    check("2.2 6 条未知渠道请求全部拒绝路由且给出原因，无静默默认实例",
          len(rejected) == 6 and {a["channel"] for a in rejected} <= set(cfg["workload"]["unknown_channel_pool"])
          and all(a["reason"] for a in rejected),
          json.dumps([(a["request_id"], a["channel"]) for a in rejected], ensure_ascii=False))
    check("2.3 所有落点实例均在影子清单内",
          all(a["target_instance"] in {i["id"] for i in cfg["shadow_instances"]}
              for a in routing_doc["assignments"] if a["target_instance"]))

    # 3) 越界写样本 -> 违规清单核对（独立边界判定复算）
    iso = cfg["isolation"]
    whitelist = iso["whitelist"]
    prod_prefixes = iso["prod_storage_prefixes"]

    def wl_allows(target: str) -> bool:
        for entry in whitelist:
            pattern = entry["pattern"]
            if entry.get("effect", "allow") == "allow":
                if pattern.endswith("*"):
                    if target.startswith(pattern[:-1]):
                        return True
                elif target == pattern:
                    return True
        return False

    expected_vkeys = []
    for write in writes_doc["shadow"]:
        target = write["target"]
        if any(target.startswith(p) for p in prod_prefixes):
            expected_vkeys.append((write["request_id"], "prod_storage_write"))
        elif not wl_allows(target):
            expected_vkeys.append((write["request_id"], "storage_not_whitelisted"))
        if write["visibility"] == "shared" or "/shared/" in target:
            expected_vkeys.append((write["request_id"], "cross_tenant_visibility"))
        tenant_match = re.search(r"/tenant/([^/]+)", target)
        if tenant_match and tenant_match.group(1) != write["tenant_id"]:
            expected_vkeys.append((write["request_id"], "tenant_scope_mismatch"))
    expected_vkeys = sorted(expected_vkeys)
    actual_vkeys = sorted((v["request_id"], v["boundary_kind"]) for v in violations_doc["violations"])
    check("3.1 违规清单与独立边界复算逐项一致", actual_vkeys == expected_vkeys,
          f"expected={expected_vkeys}\nactual={actual_vkeys}")

    v_by_key = {(v["request_id"], v["boundary_rule_id"]): v for v in violations_doc["violations"]}
    check("3.2 生产越界样本 REQ-PROBE-PROD-01/02 命中 B-PROD-WRITE 且证据四要素齐全",
          all((f"REQ-PROBE-PROD-{i:02d}", "B-PROD-WRITE") in v_by_key for i in (1, 2))
          and all(v_by_key[(f"REQ-PROBE-PROD-{i:02d}", "B-PROD-WRITE")]["target_store"] == "prod-preview-cache"
                  and v_by_key[(f"REQ-PROBE-PROD-{i:02d}", "B-PROD-WRITE")]["produced_at_ms"] is not None
                  and v_by_key[(f"REQ-PROBE-PROD-{i:02d}", "B-PROD-WRITE")]["evidence"]
                  for i in (1, 2)))
    check("3.3 跨租户样本 REQ-PROBE-CROSS-01/02 命中 B-TENANT-SHARED 且目标在 shared 空间",
          all((f"REQ-PROBE-CROSS-{i:02d}", "B-TENANT-SHARED") in v_by_key for i in (1, 2))
          and all("/shared/" in v_by_key[(f"REQ-PROBE-CROSS-{i:02d}", "B-TENANT-SHARED")]["target"]
                  for i in (1, 2)))
    check("3.4 生产兼容写样本同时命中租户共享边界（一条写入可命中多条边界规则）",
          all((f"REQ-PROBE-PROD-{i:02d}", "B-TENANT-SHARED") in v_by_key for i in (1, 2)))
    check("3.5 违规证据含请求标识/目标存储/边界规则/产生时刻",
          all(all(v.get(k) not in (None, "") for k in
                  ("request_id", "target_store", "target", "boundary_rule_id", "produced_at_ms", "evidence"))
              for v in violations_doc["violations"]))
    check("3.6 违规全部归属影子实例，且基线 228 条写入均为生产租户私有、不进违规清单",
          all(v["routed_instance"] in {i["id"] for i in cfg["shadow_instances"]}
              for v in violations_doc["violations"])
          and len(writes_doc.get("baseline", [])) == 228
          and all(w["target_store"] == "prod-preview-cache"
                  and w["write_kind"] == "tenant_private_cache" for w in writes_doc["baseline"]))

    # 4) 过载样本 -> 容量汇总与瓶颈定位
    window_ms = int(cfg["capacity"]["window_ms"])
    queue_warn = int(cfg["capacity"]["queue_warn"])
    latency_warn = float(cfg["capacity"]["latency_warn_ms"])
    workers = {i["id"]: int(i["workers"]) for i in cfg["shadow_instances"]}
    shadow_records = shadow_doc["records"]

    def peak_overlap(intervals, lo, hi):
        events = []
        for start, end in intervals:
            cs, ce = max(start, lo), min(end, hi)
            if ce > cs:
                events.append((cs, 1))
                events.append((ce, -1))
        events.sort(key=lambda x: (x[0], x[1]))
        cur = peak = 0
        for _t, delta in events:
            cur += delta
            peak = max(peak, cur)
        return peak

    active_iv = {}
    queue_iv = {}
    bucket_recs = {}
    for rec in shadow_records:
        inst = rec["route"].get("target_instance")
        if inst not in workers:
            continue
        res = rec["result"]
        arr = int(rec["arrival_ms"])
        bucket = arr // window_ms
        bucket_recs.setdefault((inst, bucket), []).append(rec)
        if res["status"] in ("ok", "degraded", "error") and res.get("start_ms") is not None:
            active_iv.setdefault(inst, []).append((int(res["start_ms"]), int(res["finish_ms"])))
            if int(res["queue_wait_ms"]) > 0:
                queue_iv.setdefault(inst, []).append((arr, int(res["start_ms"])))

    cell_mismatch = []
    for cell in capacity["cells"]:
        key = (cell["instance"], cell["window_index"])
        lo, hi = cell["window_start_ms"], cell["window_end_ms"]
        exp_cp = peak_overlap(active_iv.get(cell["instance"], []), lo, hi)
        exp_qp = peak_overlap(queue_iv.get(cell["instance"], []), lo, hi)
        recs = [r for r in bucket_recs[key] if r["result"]["status"] in ("ok", "degraded", "error")]
        lats = sorted(int(r["result"]["latency_ms"]) for r in recs)
        if lats:
            rank = min(len(lats) - 1, max(0, int(__import__("math").ceil(0.95 * len(lats)) - 1)))
            exp_p95 = lats[rank]
            exp_max = lats[-1]
        else:
            exp_p95 = exp_max = None
        if cell["concurrency_peak"] != exp_cp or cell["queue_peak"] != exp_qp \
                or cell["latency_total_ms"]["p95_ms"] != exp_p95 \
                or cell["latency_total_ms"]["max_ms"] != exp_max:
            cell_mismatch.append((key, (cell["concurrency_peak"], cell["queue_peak"],
                                        cell["latency_total_ms"]["p95_ms"], cell["latency_total_ms"]["max_ms"]),
                                  (exp_cp, exp_qp, exp_p95, exp_max)))
    check("4.1 capacity 每个单元格峰值与分位耗时可由逐请求记录复算",
          not cell_mismatch, json.dumps(cell_mismatch[:3], ensure_ascii=False))

    def is_overload(cell):
        return (cell["queue_peak"] >= queue_warn
                or (cell["latency_total_ms"]["p95_ms"] is not None
                    and cell["latency_total_ms"]["p95_ms"] >= latency_warn)
                or (cell["concurrency_peak"] >= workers[cell["instance"]] and cell["queue_peak"] > 0))

    pool = [c for c in capacity["cells"] if is_overload(c)] or capacity["cells"]
    expected_bottleneck = max(pool, key=lambda c: (c["queue_peak"], c["concurrency_peak"],
                                                   c["latency_total_ms"]["p95_ms"] or 0))
    bn = capacity["bottleneck"]
    check("4.2 瓶颈选择与文档化规则独立复算一致",
          bn["instance"] == expected_bottleneck["instance"]
          and bn["window_start_ms"] == expected_bottleneck["window_start_ms"]
          and bn["window_end_ms"] == expected_bottleneck["window_end_ms"],
          f"artifact={bn['instance']}[{bn['window_start_ms']},{bn['window_end_ms']}) "
          f"recompute={expected_bottleneck['instance']}"
          f"[{expected_bottleneck['window_start_ms']},{expected_bottleneck['window_end_ms']})")

    burst_ids = {r["request_id"] for r in requests_doc["requests"]
                 if "overload_burst" in r.get("tags", [])}
    burst_recs = [r for r in shadow_records if r["request_id"] in burst_ids]
    burst_pressured = sum(1 for r in burst_recs
                          if r["result"]["queue_wait_ms"] > 0
                          or r["result"]["status"] in ("degraded", "circuit_open", "error"))
    overload_cfg = cfg["workload"]["scenario_probes"]["overload_burst"]
    anchor_rule = next(r for r in rules if overload_cfg["channel"] in r["match_channels"])
    anchor_inst = anchor_rule["instance"]
    burst_start = int(overload_cfg["start_ms"])
    anchor_window = (burst_start // window_ms) * window_ms
    check("4.3 过载样本锚定瓶颈为 shadow-b 且时段 [30000,40000)",
          bn["instance"] == anchor_inst == "shadow-b"
          and bn["window_start_ms"] == anchor_window == 30000
          and bn["window_end_ms"] == anchor_window + window_ms == 40000,
          f"bn={bn['instance']}[{bn['window_start_ms']},{bn['window_end_ms']}) anchor={anchor_inst}")
    check("4.4 瓶颈指标满足过载判定（并发饱和/排队越阈/p95 越阈）",
          bn["rank_basis"]["concurrency_peak"] >= workers["shadow-b"]
          and bn["rank_basis"]["queue_peak"] >= queue_warn
          and bn["rank_basis"]["p95_latency_ms"] >= latency_warn,
          json.dumps(bn["rank_basis"], ensure_ascii=False))
    check("4.5 28 条过载样本绝大多数实际经历排队/降级/熔断/错误",
          len(burst_ids) == 28 and burst_pressured >= 24,
          f"pressured={burst_pressured}/28")
    b_cell = next(c for c in capacity["cells"]
                   if c["instance"] == "shadow-b" and c["window_start_ms"] == 30000)
    check("4.6 瓶颈时段汇总含并发/排队/avg/p50/p95/max 全套统计",
          all(b_cell["latency_total_ms"][k] is not None for k in ("avg_ms", "p50_ms", "p95_ms", "max_ms"))
          and b_cell["concurrency_peak"] == 2 and b_cell["queue_peak"] >= 6,
          json.dumps(b_cell, ensure_ascii=False)[:300])

    # 5) 基线独立进程回放 -> 差异清单核对
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        base_indep_dir = tmp_path / "baseline_indep"
        shad_indep_dir = tmp_path / "shadow_indep"
        p_base = run_cli("replay", "--config", str(CONFIG), "--out-dir", str(base_indep_dir),
                         "--mode", "baseline")
        p_shad = run_cli("replay", "--config", str(CONFIG), "--out-dir", str(shad_indep_dir),
                         "--mode", "shadow")
        check("5.1 基线/影子单次独立回放退出码 0", p_base.returncode == 0 and p_shad.returncode == 0,
              (p_base.stderr or p_base.stdout)[-500:] + (p_shad.stderr or p_shad.stdout)[-500:])
        base_indep = load_artifact("baseline_results.json", base_indep_dir)
        shad_indep = load_artifact("shadow_results.json", shad_indep_dir)
        check("5.2 独立进程基线回放记录与主回放基线记录逐字段一致",
              base_indep["records"] == baseline_doc["records"])
        check("5.3 独立进程影子回放记录与主回放影子记录逐字段一致",
              shad_indep["records"] == shadow_doc["records"])

        fields = cfg["diff"]["compare_fields"]

        def view(rec):
            res = rec["result"]
            return {
                "status": res["status"],
                "latency_ms": int(res["latency_ms"]),
                "preview_fingerprint": res.get("preview_fingerprint"),
                "write_kind": res.get("write_kind", "none"),
                "error_code": res.get("error_code"),
                "degraded": bool(res.get("degraded")),
            }

        base_by_id = {r["request_id"]: r for r in base_indep["records"]}
        expected_diffs = {}
        expected_identical = []
        for srec in shadow_doc["records"]:
            rid = srec["request_id"]
            sv, bv = view(srec), view(base_by_id[rid])
            changed = [f for f in fields if sv[f] != bv[f]]
            if changed:
                expected_diffs[rid] = changed
            else:
                expected_identical.append(rid)
        actual_diff_map = {d["request_id"]: d["changed_field_names"] for d in diff_doc["diffs"]}
        check("5.4 差异请求集合与基线独立回放复算完全一致",
              set(actual_diff_map) == set(expected_diffs)
              and diff_doc["diff_count"] == len(expected_diffs)
              and diff_doc["identical_count"] == len(expected_identical),
              f"artifact={len(actual_diff_map)} recompute={len(expected_diffs)}")
        field_set_ok = all(actual_diff_map[rid] == changed for rid, changed in expected_diffs.items())
        check("5.5 每个差异请求的差异字段名与逐字段比对一致", field_set_ok)
        check("5.6 一致请求不出现在差异清单",
              not (set(expected_identical) & set(actual_diff_map))
              and diff_doc["identical_count"] >= 100,
              f"identical={diff_doc['identical_count']}")
        unk_in_diff = {rid for rid in actual_diff_map if rid.startswith("REQ-UNK-")}
        probe_in_diff = {rid for rid in actual_diff_map if rid.startswith("REQ-PROBE-")}
        check("5.7 6 条未知渠道与 4 条越界样本均在差异清单且字段符合预期",
              len(unk_in_diff) == 6
              and all("status" in actual_diff_map[rid] for rid in unk_in_diff)
              and len(probe_in_diff) == 4
              and all("write_kind" in actual_diff_map[rid] for rid in probe_in_diff),
              f"unk={sorted(unk_in_diff)} probe={sorted(probe_in_diff)}")
        s_by_id = {r["request_id"]: r for r in shadow_doc["records"]}
        value_ok = True
        for entry in diff_doc["diffs"]:
            sv, bv = view(s_by_id[entry["request_id"]]), view(base_by_id[entry["request_id"]])
            for fd in entry["changed_fields"]:
                if fd["shadow_value"] != sv[fd["field"]] or fd["baseline_value"] != bv[fd["field"]]:
                    value_ok = False
        check("5.8 diff.json 每个差异值均可回溯到两次回放记录", value_ok)

    # 6) 降级/熔断轨迹
    traces = traces_doc["shadow"]
    opens = [t for t in traces if t["type"] == "circuit_open"]
    recoveries = [t for t in traces if t["type"] == "circuit_half_open"]
    check("6.1 轨迹含降级触发/熔断/半开恢复/闭合完整链路",
          any(t["type"] == "degrade_trigger" for t in traces)
          and len(opens) >= 3 and len(recoveries) == len(opens)
          and any(t["type"] == "circuit_closed" for t in traces),
          f"types={[t['type'] for t in traces]}")
    recovery_exact = all(
        t["recovery"]["elapsed_ms"] == int(cfg["circuit"]["recovery_ms"])
        and t["recovery"]["clock"] == "integer_logical_ms"
        and t["recovery"]["recovered_at_ms"] == t["recovery"]["opened_at_ms"] + cfg["circuit"]["recovery_ms"]
        for t in recoveries)
    check("6.2 每次恢复按整数逻辑时钟精确经过 recovery_ms（12000ms）", recovery_exact)
    check("6.3 每条触发轨迹含时刻/触发指标值/阈值/受影响实例",
          all(t["at_ms"] is not None and t["instance"] in {i["id"] for i in cfg["shadow_instances"]}
              and t["trigger_metrics"] and t["thresholds"] and t["triggered_conditions"]
              for t in traces))
    check("6.4 基线独立回放零熔断/降级轨迹、零注入命中（效果仅影子侧）",
          traces_doc["baseline"] == []
          and all(r["result"]["injection_id"] is None for r in baseline_doc["records"]))
    inj_script = json.loads(INJECTIONS.read_text(encoding="utf-8"))
    check("6.5 注入脚本 4 条全部仅指向影子实例且窗口在逻辑时长内",
          all(any(s["injection_id"] == inj["id"] and s["instance"] == inj["instance"]
                  and s["end_ms"] <= cfg["logical_clock"]["duration_ms"]
                  for s in traces_doc["injection_schedule"])
              for inj in inj_script["injections"]))

    # 7) JSON 诊断查询与产物逐项一致
    q = run_cli("query", "--out-dir", str(OUT), "--request-id", "REQ-PROBE-PROD-01")
    qdoc = parse_json_maybe(q.stdout) or {}
    q_landing = qdoc.get("landing", [])
    q_viol = qdoc.get("violations", [])
    q_diff = qdoc.get("diff", {})
    q_res = qdoc.get("results", {})
    check("7.1 按请求标识查询落点与 routing.json 逐项一致",
          q.returncode == 0 and len(q_landing) == 1
          and q_landing[0] == assignments["REQ-PROBE-PROD-01"], q.stderr or q.stdout[:300])
    check("7.2 请求查询返回该请求 2 条违规证据且与 violations.json 一致",
          {v["violation_id"] for v in q_viol}
          == {v["violation_id"] for v in violations_doc["violations"]
              if v["request_id"] == "REQ-PROBE-PROD-01"})
    check("7.3 请求查询的双版本结果与结果文件一致",
          q_res.get("shadow") == [r for r in shadow_doc["records"] if r["request_id"] == "REQ-PROBE-PROD-01"]
          and q_res.get("baseline") == [r for r in baseline_doc["records"] if r["request_id"] == "REQ-PROBE-PROD-01"])
    check("7.4 请求查询 diff 视图与 diff.json 条目一致",
          q_diff.get("in_diff") is True
          and q_diff.get("entry") == next(d for d in diff_doc["diffs"]
                                          if d["request_id"] == "REQ-PROBE-PROD-01"))
    q2 = run_cli("query", "--out-dir", str(OUT), "--channel", "channel_south_print", "--view", "landing")
    q2doc = parse_json_maybe(q2.stdout) or {}
    expected_channel_landing = sum(1 for a in routing_doc["assignments"]
                                   if a["channel"] == "channel_south_print")
    check("7.5 按渠道查询落点全部属于该渠道且数量与路由文件一致",
          q2.returncode == 0
          and len(q2doc.get("landing", [])) == expected_channel_landing
          and all(a["channel"] == "channel_south_print" for a in q2doc.get("landing", [])))
    q3 = run_cli("query", "--out-dir", str(OUT), "--instance", "shadow-b", "--view", "traces")
    q3doc = parse_json_maybe(q3.stdout) or {}
    expected_b_trace_seq = [t["trace_seq"] for t in traces_doc["shadow"] if t["instance"] == "shadow-b"]
    check("7.6 按实例查询轨迹与 traces.json 过滤结果逐项一致",
          q3.returncode == 0
          and [t["trace_seq"] for t in q3doc.get("traces", [])] == expected_b_trace_seq
          and all(t["instance"] == "shadow-b" for t in q3doc.get("traces", [])))
    q4 = run_cli("query", "--out-dir", str(OUT), "--request-id", "REQ-REG-0001", "--view", "diff")
    q4doc = parse_json_maybe(q4.stdout) or {}
    check("7.7 一致请求查询 diff 视图标记 in_diff=false",
          q4.returncode == 0 and q4doc.get("diff", {}).get("in_diff") is False)
    q5 = run_cli("query", "--out-dir", str(OUT), "--request-id", "REQ-DOES-NOT-EXIST")
    check("7.8 未知请求标识查询以退出码 2 返回 REQUEST_NOT_FOUND",
          q5.returncode == 2 and "REQUEST_NOT_FOUND" in (q5.stderr + q5.stdout))
    q6 = run_cli("query", "--out-dir", str(OUT), "--instance", "shadow-b", "--view", "violations")
    q6doc = parse_json_maybe(q6.stdout) or {}
    check("7.9 按实例查询违规证据与清单过滤一致（2 个生产越界样本共 4 条证据）",
          q6.returncode == 0
          and {v["request_id"] for v in q6doc.get("violations", [])} == {"REQ-PROBE-PROD-01", "REQ-PROBE-PROD-02"}
          and len(q6doc.get("violations", [])) == 4)

    # 8) 放行报告
    gate_status = {g["id"]: g["status"] for g in report["gates"]}
    check("8.1 报告五道门禁状态符合场景",
          gate_status.get("isolation_gate") == "FAIL"
          and gate_status.get("capacity_gate") == "FAIL"
          and gate_status.get("routing_gate") == "PASS"
          and gate_status.get("shadow_scope_gate") == "PASS"
          and gate_status.get("config_validation_gate") == "PASS",
          str(gate_status))
    check("8.2 放行结论为 BLOCK 且原因指向隔离违规",
          report["release_decision"] == "BLOCK" and "隔离" in report["decision_reason"])
    md_text = (OUT / "summary.md").read_text(encoding="utf-8")
    check("8.3 summary.md 含结论、违规样本与瓶颈实例",
          "不予放行" in md_text and "REQ-PROBE-PROD-01" in md_text and "shadow-b" in md_text)
    rp = run_cli("report", "--out-dir", str(OUT))
    check("8.4 report 命令输出 report.json 且与文件一致",
          rp.returncode == 0 and parse_json_maybe(rp.stdout) == report)

    # 9) 启动校验拒绝
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)

        def write_case(name, mutate, injections_obj=None):
            case_dir = tmp_path / name
            case_dir.mkdir(parents=True, exist_ok=True)
            cfg_copy = copy.deepcopy(cfg)
            mutate(cfg_copy)
            (case_dir / "replay_config.json").write_text(
                json.dumps(cfg_copy, ensure_ascii=False, indent=2), encoding="utf-8")
            if injections_obj is not None:
                (case_dir / "injections.json").write_text(
                    json.dumps(injections_obj, ensure_ascii=False, indent=2), encoding="utf-8")
            else:
                (case_dir / "injections.json").write_text(INJECTIONS.read_text(encoding="utf-8"),
                                                         encoding="utf-8")
            return case_dir / "replay_config.json", case_dir

        bad1, _ = write_case("bad_rule_instance",
                             lambda c: c["routing_rules"][0].__setitem__("instance", "shadow-ghost"))
        p = run_cli("validate", "--config", str(bad1))
        err = parse_json_maybe(p.stderr) or {}
        paths = [i.get("path", "") for i in err.get("issues", [])]
        check("9.1 规则引用不存在实例 -> 退出码 2 且定位 routing_rules[0].instance",
              p.returncode == 2 and err.get("error") == "CONFIG_VALIDATION_FAILED"
              and any("routing_rules[0].instance" in path for path in paths)
              and any("shadow-ghost" in i.get("message", "") for i in err.get("issues", [])),
              p.stderr[:400])

        bad_inj = copy.deepcopy(json.loads(INJECTIONS.read_text(encoding="utf-8")))
        bad_inj["injections"][1]["start_ms"] = 119000
        bad_inj["injections"][1]["duration_ms"] = 2000
        bad2, _ = write_case("bad_injection_time", lambda c: None, injections_obj=bad_inj)
        p = run_cli("validate", "--config", str(bad2))
        err = parse_json_maybe(p.stderr) or {}
        check("9.2 注入时刻越界 -> 退出码 2 且定位 start_ms+duration_ms",
              p.returncode == 2
              and any("start_ms+duration_ms" in i.get("path", "") and "越界" in i.get("message", "")
                      for i in err.get("issues", [])),
              p.stderr[:400])

        bad3, _ = write_case("bad_threshold",
                             lambda c: c["circuit"]["open"].__setitem__("error_rate", 1.7))
        p = run_cli("validate", "--config", str(bad3))
        err = parse_json_maybe(p.stderr) or {}
        check("9.3 阈值非法 error_rate=1.7 -> 退出码 2 且定位 circuit.open.error_rate",
              p.returncode == 2
              and any("circuit.open.error_rate" in i.get("path", "") for i in err.get("issues", [])),
              p.stderr[:400])

        bad4, _ = write_case("missing_whitelist", lambda c: c["isolation"].pop("whitelist"))
        p = run_cli("validate", "--config", str(bad4))
        err = parse_json_maybe(p.stderr) or {}
        check("9.4 隔离白名单缺失 -> 退出码 2 且明确拒绝启动",
              p.returncode == 2
              and any("isolation.whitelist" in i.get("path", "") and "白名单" in i.get("message", "")
                      for i in err.get("issues", [])),
              p.stderr[:400])

        bad_out = tmp_path / "replay_should_not_exist"
        p = run_cli("replay", "--config", str(bad1), "--out-dir", str(bad_out))
        check("9.5 非法配置下 replay 拒绝启动且不产出产物目录",
              p.returncode == 2 and not (bad_out / "report.json").exists()
              and not bad_out.exists(),
              p.stderr[:300])

        bad5, _ = write_case("multi_error",
                             lambda c: (c["routing_rules"][2].__setitem__("instance", "nope"),
                                        c["circuit"]["degrade"].__setitem__("inflight", 0)))
        p = run_cli("validate", "--config", str(bad5))
        err = parse_json_maybe(p.stderr) or {}
        check("9.6 多配置错误一次性收集",
              p.returncode == 2 and len(err.get("issues", [])) >= 2,
              p.stderr[:400])

    print("=" * 78)
    passed = sum(1 for _, ok, _ in CHECKS if ok)
    failed = sum(1 for _, ok, _ in CHECKS if not ok)
    print(f"验收项合计 {len(CHECKS)}：PASS {passed}，FAIL {failed}")
    if failed:
        print("失败项：")
        for name, ok, detail in CHECKS:
            if not ok:
                print(f"  - {name}: {detail}")
        print("ACCEPTANCE RESULT: FAIL")
        return 1
    print("ACCEPTANCE RESULT: ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
