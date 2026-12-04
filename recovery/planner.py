"""主流程管线：副本可用性矩阵、三级分级、损坏区间、恢复批次与缺口清单。"""
from __future__ import annotations

import numpy as np

TIER_MULTI = "multi"
TIER_SINGLE = "single"
TIER_NONE = "none"
TIER_RANK = {TIER_SINGLE: 0, TIER_MULTI: 1}

REASON_ALL_DIGEST = "all_digest_mismatch"
REASON_ALL_MEDIA = "all_media_unhealthy"
REASON_MIXED = "mixed"

SORT_RULE = ("tier(single before multi), bytes desc, photo_id asc; "
             "a photo larger than the batch budget forms its own over_budget batch")


def build_availability(ledger, copies, events, isolated_copies=frozenset()):
    """建立副本可用性矩阵条目，并收集可定位的数据缺陷记录。"""
    defects = []
    photos = {}
    for entry in ledger.get("photos", []):
        pid = entry["photo_id"]
        if pid in photos:
            defects.append({"type": "duplicate_ledger_entry", "photo_id": pid,
                            "detail": "台账中存在重复照片登记"})
            continue
        photos[pid] = entry

    copy_media = {}
    registered = {}
    for record in copies.get("copies", []):
        pid, idx, media = record["photo_id"], record["copy_index"], record["media_id"]
        if pid not in photos:
            defects.append({"type": "copy_for_unknown_photo", "photo_id": pid,
                            "copy_index": idx,
                            "detail": "副本登记指向台账之外的照片"})
            continue
        key = (pid, idx)
        if key in copy_media:
            defects.append({"type": "duplicate_copy_index", "photo_id": pid,
                            "copy_index": idx, "media_id": media,
                            "detail": "同一照片重复登记相同副本序号"})
            continue
        copy_media[key] = media
        registered.setdefault(pid, set()).add(idx)

    for pid, info in photos.items():
        expected = info.get("copies_expected")
        if expected is None:
            continue
        got = registered.get(pid, set())
        if len(got) < expected:
            defects.append({"type": "missing_copy_registration", "photo_id": pid,
                            "expected": expected, "registered": len(got),
                            "detail": "副本登记数量少于台账预期"})

    digest_ok = {key: True for key in copy_media}
    media_health = {}
    for event in sorted(events.get("events", []), key=lambda e: e["seq"]):
        etype = event.get("type")
        if etype == "checksum":
            key = (event["photo_id"], event["copy_index"])
            if key not in copy_media:
                defects.append({"type": "checksum_for_unregistered_copy",
                                "photo_id": event["photo_id"],
                                "copy_index": event["copy_index"],
                                "event_seq": event["seq"],
                                "detail": "校验事件指向未登记的副本"})
                continue
            digest_ok[key] = event.get("observed_digest") == photos[key[0]].get("digest")
        elif etype == "media_health":
            media_health[event["media_id"]] = bool(event["healthy"])

    entries = []
    for (pid, idx), media in sorted(copy_media.items()):
        ok = digest_ok[(pid, idx)]
        healthy = media_health.get(media, True)
        isolated = (pid, idx) in isolated_copies
        entries.append({
            "photo_id": pid,
            "copy_index": idx,
            "media_id": media,
            "digest_ok": ok,
            "media_healthy": healthy,
            "isolated": isolated,
            "usable": ok and healthy and not isolated,
        })
    return photos, entries, defects


def classify(photos, entries):
    """按可用副本数把照片划分为 multi / single / none 三级。"""
    photo_ids = sorted(photos)
    row_of = {pid: row for row, pid in enumerate(photo_ids)}
    width = max((e["copy_index"] for e in entries), default=-1) + 1
    usable = np.zeros((len(photo_ids), width), dtype=bool)
    for entry in entries:
        if entry["usable"]:
            usable[row_of[entry["photo_id"]], entry["copy_index"]] = True
    counts = usable.sum(axis=1)
    tiers = {}
    for pid in photo_ids:
        row = row_of[pid]
        usable_idx = [int(i) for i in np.nonzero(usable[row])[0]]
        n_ok = int(counts[row])
        tier = TIER_MULTI if n_ok >= 2 else (TIER_SINGLE if n_ok == 1 else TIER_NONE)
        tiers[pid] = {"tier": tier, "usable_copies": usable_idx}
    return tiers


def damaged_intervals(entries, tiers):
    """把同一介质上连续损坏的副本按副本序号聚并为区间。"""
    by_media = {}
    for entry in entries:
        if not entry["usable"]:
            by_media.setdefault(entry["media_id"], []).append(entry)
    intervals = []
    for media in sorted(by_media):
        group = sorted(by_media[media],
                       key=lambda e: (e["copy_index"], e["photo_id"]))
        current = [group[0]]
        for entry in group[1:]:
            if entry["copy_index"] <= current[-1]["copy_index"] + 1:
                current.append(entry)
            else:
                intervals.append(_make_interval(media, current, tiers))
                current = [entry]
        intervals.append(_make_interval(media, current, tiers))
    return intervals


