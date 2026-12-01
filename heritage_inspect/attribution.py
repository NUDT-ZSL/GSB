"""省略主语与“该/其/此”回指句的构件归属裁决。"""


DEFAULT_WEIGHTS = {
    "recency": 1.0,
    "last_topic": 2.0,
    "frequency": 0.5,
    "same_paragraph": 2.0,
    "type_affinity": 4.5,
    "type_conflict_penalty": 1.0,
    "cross_paragraph_penalty": 1.5,
}


class Attributor:
    """按句序累积构件话题，并对每个变化事件做候选打分。"""

    def __init__(
        self,
        instances,
        component_lexicon=None,
        window=5,
        gap_threshold=1.5,
        weights=None,
    ):
        self.instance_by_id = {item["id"]: item for item in instances}
        self.component_lexicon = component_lexicon
        self._type_entry_index = self._build_type_index(component_lexicon)
        self.window = window
        self.gap_threshold = gap_threshold
        self.weights = dict(DEFAULT_WEIGHTS)
        if weights:
            self.weights.update(weights)
        self._history = []
        self._decisions = []

    def _build_type_index(self, component_lexicon):
        if not component_lexicon:
            return {}
        return {
            entry["type_name"]: entry
            for entry in component_lexicon.get("component_types", [])
        }

    def _anaphor_matches_type(self, anaphor_surface, anaphor_hint, instance_type):
        if not anaphor_surface and not anaphor_hint:
            return False
        type_entry = self._type_entry_index.get(instance_type, {})
        accepted = set(type_entry.get("anaphors", []))
        accepted.update(type_entry.get("aliases", []))
        if anaphor_surface and anaphor_surface in accepted:
            return True
        if anaphor_hint and anaphor_hint in accepted:
            return True
        return False

    def add_component_mentions(self, component_mentions):
        for mention in component_mentions:
            if mention["kind"] == "instance":
                self._history.append(mention)

    def record_decision(self, decision):
        self._decisions.append(decision)

    def attribute(self, change, component_mentions, sentence):
        """返回 (归属事件结构 or None, 歧义结构 or None)。"""
        same_sentence = [
            mention
            for mention in component_mentions
            if mention["kind"] == "instance"
        ]
        if len(same_sentence) == 1:
            candidate = same_sentence[0]
            decision = self._single_mention_decision(change, candidate, sentence)
            self._history.append(candidate)
            self._decisions.append(decision)
            return decision, None
        if len(same_sentence) > 1:
            ambiguity = self._ambiguity_from_candidates(
                change, sentence, same_sentence
            )
            return None, ambiguity

        scored = self._score_candidates(change, sentence)
        return self._adjudicate(change, sentence, scored)

    def _single_mention_decision(self, change, mention, sentence):
        instance = self.instance_by_id[mention["instance_id"]]
        candidates = [
            {
                "instance_id": mention["instance_id"],
                "total_score": 10.0,
                "score_breakdown": {"same_sentence_explicit": 10.0},
                "evidence_sentence_orders": [sentence["order"]],
            }
        ]
        return self._build_decision(
            change,
            sentence,
            mention["instance_id"],
            candidates,
            "句内出现唯一带测绘编号的构件提及，直接归属",
            mention,
            instance.get("type"),
        )

    def _score_candidates(self, change, sentence):
        recent = self._history[-self.window:]
        candidate_ids = []
        for mention in reversed(recent):
            instance_id = mention["instance_id"]
            if instance_id not in candidate_ids:
                candidate_ids.append(instance_id)
        scored = []
        latest_instance = recent[-1]["instance_id"] if recent else None
        for rank, instance_id in enumerate(candidate_ids):
            instance_mentions = [
                item for item in recent if item["instance_id"] == instance_id
            ]
            latest_mention = instance_mentions[-1]
            distance = sentence["order"] - latest_mention["sentence_order"]
            frequency = len(instance_mentions)
            same_paragraph = (
                latest_mention["paragraph_id"] == sentence["paragraph_id"]
            )
            anaphor_hint = change.get("anaphor_type_hint")
            anaphor_surface = change.get("anaphor_surface")
            affinity_mentions = [
                item
                for item in instance_mentions
                if self._anaphor_matches_type(
                    anaphor_surface, anaphor_hint, item["type_hint"]
                )
            ]
            type_match = bool(affinity_mentions)
            breakdown = {
                "recency": self.weights["recency"] / max(distance, 1),
                "last_topic": (
                    self.weights["last_topic"]
                    if instance_id == latest_instance
                    else 0.0
                ),
                "frequency": self.weights["frequency"] * frequency,
                "same_paragraph": (
                    self.weights["same_paragraph"] if same_paragraph else 0.0
                ),
                "cross_paragraph_penalty": (
                    -self.weights["cross_paragraph_penalty"]
                    if not same_paragraph
                    else 0.0
                ),
                "type_affinity": (
                    self.weights["type_affinity"] if type_match else 0.0
                ),
                "type_conflict_penalty": 0.0,
            }
            if anaphor_hint and not type_match:
                breakdown["type_conflict_penalty"] = -self.weights[
                    "type_conflict_penalty"
                ]
            total_score = round(sum(breakdown.values()), 4)
            scored.append(
                {
                    "instance_id": instance_id,
                    "component_type": self.instance_by_id[instance_id].get(
                        "type"
                    ),
                    "total_score": total_score,
                    "score_breakdown": breakdown,
                    "evidence_sentence_orders": sorted(
                        {
                            item["sentence_order"]
                            for item in instance_mentions
                        }
                    ),
                    "sentence_distance": distance,
                    "same_paragraph": same_paragraph,
                }
            )
        scored.sort(key=lambda item: item["total_score"], reverse=True)
        return scored

    def _adjudicate(self, change, sentence, scored):
        if not scored:
            ambiguity = self._empty_candidate_ambiguity(change, sentence)
            return None, ambiguity
        best = scored[0]
        unique_top = [
            item for item in scored if item["total_score"] == best["total_score"]
        ]
        if len(unique_top) > 1:
            return None, self._ambiguity(
                change, sentence, scored, "最高分并列，不存在唯一最高分候选"
            )
        second_score = scored[1]["total_score"] if len(scored) > 1 else float(
            "-inf"
        )
        if best["total_score"] - second_score < self.gap_threshold:
            return None, self._ambiguity(
                change,
                sentence,
                scored,
                "最高分与次高分之差低于拒判阈值{}".format(self.gap_threshold),
            )
        instance = self.instance_by_id[best["instance_id"]]
        decision = self._build_decision(
            change,
            sentence,
            best["instance_id"],
            scored,
            "唯一最高分且分差达到阈值{}".format(self.gap_threshold),
            None,
            instance.get("type"),
        )
        self._decisions.append(decision)
        return decision, None

    def _build_decision(
        self,
        change,
        sentence,
        instance_id,
        candidates,
        reason,
        anchor_mention,
        component_type,
    ):
        basis_orders = sorted(
            {
                order
                for candidate in candidates
                for order in candidate.get("evidence_sentence_orders", [])
            }
        )
        return {
            "event_id": change["event_id"],
            "record_id": change["record_id"],
            "status": "已归属",
            "instance_id": instance_id,
            "component_type": component_type,
            "change_type": change["change_type"],
            "sentence_order": sentence["order"],
            "sentence_text": sentence["text"],
            "paragraph_id": sentence["paragraph_id"],
            "change_norm_span": change["norm_span"],
            "change_raw_span": change["raw_span"],
            "matched_text": change["matched_text"],
            "match_source": change["match_source"],
            "attributes": change["attributes"],
            "attribution_basis": {
                "reason": reason,
                "evidence_sentence_orders": basis_orders,
                "anchor_instance_id": (
                    anchor_mention["instance_id"] if anchor_mention else None
                ),
                "anaphor_surface": change.get("anaphor_surface"),
                "anaphor_type_hint": change.get("anaphor_type_hint"),
                "topic_continuity_score": self._topic_score(instance_id),
                "candidates": candidates,
                "weights": self.weights,
                "gap_threshold": self.gap_threshold,
            },
        }

    def _topic_score(self, instance_id):
        recent = self._history[-self.window:]
        mentions = [
            item for item in recent if item["instance_id"] == instance_id
        ]
        if not mentions:
            return 0.0
        return round(
            len(mentions)
            / max(len(recent), 1)
            * self.weights["frequency"],
            4,
        )

    def _ambiguity_from_candidates(self, change, sentence, same_sentence):
        scored = []
        for mention in same_sentence:
            scored.append(
                {
                    "instance_id": mention["instance_id"],
                    "component_type": self.instance_by_id[
                        mention["instance_id"]
                    ].get("type"),
                    "total_score": 0.0,
                    "score_breakdown": {
                        "same_sentence_competing_instance": 0.0
                    },
                    "evidence_sentence_orders": [sentence["order"]],
                    "sentence_distance": 0,
                    "same_paragraph": True,
                }
            )
        return self._ambiguity(
            change,
            sentence,
            scored,
            "同一句内出现多个带编号构件，归属冲突，禁止强行指派",
        )

    def _ambiguity(self, change, sentence, scored, reason):
        ambiguity = {
            "event_id": change["event_id"],
            "record_id": change["record_id"],
            "status": "待定",
            "reject_reason": reason,
            "change_type": change["change_type"],
            "sentence_order": sentence["order"],
            "sentence_text": sentence["text"],
            "paragraph_id": sentence["paragraph_id"],
            "change_norm_span": change["norm_span"],
            "change_raw_span": change["raw_span"],
            "matched_text": change["matched_text"],
            "attributes": change["attributes"],
            "anaphor_surface": change.get("anaphor_surface"),
            "anaphor_type_hint": change.get("anaphor_type_hint"),
            "candidate_components": scored,
            "adjacent_decided_events": self._adjacent_evidence(sentence),
        }
        self._decisions.append(ambiguity)
        return ambiguity

    def _empty_candidate_ambiguity(self, change, sentence):
        return self._ambiguity(
            change,
            sentence,
            [],
            "窗口内没有可作先行语的构件实例",
        )

    def _adjacent_evidence(self, sentence):
        evidence = []
        for decision in self._decisions[-3:]:
            if decision.get("status") != "已归属":
                continue
            evidence.append(
                {
                    "event_id": decision["event_id"],
                    "instance_id": decision["instance_id"],
                    "sentence_order": decision["sentence_order"],
                    "sentence_text": decision["sentence_text"],
                }
            )
        return evidence
