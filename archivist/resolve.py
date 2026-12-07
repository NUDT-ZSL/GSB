"""Place directory loading and mention-to-entity resolution."""

import json

MERGE_SIM_THRESHOLD = 0.6
NEAR_NAME_THRESHOLD = 0.35


def bigram_sim(a, b):
    if a == b:
        return 1.0
    if len(a) < 2 or len(b) < 2:
        return 0.0
    ga = {a[i:i + 2] for i in range(len(a) - 1)}
    gb = {b[i:i + 2] for i in range(len(b) - 1)}
    inter = len(ga & gb)
    return 2.0 * inter / (len(ga) + len(gb)) if (ga or gb) else 0.0


class Directory:
    def __init__(self, places):
        self.places = {p["place_id"]: p for p in places}
        self.index = {}
        for p in places:
            self._add(p["current_name"], p["place_id"], "现用名")
            for h in p.get("historical_names", []):
                self._add(h, p["place_id"], "历史名")
            for a in p.get("aliases", []):
                self._add(a, p["place_id"], "别名")

    def _add(self, name, place_id, kind):
        self.index.setdefault(name, []).append((place_id, kind))

    def lookup(self, name):
        return self.index.get(name, [])

    def all_names(self):
        return list(self.index)

    def block_of(self, place_id):
        return self.places[place_id]["block"]

    def current_name_of(self, place_id):
        return self.places[place_id]["current_name"]

    def all_place_names(self):
        names = []
        for p in self.places.values():
            names.append(p["current_name"])
            names.extend(p.get("historical_names", []))
            names.extend(p.get("aliases", []))
        return names


def load_directory(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    places = data.get("places")
    if not isinstance(places, list):
        raise ValueError("directory json missing places list")
    for p in places:
        for key in ("place_id", "current_name", "block"):
            if key not in p:
                raise ValueError("directory record missing field: %s" % key)
    return Directory(places)


def load_photos(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    index = {}
    for ph in data.get("photos", []):
        index.setdefault(ph["location_name"], []).append(ph)
    return index


def resolve_entities(events, sent_records, directory, photo_index, transcripts):
    """把事件与提及中的称谓归并到地点实体，返回实体表与复核项。"""
    occurrences = []
    for rec in sent_records:
        block = transcripts[rec["transcript_id"]]["block"]
        for m in rec["mentions"]:
            occurrences.append({
                "name": m["name"], "oov": m["oov"],
                "transcript_id": rec["transcript_id"],
                "sentence_index": rec["sentence_index"],
                "block_context": block,
            })

    entities = {}
    name_block_map = {}
    reviews = []
    unk_seq = [0]

    def entity_for(name, block):
        key = (name, block)
        if key in name_block_map:
            return name_block_map[key], None
        hits = directory.lookup(name)
        rationale = None
        if hits:
            if len(hits) == 1:
                place_id, kind = hits[0]
                rationale = "目录命中（%s）" % kind
                if directory.block_of(place_id) != block:
                    rationale += "；街区不一致（目录:%s/叙述:%s）" % (
                        directory.block_of(place_id), block)
            else:
                matched = [h for h in hits
                           if directory.block_of(h[0]) == block]
                if matched:
                    place_id, kind = matched[0]
                    rationale = ("目录多处命中，按街区上下文（%s）消解为 %s（%s）"
                                 % (block, place_id, kind))
                else:
                    place_id, kind = hits[0]
                    rationale = "目录多处命中但街区均不一致，暂归 %s" % place_id
            entity_id = place_id
        else:
            best_name, best_sim, best_place = None, 0.0, None
            for cand in directory.all_names():
                sim = bigram_sim(name, cand)
                if sim > best_sim:
                    best_sim, best_name = sim, cand
                    best_place = directory.lookup(cand)[0][0]
            photo_blocks = {ph["block"] for ph in photo_index.get(name, [])}
            if best_sim >= MERGE_SIM_THRESHOLD and (
                    directory.block_of(best_place) == block
                    or block in photo_blocks):
                entity_id = best_place
                rationale = ("未登录称谓，与目录名「%s」字面相似 %.2f "
                             "且街区一致（%s），归并" % (
                                 best_name, best_sim, block))
            else:
                unk_seq[0] += 1
                entity_id = "UNK_%02d" % unk_seq[0]
                rationale = "未登录称谓，无目录命中，新建候选实体"
                if best_name and best_sim >= NEAR_NAME_THRESHOLD:
                    same_block = directory.block_of(best_place) == block
                    kind = "近名未归并" if same_block else "疑似异地"
                    reviews.append({
                        "type": kind,
                        "description": (
                            "称谓「%s」（%s）与目录名「%s」（%s，%s）"
                            "字面相似 %.2f，%s，未归并，请复核" % (
                                name, block, best_name, best_place,
                                directory.block_of(best_place), best_sim,
                                "街区一致但相似度不足" if same_block
                                else "街区不一致")),
                        "name": name,
                        "candidate": best_name,
                        "similarity": round(best_sim, 2),
                    })
        entity = entities.setdefault(entity_id, {
            "entity_id": entity_id,
            "canonical_name": (directory.current_name_of(entity_id)
                               if entity_id in directory.places else name),
            "in_directory": entity_id in directory.places,
            "names": set(),
            "blocks": set(),
            "rationales": [],
        })
        entity["names"].add(name)
        entity["blocks"].add(block)
        if rationale:
            entity["rationales"].append("「%s」: %s" % (name, rationale))
        name_block_map[key] = entity_id
        return entity_id, rationale

    for occ in occurrences:
        entity_for(occ["name"], occ["block_context"])

    by_name = {}
    for (name, block), eid in name_block_map.items():
        by_name.setdefault(name, set()).add(eid)
    for name, eids in by_name.items():
        if len(eids) > 1:
            reviews.append({
                "type": "疑似异地",
                "description": (
                    "同名称谓「%s」出现在不同街区上下文中，已按街区拆分为 "
                    "%s，疑似异地同名，请复核" % (name, "、".join(sorted(eids)))),
                "name": name,
                "entities": sorted(eids),
            })

    for ev in events:
        eids = set()
        for field in ("old_name", "new_name"):
            name = ev.get(field)
            if name:
                eid, _ = entity_for(name, ev["block_context"])
                eids.add(eid)
        ev["entity_id"] = sorted(eids)[0] if eids else None
        if len(eids) > 1:
            reviews.append({
                "type": "跨实体事件",
                "description": (
                    "事件 %s 的旧名与新名归并到不同实体 %s，请复核" % (
                        ev["event_id"], sorted(eids))),
                "event_id": ev["event_id"],
            })

    for e in entities.values():
        e["names"] = sorted(e["names"])
        e["blocks"] = sorted(e["blocks"])
    return entities, reviews
