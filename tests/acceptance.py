#!/usr/bin/env python3
"""验收脚本：逐照片核对分级与缺口、损坏区间、预算约束下的批次顺序，
并验证中断续做与增量/全量重算一致性。"""
import json
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLES = os.path.join(ROOT, "samples")
OUT = os.path.join(ROOT, "out")
OUT_FULL = os.path.join(ROOT, "out_full")
DB = os.path.join(OUT, "state.db")
DB_FULL = os.path.join(OUT_FULL, "state.db")
BUDGET = 2_000_000_000

FAILURES = []


def check(name, condition, detail=""):
    status = "PASS" if condition else "FAIL"
    line = "[%s] %s" % (status, name)
    if detail and not condition:
        line += " -- " + str(detail)
    print(line)
    if not condition:
        FAILURES.append(name)


def run_cli(*cli_args):
    return subprocess.run([sys.executable, "-m", "recovery.cli", *cli_args],
                          capture_output=True, text=True, cwd=ROOT)


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def repack(items, budget):
    """按文档化规则对有序照片列表重新组批（参考实现）。"""
    batches, current, current_bytes = [], [], 0

    def flush():
        nonlocal current, current_bytes
        if current:
            batches.append({"bytes": current_bytes, "over_budget": False,
                            "photos": current})
            current, current_bytes = [], 0

    for item in items:
        if item["bytes"] > budget:
            flush()
            batches.append({"bytes": item["bytes"], "over_budget": True,
                            "photos": [item]})
        elif current_bytes + item["bytes"] > budget:
            flush()
            current, current_bytes = [item], item["bytes"]
        else:
            current.append(item)
            current_bytes += item["bytes"]
    flush()
    return batches


