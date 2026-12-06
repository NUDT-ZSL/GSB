"""Record reading, process-section detection and terminology candidate extraction."""

from __future__ import annotations
import hashlib
import re
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional

from .dependency import build_adjacency
from .tokenizer import tokenize_record


METADATA_RE_TEMPLATE = r"^\s*{key}\s*[：:]\s*(.+?)\s*$"
HEADING_RE = re.compile(r"^[【\[]([^】\]]+)[】\]]$")


def parse_metadata(raw_text: str, key: str) -> Optional[str]:
    pattern = re.compile(METADATA_RE_TEMPLATE.format(key=re.escape(key)), re.MULTILINE)
    match = pattern.search(raw_text)
    return match.group(1).strip() if match else None


def read_record(path: Path) -> dict:
    raw_text = path.read_text(encoding="utf-8")
    record_id = parse_metadata(raw_text, "记录编号") or path.stem.split("_")[0]
    return {
        "record_id": record_id,
        "path": str(path),
        "file_name": path.name,
        "raw_text": raw_text,
        "work_id": parse_metadata(raw_text, "作品编号"),
        "work_name": parse_metadata(raw_text, "作品名称"),
        "record_type": parse_metadata(raw_text, "记录类型"),
        "apprentice": parse_metadata(raw_text, "学徒"),
        "record_date": parse_metadata(raw_text, "日期"),
    }


def annotate_process_context(record: dict, sentences: List[dict], resources: dict) -> List[dict]:
    process_by_name = resources["process_by_name"]
    current_process_id: Optional[str] = None
    current_source = "none"

    record_type = record.get("record_type") or ""
    for process_name, process in process_by_name.items():
        if process_name in record_type:
            current_process_id = process["process_id"]
            current_source = "record_metadata"
            break

    for sentence in sentences:
        stripped = sentence["text"].strip()
        heading_match = HEADING_RE.fullmatch(stripped)
        is_heading = False
        heading_text = None
        if heading_match:
            heading_text = heading_match.group(1)
            for process_name, process in process_by_name.items():
                if process_name in heading_text:
                    current_process_id = process["process_id"]
                    current_source = "section_heading"
                    is_heading = True
                    break

        mentioned_process = None
        for process_name, process in process_by_name.items():
            if process_name in stripped:
                mentioned_process = process
                break

        paragraph_process_id = current_process_id
        attribution_source = current_source if current_process_id else "unresolved"
        if paragraph_process_id is None and mentioned_process is not None:
            paragraph_process_id = mentioned_process["process_id"]
            attribution_source = "sentence_keyword"

        sentence["process_context"] = {
            "paragraph_process_id": paragraph_process_id,
            "paragraph_process_name": (
                resources["process_by_id"][paragraph_process_id]["process_name"]
                if paragraph_process_id in resources["process_by_id"]
                else None
            ),
            "is_heading": is_heading,
            "heading_text": heading_text,
            "mentioned_process_id": mentioned_process["process_id"] if mentioned_process else None,
            "source": attribution_source,
        }
    return sentences


def occurrence_uid(record_id: str, sentence_index: int, start: int, end: int, term_id: str) -> str:
    raw_key = f"{record_id}\0{sentence_index}\0{start}\0{end}\0{term_id}"
    return hashlib.sha1(raw_key.encode("utf-8")).hexdigest()[:16]


def _tool_entries_for_text(text: str, resources: dict) -> List[dict]:
    return resources["tool_surface_index"].get(text, [])


def _component_entries_for_text(text: str, resources: dict) -> List[dict]:
    return resources["component_surface_index"].get(text, [])


