# -*- coding: utf-8 -*-
"""主流程编排：分词 -> 依存 -> 指称 -> 聚类 -> 链接 -> 事件 -> 参考比对 -> 评估。"""

import json
import os

from . import records as records_mod
from .clustering import cluster_mentions
from .evaluate import evaluate
from .events import resolve_events
from .linking import link_clusters
from .mentions import extract_mentions
from .parser import parse_sentence
from .reference import compare_partitions, reference_clusters
from .tokenizer import tokenize


def load_sample(sample_dir):
    with open(os.path.join(sample_dir, "text.txt"), "r", encoding="utf-8") as fh:
        text = fh.read()
    with open(os.path.join(sample_dir, "meta.json"), "r", encoding="utf-8") as fh:
        meta = json.load(fh)
    with open(os.path.join(sample_dir, "fields.json"), "r", encoding="utf-8") as fh:
        fields = json.load(fh)
    with open(os.path.join(sample_dir, "events.json"), "r", encoding="utf-8") as fh:
        events = json.load(fh)
    gold = None
    gold_path = os.path.join(sample_dir, "gold.json")
    if os.path.exists(gold_path):
        with open(gold_path, "r", encoding="utf-8") as fh:
            gold = json.load(fh)
    return text, meta, fields, events, gold


def process_paragraph(text, meta, fields, events, gold=None):
    """处理单段，返回完整消解结果（确定性输出，不含时间戳）。"""
    sentences = tokenize(text)
    parsed_by_sent = {}
    arcs = []
    for sent in sentences:
        parsed = parse_sentence(sent)
        parsed_by_sent[sent["id"]] = parsed
        arcs.extend(parsed["arcs"])
    mentions = extract_mentions(sentences, parsed_by_sent)
    clusters, vetoes = cluster_mentions(mentions)
    links, review = link_clusters(clusters, fields["entities"])
    event_results = resolve_events(events["events"], parsed_by_sent,
                                   mentions, clusters, links)
    ref = reference_clusters(mentions)
    ref_compare = compare_partitions(clusters, ref)
    tokens_out = []
    for sent in sentences:
        for t in sent["tokens"]:
            tokens_out.append({
                "form": t["form"], "pos": t["pos"], "sent": t["sent"],
                "start": t["start"], "end": t["end"],
            })
    mentions_out = []
    for m in mentions:
        mentions_out.append({k: m[k] for k in (
            "id", "sent", "start", "end", "surface", "kind", "role",
            "etype", "gender", "number", "gov", "evidence")})
    clusters_out = []
    for c in clusters:
        clusters_out.append({
            "id": c["id"], "members": c["member_ids"],
            "etype": c["etype"], "gender": c["gender"],
            "number": c["number"], "cohesion": c["cohesion"],
        })
    result = {
        "paragraph_id": meta["paragraph_id"],
        "version": meta["version"],
        "content_hash": records_mod.content_hash(text),
        "sentences": [
            {"id": s["id"], "start": s["start"], "end": s["end"], "text": s["text"]}
            for s in sentences
        ],
        "tokens": tokens_out,
        "arcs": arcs,
        "mentions": mentions_out,
        "clusters": clusters_out,
        "vetoes": vetoes,
        "links": links,
        "review_list": review,
        "events": event_results,
        "reference_clusters": ref,
        "reference_compare": ref_compare,
    }
    if gold is not None:
        result["eval"] = evaluate(gold, mentions, clusters, links, event_results)
    return result
