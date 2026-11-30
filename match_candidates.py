#!/usr/bin/env python3
"""离线技能规范化、候选人匹配评分与可复算报告生成器。"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
import unicodedata
from collections import defaultdict, deque
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Iterable


PRECISION = 6
QUANT = Decimal("0.000001")
RELATION_PRIORITY = {
    "exact": 6,
    "equivalent": 5,
    "synonym": 4,
    "lower": 3,
    "upper": 2,
    "missing": 1,
}
RELATION_LABELS = {
    "exact": "精确",
    "synonym": "同义",
    "equivalent": "等价",
    "lower": "下位覆盖",
    "upper": "上位能力",
    "missing": "未命中",
    "unresolved": "未规范",
}
WEIGHT_KEYS = ("coverage", "hierarchy", "experience", "scarcity")
CYCLE_TERMINATION_RULE = (
    "层级遍历使用 BFS；每个概念只访问一次，队列按概念 ID 与边 ID 稳定排序，"
    "最大深度为概念数；同一强连通分量按等价处理并输出闭环边。"
)


def q(value: Any) -> Decimal:
    return Decimal(str(value)).quantize(QUANT, rounding=ROUND_HALF_UP)


def f(value: Decimal | float | int) -> float:
    return float(q(value))


def load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def strip_parentheticals(text: str) -> str:
    pattern = re.compile(r"\([^()]*\)|（[^（）]*）|\[[^\[\]]*\]|【[^【】]*】")
    previous = None
    while previous != text:
        previous = text
        text = pattern.sub(" ", text)
    return text


VERSION_PATTERNS = (
    re.compile(
        r"(?i)(?:(?<=[a-z])|(?<=[\u4e00-\u9fff]))\s*(?:version|版本)?\s*"
        r"v?\d+(?:\.\d+)+(?:[-+][0-9a-z.]+)?"
    ),
    re.compile(r"(?i)\b(?:version|ver\.?|v)\s*\d+(?:\.\d+)*(?:[-+][0-9a-z.]+)?\b"),
    re.compile(r"(?<=\s)\d+(?:\.\d+)+(?:[-+][0-9a-z.]+)?\s*$"),
    re.compile(r"\s+(?:19|20)\d{2}$"),
)
FAMILIARITY_PREFIX = re.compile(
    r"^(?:熟练掌握|熟悉|精通|掌握|了解|具备|会使用|使用|擅长|拥有|有)\s*"
)
SKILL_SUFFIX = re.compile(r"(?:相关工作经验|相关经验|工作经验|技能|能力|经验)$")
MATCH_PUNCTUATION = re.compile(r"[，。；：、,.!?！？;:（）()\[\]{}【】“”\"'‘’<>《》]")


def clean_phrase(text: str, remove_modifiers: bool = True) -> str:
    cleaned = unicodedata.normalize("NFKC", str(text)).strip()
    if not remove_modifiers:
        return re.sub(r"\s+", " ", cleaned)
    cleaned = strip_parentheticals(cleaned)
    for pattern in VERSION_PATTERNS:
        cleaned = pattern.sub(" ", cleaned)
    cleaned = FAMILIARITY_PREFIX.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,，;；")
    cleaned = SKILL_SUFFIX.sub("", cleaned).strip()
    return cleaned


def phrase_key(text: str, remove_modifiers: bool = True) -> str:
    cleaned = clean_phrase(text, remove_modifiers=remove_modifiers)
    key = unicodedata.normalize("NFKC", cleaned).casefold()
    key = re.sub(r"\s+", "", key)
    return MATCH_PUNCTUATION.sub("", key)


def certification_key(text: str) -> str:
    key = unicodedata.normalize("NFKC", str(text)).casefold()
    key = re.sub(r"\s+", "", key)
    return MATCH_PUNCTUATION.sub("", key)


class Ontology:
    def __init__(self, data: dict[str, Any]):
        self.data = data
        self.version = str(data.get("version", "unknown"))
        self.concepts: dict[str, dict[str, Any]] = data.get("concepts", {})
        self.relations: list[dict[str, Any]] = data.get("relations", [])
        self.lexicon: list[dict[str, Any]] = data.get("lexicon", [])
        self.issues: list[str] = []
        self._concept_parent: dict[str, str] = {
            concept_id: concept_id for concept_id in self.concepts
        }
        self._concept_rank: dict[str, int] = {
            concept_id: 0 for concept_id in self.concepts
        }
        self.parents: dict[str, set[str]] = defaultdict(set)
        self.children: dict[str, set[str]] = defaultdict(set)
        self.parent_edges: dict[tuple[str, str], list[str]] = defaultdict(list)
        self.association_edges: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
        self.label_index: dict[str, list[str]] = defaultdict(list)
        self.lexicon_index: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self._build_relations()
        self._build_indices()
        self.sccs = self._find_hierarchy_sccs()
        self.scc_id: dict[str, int] = {}
        for index, component in enumerate(self.sccs):
            for concept_id in component:
                self.scc_id[concept_id] = index
        self.cycles = [
            sorted(component)
            for component in self.sccs
            if len(component) > 1
            or any(edge_source == edge_target for edge_source, edge_target in self.parent_edges if edge_source in component)
        ]

    def _union(self, left: str, right: str) -> None:
        left_root = self._find(left)
        right_root = self._find(right)
        if left_root == right_root:
            return
        left_rank = self._concept_rank[left_root]
        right_rank = self._concept_rank[right_root]
        if left_rank > right_rank:
            self._concept_parent[right_root] = left_root
        elif left_rank < right_rank:
            self._concept_parent[left_root] = right_root
        elif left_root < right_root:
            self._concept_parent[right_root] = left_root
        else:
            self._concept_parent[left_root] = right_root
            self._concept_rank[right_root] += 1

    def _find(self, concept_id: str) -> str:
        parent = self._concept_parent[concept_id]
        if parent != concept_id:
            self._concept_parent[concept_id] = self._find(parent)
        return self._concept_parent[concept_id]

    def representative(self, concept_id: str) -> str:
        return self._find(concept_id)

    def canonical_label(self, concept_id: str) -> str:
        representative = self.representative(concept_id)
        return str(self.concepts.get(representative, {}).get("label", representative))

    def _build_relations(self) -> None:
        for relation in self.relations:
            relation_type = relation.get("type")
            source = relation.get("source")
            target = relation.get("target")
            relation_id = str(relation.get("id", f"{source}:{relation_type}:{target}"))
            if source not in self.concepts or target not in self.concepts:
                self.issues.append(f"关系 {relation_id} 指向未定义概念")
                continue
            if relation_type == "narrower":
                self.parents[source].add(target)
                self.children[target].add(source)
                self.parent_edges[(source, target)].append(relation_id)
            elif relation_type in {"synonym", "equivalent"}:
                self._union(source, target)
                self.association_edges[(source, target)].append(
                    {"id": relation_id, "type": relation_type}
                )
                self.association_edges[(target, source)].append(
                    {"id": relation_id, "type": relation_type}
                )
            else:
                self.issues.append(f"关系 {relation_id} 的类型 {relation_type} 不受支持")

    def _build_indices(self) -> None:
        for concept_id in sorted(self.concepts):
            label = str(self.concepts[concept_id].get("label", ""))
            key = phrase_key(label)
            if key:
                self.label_index[key].append(concept_id)
        for entry in self.lexicon:
            concept_id = entry.get("concept")
            if concept_id not in self.concepts:
                self.issues.append(f"词条 {entry.get('id')} 指向未定义概念")
                continue
            key = phrase_key(str(entry.get("phrase", "")))
            if key:
                self.lexicon_index[key].append(entry)
        for key, concept_ids in self.label_index.items():
            unique = sorted(set(concept_ids))
            if len(unique) > 1:
                self.issues.append(f"标签 {key} 同时指向 {', '.join(unique)}")
        for key, entries in self.lexicon_index.items():
            unique = sorted({str(item["concept"]) for item in entries})
            if len(unique) > 1:
                self.issues.append(f"词条 {key} 同时指向 {', '.join(unique)}")

    def _find_hierarchy_sccs(self) -> list[list[str]]:
        index = 0
        indices: dict[str, int] = {}
        lowlinks: dict[str, int] = {}
        stack: list[str] = []
        on_stack: set[str] = set()
        components: list[list[str]] = []

        def strongconnect(node: str) -> None:
            nonlocal index
            indices[node] = index
            lowlinks[node] = index
            index += 1
            stack.append(node)
            on_stack.add(node)
            for neighbor in sorted(self.parents.get(node, set())):
                if neighbor not in indices:
                    strongconnect(neighbor)
                    lowlinks[node] = min(lowlinks[node], lowlinks[neighbor])
                elif neighbor in on_stack:
                    lowlinks[node] = min(lowlinks[node], indices[neighbor])
            if lowlinks[node] == indices[node]:
                component: list[str] = []
                while stack:
                    member = stack.pop()
                    on_stack.remove(member)
                    component.append(member)
                    if member == node:
                        break
                components.append(sorted(component))

        for concept_id in sorted(self.concepts):
            if concept_id not in indices:
                strongconnect(concept_id)
        return sorted(components, key=lambda item: tuple(item))

    def _association_path(self, start: str, goal: str) -> dict[str, Any] | None:
        queue: deque[str] = deque([start])
        visited = {start}
        previous: dict[str, tuple[str, dict[str, str]] | None] = {start: None}
        while queue:
            node = queue.popleft()
            if node == goal:
                nodes = [goal]
                edges: list[dict[str, str]] = []
                cursor = goal
                while previous[cursor] is not None:
                    source, edge = previous[cursor]
                    edges.append(edge)
                    nodes.append(source)
                    cursor = source
                return {
                    "nodes": list(reversed(nodes)),
                    "edges": list(reversed(edges)),
                    "distance": len(edges),
                }
            candidates = []
            for neighbor, edge_list in self.association_edges.items():
                if neighbor[0] == node:
                    for edge in edge_list:
                        candidates.append((neighbor[1], edge["type"], edge["id"], edge))
            for neighbor, _kind, _edge_id, edge in sorted(candidates):
                if neighbor in visited:
                    continue
                visited.add(neighbor)
                previous[neighbor] = (node, edge)
                queue.append(neighbor)
        return None

    def _representative_relation(self, concept_id: str, representative: str) -> tuple[str, list[str]]:
        if concept_id == representative:
            return "exact", []
        path = self._association_path(concept_id, representative)
        if not path:
            return "equivalent", []
        edge_types = [edge["type"] for edge in path["edges"]]
        relation = "equivalent" if "equivalent" in edge_types else "synonym"
        return relation, [edge["id"] for edge in path["edges"]]

    def _bfs_parent_path(self, start: str, goal: str) -> dict[str, Any] | None:
        queue: deque[str] = deque([start])
        visited = {start}
        previous: dict[str, tuple[str, str] | None] = {start: None}
        max_visits = len(self.concepts) + 1
        visits = 0
        while queue and visits < max_visits:
            node = queue.popleft()
            visits += 1
            if node == goal:
                nodes = [goal]
                edges: list[str] = []
                cursor = goal
                while previous[cursor] is not None:
                    source, edge_id = previous[cursor]
                    edges.append(edge_id)
                    nodes.append(source)
                    cursor = source
                path_nodes = list(reversed(nodes))
                return {
                    "nodes": path_nodes,
                    "edges": list(reversed(edges)),
                    "distance": len(edges),
                }
            for neighbor in sorted(self.parents.get(node, set())):
                if neighbor in visited:
                    continue
                visited.add(neighbor)
                edge_ids = sorted(self.parent_edges.get((node, neighbor), []))
                edge_id = edge_ids[0] if edge_ids else f"{node}->{neighbor}"
                previous[neighbor] = (node, edge_id)
                queue.append(neighbor)
        return None

    def _same_cycle(self, left: str, right: str) -> bool:
        return self.scc_id.get(left) == self.scc_id.get(right) and any(
            left in component and right in component for component in self.cycles
        )

    def _containment_match(self, key: str) -> tuple[dict[str, Any], str] | None:
        candidates: list[tuple[float, int, str, dict[str, Any]]] = []
        for alias_key, entries in self.lexicon_index.items():
            if alias_key == key or len(alias_key) < 2:
                continue
            position = key.find(alias_key)
            if position < 0:
                continue
            before = key[position - 1] if position > 0 else ""
            after_position = position + len(alias_key)
            after = key[after_position] if after_position < len(key) else ""
            if alias_key[0].isascii() and before.isalnum():
                continue
            if alias_key[-1].isascii() and after.isalnum():
                continue
            ratio = len(alias_key) / len(key)
            if ratio < 0.5:
                continue
            for entry in entries:
                candidates.append((ratio, len(alias_key), str(entry.get("id", "")), entry))
        if not candidates:
            return None
        candidates.sort(key=lambda item: (-item[0], -item[1], item[2]))
        return candidates[0][3], f"{candidates[0][3].get('id')}:containment"

    def resolve(self, raw_phrase: str) -> dict[str, Any]:
        cleaned = clean_phrase(raw_phrase, remove_modifiers=True)
        key = phrase_key(raw_phrase, remove_modifiers=True)
        raw_normalized = unicodedata.normalize("NFKC", str(raw_phrase)).strip()
        result: dict[str, Any] = {
            "raw_phrase": raw_phrase,
            "cleaned_phrase": cleaned,
            "phrase_key": key,
            "modifiers_removed": cleaned != raw_normalized,
            "normalized_skill_id": None,
            "concept_id": None,
            "canonical_label": None,
            "mapping_method": "unresolved",
            "mapping_method_cn": RELATION_LABELS["unresolved"],
            "confidence": 0.0,
            "basis_edge": None,
            "basis_edges": [],
            "unresolved": True,
            "reason": "短语为空或清理修饰后为空",
        }
        if not key:
            return result

        entry: dict[str, Any] | None = None
        basis_suffix = ""
        if key in self.label_index:
            concept_ids = sorted(self.label_index[key])
            concept_id = concept_ids[0]
            representative = self.representative(concept_id)
            relation, basis_edges = self._representative_relation(concept_id, representative)
            confidence = 1.0 if relation == "exact" else 0.995
            basis_edges = basis_edges or [f"label:{concept_id}"]
        elif key in self.lexicon_index:
            entry = sorted(
                self.lexicon_index[key],
                key=lambda item: (
                    -float(item.get("confidence", 0.0)),
                    -RELATION_PRIORITY.get(str(item.get("relation")), 0),
                    str(item.get("id", "")),
                ),
            )[0]
            concept_id = str(entry["concept"])
            representative = self.representative(concept_id)
            canonical_relation, canonical_edges = self._representative_relation(
                concept_id, representative
            )
            entry_relation = str(entry.get("relation", "synonym"))
            relation = (
                "equivalent"
                if entry_relation == "equivalent" or canonical_relation == "equivalent"
                else "synonym"
            )
            confidence = float(entry.get("confidence", 0.9))
            basis_edges = [str(entry.get("id", ""))] + canonical_edges
        else:
            contained = self._containment_match(key)
            if contained is None:
                result["reason"] = "本体精确词条、同义词与包含匹配均未命中"
                return result
            entry, basis_suffix = contained
            concept_id = str(entry["concept"])
            representative = self.representative(concept_id)
            canonical_relation, canonical_edges = self._representative_relation(
                concept_id, representative
            )
            entry_relation = str(entry.get("relation", "synonym"))
            relation = (
                "equivalent"
                if entry_relation == "equivalent" or canonical_relation == "equivalent"
                else "synonym"
            )
            confidence = float(entry.get("confidence", 0.9)) * 0.95
            basis_edges = [str(entry.get("id", "")) + basis_suffix] + canonical_edges

        result.update(
            {
                "normalized_skill_id": representative,
                "concept_id": concept_id,
                "canonical_label": self.canonical_label(representative),
                "mapping_method": relation,
                "mapping_method_cn": RELATION_LABELS[relation],
                "confidence": f(confidence),
                "basis_edge": " + ".join(edge for edge in basis_edges if edge),
                "basis_edges": [edge for edge in basis_edges if edge],
                "unresolved": False,
                "reason": "按本体词条映射到规范化技能",
            }
        )
        return result

    def compare(self, candidate_concept: str, requirement_concept: str) -> dict[str, Any]:
        candidate_rep = self.representative(candidate_concept)
        requirement_rep = self.representative(requirement_concept)
        if candidate_concept == requirement_concept:
            return {
                "relation": "exact",
                "relation_cn": RELATION_LABELS["exact"],
                "coverage": True,
                "similarity": 1.0,
                "distance": 0,
                "basis_edges": [f"same-concept:{candidate_concept}"],
                "basis_edge": f"same-concept:{candidate_concept}",
                "path_nodes": [candidate_concept],
                "cycle_detected": False,
                "termination_rule": CYCLE_TERMINATION_RULE,
            }
        if candidate_rep == requirement_rep:
            relation, edges = self._representative_relation(candidate_concept, requirement_rep)
            if relation == "exact":
                relation = "synonym"
            return {
                "relation": relation,
                "relation_cn": RELATION_LABELS[relation],
                "coverage": True,
                "similarity": 1.0,
                "distance": 0,
                "basis_edges": edges or [f"canonical-group:{candidate_rep}"],
                "basis_edge": " + ".join(edges) or f"canonical-group:{candidate_rep}",
                "path_nodes": [candidate_concept, requirement_concept],
                "cycle_detected": False,
                "termination_rule": CYCLE_TERMINATION_RULE,
            }
        if self._same_cycle(candidate_concept, requirement_concept):
            forward = self._bfs_parent_path(candidate_concept, requirement_concept)
            backward = self._bfs_parent_path(requirement_concept, candidate_concept)
            edges = []
            nodes = []
            if forward:
                edges.extend(forward["edges"])
                nodes.extend(forward["nodes"])
            if backward:
                edges.extend(backward["edges"])
                nodes.extend(backward["nodes"])
            unique_edges = list(dict.fromkeys(edges))
            return {
                "relation": "equivalent",
                "relation_cn": RELATION_LABELS["equivalent"],
                "coverage": True,
                "similarity": 1.0,
                "distance": 0,
                "basis_edges": unique_edges,
                "basis_edge": " + ".join(unique_edges),
                "path_nodes": list(dict.fromkeys(nodes)),
                "cycle_detected": True,
                "termination_rule": (
                    "检测到同一层级强连通分量，按等价覆盖处理；"
                    "BFS 每节点仅访问一次，结果按边 ID 稳定输出"
                ),
            }

        candidate_to_requirement = self._bfs_parent_path(candidate_concept, requirement_concept)
        requirement_to_candidate = self._bfs_parent_path(requirement_concept, candidate_concept)
        if candidate_to_requirement:
            return {
                "relation": "lower",
                "relation_cn": RELATION_LABELS["lower"],
                "coverage": True,
                "similarity": 1.0,
                "distance": candidate_to_requirement["distance"],
                "basis_edges": candidate_to_requirement["edges"],
                "basis_edge": " + ".join(candidate_to_requirement["edges"]),
                "path_nodes": candidate_to_requirement["nodes"],
                "cycle_detected": False,
                "termination_rule": CYCLE_TERMINATION_RULE,
            }
        if requirement_to_candidate:
            distance = requirement_to_candidate["distance"]
            similarity = f(Decimal(1) / Decimal(distance + 1))
            return {
                "relation": "upper",
                "relation_cn": RELATION_LABELS["upper"],
                "coverage": False,
                "similarity": similarity,
                "distance": distance,
                "basis_edges": requirement_to_candidate["edges"],
                "basis_edge": " + ".join(requirement_to_candidate["edges"]),
                "path_nodes": requirement_to_candidate["nodes"],
                "cycle_detected": False,
                "termination_rule": CYCLE_TERMINATION_RULE,
            }
        return {
            "relation": "missing",
            "relation_cn": RELATION_LABELS["missing"],
            "coverage": False,
            "similarity": 0.0,
            "distance": None,
            "basis_edges": [],
            "basis_edge": None,
            "path_nodes": [],
            "cycle_detected": False,
            "termination_rule": CYCLE_TERMINATION_RULE,
        }


def resolve_candidate(
    candidate: dict[str, Any], ontology: Ontology
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    normalizations: list[dict[str, Any]] = []
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    unresolved: list[dict[str, Any]] = []
    occurrence_index = 0
    for experience in candidate.get("experiences", []):
        for phrase in experience.get("skills", []):
            resolution = ontology.resolve(str(phrase))
            resolution["candidate_id"] = candidate["candidate_id"]
            resolution["experience_id"] = experience.get("id")
            resolution["company"] = experience.get("company")
            resolution["title"] = experience.get("title")
            resolution["occurrence_index"] = occurrence_index
            occurrence_index += 1
            normalizations.append(resolution)
            if resolution["normalized_skill_id"]:
                groups[str(resolution["normalized_skill_id"])].append(resolution)
            else:
                unresolved.append(resolution)

    inventory: list[dict[str, Any]] = []
    for skill_id in sorted(groups):
        records = groups[skill_id]
        records.sort(
            key=lambda item: (
                -float(item["confidence"]),
                -RELATION_PRIORITY.get(str(item["mapping_method"]), 0),
                int(item["occurrence_index"]),
            )
        )
        primary = records[0]
        evidence = [
            {
                "phrase": item["raw_phrase"],
                "experience_id": item["experience_id"],
                "company": item["company"],
                "title": item["title"],
                "mapping_method": item["mapping_method"],
                "confidence": item["confidence"],
                "basis_edge": item["basis_edge"],
            }
            for item in sorted(records, key=lambda row: int(row["occurrence_index"]))
        ]
        inventory.append(
            {
                "normalized_skill_id": skill_id,
                "canonical_label": primary["canonical_label"],
                "concept_id": primary["concept_id"],
                "mapping_method": primary["mapping_method"],
                "mapping_method_cn": primary["mapping_method_cn"],
                "confidence": primary["confidence"],
                "basis_edge": primary["basis_edge"],
                "primary_phrase": primary["raw_phrase"],
                "primary_experience_id": primary["experience_id"],
                "evidence": evidence,
                "deduplicated_occurrences": len(records),
            }
        )
    summary = {
        "raw_phrase_count": len(normalizations),
        "resolved_phrase_count": len(normalizations) - len(unresolved),
        "unresolved_phrase_count": len(unresolved),
        "unique_normalized_skill_count": len(inventory),
        "deduplicated_phrase_count": len(normalizations) - len(unresolved) - len(inventory),
        "unresolved_phrases": [item["raw_phrase"] for item in unresolved],
    }
    return normalizations, inventory, summary


def resolve_job_requirements(job: dict[str, Any], ontology: Ontology) -> list[dict[str, Any]]:
    resolved: list[dict[str, Any]] = []
    for requirement in job.get("requirements", []):
        resolution = ontology.resolve(str(requirement["skill"]))
        resolved.append(
            {
                **requirement,
                "normalization": {
                    key: resolution[key]
                    for key in (
                        "raw_phrase",
                        "cleaned_phrase",
                        "normalized_skill_id",
                        "concept_id",
                        "canonical_label",
                        "mapping_method",
                        "mapping_method_cn",
                        "confidence",
                        "basis_edge",
                        "unresolved",
                        "reason",
                    )
                },
            }
        )
    return resolved


def match_requirement(
    requirement: dict[str, Any],
    inventory: list[dict[str, Any]],
    ontology: Ontology,
) -> dict[str, Any]:
    requirement_concept = requirement["normalization"]["concept_id"]
    options: list[tuple[dict[str, Any], dict[str, Any]]] = []
    if requirement_concept:
        for item in inventory:
            comparison = ontology.compare(str(item["concept_id"]), str(requirement_concept))
            if comparison["relation"] != "missing":
                options.append((item, comparison))
    options.sort(
        key=lambda pair: (
            -int(pair[1]["coverage"]),
            -float(pair[1]["similarity"]),
            -float(pair[0]["confidence"]),
            -RELATION_PRIORITY.get(str(pair[1]["relation"]), 0),
            str(pair[0]["normalized_skill_id"]),
            str(pair[0]["concept_id"]),
        )
    )
    base = {
        "requirement_id": requirement["id"],
        "requirement_phrase": requirement["skill"],
        "necessity": requirement["necessity"],
        "business_note": requirement.get("business_note"),
        "normalized_requirement_id": requirement["normalization"]["normalized_skill_id"],
    }
    if not options or not requirement_concept:
        reason = (
            "岗位技能要求未规范，无法匹配"
            if not requirement_concept
            else "候选人技能库中不存在与该要求相同、同义、等价或层级相关的技能"
        )
        return {
            **base,
            "status": "missing",
            "relation": "missing",
            "relation_cn": RELATION_LABELS["missing"],
            "covered": False,
            "candidate_skill_id": None,
            "candidate_phrase": None,
            "canonical_label": None,
            "candidate_mapping_method": None,
            "requirement_mapping_method": requirement["normalization"]["mapping_method"],
            "source_experience_ids": [],
            "source_phrases": [],
            "basis_edges": [],
            "basis_edge": None,
            "hierarchy_similarity": 0.0,
            "candidate_match_confidence": 0.0,
            "cycle_detected": False,
            "termination_rule": CYCLE_TERMINATION_RULE,
            "reason": reason,
        }
    skill, comparison = options[0]
    relation = str(comparison["relation"])
    if relation == "exact":
        phrase_methods = {
            str(skill["mapping_method"]),
            str(requirement["normalization"]["mapping_method"]),
        }
        if "equivalent" in phrase_methods:
            relation = "equivalent"
        elif "synonym" in phrase_methods:
            relation = "synonym"
    basis_edges = list(comparison["basis_edges"])
    for mapping_method, basis_edge in (
        (skill["mapping_method"], skill["basis_edge"]),
        (
            requirement["normalization"]["mapping_method"],
            requirement["normalization"]["basis_edge"],
        ),
    ):
        if (
            mapping_method in {"synonym", "equivalent"}
            and basis_edge
            and basis_edge not in basis_edges
        ):
            basis_edges.append(str(basis_edge))
    if comparison["coverage"]:
        status = "covered"
        reason = (
            f"简历技能“{skill['primary_phrase']}”以{RELATION_LABELS[relation]}方式"
            f"覆盖岗位要求“{requirement['skill']}”。"
        )
    else:
        status = "upper_only"
        reason = (
            f"简历技能“{skill['primary_phrase']}”是岗位要求“{requirement['skill']}”的"
            f"上位能力，按方向不记为完整覆盖，仍需证明更具体技能。"
        )
    evidence = skill["evidence"]
    return {
        **base,
        "status": status,
        "relation": relation,
        "relation_cn": RELATION_LABELS[relation],
        "covered": bool(comparison["coverage"]),
        "candidate_skill_id": skill["normalized_skill_id"],
        "candidate_phrase": skill["primary_phrase"],
        "canonical_label": skill["canonical_label"],
        "candidate_mapping_method": skill["mapping_method"],
        "requirement_mapping_method": requirement["normalization"]["mapping_method"],
        "source_experience_ids": sorted({str(item["experience_id"]) for item in evidence}),
        "source_phrases": sorted({str(item["phrase"]) for item in evidence}),
        "basis_edges": basis_edges,
        "basis_edge": " + ".join(basis_edges),
        "hierarchy_similarity": comparison["similarity"],
        "candidate_match_confidence": skill["confidence"],
        "path_nodes": comparison["path_nodes"],
        "cycle_detected": comparison["cycle_detected"],
        "termination_rule": comparison["termination_rule"],
        "reason": reason,
    }


def coverage_components(
    job: dict[str, Any], matches: list[dict[str, Any]]
) -> dict[str, Any]:
    groups: dict[str, dict[str, int]] = {
        "required": {"total": 0, "covered": 0, "upper_only": 0, "missing": 0},
        "preferred": {"total": 0, "covered": 0, "upper_only": 0, "missing": 0},
    }
    for match in matches:
        necessity = str(match["necessity"])
        if necessity not in groups:
            continue
        groups[necessity]["total"] += 1
        if match["covered"]:
            groups[necessity]["covered"] += 1
        elif match["status"] == "upper_only":
            groups[necessity]["upper_only"] += 1
            groups[necessity]["missing"] += 1
        else:
            groups[necessity]["missing"] += 1
    required_coverage = (
        q(Decimal(groups["required"]["covered"]) / Decimal(groups["required"]["total"]))
        if groups["required"]["total"]
        else None
    )
    preferred_coverage = (
        q(Decimal(groups["preferred"]["covered"]) / Decimal(groups["preferred"]["total"]))
        if groups["preferred"]["total"]
        else None
    )
    configured = job.get("coverage_weights", {"required": 0.75, "preferred": 0.25})
    required_weight = Decimal(str(configured.get("required", 0.75)))
    preferred_weight = Decimal(str(configured.get("preferred", 0.25)))
    total_weight = required_weight + preferred_weight
    if total_weight <= 0:
        raise ValueError(f"{job['id']}: coverage_weights 之和必须大于 0")
    required_weight /= total_weight
    preferred_weight /= total_weight
    if required_coverage is not None and preferred_coverage is not None:
        coverage = q(required_weight * required_coverage + preferred_weight * preferred_coverage)
        formula = (
            f"{f(required_weight):g}*必需要求覆盖率({groups['required']['covered']}/"
            f"{groups['required']['total']}) + {f(preferred_weight):g}*加分要求覆盖率"
            f"({groups['preferred']['covered']}/{groups['preferred']['total']})"
        )
    elif required_coverage is not None:
        coverage = required_coverage
        formula = (
            f"必需要求覆盖率 {groups['required']['covered']}/"
            f"{groups['required']['total']}（无加分要求）"
        )
    elif preferred_coverage is not None:
        coverage = preferred_coverage
        formula = (
            f"加分要求覆盖率 {groups['preferred']['covered']}/"
            f"{groups['preferred']['total']}（无必需要求）"
        )
    else:
        coverage = Decimal(1)
        formula = "无技能要求，覆盖率按 1 处理"

    missing_required = [
        {
            "requirement_id": item["requirement_id"],
            "skill": item["requirement_phrase"],
            "gap_type": item["status"],
            "reason": item["reason"],
        }
        for item in matches
        if item["necessity"] == "required" and not item["covered"]
    ]
    missing_preferred = [
        {
            "requirement_id": item["requirement_id"],
            "skill": item["requirement_phrase"],
            "gap_type": item["status"],
            "reason": item["reason"],
        }
        for item in matches
        if item["necessity"] == "preferred" and not item["covered"]
    ]
    return {
        "overall_coverage": f(coverage),
        "required_coverage": f(required_coverage) if required_coverage is not None else None,
        "preferred_coverage": f(preferred_coverage) if preferred_coverage is not None else None,
        "required": groups["required"],
        "preferred": groups["preferred"],
        "overall_formula": formula,
        "missing_required_count": len(missing_required),
        "missing_preferred_count": len(missing_preferred),
        "missing_required": missing_required,
        "missing_preferred": missing_preferred,
        "required_upper_only_count": groups["required"]["upper_only"],
        "preferred_upper_only_count": groups["preferred"]["upper_only"],
    }


def hard_conditions(
    job: dict[str, Any], candidate: dict[str, Any]
) -> dict[str, Any]:
    configured = job.get("hard_conditions", {})
    required_certifications = list(configured.get("certifications", []))
    candidate_certifications = list(candidate.get("certifications", []))
    candidate_cert_keys = {certification_key(item) for item in candidate_certifications}
    missing_certifications = [
        cert
        for cert in required_certifications
        if certification_key(cert) not in candidate_cert_keys
    ]
    certification_passed = not missing_certifications
    minimum_years = float(configured.get("min_years", 0) or 0)
    actual_years = float(candidate.get("total_years", 0) or 0)
    years_passed = actual_years >= minimum_years
    details = [
        {
            "condition": "certification",
            "required": required_certifications,
            "actual": candidate_certifications,
            "missing": missing_certifications,
            "passed": certification_passed,
        },
        {
            "condition": "min_years",
            "required": minimum_years,
            "actual": actual_years,
            "passed": years_passed,
        },
    ]
    return {
        "passed": certification_passed and years_passed,
        "certification_passed": certification_passed,
        "years_passed": years_passed,
        "details": details,
    }


def experience_fit(
    job: dict[str, Any], candidate: dict[str, Any]
) -> float:
    minimum_years = float(job.get("hard_conditions", {}).get("min_years", 0) or 0)
    target_years = float(job.get("experience_target_years", minimum_years) or 0)
    actual_years = float(candidate.get("total_years", 0) or 0)
    if target_years <= 0:
        return 1.0
    return f(min(Decimal(1), Decimal(str(actual_years)) / Decimal(str(target_years))))


def score_breakdown(
    job: dict[str, Any],
    values: dict[str, float],
    default_weights: dict[str, float],
) -> dict[str, Any]:
    configured = dict(default_weights)
    configured.update(job.get("scoring_weights", {}))
    weights = {key: q(configured[key]) for key in WEIGHT_KEYS}
    weight_sum = sum(weights.values(), Decimal(0))
    if weight_sum != Decimal(1):
        raise ValueError(f"{job['id']}: scoring_weights 之和必须为 1，实际为 {weight_sum}")
    components: dict[str, Any] = {}
    weighted_total = Decimal(0)
    for key in WEIGHT_KEYS:
        component_value = q(values[key])
        weighted_points = q(weights[key] * component_value * Decimal(100))
        components[key] = {
            "value": f(component_value),
            "weight": f(weights[key]),
            "weighted_points": f(weighted_points),
        }
        weighted_total += weighted_points
    score = q(weighted_total)
    score_micro_points = int(score * Decimal(1_000_000))
    return {
        "components": components,
        "score": f(score),
        "score_decimal": f"{score:.6f}",
        "score_micro_points": score_micro_points,
        "precision": PRECISION,
        "sum_weighted_points": f(sum((q(item["weighted_points"]) for item in components.values()), Decimal(0))),
        "formula": (
            "总分 = 100 * (覆盖率权重*覆盖率 + 层级相似度权重*层级相似度 + "
            "经验符合度权重*经验符合度 + 稀缺度权重*稀缺度)，各分量先量化到 6 位小数"
        ),
    }


def assemble_candidate_metrics(
    job: dict[str, Any],
    candidate: dict[str, Any],
    requirement_matches: list[dict[str, Any]],
    scarcity_scores: dict[str, float],
    default_weights: dict[str, float],
) -> dict[str, Any]:
    coverage = coverage_components(job, requirement_matches)
    if requirement_matches:
        hierarchy_similarity = f(
            sum(Decimal(str(item["hierarchy_similarity"])) for item in requirement_matches)
            / Decimal(len(requirement_matches))
        )
        scarcity_score = f(
            sum(
                Decimal(str(scarcity_scores.get(str(item["normalized_requirement_id"]), 0.0)))
                * Decimal(str(item["hierarchy_similarity"]))
                for item in requirement_matches
            )
            / Decimal(len(requirement_matches))
        )
    else:
        hierarchy_similarity = 1.0
        scarcity_score = 0.0
    exp_fit = experience_fit(job, candidate)
    breakdown = score_breakdown(
        job,
        {
            "coverage": coverage["overall_coverage"],
            "hierarchy": hierarchy_similarity,
            "experience": exp_fit,
            "scarcity": scarcity_score,
        },
        default_weights,
    )
    hard = hard_conditions(job, candidate)
    minimum_score = Decimal(str(job.get("recommendation", {}).get("min_score", 0)))
    score_value = Decimal(str(breakdown["score"]))
    score_passed = score_value >= minimum_score
    if not hard["passed"]:
        recommendation_status = "hard_condition_failed"
    elif not score_passed:
        recommendation_status = "below_threshold"
    else:
        recommendation_status = "recommended"
    return {
        "coverage": coverage,
        "hierarchy_similarity": hierarchy_similarity,
        "experience_fit": exp_fit,
        "scarcity_score": scarcity_score,
        "score_breakdown": breakdown,
        "score": breakdown["score"],
        "score_micro_points": breakdown["score_micro_points"],
        "minimum_recommendation_score": f(minimum_score),
        "score_threshold_passed": score_passed,
        "hard_conditions": hard,
        "recommended": recommendation_status == "recommended",
        "recommendation_status": recommendation_status,
    }


def rank_results(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ordered = sorted(
        candidates,
        key=lambda item: (-int(item["score_micro_points"]), str(item["candidate_id"])),
    )
    for rank, item in enumerate(ordered, start=1):
        item["rank"] = rank
    return ordered


def run_job(
    job: dict[str, Any],
    ontology: Ontology,
    scarcity_scores: dict[str, float],
    resumes: list[dict[str, Any]],
    default_weights: dict[str, float],
) -> dict[str, Any]:
    resolved_requirements = resolve_job_requirements(job, ontology)
    candidates: list[dict[str, Any]] = []
    for candidate in resumes:
        normalizations, inventory, normalization_summary = resolve_candidate(
            candidate, ontology
        )
        requirement_matches = [
            match_requirement(requirement, inventory, ontology)
            for requirement in resolved_requirements
        ]
        metrics = assemble_candidate_metrics(
            job,
            candidate,
            requirement_matches,
            scarcity_scores,
            default_weights,
        )
        evidence = []
        for match in requirement_matches:
            evidence.append(
                {
                    "requirement_id": match["requirement_id"],
                    "requirement": match["requirement_phrase"],
                    "candidate_skill": match["candidate_phrase"],
                    "source_experience_ids": match["source_experience_ids"],
                    "relation": match["relation"],
                    "covered": match["covered"],
                    "reason": match["reason"],
                }
            )
        candidates.append(
            {
                "candidate_id": candidate["candidate_id"],
                "name": candidate.get("name"),
                "total_years": candidate.get("total_years"),
                "certifications": candidate.get("certifications", []),
                "normalization": {
                    "summary": normalization_summary,
                    "items": normalizations,
                },
                "skill_inventory": inventory,
                "requirement_matches": requirement_matches,
                **metrics,
                "score_evidence": evidence,
            }
        )
    ranked = rank_results(candidates)
    recommendation_list = [
        item["candidate_id"] for item in ranked if item["recommended"]
    ]
    return {
        "job_id": job["id"],
        "job_version": job.get("version"),
        "title": job.get("title"),
        "business_line": job.get("business_line"),
        "description": job.get("description"),
        "weights": {
            key: f(q(dict(default_weights, **job.get("scoring_weights", {}))[key]))
            for key in WEIGHT_KEYS
        },
        "coverage_weights": job.get("coverage_weights", {"required": 0.75, "preferred": 0.25}),
        "hard_conditions": job.get("hard_conditions", {}),
        "experience_target_years": job.get("experience_target_years"),
        "recommendation": job.get("recommendation", {}),
        "requirements": [
            {
                "id": item["id"],
                "skill": item["skill"],
                "necessity": item["necessity"],
                "business_note": item.get("business_note"),
                "normalization": item["normalization"],
            }
            for item in resolved_requirements
        ],
        "ranking": [item["candidate_id"] for item in ranked],
        "recommendation_list": recommendation_list,
        "candidates": ranked,
    }


def baseline_candidate(
    job: dict[str, Any],
    candidate: dict[str, Any],
    resolved_requirements: list[dict[str, Any]],
    scarcity_scores: dict[str, float],
    default_weights: dict[str, float],
) -> dict[str, Any]:
    evidence: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for experience in candidate.get("experiences", []):
        for phrase in experience.get("skills", []):
            key = phrase_key(str(phrase), remove_modifiers=False)
            evidence[key].append(
                {
                    "phrase": phrase,
                    "experience_id": experience.get("id"),
                }
            )
    matches: list[dict[str, Any]] = []
    for requirement in resolved_requirements:
        key = phrase_key(str(requirement["skill"]), remove_modifiers=False)
        hits = evidence.get(key, [])
        covered = bool(hits)
        matches.append(
            {
                "requirement_id": requirement["id"],
                "requirement_phrase": requirement["skill"],
                "necessity": requirement["necessity"],
                "normalized_requirement_id": requirement["normalization"]["normalized_skill_id"],
                "status": "covered" if covered else "missing",
                "relation": "exact" if covered else "missing",
                "covered": covered,
                "hierarchy_similarity": 1.0 if covered else 0.0,
                "source_experience_ids": sorted(
                    {str(item["experience_id"]) for item in hits}
                ),
                "source_phrases": sorted({str(item["phrase"]) for item in hits}),
                "reason": "纯关键词精确命中" if covered else "纯关键词未精确命中",
            }
        )
    metrics = assemble_candidate_metrics(
        job, candidate, matches, scarcity_scores, default_weights
    )
    return {
        "candidate_id": candidate["candidate_id"],
        "name": candidate.get("name"),
        "matched_requirement_ids": [
            item["requirement_id"] for item in matches if item["covered"]
        ],
        "matched_requirement_count": sum(1 for item in matches if item["covered"]),
        "requirement_matches": matches,
        "coverage": metrics["coverage"],
        "hierarchy_similarity": metrics["hierarchy_similarity"],
        "experience_fit": metrics["experience_fit"],
        "scarcity_score": metrics["scarcity_score"],
        "score_breakdown": metrics["score_breakdown"],
        "score": metrics["score"],
        "score_micro_points": metrics["score_micro_points"],
        "hard_conditions": metrics["hard_conditions"],
        "recommended": metrics["recommended"],
        "recommendation_status": metrics["recommendation_status"],
    }


def run_baseline(
    job: dict[str, Any],
    ontology: Ontology,
    scarcity_scores: dict[str, float],
    resumes: list[dict[str, Any]],
    default_weights: dict[str, float],
) -> dict[str, Any]:
    resolved_requirements = resolve_job_requirements(job, ontology)
    candidates = [
        baseline_candidate(
            job,
            candidate,
            resolved_requirements,
            scarcity_scores,
            default_weights,
        )
        for candidate in resumes
    ]
    ranked = sorted(
        candidates,
        key=lambda item: (-int(item["score_micro_points"]), str(item["candidate_id"])),
    )
    for rank, item in enumerate(ranked, start=1):
        item["rank"] = rank
    return {
        "job_id": job["id"],
        "ranking": [item["candidate_id"] for item in ranked],
        "recommendation_list": [
            item["candidate_id"] for item in ranked if item["recommended"]
        ],
        "candidates": ranked,
    }


def baseline_comparison(
    ontology_job: dict[str, Any], baseline_job: dict[str, Any]
) -> dict[str, Any]:
    ontology_candidates = {
        item["candidate_id"]: item for item in ontology_job["candidates"]
    }
    baseline_candidates = {
        item["candidate_id"]: item for item in baseline_job["candidates"]
    }
    ontology_hits = sum(
        1
        for candidate in ontology_candidates.values()
        for match in candidate["requirement_matches"]
        if match["covered"]
    )
    baseline_hits = sum(
        int(candidate["matched_requirement_count"])
        for candidate in baseline_candidates.values()
    )
    hit_improvements: list[dict[str, Any]] = []
    rank_changes: list[dict[str, Any]] = []
    for candidate_id in sorted(ontology_candidates):
        ontology_candidate = ontology_candidates[candidate_id]
        baseline_candidate_row = baseline_candidates[candidate_id]
        ontology_covered = {
            item["requirement_id"]
            for item in ontology_candidate["requirement_matches"]
            if item["covered"]
        }
        baseline_covered = set(baseline_candidate_row["matched_requirement_ids"])
        for requirement_id in sorted(ontology_covered - baseline_covered):
            match = next(
                item
                for item in ontology_candidate["requirement_matches"]
                if item["requirement_id"] == requirement_id
            )
            hit_improvements.append(
                {
                    "candidate_id": candidate_id,
                    "requirement_id": requirement_id,
                    "requirement": match["requirement_phrase"],
                    "ontology_phrase": match["candidate_phrase"],
                    "relation": match["relation"],
                }
            )
        old_rank = int(baseline_candidate_row["rank"])
        new_rank = int(ontology_candidate["rank"])
        rank_changes.append(
            {
                "candidate_id": candidate_id,
                "baseline_rank": old_rank,
                "ontology_rank": new_rank,
                "delta": new_rank - old_rank,
                "direction": (
                    "up"
                    if new_rank < old_rank
                    else "down"
                    if new_rank > old_rank
                    else "same"
                ),
                "baseline_score": baseline_candidate_row["score"],
                "ontology_score": ontology_candidate["score"],
            }
        )
    return {
        "job_id": ontology_job["job_id"],
        "ontology_matched_requirement_pairs": ontology_hits,
        "baseline_exact_matched_requirement_pairs": baseline_hits,
        "normalization_added_hits": ontology_hits - baseline_hits,
        "hit_improvements": hit_improvements,
        "rank_changes": rank_changes,
        "ranking_changed": ontology_job["ranking"] != baseline_job["ranking"],
        "baseline_ranking": baseline_job["ranking"],
        "ontology_ranking": ontology_job["ranking"],
        "recommendation_added": sorted(
            set(ontology_job["recommendation_list"]) - set(baseline_job["recommendation_list"])
        ),
        "recommendation_removed": sorted(
            set(baseline_job["recommendation_list"]) - set(ontology_job["recommendation_list"])
        ),
    }


def compare_runs(
    old_job: dict[str, Any],
    new_job: dict[str, Any],
    old_label: str,
    new_label: str,
) -> dict[str, Any]:
    old_candidates = {item["candidate_id"]: item for item in old_job["candidates"]}
    new_candidates = {item["candidate_id"]: item for item in new_job["candidates"]}
    rank_changes = []
    for candidate_id in sorted(set(old_candidates) | set(new_candidates)):
        old_candidate = old_candidates.get(candidate_id)
        new_candidate = new_candidates.get(candidate_id)
        old_rank = old_candidate["rank"] if old_candidate else None
        new_rank = new_candidate["rank"] if new_candidate else None
        rank_changes.append(
            {
                "candidate_id": candidate_id,
                "old_rank": old_rank,
                "new_rank": new_rank,
                "delta": (
                    new_rank - old_rank
                    if old_rank is not None and new_rank is not None
                    else None
                ),
                "old_score": old_candidate["score"] if old_candidate else None,
                "new_score": new_candidate["score"] if new_candidate else None,
                "old_recommended": old_candidate["recommended"] if old_candidate else None,
                "new_recommended": new_candidate["recommended"] if new_candidate else None,
            }
        )
    return {
        "old_label": old_label,
        "new_label": new_label,
        "added_recommended": sorted(
            set(new_job["recommendation_list"]) - set(old_job["recommendation_list"])
        ),
        "exited_recommended": sorted(
            set(old_job["recommendation_list"]) - set(new_job["recommendation_list"])
        ),
        "old_recommendation_list": old_job["recommendation_list"],
        "new_recommendation_list": new_job["recommendation_list"],
        "old_ranking": old_job["ranking"],
        "new_ranking": new_job["ranking"],
        "rank_changes": rank_changes,
    }


def job_requirement_changes(old_job: dict[str, Any], new_job: dict[str, Any]) -> dict[str, Any]:
    old_requirements = {item["id"]: item for item in old_job["requirements"]}
    new_requirements = {item["id"]: item for item in new_job["requirements"]}
    added = [
        new_requirements[key] for key in sorted(set(new_requirements) - set(old_requirements))
    ]
    removed = [
        old_requirements[key] for key in sorted(set(old_requirements) - set(new_requirements))
    ]
    updated = []
    for requirement_id in sorted(set(old_requirements) & set(new_requirements)):
        old = old_requirements[requirement_id]
        new = new_requirements[requirement_id]
        changed_fields = [
            field
            for field in ("skill", "necessity", "business_note")
            if old.get(field) != new.get(field)
        ]
        if changed_fields:
            updated.append(
                {
                    "requirement_id": requirement_id,
                    "changed_fields": changed_fields,
                    "old": old,
                    "new": new,
                }
            )
    return {
        "job_id": old_job["job_id"],
        "old_version": old_job["job_version"],
        "new_version": new_job["job_version"],
        "added": added,
        "removed": removed,
        "updated": updated,
        "hard_conditions_old": old_job["hard_conditions"],
        "hard_conditions_new": new_job["hard_conditions"],
        "hard_conditions_changed": old_job["hard_conditions"]
        != new_job["hard_conditions"],
        "scoring_weights_old": old_job["weights"],
        "scoring_weights_new": new_job["weights"],
        "scoring_weights_changed": old_job["weights"] != new_job["weights"],
        "coverage_weights_old": old_job["coverage_weights"],
        "coverage_weights_new": new_job["coverage_weights"],
        "coverage_weights_changed": old_job["coverage_weights"]
        != new_job["coverage_weights"],
        "experience_target_years_old": old_job.get("experience_target_years"),
        "experience_target_years_new": new_job.get("experience_target_years"),
        "experience_target_changed": old_job.get("experience_target_years")
        != new_job.get("experience_target_years"),
        "recommendation_old": old_job.get("recommendation", {}),
        "recommendation_new": new_job.get("recommendation", {}),
        "recommendation_changed": old_job.get("recommendation", {})
        != new_job.get("recommendation", {}),
    }


def normalization_changes(
    old_ontology: Ontology,
    new_ontology: Ontology,
    jobs: list[dict[str, Any]],
    resumes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    changes: list[dict[str, Any]] = []
    for candidate in resumes:
        for experience in candidate.get("experiences", []):
            for position, phrase in enumerate(experience.get("skills", [])):
                old = old_ontology.resolve(str(phrase))
                new = new_ontology.resolve(str(phrase))
                old_signature = (
                    old["normalized_skill_id"],
                    old["mapping_method"],
                    old["confidence"],
                )
                new_signature = (
                    new["normalized_skill_id"],
                    new["mapping_method"],
                    new["confidence"],
                )
                if old_signature != new_signature:
                    changes.append(
                        {
                            "scope": "candidate",
                            "candidate_id": candidate["candidate_id"],
                            "experience_id": experience.get("id"),
                            "skill_position": position,
                            "phrase": phrase,
                            "old": {
                                key: old[key]
                                for key in (
                                    "normalized_skill_id",
                                    "canonical_label",
                                    "mapping_method",
                                    "confidence",
                                    "basis_edge",
                                    "unresolved",
                                )
                            },
                            "new": {
                                key: new[key]
                                for key in (
                                    "normalized_skill_id",
                                    "canonical_label",
                                    "mapping_method",
                                    "confidence",
                                    "basis_edge",
                                    "unresolved",
                                )
                            },
                        }
                    )
    for job in jobs:
        for requirement in job.get("requirements", []):
            phrase = requirement["skill"]
            old = old_ontology.resolve(str(phrase))
            new = new_ontology.resolve(str(phrase))
            old_signature = (
                old["normalized_skill_id"],
                old["mapping_method"],
                old["confidence"],
            )
            new_signature = (
                new["normalized_skill_id"],
                new["mapping_method"],
                new["confidence"],
            )
            if old_signature != new_signature:
                changes.append(
                    {
                        "scope": "job_requirement",
                        "job_id": job["id"],
                        "requirement_id": requirement["id"],
                        "phrase": phrase,
                        "old": {
                            key: old[key]
                            for key in (
                                "normalized_skill_id",
                                "canonical_label",
                                "mapping_method",
                                "confidence",
                                "basis_edge",
                                "unresolved",
                            )
                        },
                        "new": {
                            key: new[key]
                            for key in (
                                "normalized_skill_id",
                                "canonical_label",
                                "mapping_method",
                                "confidence",
                                "basis_edge",
                                "unresolved",
                            )
                        },
                    }
                )
    return changes


def clone_candidate_with_replacements(
    candidate: dict[str, Any],
    replacements: dict[str, str | None],
    remove_skill_ids: set[str] | None = None,
    ontology: Ontology | None = None,
) -> dict[str, Any]:
    cloned = copy.deepcopy(candidate)
    remove_skill_ids = remove_skill_ids or set()
    for experience in cloned.get("experiences", []):
        updated_skills = []
        for phrase in experience.get("skills", []):
            if ontology and remove_skill_ids:
                resolution = ontology.resolve(str(phrase))
                if resolution["normalized_skill_id"] in remove_skill_ids:
                    continue
            replacement = replacements.get(str(phrase), phrase)
            if replacement is not None:
                updated_skills.append(replacement)
        experience["skills"] = updated_skills
    return cloned


def find_candidate(result: dict[str, Any], candidate_id: str) -> dict[str, Any]:
    return next(
        item for item in result["candidates"] if item["candidate_id"] == candidate_id
    )


def robustness_checks(
    job: dict[str, Any],
    ontology: Ontology,
    scarcity_scores: dict[str, float],
    resumes: list[dict[str, Any]],
    default_weights: dict[str, float],
    base_result: dict[str, Any],
) -> dict[str, Any]:
    original_candidate = next(item for item in resumes if item["candidate_id"] == "C001")
    original_result = find_candidate(base_result, "C001")

    synonym_candidate = clone_candidate_with_replacements(
        original_candidate,
        {"Kubernetes（v1.25）": "K8s 运维（v1.28）"},
    )
    synonym_result = run_job(
        job, ontology, scarcity_scores, [synonym_candidate], default_weights
    )
    synonym_rewritten = synonym_result["candidates"][0]

    preferred_candidate = clone_candidate_with_replacements(
        original_candidate,
        {"Terraform": "IaC"},
    )
    preferred_result = run_job(
        job, ontology, scarcity_scores, [preferred_candidate], default_weights
    )
    preferred_rewritten = preferred_result["candidates"][0]

    missing_candidate = clone_candidate_with_replacements(
        original_candidate,
        {},
        remove_skill_ids={"skill.kubernetes"},
        ontology=ontology,
    )
    missing_result = run_job(
        job, ontology, scarcity_scores, [missing_candidate], default_weights
    )
    missing_rewritten = missing_result["candidates"][0]
    required_total = original_result["coverage"]["required"]["total"]
    required_weight = Decimal(
        str(job.get("coverage_weights", {}).get("required", 0.75))
    )
    preferred_weight = Decimal(
        str(job.get("coverage_weights", {}).get("preferred", 0.25))
    )
    weight_total = required_weight + preferred_weight
    effective_required_weight = required_weight / weight_total
    expected_coverage_delta = (
        -effective_required_weight / Decimal(required_total)
        if required_total
        else Decimal(0)
    )
    observed_coverage_delta = (
        Decimal(str(missing_rewritten["coverage"]["overall_coverage"]))
        - Decimal(str(original_result["coverage"]["overall_coverage"]))
    )
    component_deltas = {}
    for key in WEIGHT_KEYS:
        before = Decimal(
            str(original_result["score_breakdown"]["components"][key]["value"])
        )
        after = Decimal(
            str(missing_rewritten["score_breakdown"]["components"][key]["value"])
        )
        weighted_before = Decimal(
            str(original_result["score_breakdown"]["components"][key]["weighted_points"])
        )
        weighted_after = Decimal(
            str(missing_rewritten["score_breakdown"]["components"][key]["weighted_points"])
        )
        component_deltas[key] = {
            "before": f(before),
            "after": f(after),
            "value_delta": f(after - before),
            "weighted_points_before": f(weighted_before),
            "weighted_points_after": f(weighted_after),
            "weighted_points_delta": f(weighted_after - weighted_before),
        }

    def inventory_signature(candidate_result: dict[str, Any]) -> list[str]:
        return [item["normalized_skill_id"] for item in candidate_result["skill_inventory"]]

    weighted_drop_total = sum(
        (
            Decimal(str(delta["weighted_points_delta"]))
            for delta in component_deltas.values()
        ),
        Decimal(0),
    )
    score_drop = Decimal(str(original_result["score"])) - Decimal(
        str(missing_rewritten["score"])
    )

    return {
        "synonym_rewrite": {
            "candidate_id": "C001",
            "job_id": job["id"],
            "original_phrase": "Kubernetes（v1.25）",
            "rewritten_phrase": "K8s 运维（v1.28）",
            "normalization_before": next(
                item
                for item in original_result["normalization"]["items"]
                if item["raw_phrase"] == "Kubernetes（v1.25）"
            ),
            "normalization_after": next(
                item
                for item in synonym_rewritten["normalization"]["items"]
                if item["raw_phrase"] == "K8s 运维（v1.28）"
            ),
            "inventory_equal": inventory_signature(original_result)
            == inventory_signature(synonym_rewritten),
            "normalized_skill_ids_equal": inventory_signature(original_result)
            == inventory_signature(synonym_rewritten),
            "score_before": original_result["score"],
            "score_after": synonym_rewritten["score"],
            "score_equal": original_result["score_micro_points"]
            == synonym_rewritten["score_micro_points"],
            "hard_conditions_equal": original_result["hard_conditions"]
            == synonym_rewritten["hard_conditions"],
        },
        "preferred_skill_rewrite": {
            "candidate_id": "C001",
            "job_id": job["id"],
            "original_phrase": "Terraform",
            "rewritten_phrase": "IaC",
            "hard_conditions_before": original_result["hard_conditions"],
            "hard_conditions_after": preferred_rewritten["hard_conditions"],
            "hard_conditions_equal": original_result["hard_conditions"]
            == preferred_rewritten["hard_conditions"],
            "score_before": original_result["score"],
            "score_after": preferred_rewritten["score"],
            "score_equal": original_result["score_micro_points"]
            == preferred_rewritten["score_micro_points"],
        },
        "required_skill_removed": {
            "candidate_id": "C001",
            "job_id": job["id"],
            "removed_skill_id": "skill.kubernetes",
            "required_total": required_total,
            "required_covered_before": original_result["coverage"]["required"]["covered"],
            "required_covered_after": missing_rewritten["coverage"]["required"]["covered"],
            "coverage_before": original_result["coverage"]["overall_coverage"],
            "coverage_after": missing_rewritten["coverage"]["overall_coverage"],
            "observed_coverage_delta": f(observed_coverage_delta),
            "expected_coverage_delta_from_formula": f(expected_coverage_delta),
            "coverage_delta_recomputed": observed_coverage_delta
            == expected_coverage_delta,
            "coverage_formula_before": original_result["coverage"]["overall_formula"],
            "coverage_formula_after": missing_rewritten["coverage"]["overall_formula"],
            "component_deltas": component_deltas,
            "score_before": original_result["score"],
            "score_after": missing_rewritten["score"],
            "score_drop": f(
                score_drop
            ),
            "weighted_points_drop_total": f(-weighted_drop_total),
            "score_drop_recomputed_from_components": score_drop
            == -weighted_drop_total,
            "affected_components": [
                key
                for key, delta in component_deltas.items()
                if q(delta["value_delta"]) != 0
            ],
        },
    }


def run_cycle_probe(
    data_dir: Path,
    default_weights: dict[str, float],
) -> dict[str, Any]:
    ontology_path = data_dir / "edge_cases" / "cyclic_ontology.json"
    job_path = data_dir / "edge_cases" / "cycle_job.json"
    resume_path = data_dir / "edge_cases" / "cycle_resume.json"
    ontology = Ontology(load_json(ontology_path))
    job_data = load_json(job_path)
    resume_data = load_json(resume_path)
    job = job_data["jobs"][0]
    scarcity = {
        "skill.cycle.a": 0.5,
        "skill.cycle.b": 0.8,
    }
    result = run_job(
        job,
        ontology,
        scarcity,
        resume_data["candidates"],
        default_weights,
    )
    candidate = result["candidates"][0]
    match = candidate["requirement_matches"][0]
    return {
        "ontology_version": ontology.version,
        "detected_cycles": ontology.cycles,
        "candidate_id": candidate["candidate_id"],
        "requirement_id": match["requirement_id"],
        "relation": match["relation"],
        "coverage": match["covered"],
        "cycle_detected": match["cycle_detected"],
        "basis_edges": match["basis_edges"],
        "termination_rule": match["termination_rule"],
        "terminated": True,
        "score": candidate["score"],
    }


def validate_report(
    report: dict[str, Any],
    gold: dict[str, Any],
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def add_check(check_id: str, passed: bool, expected: Any, actual: Any) -> None:
        checks.append(
            {
                "check_id": check_id,
                "passed": bool(passed),
                "expected": expected,
                "actual": actual,
            }
        )

    jobs = report["jobs"]
    statistics = report["statistics"]
    add_check(
        "statistics:evaluation_count",
        statistics["candidate_job_evaluations"]
        == sum(len(job["candidates"]) for job in jobs.values()),
        True,
        statistics["candidate_job_evaluations"],
    )
    add_check(
        "statistics:baseline_added_hits",
        statistics["baseline"]["normalization_added_hits"]
        == sum(
            item["normalization_added_hits"]
            for item in report["baseline_comparison"].values()
        ),
        True,
        statistics["baseline"]["normalization_added_hits"],
    )
    for check in gold.get("normalization_checks", []):
        job_result = jobs[check["job_id"]]
        candidate = find_candidate(job_result, check["candidate_id"])
        item = next(
            (
                row
                for row in candidate["normalization"]["items"]
                if row["raw_phrase"] == check["phrase"]
            ),
            None,
        )
        actual = (
            {
                "normalized_skill_id": item["normalized_skill_id"],
                "mapping_method": item["mapping_method"],
            }
            if item
            else None
        )
        expected = {
            "normalized_skill_id": check["expected_skill_id"],
            "mapping_method": check["expected_mapping_method"],
        }
        add_check(
            f"normalization:{check['candidate_id']}:{check['phrase']}",
            actual == expected,
            expected,
            actual,
        )

    for job_id, expected_map in gold.get("hard_conditions", {}).items():
        for candidate_id, expected in sorted(expected_map.items()):
            actual = find_candidate(jobs[job_id], candidate_id)["hard_conditions"]["passed"]
            add_check(
                f"hard_conditions:{job_id}:{candidate_id}",
                actual == expected,
                expected,
                actual,
            )

    for job_id, expected_ranking in gold.get("rankings", {}).items():
        actual = jobs[job_id]["ranking"]
        add_check(
            f"ranking:{job_id}",
            actual == expected_ranking,
            expected_ranking,
            actual,
        )

    for job_id, expected_recommended in gold.get("recommendations", {}).items():
        actual = jobs[job_id]["recommendation_list"]
        add_check(
            f"recommendations:{job_id}",
            actual == expected_recommended,
            expected_recommended,
            actual,
        )

    for job_id, job_result in sorted(jobs.items()):
        baseline_job = report["baseline"][job_id]
        comparison = report["baseline_comparison"][job_id]
        expected_baseline_ranking = sorted(
            baseline_job["candidates"],
            key=lambda row: (-row["score_micro_points"], row["candidate_id"]),
        )
        add_check(
            f"baseline_ranking_reproducible:{job_id}",
            [row["candidate_id"] for row in expected_baseline_ranking]
            == baseline_job["ranking"],
            baseline_job["ranking"],
            [row["candidate_id"] for row in expected_baseline_ranking],
        )
        add_check(
            f"baseline_hit_stat:{job_id}",
            comparison["normalization_added_hits"]
            == comparison["ontology_matched_requirement_pairs"]
            - comparison["baseline_exact_matched_requirement_pairs"],
            True,
            comparison["normalization_added_hits"]
            == comparison["ontology_matched_requirement_pairs"]
            - comparison["baseline_exact_matched_requirement_pairs"],
        )
        add_check(
            f"recommendation_set:{job_id}",
            job_result["recommendation_list"]
            == [
                candidate["candidate_id"]
                for candidate in job_result["candidates"]
                if candidate["recommended"]
            ],
            job_result["recommendation_list"],
            [
                candidate["candidate_id"]
                for candidate in job_result["candidates"]
                if candidate["recommended"]
            ],
        )
        for candidate in job_result["candidates"]:
            component_sum = q(
                sum(
                    (
                        q(component["weighted_points"])
                        for component in candidate["score_breakdown"][
                            "components"
                        ].values()
                    ),
                    Decimal(0),
                )
            )
            add_check(
                f"score_sum:{job_id}:{candidate['candidate_id']}",
                component_sum == q(candidate["score"]),
                f(component_sum),
                candidate["score"],
            )
            unstable = sorted(
                job_result["candidates"],
                key=lambda row: (-row["score_micro_points"], row["candidate_id"]),
            )
            add_check(
                f"ranking_reproducible:{job_id}:{candidate['candidate_id']}",
                [row["candidate_id"] for row in unstable]
                == job_result["ranking"],
                job_result["ranking"],
                [row["candidate_id"] for row in unstable],
            )
            add_check(
                f"hard_failure_not_recommended:{job_id}:{candidate['candidate_id']}",
                candidate["hard_conditions"]["passed"] or not candidate["recommended"],
                True,
                candidate["hard_conditions"]["passed"] or not candidate["recommended"],
            )

    robust = report["robustness"]
    add_check(
        "robustness:synonym_score_equal",
        robust["synonym_rewrite"]["score_equal"],
        True,
        robust["synonym_rewrite"]["score_equal"],
    )
    add_check(
        "robustness:synonym_normalized_skill_ids_equal",
        robust["synonym_rewrite"]["normalized_skill_ids_equal"],
        True,
        robust["synonym_rewrite"]["normalized_skill_ids_equal"],
    )
    add_check(
        "robustness:preferred_rewrite_hard_conditions_equal",
        robust["preferred_skill_rewrite"]["hard_conditions_equal"],
        True,
        robust["preferred_skill_rewrite"]["hard_conditions_equal"],
    )
    add_check(
        "robustness:missing_required_coverage_recomputed",
        robust["required_skill_removed"]["coverage_delta_recomputed"],
        True,
        robust["required_skill_removed"]["coverage_delta_recomputed"],
    )
    add_check(
        "robustness:missing_required_score_drop_recomputed",
        robust["required_skill_removed"]["score_drop_recomputed_from_components"],
        True,
        robust["required_skill_removed"]["score_drop_recomputed_from_components"],
    )
    add_check(
        "cycle:terminated_with_equivalence",
        report["cycle_probe"]["terminated"]
        and report["cycle_probe"]["cycle_detected"]
        and report["cycle_probe"]["coverage"],
        True,
        {
            "terminated": report["cycle_probe"]["terminated"],
            "cycle_detected": report["cycle_probe"]["cycle_detected"],
            "coverage": report["cycle_probe"]["coverage"],
        },
    )
    for job_id, version_row in sorted(
        report["version_comparison"]["jobs"].items()
    ):
        change = version_row["job_change"]
        add_check(
            f"job_version_recommendation_diff:{job_id}",
            change["added_recommended"]
            == sorted(
                set(change["new_recommendation_list"])
                - set(change["old_recommendation_list"])
            )
            and change["exited_recommended"]
            == sorted(
                set(change["old_recommendation_list"])
                - set(change["new_recommendation_list"])
            ),
            True,
            {
                "added": change["added_recommended"],
                "exited": change["exited_recommended"],
            },
        )

    passed = sum(1 for check in checks if check["passed"])
    return {
        "summary": {
            "total_checks": len(checks),
            "passed_checks": passed,
            "failed_checks": len(checks) - passed,
            "all_passed": passed == len(checks),
        },
        "checks": checks,
    }


def build_summary_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# 候选人技能匹配报告摘要",
        "",
        f"- 本体版本：`{report['metadata']['ontology_version']}`",
        f"- 岗位版本：`{report['metadata']['job_set_version']}`",
        f"- 稀缺度版本：`{report['metadata']['scarcity_version']}`",
        f"- 验证：{report['validation']['summary']['passed_checks']}/"
        f"{report['validation']['summary']['total_checks']} 通过",
        f"- 候选人-岗位评估：{report['statistics']['candidate_job_evaluations']} 次",
        f"- 必需技能覆盖：{report['statistics']['requirement_matching']['required']['covered']}/"
        f"{report['statistics']['requirement_matching']['required']['total']}",
        f"- 加分技能覆盖：{report['statistics']['requirement_matching']['preferred']['covered']}/"
        f"{report['statistics']['requirement_matching']['preferred']['total']}",
        f"- 硬性条件失败评估：{report['statistics']['requirement_matching']['hard_condition_failures']} 次",
        f"- 推荐评估：{report['statistics']['requirement_matching']['recommended_evaluations']} 次",
        "",
        "## 岗位结果",
        "",
    ]
    for job_id, job in report["jobs"].items():
        lines.extend(
            [
                f"### {job['title']} (`{job_id}`)",
                "",
                f"- 排名：{' > '.join(job['ranking'])}",
                f"- 推荐名单：{', '.join(job['recommendation_list']) or '无'}",
                "",
                "| 名次 | 候选人 | 总分 | 覆盖率 | 硬性条件 | 推荐 |",
                "| ---: | --- | ---: | ---: | --- | --- |",
            ]
        )
        for candidate in job["candidates"]:
            lines.append(
                f"| {candidate['rank']} | {candidate['candidate_id']} "
                f"| {candidate['score']:.6f} "
                f"| {candidate['coverage']['overall_coverage']:.6f} "
                f"| {'通过' if candidate['hard_conditions']['passed'] else '不通过'} "
                f"| {'是' if candidate['recommended'] else '否'} |"
            )
        comparison = report["baseline_comparison"][job_id]
        lines.extend(
            [
                "",
                f"- 规范化新增命中：{comparison['normalization_added_hits']} "
                f"（本体 {comparison['ontology_matched_requirement_pairs']} / "
                f"关键词 {comparison['baseline_exact_matched_requirement_pairs']}）",
                f"- 排序是否变化：{'是' if comparison['ranking_changed'] else '否'}",
                "",
            ]
        )
    lines.extend(
        [
            "## 版本变化",
            "",
            f"- 岗位版本新增推荐：{report['version_comparison']['jobs']['job.sre']['job_change']['added_recommended']}",
            f"- 岗位版本退出推荐：{report['version_comparison']['jobs']['job.sre']['job_change']['exited_recommended']}",
            "- SRE 名次变化："
            + ", ".join(
                f"{item['candidate_id']} {item['old_rank']}->{item['new_rank']}"
                for item in report["version_comparison"]["jobs"]["job.sre"][
                    "job_change"
                ]["rank_changes"]
                if item["old_rank"] != item["new_rank"]
            ),
            f"- 本体变化导致规范化变化条数：{len(report['version_comparison']['ontology_change']['normalization_changes'])}",
            "",
            "## 鲁棒性",
            "",
            f"- 同义改写分数一致：{report['robustness']['synonym_rewrite']['score_equal']}",
            f"- 必需技能缺失覆盖降幅可复算：{report['robustness']['required_skill_removed']['coverage_delta_recomputed']}",
            f"- 加分技能改写不改变硬性条件：{report['robustness']['preferred_skill_rewrite']['hard_conditions_equal']}",
            f"- 本体环路可终止：{report['cycle_probe']['terminated']}",
            "",
            "完整逐项解释、分数分解和基线明细见 `report.json`。",
            "",
        ]
    )
    return "\n".join(lines)


def build_statistics(
    results: dict[str, Any],
    comparisons: dict[str, Any],
) -> dict[str, Any]:
    raw_phrases = 0
    resolved_phrases = 0
    unresolved_phrases = 0
    deduplicated_phrases = 0
    required = {"total": 0, "covered": 0, "upper_only": 0, "missing": 0}
    preferred = {"total": 0, "covered": 0, "upper_only": 0, "missing": 0}
    hard_failures = 0
    recommended = 0
    for job in results.values():
        for candidate in job["candidates"]:
            summary = candidate["normalization"]["summary"]
            raw_phrases += summary["raw_phrase_count"]
            resolved_phrases += summary["resolved_phrase_count"]
            unresolved_phrases += summary["unresolved_phrase_count"]
            deduplicated_phrases += summary["deduplicated_phrase_count"]
            for group_name, target in (
                ("required", required),
                ("preferred", preferred),
            ):
                group = candidate["coverage"][group_name]
                for key in ("total", "covered", "upper_only", "missing"):
                    target[key] += group[key]
            if not candidate["hard_conditions"]["passed"]:
                hard_failures += 1
            if candidate["recommended"]:
                recommended += 1
    ontology_hits = sum(
        item["ontology_matched_requirement_pairs"]
        for item in comparisons.values()
    )
    baseline_hits = sum(
        item["baseline_exact_matched_requirement_pairs"]
        for item in comparisons.values()
    )
    return {
        "candidate_job_evaluations": sum(
            len(job["candidates"]) for job in results.values()
        ),
        "normalization": {
            "raw_phrase_occurrences": raw_phrases,
            "resolved_occurrences": resolved_phrases,
            "unresolved_occurrences": unresolved_phrases,
            "deduplicated_occurrences": deduplicated_phrases,
        },
        "requirement_matching": {
            "required": required,
            "preferred": preferred,
            "hard_condition_failures": hard_failures,
            "recommended_evaluations": recommended,
        },
        "baseline": {
            "ontology_matched_requirement_pairs": ontology_hits,
            "baseline_exact_matched_requirement_pairs": baseline_hits,
            "normalization_added_hits": ontology_hits - baseline_hits,
        },
        "jobs_with_ranking_change_vs_baseline": sum(
            1 for item in comparisons.values() if item["ranking_changed"]
        ),
    }


def build_report(data_dir: Path) -> dict[str, Any]:
    ontology_v1 = Ontology(load_json(data_dir / "ontology_v1.json"))
    ontology_v2 = Ontology(load_json(data_dir / "ontology_v2.json"))
    job_data_v1 = load_json(data_dir / "jobs_v1.json")
    job_data_v2 = load_json(data_dir / "jobs_v2.json")
    scarcity_data = load_json(data_dir / "scarcity.json")
    resume_data = load_json(data_dir / "resumes.json")
    gold = load_json(data_dir / "gold_labels.json")
    default_weights = job_data_v1["default_scoring_weights"]
    scarcity_scores = {
        skill_id: float(item["score"])
        for skill_id, item in scarcity_data.get("skills", {}).items()
    }
    resumes = resume_data["candidates"]
    jobs_v1 = job_data_v1["jobs"]
    jobs_v2 = job_data_v2["jobs"]

    results: dict[str, Any] = {}
    baselines: dict[str, Any] = {}
    comparisons: dict[str, Any] = {}
    for job in jobs_v1:
        job_result = run_job(
            job, ontology_v1, scarcity_scores, resumes, default_weights
        )
        baseline_result = run_baseline(
            job, ontology_v1, scarcity_scores, resumes, default_weights
        )
        results[job["id"]] = job_result
        baselines[job["id"]] = baseline_result
        comparisons[job["id"]] = baseline_comparison(job_result, baseline_result)

    sre_job = next(job for job in jobs_v1 if job["id"] == "job.sre")
    robustness = robustness_checks(
        sre_job,
        ontology_v1,
        scarcity_scores,
        resumes,
        default_weights,
        results["job.sre"],
    )

    job_version_results: dict[str, Any] = {}
    jobs_v2_by_id = {job["id"]: job for job in jobs_v2}
    for job in jobs_v1:
        new_job = jobs_v2_by_id[job["id"]]
        new_result = run_job(
            new_job, ontology_v1, scarcity_scores, resumes, default_weights
        )
        change = compare_runs(
            results[job["id"]],
            new_result,
            f"job_version:{job.get('version')}",
            f"job_version:{new_job.get('version')}",
        )
        change["requirement_changes"] = job_requirement_changes(
            results[job["id"]], new_result
        )
        job_version_results[job["id"]] = {
            "job_change": change,
            "new_result": new_result,
        }

    ontology_results: dict[str, Any] = {}
    for job in jobs_v1:
        new_result = run_job(
            job, ontology_v2, scarcity_scores, resumes, default_weights
        )
        ontology_results[job["id"]] = {
            "comparison": compare_runs(
                results[job["id"]],
                new_result,
                f"ontology_version:{ontology_v1.version}",
                f"ontology_version:{ontology_v2.version}",
            ),
            "new_result": new_result,
        }

    norm_changes = normalization_changes(
        ontology_v1, ontology_v2, jobs_v1, resumes
    )
    cycle_probe = run_cycle_probe(data_dir, default_weights)
    report = {
        "metadata": {
            "format_version": "1.0.0",
            "description": "离线技能本体规范化、候选人评分、解释、基线与版本对比报告",
            "ontology_version": ontology_v1.version,
            "ontology_v2_version": ontology_v2.version,
            "job_set_version": job_data_v1["version"],
            "job_set_v2_version": job_data_v2["version"],
            "scarcity_version": scarcity_data["version"],
            "resume_set_version": resume_data["version"],
            "candidate_count": len(resumes),
            "job_count": len(jobs_v1),
            "score_precision": PRECISION,
            "stable_sort_rule": "总分降序；同分按 candidate_id 升序",
            "cycle_termination_rule": CYCLE_TERMINATION_RULE,
        },
        "ontology": {
            "version": ontology_v1.version,
            "concept_count": len(ontology_v1.concepts),
            "lexicon_entry_count": len(ontology_v1.lexicon),
            "relation_count": len(ontology_v1.relations),
            "detected_cycles": ontology_v1.cycles,
            "integrity_issues": ontology_v1.issues,
        },
        "jobs": results,
        "statistics": build_statistics(results, comparisons),
        "baseline": baselines,
        "baseline_comparison": comparisons,
        "robustness": robustness,
        "version_comparison": {
            "jobs": job_version_results,
            "ontology_change": {
                "old_version": ontology_v1.version,
                "new_version": ontology_v2.version,
                "normalization_changes": norm_changes,
                "jobs": ontology_results,
            },
        },
        "cycle_probe": cycle_probe,
    }
    report["validation"] = validate_report(report, gold)
    return report


def parse_args(argv: Iterable[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="离线技能规范化与候选人匹配评分报告生成器"
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path(__file__).resolve().parent / "data",
        help="输入数据目录",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).resolve().parent / "artifacts" / "report.json",
        help="结构化 JSON 报告路径",
    )
    parser.add_argument(
        "--summary",
        type=Path,
        default=Path(__file__).resolve().parent / "artifacts" / "report_summary.md",
        help="Markdown 摘要路径",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="验证失败时返回非零退出码",
    )
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Iterable[str] | None = None) -> int:
    args = parse_args(argv)
    report = build_report(args.data_dir)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.summary.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    args.summary.write_text(build_summary_markdown(report), encoding="utf-8")
    summary = report["validation"]["summary"]
    print(
        f"报告已写入 {args.output}；验证 {summary['passed_checks']}/"
        f"{summary['total_checks']} 通过。"
    )
    if summary["failed_checks"]:
        for check in report["validation"]["checks"]:
            if not check["passed"]:
                print(
                    f"失败: {check['check_id']} expected={check['expected']} "
                    f"actual={check['actual']}",
                    file=sys.stderr,
                )
    if args.check and not summary["all_passed"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
