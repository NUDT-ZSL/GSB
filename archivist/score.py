"""Confidence scoring for events and rename chains."""

LOW_CONFIDENCE_THRESHOLD = 60


def score_event(event):
    """单事件置信度：来源可信度 × 叙述确定性 × 证据句因子。"""
    base = event["speaker_role_weight"] * event["certainty_weight"]
    n = len({(e["transcript_id"], e["sentence_index"])
             for e in event["evidence"]})
    downgrades = []
    factor = 1.0
    if n < 2:
        factor = 0.7
        downgrades.append("证据句不足（仅%d句），置信度降级" % n)
    score = round(100 * base * factor)
    return score, downgrades


def score_transition(transition_events):
    """归并链中一次改名的置信度：取各证据事件来源评分的上限。"""
    base = max(e["speaker_role_weight"] * e["certainty_weight"]
               for e in transition_events)
    n = len({(ev["transcript_id"], ev["sentence_index"])
             for e in transition_events for ev in e["evidence"]})
    downgrades = []
    factor = 1.0
    if n < 2:
        factor = 0.7
        downgrades.append("证据句不足（仅%d句），置信度降级" % n)
    return round(100 * base * factor), downgrades


def apply_scoring(events, chains):
    """为事件与归并链打分，返回低置信复核项与证据不足降级说明。"""
    reviews = []
    for ev in events:
        score, downgrades = score_event(ev)
        ev["confidence"] = score
        ev["downgrades"] = downgrades
        if score < LOW_CONFIDENCE_THRESHOLD:
            reviews.append({
                "type": "低置信事件",
                "event_id": ev["event_id"],
                "confidence": score,
                "description": "事件 %s 置信度 %d，降级原因：%s" % (
                    ev["event_id"], score,
                    "；".join(downgrades) or "来源可信度低"),
            })
    for chain in chains:
        scores = []
        for tr in chain["transitions"]:
            tr_events = [e for e in events
                         if e["event_id"] in tr["event_ids"]]
            if not tr_events:
                continue
            score, downgrades = score_transition(tr_events)
            tr["confidence"] = score
            tr["downgrades"] = downgrades
            scores.append(score)
        chain["confidence"] = min(scores) if scores else 0
        if chain["confidence"] < LOW_CONFIDENCE_THRESHOLD and scores:
            reviews.append({
                "type": "低置信归并链",
                "entity_id": chain["entity_id"],
                "confidence": chain["confidence"],
                "description": "实体 %s 的改名链置信度 %d，请复核" % (
                    chain["entity_id"], chain["confidence"]),
            })
    return reviews