def _make_interval(media, copies, tiers):
    photo_ids = sorted({c["photo_id"] for c in copies})
    return {
        "media_id": media,
        "copy_index_start": copies[0]["copy_index"],
        "copy_index_end": copies[-1]["copy_index"],
        "affected_photos": len(photo_ids),
        "single_copy_photos": sum(
            1 for pid in photo_ids if tiers[pid]["tier"] == TIER_SINGLE),
        "copies": [{"photo_id": c["photo_id"], "copy_index": c["copy_index"]}
                   for c in copies],
        "recommendation": "isolate",
    }


def plan_batches(photos, tiers, budget, excluded_photos=frozenset(), seq_start=1):
    """唯一副本优先、同级字节降序的恢复批次；超预算照片单独成批并标记。"""
    recoverable = [pid for pid, info in tiers.items()
                   if info["tier"] in TIER_RANK and pid not in excluded_photos]
    recoverable.sort(key=lambda pid: (TIER_RANK[tiers[pid]["tier"]],
                                      -photos[pid]["bytes"], pid))
    batches = []
    current, current_bytes = [], 0

    def flush():
        nonlocal current, current_bytes
        if current:
            batches.append({"batch_seq": len(batches) + seq_start,
                            "bytes": current_bytes, "over_budget": False,
                            "photos": current})
            current, current_bytes = [], 0

    for pid in recoverable:
        size = photos[pid]["bytes"]
        item = {"photo_id": pid, "tier": tiers[pid]["tier"], "bytes": size}
        if size > budget:
            flush()
            batches.append({"batch_seq": len(batches) + seq_start,
                            "bytes": size, "over_budget": True, "photos": [item]})
        elif current_bytes + size > budget:
            flush()
            current, current_bytes = [item], size
        else:
            current.append(item)
            current_bytes += size
    flush()
    return batches


def gap_list(photos, entries, tiers):
    """无可用副本照片的缺口清单与汇总。"""
    by_photo = {}
    for entry in entries:
        by_photo.setdefault(entry["photo_id"], []).append(entry)
    gaps = []
    for pid in sorted(photos):
        if tiers[pid]["tier"] != TIER_NONE:
            continue
        copies = by_photo.get(pid, [])
        if copies and all(not c["digest_ok"] for c in copies):
            reason = REASON_ALL_DIGEST
        elif copies and all(not c["media_healthy"] for c in copies):
            reason = REASON_ALL_MEDIA
        else:
            reason = REASON_MIXED
        gaps.append({
            "photo_id": pid,
            "bytes": photos[pid]["bytes"],
            "reason": reason,
            "copies": [{"copy_index": c["copy_index"], "media_id": c["media_id"],
                        "digest_ok": c["digest_ok"],
                        "media_healthy": c["media_healthy"]} for c in copies],
        })
    return {
        "gaps": gaps,
        "summary": {
            "count": len(gaps),
            "total_bytes": sum(g["bytes"] for g in gaps),
            "action": "external_retrieval_or_reshoot",
        },
    }


def run_pipeline(ledger, copies, events, budget, excluded_photos=frozenset(),
                 isolated_copies=frozenset(), batch_seq_start=1):
    """完整执行一次规划，返回四份结果。"""
    photos, entries, defects = build_availability(ledger, copies, events,
                                                  isolated_copies)
    tiers = classify(photos, entries)
    intervals = damaged_intervals(entries, tiers)
    batches = plan_batches(photos, tiers, budget, excluded_photos, batch_seq_start)
    gaps = gap_list(photos, entries, tiers)

    by_photo = {}
    for entry in entries:
        by_photo.setdefault(entry["photo_id"], []).append(entry)
    classification = {
        "photos": [
            {"photo_id": pid,
             "tier": tiers[pid]["tier"],
             "usable_copies": tiers[pid]["usable_copies"],
             "bytes": photos[pid]["bytes"],
             "copies": by_photo.get(pid, [])}
            for pid in sorted(photos)
        ],
        "defects": defects,
        "summary": {tier: sum(1 for info in tiers.values() if info["tier"] == tier)
                    for tier in (TIER_MULTI, TIER_SINGLE, TIER_NONE)},
    }
    return {
        "classification": classification,
        "intervals": {"intervals": intervals},
        "batches": {"budget_bytes": budget, "sort_rule": SORT_RULE,
                    "batches": batches},
        "gaps": gaps,
    }
