"""消息分词、变量占位替换与语义模板归并。

归并必须同时满足两个条件：

1. 词元集合（含概念同义词扩展）的 Jaccard 相似度 >= SIMILARITY_THRESHOLD
2. 有序签名的最长公共前缀长度 >= LCP_MIN

同时引入领域概念词典作为硬约束：不同概念即使格式相近也不合并，并保留
歧义拆分记录；同一概念的跨装置不同措辞通过同义词扩展获得高相似度。
"""

import re

from .config import LCP_MIN, SIMILARITY_THRESHOLD

# 扫描顺序很关键：引号、IP、0x 十六进制优先于普通数字与单词
TOKEN_PATTERN = re.compile(
    r'"[^"]*"'
    r"|(?P<ip>\d{1,3}(?:\.\d{1,3}){3})"
    r"|(?P<hex>0x[0-9a-fA-F]+)"
    r"|(?P<num>\d+(?:\.\d+)?)"
    r"|(?P<word>[A-Za-z][A-Za-z0-9-]*)"
)

# 概念 -> 同义词组；组的第一个词是归一后的规范词元。
# 分词后先把同义措辞替换为规范词元，再做相似度与最长公共前缀判断，
# 这样不同装置的不同措辞只要语义相同就会共享有序前缀。
CONCEPTS = {
    "oil_temp_high": [
        ["oil"],
        ["temperature", "temp"],
        ["high", "overheat", "overheated", "rise", "rising"],
    ],
    "oil_level_low": [
        ["oil"],
        ["level"],
        ["low", "drop", "dropping", "fall"],
    ],
    "oil_sensor_drift": [
        ["oil"],
        ["sensor"],
        ["drift", "deviation", "bias"],
    ],
    "sf6_pressure_low": [
        ["sf6"],
        ["pressure"],
        ["low", "drop", "dropping", "fall"],
    ],
    "breaker_trip": [
        ["breaker"],
        ["trip", "tripped", "tripping"],
        ["operation", "operate", "open", "opened"],
    ],
    "cooling_fan_fault": [
        ["cooling", "cooler"],
        ["fan"],
        ["fault", "abnormal", "failure", "failed", "stop", "stopped"],
    ],
    "routine_inspection": [
        ["inspection", "check", "routine"],
        ["periodic", "regular"],
        ["cycle", "scan", "scheduled"],
    ],
    "communication_loss": [
        ["communication", "comm"],
        ["link"],
        ["heartbeat", "heart-beat"],
        ["lost", "loss", "timeout", "disconnect", "disconnected"],
    ],
}

# 同分情况下的稳定优先级：更具体的概念排在前面，避免被通用概念吞掉
CONCEPT_ORDER = [
    "oil_sensor_drift",
    "oil_temp_high",
    "oil_level_low",
    "sf6_pressure_low",
    "breaker_trip",
    "cooling_fan_fault",
    "routine_inspection",
    "communication_loss",
]

# 词元 -> (所属概念, 规范词元)，构建一次全局复用
CANONICAL = {}
for _concept, _groups in CONCEPTS.items():
    for _group in _groups:
        for _word in _group:
            CANONICAL[_word] = (_concept, _group[0])


def tokenize(message):
    """分词、变量占位替换、同义词归一，返回有序签名与替换明细。"""
    signature, replacements = [], []
    for match in TOKEN_PATTERN.finditer(message):
        token = match.group(0)
        if token.startswith('"'):
            placeholder = "<STR>"
        elif match.group("ip"):
            placeholder = "<IP>"
        elif match.group("hex"):
            placeholder = "<HEX>"
        elif match.group("num"):
            placeholder = "<NUM>"
        else:
            word = token.lower()
            placeholder = CANONICAL.get(word, (None, word))[1]
        if placeholder.startswith("<"):
            replacements.append({"raw": token, "placeholder": placeholder})
        signature.append(placeholder)
    return signature, replacements


def _concept_vocabulary(concept_id):
    vocabulary = set()
    for group in CONCEPTS[concept_id]:
        vocabulary.add(group[0])
    return vocabulary


def detect_concept(signature):
    """基于同义词组命中数识别领域概念，返回概念编号与命中明细。"""
    token_set = set(signature)
    scores = []
    for concept_id in CONCEPT_ORDER:
        hit_groups = []
        for group in CONCEPTS[concept_id]:
            hits = {group[0]} & token_set
            if hits:
                hit_groups.append(sorted(hits))
        # 组全命中给加权分，部分命中给普通分；具体概念在同分时按优先级取胜
        full_groups = len(CONCEPTS[concept_id])
        weighted = len(hit_groups) + (1.0 if len(hit_groups) == full_groups else 0.0)
        scores.append((weighted, len(hit_groups), concept_id, hit_groups))
    scores.sort(key=lambda item: (-item[0], -item[1],
                                  CONCEPT_ORDER.index(item[2])))
    best_score, _, concept_id, hit_groups = scores[0]
    if best_score == 0:
        return None, []
    return concept_id, hit_groups


