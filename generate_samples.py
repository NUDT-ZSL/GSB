#!/usr/bin/env python3
"""固定种子样本生成脚本。

产出照片台账、副本放置清单、校验事件序列、续做期间到达的增量事件
以及副本可用性真值文件，全部写入本地 JSON，供本机重复运行。
"""
import argparse
import hashlib
import json
import os
import random

SEED = 20261205
MB = 1024 * 1024
MEDIA = ["M1", "M2", "M3", "M4"]
UNHEALTHY_MEDIA = "M3"
EXTRA_UNHEALTHY_MEDIA = "M4"


def photo_digest(photo_id):
    return hashlib.sha1(photo_id.encode("utf-8")).hexdigest()[:16]


def build_plan(rng):
    plan = {}
    for i in range(1, 37):
        pid = "P%03d" % i
        size = rng.randint(30, 1800) * MB
        count = rng.choices([1, 2, 3], weights=[2, 5, 3])[0]
        meds = rng.sample(MEDIA, count)
        plan[pid] = {
            "bytes": size,
            "expected": count,
            "placements": [(idx, meds[idx]) for idx in range(count)],
        }
    # 受控场景：超预算唯一副本、超预算多副本、三类缺口原因、两类数据缺陷
    plan["P005"] = {"bytes": 2600 * MB, "expected": 2,
                    "placements": [(0, "M1"), (1, "M2")]}
    plan["P006"] = {"bytes": 2200 * MB, "expected": 3,
                    "placements": [(0, "M1"), (1, "M2"), (2, "M4")]}
    plan["P010"] = {"bytes": 400 * MB, "expected": 1, "placements": [(0, "M3")]}
    plan["P011"] = {"bytes": 500 * MB, "expected": 2,
                    "placements": [(0, "M1"), (1, "M2")]}
    plan["P012"] = {"bytes": 600 * MB, "expected": 2,
                    "placements": [(0, "M2"), (1, "M3")]}
    plan["P030"] = {"bytes": 300 * MB, "expected": 3,
                    "placements": [(0, "M1"), (1, "M2")]}  # 缺失副本登记
    plan["P031"] = {"bytes": 350 * MB, "expected": 2,
                    "placements": [(0, "M1"), (1, "M2")]}  # 重复副本序号
    return plan


def build_checksum_failures(rng, plan):
    failures = {("P005", 0), ("P011", 0), ("P011", 1), ("P012", 0)}
    pool = []
    controlled = {"P005", "P006", "P010", "P011", "P012", "P030", "P031"}
    for pid, cfg in plan.items():
        if pid in controlled or len(cfg["placements"]) < 2:
            continue
        spare = [idx for idx, media in cfg["placements"]
                 if media not in (UNHEALTHY_MEDIA, EXTRA_UNHEALTHY_MEDIA)]
        if spare:
            pool.append((pid, rng.choice(spare)))
    rng.shuffle(pool)
    for key in pool[:8]:
        failures.add(key)
    return failures


def evaluate(plan, checksum_fail, extra_unhealthy=False):
    """按给定损坏集合与介质健康状态计算真值。"""
    unhealthy = {UNHEALTHY_MEDIA}
    if extra_unhealthy:
        unhealthy.add(EXTRA_UNHEALTHY_MEDIA)
    copies = {}
    tiers = {}
    gaps = {}
    for pid, cfg in plan.items():
        usable = []
        entries = []
        for idx, media in cfg["placements"]:
            digest_ok = (pid, idx) not in checksum_fail
            media_healthy = media not in unhealthy
            entries.append({
                "copy_index": idx,
                "media_id": media,
                "digest_ok": digest_ok,
                "media_healthy": media_healthy,
                "usable": digest_ok and media_healthy,
            })
            if digest_ok and media_healthy:
                usable.append(idx)
        copies[pid] = entries
        tier = "multi" if len(usable) >= 2 else ("single" if len(usable) == 1 else "none")
        tiers[pid] = tier
        if tier == "none":
            if all(not e["digest_ok"] for e in entries):
                reason = "all_digest_mismatch"
            elif all(not e["media_healthy"] for e in entries):
                reason = "all_media_unhealthy"
            else:
                reason = "mixed"
            gaps[pid] = reason
    return {"copies": copies, "tiers": tiers, "gaps": gaps}


def main():
    parser = argparse.ArgumentParser(description="生成固定种子样本文件")
    parser.add_argument("--outdir", default="samples")
    args = parser.parse_args()
    rng = random.Random(SEED)
    plan = build_plan(rng)
    checksum_fail = build_checksum_failures(rng, plan)

    ledger = {"photos": [
        {"photo_id": pid, "bytes": cfg["bytes"], "digest": photo_digest(pid),
         "copies_expected": cfg["expected"]}
        for pid, cfg in sorted(plan.items())
    ]}

    copy_records = []
    for pid, cfg in sorted(plan.items()):
        for idx, media in cfg["placements"]:
            copy_records.append({"photo_id": pid, "copy_index": idx, "media_id": media})
    copy_records.append({"photo_id": "P031", "copy_index": 1, "media_id": "M2"})  # 重复登记
    copies = {"copies": copy_records}

    events = []
    seq = 0
    for media in MEDIA:
        if media == UNHEALTHY_MEDIA:
            continue
        seq += 1
        events.append({"seq": seq, "type": "media_health",
                       "media_id": media, "healthy": True})
    for pid, cfg in sorted(plan.items()):
        for idx, _media in cfg["placements"]:
            seq += 1
            bad = (pid, idx) in checksum_fail
            events.append({
                "seq": seq, "type": "checksum", "photo_id": pid, "copy_index": idx,
                "observed_digest": "corrupt%010d" % seq if bad else photo_digest(pid),
            })
    seq += 1
    events.append({"seq": seq, "type": "media_health",
                   "media_id": UNHEALTHY_MEDIA, "healthy": False})

    truth = evaluate(plan, checksum_fail)

    # 续做期间到达的增量事件：两份新校验失败 + M4 介质转为不健康
    extra = []
    chosen = 0
    for pid in sorted(plan):
        if chosen >= 2:
            break
        if truth["tiers"][pid] != "multi":
            continue
        for idx, media in plan[pid]["placements"]:
            if (pid, idx) not in checksum_fail and media not in (
                    UNHEALTHY_MEDIA, EXTRA_UNHEALTHY_MEDIA):
                seq += 1
                extra.append({"seq": seq, "type": "checksum", "photo_id": pid,
                              "copy_index": idx, "observed_digest": "corrupt%010d" % seq})
                checksum_fail.add((pid, idx))
                chosen += 1
                break
    seq += 1
    extra.append({"seq": seq, "type": "media_health",
                  "media_id": EXTRA_UNHEALTHY_MEDIA, "healthy": False})

    os.makedirs(args.outdir, exist_ok=True)

    def dump(name, payload):
        with open(os.path.join(args.outdir, name), "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")

    dump("ledger.json", ledger)
    dump("copies.json", copies)
    dump("events.json", {"events": events})
    dump("events_extra.json", {"events": extra})
    dump("truth.json", {
        "copies": truth["copies"],
        "tiers": truth["tiers"],
        "gaps": truth["gaps"],
        "checksum_failures": sorted(list(k) for k in checksum_fail),
    })
    summary = {t: sum(1 for x in truth["tiers"].values() if x == t)
               for t in ("multi", "single", "none")}
    print(json.dumps({"outdir": args.outdir, "photos": len(plan),
                      "events": len(events), "extra_events": len(extra),
                      "tiers": summary, "gaps": sorted(truth["gaps"])},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
