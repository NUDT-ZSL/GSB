"""编排：输入 JSON → 引用解析 → 事件抽取 → 版本消歧 → 归属 → 结果清单。"""
from __future__ import annotations

from typing import Dict, List

from .attribution import attribute_references
from .common import containing_span, split_sentences
from .extract_events import extract_events
from .extract_refs import ReferenceExtractor, suggest_law_candidates
from .versioning import disambiguate


def run_pipeline(input_data: dict) -> dict:
    extracted = ReferenceExtractor(input_data).run()
    refs: List[Dict] = extracted["references"]
    art_exprs: List[Dict] = extracted["article_expressions"]

    events_by_pid: Dict[str, List[Dict]] = {}
    sentences_by_pid: Dict[str, List[Dict]] = {}
    for para in input_data["paragraphs"]:
        pid = para["paragraph_id"]
        events_by_pid[pid] = extract_events(para)
        sentences_by_pid[pid] = split_sentences(para["text"])

    # 版本消歧（引用已按段落/偏移排序；推断锚点一定在前）
    ref_by_id = {r["ref_id"]: r for r in refs}
    for ref in refs:
        sentences = sentences_by_pid[ref["paragraph_id"]]
        sent = containing_span(sentences, ref["start"])
        context = sent["text"] if sent else ""
        vblock = disambiguate(ref, context)
        anchor_id = ref.get("inherit_version_ref_id")
        if anchor_id and anchor_id in ref_by_id and ref_by_id[anchor_id].get("version"):
            anchor_v = ref_by_id[anchor_id]["version"]
            vblock = {
                **anchor_v,
                "status": anchor_v["status"],
                "version_inherited": True,
                "winner_reason": anchor_v["winner_reason"]
                + f" 本引用为推断形式，版本随锚点 {anchor_id} 继承。",
            }
        ref["version"] = vblock

    attribute_references(refs, events_by_pid, sentences_by_pid)

    # 法规映射缺失时给出名称候选与依据（需求 2 兜底）
    for ref in refs:
        if not ref["law_id"] and ref.get("law_token"):
            ref["law_candidates"] = suggest_law_candidates(
                ref["law_token"], extracted["registry"], input_data["paragraphs"])
        else:
            ref["law_candidates"] = []

    # 条文号表达清单（需求 1）：关联所属引用的规范标识与版本状态
    ref_by_para_seq = {
        (r["paragraph_id"], r["para_seq"]): r for r in refs
    }
    expressions = []
    expr_seq = {}
    for expr in art_exprs:
        pid = expr["paragraph_id"]
        expr_seq[pid] = expr_seq.get(pid, 0) + 1
        linked = ref_by_para_seq.get((pid, expr.get("ref_seq"))) if expr.get("ref_seq") else None
        if expr["range_end"]:
            form = "第X条至第Z条"
        elif expr["paragraph_no"]:
            form = "第X条第Y款"
        else:
            form = "第X条"
        expressions.append({
            "expr_id": f"EX-{pid}-{expr_seq[pid]:02d}",
            "paragraph_id": pid,
            "start": expr["start"],
            "end": expr["end"],
            "raw": expr["raw"],
            "form": form,
            "article_no": expr["article_no"],
            "paragraph_no": expr["paragraph_no"],
            "range_end": expr["range_end"],
            "normalized_article_id": linked["article_key"] if linked else None,
            "law_id": linked["law_id"] if linked else None,
            "version_status": linked["version"]["status"] if linked else None,
            "version_id": linked["version"]["version_id"] if linked else None,
            "candidate_versions": [c["version_id"] for c in
                                    (linked["version"]["candidates"] if linked else [])],
            "ref_id": linked["ref_id"] if linked else None,
        })

    # 引用—事件关联清单（需求 5），按段落顺序与偏移升序
    reference_list = []
    for ref in refs:
        v = ref["version"]
        reference_list.append({
            "ref_id": ref["ref_id"],
            "paragraph_id": ref["paragraph_id"],
            "start": ref["start"],
            "end": ref["end"],
            "raw": ref["raw"],
            "citation_kind": ref["kind"],
            "citation_form": ref["citation_form"],
            "law": {
                "law_id": ref["law_id"],
                "law_name": ref["law_name"],
                "law_token": ref.get("law_token"),
                "resolve_status": ref["law_resolve"],
                "alias_source": ref.get("alias_source"),
                "law_candidates": ref.get("law_candidates", []),
            },
            "article": {
                "article_no": ref["article_no"],
                "paragraph_no": ref["paragraph_no"],
                "range_end": ref["range_end"],
                "article_key": ref["article_key"],
                "expression": {
                    "raw": ref.get("art_raw"),
                    "start": ref.get("art_start"),
                    "end": ref.get("art_end"),
                },
                "inference_path": ([ref["inherit_anchor"]["path"]]
                                   if ref.get("inherit_anchor") else []),
                "anchor": (ref["inherit_anchor"] if ref.get("inherit_anchor") else None),
            },
            "version": {
                "status": v["status"],
                "version_id": v.get("version_id"),
                "version_no": v.get("version_no"),
                "year": v.get("year"),
                "candidates": v.get("candidates", []),
                "evidence": v.get("evidence", []),
                "winner_reason": v.get("winner_reason", ""),
                "version_inherited": v.get("version_inherited", False),
            },
            "attribution": ref["attribution"],
        })

    event_list = []
    for pid in sorted(events_by_pid):
        for ev in events_by_pid[pid]:
            event_list.append(ev)

    # 按事件 ID 汇总被引用的条文集合（需求 5）
    event_summary: Dict[str, Dict] = {}
    for ev in event_list:
        event_summary[ev["event_id"]] = {
            "event_id": ev["event_id"],
            "paragraph_id": ev["paragraph_id"],
            "type": ev["type"],
            "trigger": ev["trigger"],
            "arguments": ev["arguments"],
            "cited_articles": [],
        }
    ambiguous_refs = []
    for rec in reference_list:
        entry = {
            "ref_id": rec["ref_id"],
            "raw": rec["raw"],
            "paragraph_id": rec["paragraph_id"],
            "start": rec["start"],
            "article_key": rec["article"]["article_key"],
            "version_id": rec["version"]["version_id"],
            "version_status": rec["version"]["status"],
            "basis": rec["attribution"]["basis"],
        }
        if rec["attribution"]["event_id"] == "歧义":
            ambiguous_refs.append(entry)
        elif rec["attribution"]["event_id"] in event_summary:
            event_summary[rec["attribution"]["event_id"]]["cited_articles"].append(entry)

    return {
        "meta": {
            "schema": "legal-compile-result/1.0",
            "generator": "legal_compile.pipeline",
            "seed": input_data.get("meta", {}).get("seed"),
            "paragraph_count": len(input_data["paragraphs"]),
            "article_expression_count": len(expressions),
            "reference_count": len(reference_list),
            "event_count": len(event_list),
            "ambiguous_reference_count": len(ambiguous_refs),
        },
        "paragraphs": input_data["paragraphs"],
        "article_expressions": expressions,
        "references": reference_list,
        "events": event_list,
        "event_summary": event_summary,
        "ambiguous_references": ambiguous_refs,
    }