def feature_set(signature, concept_id):
    """词元集合 + 所属概念的全部同义词，用于跨措辞同概念归并。"""
    features = set(signature)
    if concept_id is not None:
        features.update(_concept_vocabulary(concept_id))
    return features


def jaccard(left, right):
    union = left | right
    if not union:
        return 0.0
    return len(left & right) / len(union)


def longest_common_prefix(left, right):
    length = 0
    for a_token, b_token in zip(left, right):
        if a_token != b_token:
            break
        length += 1
    return length


def _merge_reason(metrics):
    return (
        f"Jaccard={metrics['jaccard']:.3f}>=阈值{SIMILARITY_THRESHOLD} 且 "
        f"公共前缀={metrics['lcp']}>=下限{LCP_MIN}，概念一致"
    )


def build_templates(events):
    """对规范化事件做模板聚类，返回 (templates, merge_evidence, split_records)。"""
    templates = []
    merge_evidence = []
    split_records = []

    for event in events:
        signature, replacements = tokenize(event["message"])
        concept_id, hit_groups = detect_concept(signature)
        event["_signature"] = signature
        event["_concept_id"] = concept_id
        event["_replacements"] = replacements
        features = feature_set(signature, concept_id)

        best = None
        best_split = None
        for template in templates:
            metrics = {
                "jaccard": jaccard(features, template["_features"]),
                "lcp": longest_common_prefix(signature, template["signature"]),
            }
            metrics["matched_tokens"] = sorted(features & template["_features"])
            if concept_id != template["concept_id"]:
                if (metrics["jaccard"] >= SIMILARITY_THRESHOLD
                        and metrics["lcp"] >= LCP_MIN):
                    candidate = {
                        "event_id": event["event_id"],
                        "template_id": template["template_id"],
                        "event_concept": concept_id,
                        "template_concept": template["concept_id"],
                        "jaccard": round(metrics["jaccard"], 6),
                        "lcp": metrics["lcp"],
                        "reason": "词元双阈值已满足但领域概念不同，按硬约束拆分以保留分合边界",
                    }
                    if (best_split is None
                            or (metrics["jaccard"], metrics["lcp"]) >
                            (best_split["_jaccard_raw"], best_split["lcp"])):
                        best_split = candidate
                        best_split["_jaccard_raw"] = metrics["jaccard"]
                continue
            if (metrics["jaccard"] >= SIMILARITY_THRESHOLD
                    and metrics["lcp"] >= LCP_MIN
                    and (best is None
                         or (metrics["jaccard"], metrics["lcp"]) >
                         (best[1]["jaccard"], best[1]["lcp"]))):
                best = (template, metrics)

        # 仅保留边界消息（携带 boundary 标记）产生的代表性拆分，
        # 避免背景流量里大量同格式异概念消息刷屏；每个事件只留一条
        if best_split is not None and event.get("boundary"):
            best_split.pop("_jaccard_raw", None)
            split_records.append(best_split)

        if best is None:
            template = {
                "template_id": f"T{len(templates) + 1:04d}",
                "concept_id": concept_id,
                "signature": signature,
                "first_event_id": event["event_id"],
                "member_event_ids": [event["event_id"]],
                "device_ids": [event["device_id"]],
                "sample_messages": [{
                    "event_id": event["event_id"],
                    "device_id": event["device_id"],
                    "device_alias": event["device_alias"],
                    "message": event["message"],
                }],
                "_features": features,
            }
            templates.append(template)
            merge_evidence.append({
                "event_id": event["event_id"],
                "template_id": template["template_id"],
                "decision": "created",
                "jaccard": None,
                "lcp": None,
                "matched_tokens": [],
                "concept_id": concept_id,
                "concept_hit_groups": hit_groups,
                "signature": signature,
                "replacements": replacements,
                "reason": "首条消息，创建新模板",
            })
            continue

        template, metrics = best
        template["member_event_ids"].append(event["event_id"])
        if event["device_id"] not in template["device_ids"]:
            template["device_ids"].append(event["device_id"])
        if len(template["sample_messages"]) < 3:
            template["sample_messages"].append({
                "event_id": event["event_id"],
                "device_id": event["device_id"],
                "device_alias": event["device_alias"],
                "message": event["message"],
            })
        merge_evidence.append({
            "event_id": event["event_id"],
            "template_id": template["template_id"],
            "decision": "merged",
            "jaccard": round(metrics["jaccard"], 6),
            "lcp": metrics["lcp"],
            "matched_tokens": metrics["matched_tokens"],
            "concept_id": concept_id,
            "concept_hit_groups": hit_groups,
            "signature": signature,
            "replacements": replacements,
            "reason": _merge_reason(metrics),
        })

    for template in templates:
        template.pop("_features", None)
    split_records.sort(key=lambda item: (item["event_id"], item["template_id"]))
    return templates, merge_evidence, split_records
