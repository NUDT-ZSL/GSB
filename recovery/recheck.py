"""独立复算模块。

不共享主流程（recovery.planner）的任何可用性判定代码，用纯字典/集合
实现同一套输入下的分级集合与缺口集合重算，并支持增量事件核对。
"""
from __future__ import annotations


def init_state(ledger, copies):
    photos = {}
    for entry in ledger.get("photos", []):
        photos.setdefault(entry["photo_id"], {
            "bytes": entry["bytes"],
            "digest": entry.get("digest"),
            "copies": {},
        })
    state = {"photos": photos, "media_health": {}, "digest_ok": {}}
    for record in copies.get("copies", []):
        pid = record["photo_id"]
        if pid not in photos:
            continue
        photos[pid]["copies"].setdefault(record["copy_index"], record["media_id"])
    return state


def apply_event(state, event):
    etype = event.get("type")
    if etype == "checksum":
        pid = event["photo_id"]
        info = state["photos"].get(pid)
        if info is None or event["copy_index"] not in info["copies"]:
            return
        state["digest_ok"][(pid, event["copy_index"])] = (
            event.get("observed_digest") == info["digest"])
    elif etype == "media_health":
        state["media_health"][event["media_id"]] = bool(event["healthy"])


def apply_events(state, events):
    for event in sorted(events, key=lambda e: e["seq"]):
        apply_event(state, event)


def snapshot(state):
    """逐照片给出分级与缺口原因。"""
    tiers = {}
    gaps = {}
    for pid, info in state["photos"].items():
        n_ok = 0
        for idx, media in info["copies"].items():
            ok = state["digest_ok"].get((pid, idx), True)
            healthy = state["media_health"].get(media, True)
            if ok and healthy:
                n_ok += 1
        tier = "multi" if n_ok >= 2 else ("single" if n_ok == 1 else "none")
        tiers[pid] = tier
        if tier == "none":
            copies = info["copies"]
            oks = [state["digest_ok"].get((pid, idx), True) for idx in copies]
            healths = [state["media_health"].get(media, True)
                       for media in copies.values()]
            if copies and not any(oks):
                reason = "all_digest_mismatch"
            elif copies and not any(healths):
                reason = "all_media_unhealthy"
            else:
                reason = "mixed"
            gaps[pid] = reason
    return {"tiers": tiers, "gaps": gaps}


def full_recompute(ledger, copies, events):
    state = init_state(ledger, copies)
    if isinstance(events, dict):
        events = events.get("events", [])
    apply_events(state, events)
    return snapshot(state)


def diff_snapshots(left, right):
    """逐照片比对两份快照，返回差异列表。"""
    diffs = []
    for pid in sorted(set(left["tiers"]) | set(right["tiers"])):
        lt, rt = left["tiers"].get(pid), right["tiers"].get(pid)
        lg, rg = left["gaps"].get(pid), right["gaps"].get(pid)
        if lt != rt or lg != rg:
            diffs.append({"photo_id": pid,
                          "left_tier": lt, "right_tier": rt,
                          "left_gap": lg, "right_gap": rg})
    return diffs