def stderr_error(result):
    try:
        return json.loads(result.stderr.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return None


def main():
    for path in (OUT, OUT_FULL):
        shutil.rmtree(path, ignore_errors=True)
    gen = subprocess.run([sys.executable, "generate_samples.py",
                          "--outdir", SAMPLES], capture_output=True, text=True,
                         cwd=ROOT)
    check("样本生成", gen.returncode == 0, gen.stderr)

    common = ["--ledger", os.path.join(SAMPLES, "ledger.json"),
              "--copies", os.path.join(SAMPLES, "copies.json"),
              "--events", os.path.join(SAMPLES, "events.json"),
              "--budget", str(BUDGET)]

    r = run_cli("plan", "--ledger", os.path.join(SAMPLES, "missing.json"),
                "--copies", os.path.join(SAMPLES, "copies.json"),
                "--events", os.path.join(SAMPLES, "events.json"),
                "--budget", str(BUDGET))
    err = stderr_error(r)
    check("E_INPUT: 文件不存在",
          r.returncode != 0 and err and err.get("error") == "E_INPUT", r.stderr)
    r = run_cli("plan", "--ledger", os.path.join(SAMPLES, "ledger.json"),
                "--copies", os.path.join(SAMPLES, "copies.json"),
                "--events", os.path.join(SAMPLES, "events.json"))
    err = stderr_error(r)
    check("E_INPUT: 缺少预算参数",
          r.returncode != 0 and err and err.get("error") == "E_INPUT", r.stderr)

    r = run_cli("plan", *common, "--outdir", OUT, "--db", DB)
    check("plan 退出码为 0", r.returncode == 0, r.stderr)
    classification = load(os.path.join(OUT, "classification.json"))
    intervals_doc = load(os.path.join(OUT, "intervals.json"))
    batches_doc = load(os.path.join(OUT, "batches.json"))
    gaps_doc = load(os.path.join(OUT, "gaps.json"))
    truth = load(os.path.join(SAMPLES, "truth.json"))
    copies_doc = load(os.path.join(SAMPLES, "copies.json"))

    tiers_out = {p["photo_id"]: p for p in classification["photos"]}
    tier_ok = True
    usable_ok = True
    for pid, expected_tier in truth["tiers"].items():
        got = tiers_out.get(pid)
        if got is None or got["tier"] != expected_tier:
            tier_ok = False
            print("  tier mismatch %s: expect %s got %s" % (pid, expected_tier, got))
            continue
        expected_usable = [c["copy_index"] for c in truth["copies"][pid] if c["usable"]]
        if sorted(got["usable_copies"]) != sorted(expected_usable):
            usable_ok = False
            print("  usable mismatch %s" % pid)
    check("分级逐照片与真值一致", tier_ok)
    check("分级可追溯副本序号", usable_ok)
    check("每张照片只落入一个级别",
          all(p["tier"] in ("multi", "single", "none")
              for p in classification["photos"]))
    check("矩阵条目包含介质/摘要/健康状态",
          all(set(("media_id", "digest_ok", "media_healthy")) <= set(c)
              for p in classification["photos"] for c in p["copies"]))

    defects = classification["defects"]
    check("缺陷: 重复副本序号 P031",
          any(d["type"] == "duplicate_copy_index" and d["photo_id"] == "P031"
              for d in defects))
    check("缺陷: 缺失副本登记 P030",
          any(d["type"] == "missing_copy_registration" and d["photo_id"] == "P030"
              for d in defects))

    damaged = {}
    media_of = {}
    for rec in copies_doc["copies"]:
        media_of.setdefault((rec["photo_id"], rec["copy_index"]), rec["media_id"])
    for pid, copies in truth["copies"].items():
        for c in copies:
            if not c["usable"]:
                media = media_of[(pid, c["copy_index"])]
                damaged.setdefault(media, []).append((c["copy_index"], pid))
    expected_intervals = []
    for media, items in damaged.items():
        items.sort()
        cur = [items[0]]
        for item in items[1:]:
            if item[0] <= cur[-1][0] + 1:
                cur.append(item)
            else:
                expected_intervals.append((media, cur))
                cur = [item]
        expected_intervals.append((media, cur))
    got_intervals = intervals_doc["intervals"]
    check("区间数量一致", len(got_intervals) == len(expected_intervals),
          (len(got_intervals), len(expected_intervals)))
    interval_ok = True
    for (media, items), got in zip(sorted(expected_intervals), got_intervals):
        pids = sorted({pid for _, pid in items})
        if (got["media_id"] != media
                or got["copy_index_start"] != items[0][0]
                or got["copy_index_end"] != items[-1][0]
                or got["affected_photos"] != len(pids)
                or sorted((c["photo_id"], c["copy_index"]) for c in got["copies"])
                != sorted((pid, idx) for idx, pid in items)
                or got["recommendation"] != "isolate"):
            interval_ok = False
            print("  interval mismatch %s: %s" % (media, got))
        expected_single = sum(1 for pid in pids if truth["tiers"][pid] == "single")
        if got["single_copy_photos"] != expected_single:
            interval_ok = False
            print("  single_copy_photos mismatch %s" % media)
    check("区间介质/起止/受影响照片数/唯一副本张数一致", interval_ok)

    batches = batches_doc["batches"]
    flat = []
    budget_ok = True
    over_ok = True
    for batch in batches:
        total = sum(p["bytes"] for p in batch["photos"])
        if total != batch["bytes"]:
            budget_ok = False
        if batch["over_budget"]:
            if len(batch["photos"]) != 1 or batch["photos"][0]["bytes"] <= BUDGET:
                over_ok = False
        elif batch["bytes"] > BUDGET:
            budget_ok = False
        flat.extend(batch["photos"])
    check("批次字节量与照片累加一致且不超预算", budget_ok)
    check("超预算照片单独成批且可辨识", over_ok)
    rank = {"single": 0, "multi": 1}
    keys = [(rank[p["tier"]], -p["bytes"], p["photo_id"]) for p in flat]
    check("唯一副本优先且同级字节降序", keys == sorted(keys))
    check("超预算唯一副本照片在计划中可辨识",
          any(b["over_budget"] and b["photos"][0]["tier"] == "single"
              for b in batches))
    check("批次序列与排序规则自洽（落位可回溯）",
          repack(flat, BUDGET) == [
              {"bytes": b["bytes"], "over_budget": b["over_budget"],
               "photos": b["photos"]} for b in batches])
    recoverable = {pid for pid, t in truth["tiers"].items() if t != "none"}
    check("待恢复照片集合正确", {p["photo_id"] for p in flat} == recoverable)

    gaps = gaps_doc["gaps"]
    expected_gaps = truth["gaps"]
    check("缺口集合与真值一致", {g["photo_id"] for g in gaps} == set(expected_gaps))
    check("缺口原因逐张一致",
          all(g["reason"] == expected_gaps[g["photo_id"]] for g in gaps))
    check("缺口原因覆盖三种类型",
          {g["reason"] for g in gaps} >=
          {"all_digest_mismatch", "all_media_unhealthy", "mixed"})
    summary = gaps_doc["summary"]
    check("缺口汇总与逐条累加一致",
          summary["count"] == len(gaps)
          and summary["total_bytes"] == sum(g["bytes"] for g in gaps))

    r = run_cli("recheck", "--ledger", os.path.join(SAMPLES, "ledger.json"),
                "--copies", os.path.join(SAMPLES, "copies.json"),
                "--events", os.path.join(SAMPLES, "events.json"),
                "--outdir", OUT)
    report = load(os.path.join(OUT, "recheck_report.json"))
    check("独立复算与主流程一致", r.returncode == 0 and report["consistent"],
          json.dumps(report, ensure_ascii=False)[:400])
    r = run_cli("recheck", "--ledger", os.path.join(SAMPLES, "ledger.json"),
                "--copies", os.path.join(SAMPLES, "copies.json"),
                "--events", os.path.join(SAMPLES, "events.json"),
                "--new-events", os.path.join(SAMPLES, "events_extra.json"),
                "--outdir", OUT)
    report = load(os.path.join(OUT, "recheck_report.json"))
    check("增量结果与全量重算逐照片一致",
          r.returncode == 0 and report["consistent"]
          and not report["checks"]["incremental_vs_full"]["differences"],
          json.dumps(report, ensure_ascii=False)[:400])

    r = run_cli("commit", "--db", DB, "--batch", "1")
    check("commit 批次 1", r.returncode == 0, r.stderr)
    committed = set(p["photo_id"] for p in batches[0]["photos"])
    r = run_cli("commit", "--db", DB, "--batch", "1")
    check("重复提交同一批次被拒绝", r.returncode == 3)
    r = run_cli("resume", *common, "--outdir", OUT, "--db", DB,
                "--new-events", os.path.join(SAMPLES, "events_extra.json"))
    check("resume 退出码为 0", r.returncode == 0, r.stderr)
    remaining = load(os.path.join(OUT, "remaining_batches.json"))

    combined = {"events": load(os.path.join(SAMPLES, "events.json"))["events"]
                + load(os.path.join(SAMPLES, "events_extra.json"))["events"]}
    combined_path = os.path.join(SAMPLES, "events_combined.json")
    with open(combined_path, "w", encoding="utf-8") as fh:
        json.dump(combined, fh, ensure_ascii=False, indent=2)
    r = run_cli("plan", "--ledger", os.path.join(SAMPLES, "ledger.json"),
                "--copies", os.path.join(SAMPLES, "copies.json"),
                "--events", combined_path,
                "--budget", str(BUDGET), "--outdir", OUT_FULL, "--db", DB_FULL)
    check("不中断参考规划", r.returncode == 0, r.stderr)
    full_batches = load(os.path.join(OUT_FULL, "batches.json"))["batches"]
    full_flat = [p for b in full_batches for p in b["photos"]
                 if p["photo_id"] not in committed]
    expected_remaining = repack(full_flat, BUDGET)
    got_remaining = [{"bytes": b["bytes"], "over_budget": b["over_budget"],
                      "photos": b["photos"]} for b in remaining["batches"]]
    check("续做剩余计划与不中断执行逐照片一致", got_remaining == expected_remaining)
    remaining_ids = {p["photo_id"] for b in remaining["batches"]
                     for p in b["photos"]}
    check("已完成批次照片不再搬运", not (remaining_ids & committed))
    first_keys = {(iv["media_id"], iv["copy_index_start"], iv["copy_index_end"])
                  for iv in intervals_doc["intervals"]}
    new_keys = {(iv["media_id"], iv["copy_index_start"], iv["copy_index_end"])
                for iv in remaining["new_intervals"]}
    check("已隔离区间不再进入待恢复集合", not (first_keys & new_keys))
    check("续做识别出新增损坏区间", len(new_keys) > 0)
    check("续做输出仍满足预算约束",
          all(b["over_budget"] or b["bytes"] <= BUDGET
              for b in remaining["batches"]))

    print()
    if FAILURES:
        print("FAILED: %d 项未通过: %s" % (len(FAILURES), ", ".join(FAILURES)))
        return 1
    print("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
