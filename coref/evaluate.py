# -*- coding: utf-8 -*-
"""以人工标注真值核对指称簇、实体链接与事件论元归属。"""


def evaluate(gold, mentions, clusters, links, event_results):
    cluster_of = {}
    for c in clusters:
        for m in c["members"]:
            cluster_of[m["id"]] = c["id"]
    link_of = {l["cluster"]: l for l in links}

    resolved, errors = _resolve_gold_mentions(gold, mentions)
    gold_pair_sets = _gold_pairs(gold, resolved)
    sys_pairs = _system_pairs(resolved, cluster_of)
    cluster_metrics = _prf(gold_pair_sets, sys_pairs)

    link_total = 0
    link_correct = 0
    link_detail = []
    for chain in gold["chains"]:
        expected = chain.get("entity")
        key = _spec_key(chain["mentions"][0])
        first = resolved.get(key)
        cid = cluster_of.get(first)
        got = link_of.get(cid, {}).get("entity") if cid else None
        link_total += 1
        ok = got == expected
        link_correct += 1 if ok else 0
        link_detail.append({
            "chain_first_mention": first,
            "expected": expected, "got": got, "correct": ok,
        })

    arg_total = 0
    arg_correct = 0
    arg_detail = []
    gold_events = gold.get("events", {})
    sys_events = {e["id"]: e for e in event_results}
    for eid, roles in gold_events.items():
        sys_ev = sys_events.get(eid)
        for role, expected in roles.items():
            arg_total += 1
            got = None
            if sys_ev is not None:
                got = sys_ev["arguments"].get(role, {}).get("entity")
            ok = got == expected
            arg_correct += 1 if ok else 0
            arg_detail.append({
                "event": eid, "role": role,
                "expected": expected, "got": got, "correct": ok,
            })

    return {
        "cluster": cluster_metrics,
        "linking": {
            "total": link_total, "correct": link_correct,
            "accuracy": _acc(link_correct, link_total),
            "detail": link_detail,
        },
        "arguments": {
            "total": arg_total, "correct": arg_correct,
            "accuracy": _acc(arg_correct, arg_total),
            "detail": arg_detail,
        },
        "gold_resolution_errors": errors,
    }


def _spec_key(spec):
    items = sorted((k, v) for k, v in spec.items())
    return repr(items)


def _resolve_gold_mentions(gold, mentions):
    """把真值中的 (句号, 词形, 次序) 解析为系统指称 id。"""
    resolved = {}
    errors = []
    for chain in gold["chains"]:
        for spec in chain["mentions"]:
            key = _spec_key(spec)
            sid = spec["sentence"]
            occ = spec.get("occurrence", 0)
            if spec.get("zero"):
                cands = [m for m in mentions
                         if m["sent"] == sid and m["kind"] == "zero"]
            else:
                cands = [m for m in mentions
                         if m["sent"] == sid and m["surface"] == spec.get("surface")]
            if occ < len(cands):
                resolved[key] = cands[occ]["id"]
            else:
                errors.append("真值指称无法匹配系统输出: %s" % key)
    return resolved, errors


def _gold_pairs(gold, resolved):
    pairs = set()
    for chain in gold["chains"]:
        ids = []
        for spec in chain["mentions"]:
            key = _spec_key(spec)
            if key in resolved:
                ids.append(resolved[key])
        for i in range(len(ids)):
            for j in range(i + 1, len(ids)):
                pairs.add(tuple(sorted((ids[i], ids[j]))))
    return pairs


def _system_pairs(resolved, cluster_of):
    ids = sorted(set(resolved.values()))
    pairs = set()
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            a, b = ids[i], ids[j]
            if cluster_of.get(a) and cluster_of.get(a) == cluster_of.get(b):
                pairs.add((a, b))
    return pairs


def _prf(gold_pairs, sys_pairs):
    tp = len(gold_pairs & sys_pairs)
    if sys_pairs:
        prec = tp / len(sys_pairs)
    else:
        prec = 1.0 if not gold_pairs else 0.0
    rec = tp / len(gold_pairs) if gold_pairs else 1.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return {
        "precision": round(prec, 4),
        "recall": round(rec, 4),
        "f1": round(f1, 4),
        "gold_pairs": len(gold_pairs),
        "system_pairs": len(sys_pairs),
    }


def _acc(correct, total):
    return round(correct / total, 4) if total else 1.0