def attribute_candidate_process(candidate: dict, sentence: dict, adjacency: dict, resources: dict) -> None:
    context = sentence["process_context"]
    token_by_id = {token["id"]: token for token in sentence["tokens"]}
    direct_edges = adjacency.get(candidate["token_id"], [])

    direct_tool_entries: List[dict] = []
    direct_object_texts: List[str] = []
    dependency_facts: List[dict] = []
    for edge in direct_edges:
        other_token = token_by_id.get(edge["other_token_id"])
        if other_token is None:
            continue
        fact = {
            "token_id": other_token["id"],
            "text": other_token["text"],
            "relation": edge["relation"],
            "relation_zh": edge["relation_zh"],
            "side": edge["side"],
        }
        dependency_facts.append(fact)
        if edge["relation"] == "tool":
            direct_tool_entries.extend(_tool_entries_for_text(other_token["text"], resources))
        if edge["relation"] == "obj" and edge["side"] == "dependent":
            direct_object_texts.append(other_token["text"])

    tool_votes: Counter[str] = Counter()
    tool_evidence: List[dict] = []
    for token in sentence["tokens"]:
        entries = _tool_entries_for_text(token["text"], resources)
        for entry in entries:
            process = entry["process"]
            tool_votes[process["process_id"]] += 1
            tool_evidence.append(
                {
                    "text": token["text"],
                    "tool_name": entry["tool"]["name"],
                    "category": entry["tool"]["category"],
                    "process_id": process["process_id"],
                    "process_name": process["process_name"],
                    "direct_dependency": any(
                        fact["text"] == token["text"] and fact["relation"] == "tool"
                        for fact in dependency_facts
                    ),
                }
            )

    component_votes: Counter[str] = Counter()
    component_evidence: List[dict] = []
    for text in direct_object_texts:
        for entry in _component_entries_for_text(text, resources):
            component = entry["component"]
            if component.get("process_id"):
                component_votes[component["process_id"]] += 3
            component_evidence.append(
                {
                    "text": text,
                    "component_name": component["name"],
                    "work_id": entry["work"]["work_id"],
                    "work_name": entry["work"]["name"],
                    "process_id": component.get("process_id"),
                    "process_name": component.get("process_name"),
                    "sense_ids": component.get("sense_ids", []),
                    "via": "dependency_object",
                }
            )

    process_id = context.get("paragraph_process_id")
    attribution_source = context.get("source", "unresolved")
    attribution_notes: List[str] = []

    if process_id is None:
        votes = Counter()
        for entry in direct_tool_entries:
            votes[entry["process"]["process_id"]] += 3
        votes.update(tool_votes)
        votes.update(component_votes)
        if context.get("mentioned_process_id"):
            votes[context["mentioned_process_id"]] += 2

        if votes:
            ranked = votes.most_common()
            winner_id, winner_count = ranked[0]
            runner_up_count = ranked[1][1] if len(ranked) > 1 else 0
            if winner_count > runner_up_count:
                process_id = winner_id
                attribution_source = "tool_work_inference"
                attribution_notes.append("无显式工序段落，按工具/部件证据多数归属")
            else:
                attribution_source = "conflicting_evidence"
                attribution_notes.append("工具或部件证据在工序间均势，不予强行归属")
        else:
            attribution_source = "unresolved"
            attribution_notes.append("缺少工序标题、工序关键词、工具或部件证据")

    candidate["process_id"] = process_id
    candidate["process_name"] = (
        resources["process_by_id"][process_id]["process_name"] if process_id in resources["process_by_id"] else None
    )
    candidate["process_attribution"] = attribution_source
    candidate["process_unresolved"] = process_id is None
    candidate["attribution_notes"] = attribution_notes
    candidate["dependency_neighbors"] = dependency_facts
    candidate["tool_evidence"] = tool_evidence
    candidate["component_evidence"] = component_evidence


def build_candidates(
    record: dict,
    tokenized_sentences: List[dict],
    dependency_analyses: List[dict],
    resources: dict,
) -> List[dict]:
    candidates: List[dict] = []
    analyses_by_index = {analysis["sentence_index"]: analysis for analysis in dependency_analyses}
    for sentence in tokenized_sentences:
        sentence_index = sentence["sentence_index"]
        analysis = analyses_by_index[sentence_index]
        adjacency = build_adjacency(analysis)
        candidate_ordinal = 0
        for token in sentence["tokens"]:
            matches = resources["form_index"].get(token["text"], [])
            for match in matches:
                term = match["term_data"]
                uid = occurrence_uid(
                    record["record_id"], sentence_index, token["start"], token["end"], match["term_id"]
                )
                candidate = {
                    "occurrence_uid": uid,
                    "candidate_ordinal_in_sentence": candidate_ordinal,
                    "record_id": record["record_id"],
                    "record_path": record["path"],
                    "file_name": record["file_name"],
                    "work_id": record.get("work_id"),
                    "work_name": record.get("work_name"),
                    "sentence_index": sentence_index,
                    "line_number": sentence["line_number"],
                    "token_id": token["id"],
                    "term_id": match["term_id"],
                    "term": match["term"],
                    "matched_text": token["text"],
                    "match_form": match["form"],
                    "start": token["start"],
                    "end": token["end"],
                    "pos": token["pos"],
                    "sentence_text": sentence["text"],
                    "global_start": sentence.get("global_start", 0),
                    "process_context": sentence.get("process_context", {}),
                    "root_token_id": analysis["root_token_id"],
                    "_analysis": analysis,
                    "_adjacency": adjacency,
                }
                attribute_candidate_process(candidate, sentence, adjacency, resources)
                candidates.append(candidate)
                candidate_ordinal += 1
    return candidates
