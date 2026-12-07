"""Batch pipeline: parse -> extract -> resolve -> chain -> score -> persist."""

import datetime
import hashlib
import json
import os
import re

from . import chains as chains_mod
from . import evaluate as evaluate_mod
from . import nlp, store
from .extract import extract_events
from .resolve import load_directory, load_photos, resolve_entities
from .score import apply_scoring


def load_transcripts(transcripts_dir):
    """读取转写稿：首部“受访者：”“街区：”行为元数据，其余为正文。"""
    transcripts = {}
    for fname in sorted(os.listdir(transcripts_dir)):
        if not fname.endswith(".txt"):
            continue
        path = os.path.join(transcripts_dir, fname)
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
        speaker_header, block, body = "", "", []
        for line in lines:
            s = line.strip()
            if s.startswith("受访者："):
                speaker_header = s[len("受访者："):]
            elif s.startswith("街区："):
                block = s[len("街区："):]
            elif s:
                body.append(s)
        speaker = re.split(r"[，,]", speaker_header)[0] or fname
        tid = re.split(r"[_\.]", fname)[0]
        transcripts[tid] = {
            "transcript_id": tid,
            "file": fname,
            "speaker": speaker,
            "speaker_header": speaker_header,
            "block": block,
            "text": "\n".join(body),
        }
    return transcripts


def _directory_hash(places):
    blob = json.dumps(places, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _write_json(out_dir, name, obj):
    with open(os.path.join(out_dir, name), "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, sort_keys=True)


def build_archives(entities, chains):
    """按地点汇总沿革档案记录。"""
    chain_by_entity = {c["entity_id"]: c for c in chains}
    archives = []
    for entity_id, entity in sorted(entities.items()):
        chain = chain_by_entity.get(entity_id)
        if not chain or not chain["transitions"]:
            continue
        archives.append({
            "entity_id": entity_id,
            "canonical_name": entity["canonical_name"],
            "all_names": entity["names"],
            "blocks": entity["blocks"],
            "chain": chain["chain"],
            "transitions": chain["transitions"],
            "breaks": chain["breaks"],
            "confidence": chain.get("confidence", 0),
            "merge_rationale": chain["merge_rationale"],
        })
    return archives


def run_batch(data_dir, db_path, out_dir):
    """执行一个批次的抽取与归并，返回 (exit_code, summary)。"""
    os.makedirs(out_dir, exist_ok=True)
    transcripts = load_transcripts(os.path.join(data_dir, "transcripts"))
    directory = load_directory(os.path.join(data_dir, "places_directory.json"))
    photo_index = load_photos(os.path.join(data_dir, "photo_annotations.json"))

    lexicon = nlp.build_lexicon(directory.all_place_names())
    sent_records = []
    for tid in sorted(transcripts):
        text = transcripts[tid]["text"]
        for idx, sent in enumerate(nlp.split_sentences(text)):
            sent_records.append(
                nlp.analyze_sentence(sent, lexicon, tid, idx))

    events = extract_events(sent_records, transcripts)
    gaps = chains_mod.infer_old_names(events, sent_records)
    entities, resolve_reviews = resolve_entities(
        events, sent_records, directory, photo_index, transcripts)
    chains = chains_mod.build_chains(entities, events)
    score_reviews = apply_scoring(events, chains)
    reviews = resolve_reviews + score_reviews
    for ch in chains:
        for br in ch["breaks"]:
            gaps.append({"type": "链中断", "event_id": None,
                         "description": br["description"]})

    archives = build_archives(entities, chains)

    conn = store.connect(db_path)
    batch_id = store.next_batch_id(conn)
    places = list(directory.places.values())

    # 目录更新检测：与上一批次快照比对，标出依据旧目录判定的记录
    stale_notes = []
    prev_id = store.latest_batch_id(conn)
    if prev_id is not None:
        snapshot = store.load_directory_snapshot(conn, prev_id)
        changes = store.diff_directory(snapshot, places)
        changed_places = {c["place_id"] for c in changes}
        for c in changes:
            stale_notes.append(
                "目录更新：%s 的 %s 由 %s 变为 %s" % (
                    c["place_id"], c["field"], c["old"], c["new"]))
        for ev in events:
            if ev.get("entity_id") in changed_places:
                ev["stale_directory"] = True
        for ch in chains:
            if ch["entity_id"] in changed_places:
                ch["stale_directory"] = True
        for a in archives:
            if a["entity_id"] in changed_places:
                a["stale_directory"] = True
        for place_id in sorted(changed_places):
            reviews.append({
                "type": "依据旧目录判定",
                "description": (
                    "地点目录在本批次前已更新（%s），涉及 %s 的记录"
                    "依据旧目录判定，请复核" % (
                        "；".join(stale_notes), place_id)),
                "place_id": place_id,
            })

    run_at = datetime.datetime.now().isoformat(timespec="seconds")
    store.save_batch(conn, batch_id, run_at, _directory_hash(places),
                     events, chains, gaps, reviews, places, archives)

    _write_json(out_dir, "syntax_records.json", sent_records)
    _write_json(out_dir, "events.json", events)
    _write_json(out_dir, "entities.json",
                {k: v for k, v in sorted(entities.items())})
    _write_json(out_dir, "chains.json", chains)
    _write_json(out_dir, "gaps.json", gaps)
    _write_json(out_dir, "reviews.json", reviews)
    _write_json(out_dir, "archives.json", archives)

    summary = {
        "batch_id": batch_id,
        "sentences": len(sent_records),
        "events": len(events),
        "entities": len(entities),
        "chains": len(chains),
        "gaps": len(gaps),
        "reviews": len(reviews),
        "stale_notes": stale_notes,
    }

    # 人工标注样本核对：缺失或格式不符 → 业务错误码 + 非零退出
    gold_path = os.path.join(data_dir, "gold_events.json")
    try:
        gold = evaluate_mod.load_gold(gold_path)
    except evaluate_mod.GoldError as exc:
        summary["gold_error"] = "%s: %s" % (exc.code, exc)
        _write_json(out_dir, "eval_report.json", summary)
        return (2 if exc.code == evaluate_mod.ERR_GOLD_MISSING else 3), summary

    report = evaluate_mod.evaluate(gold, events)
    _write_json(out_dir, "eval_report.json", report)
    summary["eval"] = {
        "accuracy": report["accuracy"],
        "correct": report["correct"],
        "total": report["total_gold"],
        "missed": len(report["missed"]),
        "misbound": len(report["misbound"]),
    }
    return 0, summary


def query_archives(db_path, prefix):
    """按地名前缀从最近批次回读沿革档案。"""
    conn = store.connect(db_path)
    batch_id = store.latest_batch_id(conn)
    if batch_id is None:
        return None, []
    archives = store.load_archives(conn, batch_id)
    matched = []
    for a in archives:
        names = [a["canonical_name"]] + a.get("all_names", [])
        if any(n and n.startswith(prefix) for n in names):
            matched.append(a)
    return batch_id, matched
