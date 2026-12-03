"""检索内核：双路召回、融合排序、陈述级支持判定与诊断汇总。"""
from __future__ import annotations

import numpy as np

from .errors import DictMissError, EmptyFragmentError, LangPairError

FEATURE_NAMES = ["term_coverage", "translation_confidence", "polarity_consistency"]
LEVEL_SUPPORT = "支持"
LEVEL_WEAK = "弱支持"
LEVEL_NONE = "不支持"
LEVEL_ORDER = [LEVEL_SUPPORT, LEVEL_WEAK, LEVEL_NONE]
SUPPORT_THRESHOLD = 0.5
NEG_MARKERS = {"sa": "NA", "zh": "FEI"}


def _surface(doc_lang: str, src_lang: str, term: str, trans: dict) -> str:
    """查询词在文献语种下的表层形式：原语种用原词，目标语种用译词。"""
    return term if doc_lang == src_lang else trans[term]["target"]


def _has_positive_occurrence(tokens: list[str], surface: str, marker: str) -> bool:
    """存在未被否定标记修饰的表层词出现。"""
    for i, tok in enumerate(tokens):
        if tok == surface and (i == 0 or tokens[i - 1] != marker):
            return True
    return False


class Engine:
    def __init__(self, documents: list[dict], dictionary: dict,
                 weights=(0.5, 0.3, 0.2)):
        self.docs = {d["doc_id"]: d for d in documents}
        self.pairs = dictionary["pairs"]
        self.weights = np.asarray(weights, dtype=float)

    # ---- 词典 ----
    def translate(self, terms: list[str], src: str, tgt: str) -> dict:
        pair = f"{src}->{tgt}"
        if pair not in self.pairs:
            raise LangPairError(f"查询语种对不存在: {pair}")
        entries = self.pairs[pair]
        missing = [t for t in terms if t not in entries]
        if missing:
            raise DictMissError(f"词典缺失查询词 {missing} ({pair})")
        return {t: entries[t] for t in terms}

    # ---- 双路召回 ----
    def _match(self, terms: list[str], surface_map: dict, lang: str) -> list[dict]:
        hits = []
        for doc_id, doc in sorted(self.docs.items()):
            if doc["language"] != lang:
                continue
            tokens = set(doc["title"].split())
            for frag in doc["fragments"]:
                tokens.update(frag.split())
            matched = [t for t in terms if surface_map[t] in tokens]
            if matched:
                hits.append({"doc_id": doc_id, "matched_terms": matched,
                             "score": round(len(matched) / len(terms), 6)})
        return hits

    def recall(self, query: dict) -> tuple[dict, dict]:
        """原文路与翻译路召回；词典/语种对异常在此抛出使查询失败。"""
        src, tgt = query["source_lang"], query["target_lang"]
        terms = list(query["terms"])
        trans = self.translate(terms + list(query["negated_terms"]), src, tgt)
        orig = self._match(terms, {t: t for t in terms}, src)
        trans_hits = self._match(terms, {t: trans[t]["target"] for t in terms}, tgt)
        for hit in trans_hits:
            conf = float(np.mean([trans[t]["confidence"] for t in hit["matched_terms"]]))
            hit["score"] = round(hit["score"] * conf, 6)
        return {"orig": orig, "trans": trans_hits}, trans

    @staticmethod
    def merge(recall: dict) -> dict:
        """两路结果按文献号合并去重，保留命中词、命中路标记与各路得分。"""
        merged: dict[str, dict] = {}
        for path in ("orig", "trans"):
            for hit in recall[path]:
                cand = merged.setdefault(hit["doc_id"], {
                    "doc_id": hit["doc_id"], "matched_terms": set(),
                    "paths": set(), "path_scores": {}})
                cand["matched_terms"].update(hit["matched_terms"])
                cand["paths"].add(path)
                cand["path_scores"][path] = hit["score"]
        return merged

    # ---- 否定极性 ----
    def _neg_mismatches(self, doc: dict, neg_surface: dict) -> list[str]:
        marker = NEG_MARKERS[doc["language"]]
        bad = []
        for nt, surface in neg_surface.items():
            for frag in doc["fragments"]:
                tokens = frag.replace("；", " ").split()
                if _has_positive_occurrence(tokens, surface, marker):
                    bad.append(nt)
                    break
        return bad

    # ---- 陈述级判定 ----
    def analyze_statements(self, doc: dict, terms: list[str],
                           surface_map: dict, neg_surface: dict) -> list[dict]:
        if not doc["fragments"]:
            raise EmptyFragmentError(f"文献片段为空: {doc['doc_id']}")
        marker = NEG_MARKERS[doc["language"]]
        statements = []
        for fi, frag in enumerate(doc["fragments"]):
            offset = 0
            for si, part in enumerate(frag.split("；")):
                start, end = offset, offset + len(part)
                offset = end + 1
                tokens = part.split()
                tokset = set(tokens)
                matched = [t for t in terms if surface_map[t] in tokset]
                coverage = len(matched) / len(terms)
                mismatched = [nt for nt, s in neg_surface.items()
                              if s in tokset
                              and _has_positive_occurrence(tokens, s, marker)]
                consistent = not mismatched
                if coverage >= SUPPORT_THRESHOLD and consistent:
                    level = LEVEL_SUPPORT
                elif coverage > 0 and (coverage >= SUPPORT_THRESHOLD or consistent):
                    level = LEVEL_WEAK
                else:
                    level = LEVEL_NONE
                reason = (f"词项覆盖 {len(matched)}/{len(terms)} "
                          f"命中{matched if matched else '无'}；否定极性"
                          + ("一致" if consistent
                             else "冲突:" + ",".join(mismatched)))
                statements.append({
                    "statement_id": f"{doc['doc_id']}#f{fi}s{si}",
                    "fragment_index": fi, "statement_index": si,
                    "span": [start, end], "text": part,
                    "matched_terms": matched,
                    "coverage": round(coverage, 6),
                    "polarity_consistent": consistent,
                    "level": level, "reason": reason,
                })
        return statements

    # ---- 引用错配清单 ----
    @staticmethod
    def _citation_mismatches(cand: dict) -> list[dict]:
        if cand["statement_error"]:
            return [{"doc_id": cand["doc_id"], "statement_id": None,
                     "error": cand["statement_error"], "closest_evidence": None}]
        dropped = [s for s in cand["statements"] if s["level"] == LEVEL_NONE]
        entries = []
        for st in dropped:
            others = [s for s in cand["statements"] if s is not st]
            closest = None
            if others:
                best = max(others, key=lambda s: (s["coverage"],
                                                  -s["fragment_index"],
                                                  -s["statement_index"]))
                closest = {"statement_id": best["statement_id"],
                           "span": best["span"],
                           "coverage": best["coverage"],
                           "matched_terms": best["matched_terms"],
                           "reason": best["reason"]}
            entries.append({"doc_id": cand["doc_id"],
                            "statement_id": st["statement_id"],
                            "span": st["span"], "text": st["text"],
                            "reason": st["reason"],
                            "closest_evidence": closest})
        return entries

    # ---- 单查询全流程 ----
    def run_query(self, query: dict, truth: dict, top_k: int = 5) -> dict:
        terms = list(query["terms"])
        negated = list(query["negated_terms"])
        src = query["source_lang"]
        recall, trans = self.recall(query)
        merged = self.merge(recall)
        warnings: list[str] = []
        candidates = []
        for doc_id in sorted(merged):
            cand = merged[doc_id]
            doc = self.docs[doc_id]
            matched = sorted(cand["matched_terms"], key=terms.index)
            coverage = len(matched) / len(terms)
            if "trans" in cand["paths"]:
                tconf = float(np.mean([trans[t]["confidence"] for t in matched]))
            else:
                tconf = 1.0
            neg_surface = {nt: _surface(doc["language"], src, nt, trans)
                           for nt in negated}
            polarity = 0.0 if self._neg_mismatches(doc, neg_surface) else 1.0
            features = np.array([coverage, tconf, polarity])
            contrib = self.weights * features
            score = round(float(contrib.sum()), 6)
            dominant = FEATURE_NAMES[int(np.argmax(contrib))]
            surface_map = {t: _surface(doc["language"], src, t, trans)
                           for t in terms}
            stmt_error = None
            try:
                statements = self.analyze_statements(doc, terms, surface_map,
                                                     neg_surface)
            except EmptyFragmentError as exc:
                statements = []
                stmt_error = {"code": exc.code, "message": str(exc)}
                warnings.append(f"{exc.code} {query['query_id']}: {exc}")
            candidates.append({
                "doc_id": doc_id, "language": doc["language"],
                "title": doc["title"], "version": doc["version"],
                "matched_terms": matched, "paths": sorted(cand["paths"]),
                "path_scores": cand["path_scores"],
                "fusion": {"term_coverage": round(coverage, 6),
                           "translation_confidence": round(tconf, 6),
                           "polarity_consistency": polarity,
                           "score": score, "dominant_feature": dominant},
                "statements": statements, "statement_error": stmt_error,
            })

        # 融合排序：分数降序，同分按文献号升序。
        candidates.sort(key=lambda c: (-c["fusion"]["score"], c["doc_id"]))
        for rank, cand in enumerate(candidates, 1):
            cand["rank"] = rank

        # 最终可信答案：剔除全部陈述均不支持的候选。
        answer, mismatches = [], []
        for cand in candidates:
            levels = [s["level"] for s in cand["statements"]]
            if not levels or all(lv == LEVEL_NONE for lv in levels):
                cand["excluded"] = True
                mismatches.extend(self._citation_mismatches(cand))
                continue
            cand["excluded"] = False
            best = min(levels, key=LEVEL_ORDER.index)
            qualifier = ("含弱支持陈述，需人工复核"
                         if LEVEL_WEAK in levels else None)
            answer.append({"rank": len(answer) + 1, "doc_id": cand["doc_id"],
                           "score": cand["fusion"]["score"],
                           "support_level": best, "qualifier": qualifier,
                           "paths": cand["paths"],
                           "matched_terms": cand["matched_terms"],
                           "version": cand["version"]})
        answer = answer[:top_k]

        # 召回覆盖诊断。
        orig_docs = sorted(h["doc_id"] for h in recall["orig"])
        trans_docs = sorted(h["doc_id"] for h in recall["trans"])
        union = sorted(set(orig_docs) | set(trans_docs))
        relevant = list(truth["relevant_doc_ids"])
        covered = sorted(set(union) & set(relevant))
        correct = truth["correct_version_doc_id"]
        correct_rank = next((c["rank"] for c in candidates
                             if c["doc_id"] == correct), None)
        diagnostics = {
            "orig_path_docs": orig_docs, "trans_path_docs": trans_docs,
            "union_docs": union, "relevant_docs": relevant,
            "covered_count": len(covered), "relevant_count": len(relevant),
            "correct_version": correct, "correct_version_rank": correct_rank,
        }
        return {"query_id": query["query_id"], "status": "completed",
                "query": query, "recall": recall, "candidates": candidates,
                "answer": answer, "citation_mismatches": mismatches,
                "diagnostics": diagnostics, "warnings": warnings}


def build_diagnostics(traces: list[dict]) -> dict:
    """跨查询诊断汇总；失败查询标记为未完成且不计入覆盖统计。"""
    per_query = []
    ratios = []
    level_summary: dict[str, dict[str, int]] = {}
    for trace in traces:
        qid = trace["query_id"]
        if trace["status"] != "completed":
            per_query.append({"query_id": qid, "status": "未完成",
                              "error_code": trace["error_code"],
                              "message": trace["message"]})
            continue
        diag = trace["diagnostics"]
        per_query.append({"query_id": qid, "status": "已完成", **diag})
        ratios.append(diag["covered_count"] / diag["relevant_count"])
        pair = f"{trace['query']['source_lang']}->{trace['query']['target_lang']}"
        bucket = level_summary.setdefault(pair, {lv: 0 for lv in LEVEL_ORDER})
        for cand in trace["candidates"]:
            for st in cand["statements"]:
                bucket[st["level"]] += 1
    failed = sum(1 for t in traces if t["status"] != "completed")
    summary = {
        "total_queries": len(traces),
        "completed": len(traces) - failed,
        "failed": failed,
        "mean_coverage_ratio": (round(float(np.mean(ratios)), 6)
                                if ratios else None),
    }
    return {"summary": summary, "queries": per_query,
            "statement_level_summary": level_summary}


def format_table(diagnostics: dict) -> str:
    """召回覆盖诊断表（stdout 文本版）。"""
    lines = ["query  status  |orig|  |trans|  covered  correct_version_rank"]
    for row in diagnostics["queries"]:
        if row["status"] != "已完成":
            lines.append(f"{row['query_id']}  未完成({row['error_code']})")
            continue
        lines.append(
            f"{row['query_id']}  已完成  "
            f"orig={len(row['orig_path_docs'])}  "
            f"trans={len(row['trans_path_docs'])}  "
            f"covered={row['covered_count']}/{row['relevant_count']}  "
            f"correct_rank={row['correct_version_rank']}")
    s = diagnostics["summary"]
    lines.append(f"汇总: total={s['total_queries']} completed={s['completed']} "
                 f"failed={s['failed']} mean_coverage={s['mean_coverage_ratio']}")
    for pair, levels in diagnostics["statement_level_summary"].items():
        lines.append(f"陈述等级[{pair}]: " +
                     " ".join(f"{k}={v}" for k, v in levels.items()))
    return "\n".join(lines)
