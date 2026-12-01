"""条文引用解析：显式条文号表达、法规简称还原、省略序号/法规回指推断。"""
from __future__ import annotations

import re
from typing import Dict, List, Optional

from .common import (
    CN_DIGITS,
    article_key,
    cn_to_int,
    strip_book_title,
)
from .lexicons import (
    ALIAS_DECL_RE,
    BRACKET_LAW_CITE_RE,
    CN_NUM,
    LAW_ANAPHORA_CITE_RE,
    OMITTED_ARTICLE_RE,
)
from .registry import Registry


def _bigram_set(s: str) -> set:
    s = strip_book_title(s)
    return {s[i:i + 2] for i in range(len(s) - 1)} if len(s) >= 2 else {s}


def suggest_law_candidates(token: str, registry: "Registry", paragraphs: List[dict],
                           top_k: int = 8) -> List[Dict]:
    """映射缺失时，从条文集法规名称与案例文本提及的法规名称集合给出候选及依据。"""
    key = strip_book_title(token or "")
    candidates: List[Dict] = []
    seen = set()

    def add(name: str, law_id, source: str, pid=None, offset=None):
        norm = strip_book_title(name)
        if not norm or norm == key or norm in seen:
            return
        seen.add(norm)
        bg_a, bg_b = _bigram_set(key), _bigram_set(norm)
        jacc = len(bg_a & bg_b) / len(bg_a | bg_b) if (bg_a | bg_b) else 0.0
        shared = len(set(key) & set(norm))
        score = round(jacc * 60 + shared * 2 + (15 if key in norm or norm in key else 0), 2)
        reason = f"字符二元组相似度{round(jacc, 3)}、共享字{shared}个"
        if key in norm or norm in key:
            reason += "、存在包含关系"
        reason += f"；来源：{source}" + (f"（段落 {pid} 偏移 {offset}）" if pid else "")
        candidates.append({
            "name": norm, "law_id": law_id, "source": source,
            "paragraph_id": pid, "start": offset, "score": score, "reason": reason,
        })

    for statute in registry.statutes:
        add(statute["law_name"], statute["law_id"], "条文集法规全称")
        for short in statute.get("short_names", []):
            add(short, statute["law_id"], "条文集简称")
    for para in paragraphs:
        for m in re.finditer(r"《([^》]{2,40})》", para["text"]):
            name = m.group(1)
            law_id = registry.resolve_law_token(name)
            add(name, law_id, "案例文本提及的法规名称", para["paragraph_id"], m.start())
    candidates.sort(key=lambda c: c["score"], reverse=True)
    return candidates[:top_k]

ART_EXPR_RE = re.compile(
    rf"第\s*(?P<no>{CN_NUM})\s*条"
    rf"(?:\s*第\s*(?P<kuan>{CN_NUM})\s*款)?"
    rf"(?:\s*(?:至|到|—|–|-|~)\s*第?\s*(?P<range_to>{CN_NUM})\s*条)?"
)


def parse_art_expr(text: str) -> Dict:
    m = ART_EXPR_RE.search(text)
    if not m:
        return {"article_no": None, "paragraph_no": None, "range_end": None, "raw": text}
    return {
        "article_no": cn_to_int(m.group("no")),
        "paragraph_no": cn_to_int(m.group("kuan")) if m.group("kuan") else None,
        "range_end": cn_to_int(m.group("range_to")) if m.group("range_to") else None,
        "raw": m.group(0),
        "match_start": m.start(),
        "match_end": m.end(),
    }


class AliasIndex:
    """法规全称—简称映射；声明来自全文，作用域为同段落或相邻段落。"""

    def __init__(self, registry: Registry):
        self.registry = registry
        self.declarations: List[Dict] = []
        for para_index, para in enumerate(registry.paragraphs):
            text = para["text"]
            for m in ALIAS_DECL_RE.finditer(text):
                law_id = registry.resolve_law_token(m.group("full"))
                short = strip_book_title(m.group("short"))
                self.declarations.append({
                    "short": short,
                    "law_id": law_id,
                    "full": strip_book_title(m.group("full")),
                    "paragraph_id": para["paragraph_id"],
                    "para_index": para_index,
                    "start": m.start(),
                    "end": m.end(),
                    "raw": m.group(0),
                })

    def resolve(self, short_token: str, para_index: int) -> tuple:
        """返回 (law_id, source_dict)。优先同/相邻段落的映射声明，其次条文集简称。"""
        key = strip_book_title(short_token)
        nearby = [
            d for d in self.declarations
            if d["short"] == key and abs(d["para_index"] - para_index) <= 1
        ]
        if nearby:
            nearby.sort(key=lambda d: (abs(d["para_index"] - para_index), d["start"]))
            d = nearby[0]
            if d["law_id"]:
                return d["law_id"], {
                    "kind": "alias_declaration",
                    "mapping": f"{key} → {d['full']}",
                    "source_paragraph_id": d["paragraph_id"],
                    "source_start": d["start"],
                    "source_end": d["end"],
                    "source_raw": d["raw"],
                    "scope": "同段落" if d["para_index"] == para_index else "相邻段落",
                }
        law_id = self.registry.resolve_law_token(key)
        if law_id:
            return law_id, {
                "kind": "statute_short_name",
                "mapping": f"{key} → {self.registry.law_name(law_id)}",
                "source_paragraph_id": None,
                "source_start": None,
                "source_end": None,
                "source_raw": None,
                "scope": "条文集简称表",
            }
        return None, None


class ReferenceExtractor:
    def __init__(self, data: dict):
        self.registry = Registry(data)
        self.aliases = AliasIndex(self.registry)
        self.references: List[Dict] = []
        self.article_expressions: List[Dict] = []

    def run(self) -> Dict:
        for para_index, para in enumerate(self.registry.paragraphs):
            self._process_paragraph(para, para_index)
        self.references.sort(key=lambda r: (r["para_index"], r["start"], r["end"]))
        for seq, ref in enumerate(self.references, start=1):
            if ref["para_index"] == ref.get("_para_seq_base"):
                pass
        # 分配段落内序号与全局 ref_id
        per_para_count: Dict[str, int] = {}
        for ref in self.references:
            pid = ref["paragraph_id"]
            per_para_count[pid] = per_para_count.get(pid, 0) + 1
            ref["para_seq"] = per_para_count[pid]
            ref["ref_id"] = f"REF-{pid}-{ref['para_seq']:02d}"
        # 回填推断锚点的 ref_id
        id_by_para_seq = {
            (r["paragraph_id"], r["para_seq"]): r["ref_id"] for r in self.references
        }
        for ref in self.references:
            anchor = ref.get("inherit_anchor")
            if anchor and anchor.get("para_seq") is not None:
                anchor["anchor_ref_id"] = id_by_para_seq.get(
                    (ref["paragraph_id"], anchor["para_seq"])
                )
            if ref.get("inherit_version_from") is not None:
                ref["inherit_version_ref_id"] = id_by_para_seq.get(
                    (ref["paragraph_id"], ref["inherit_version_from"])
                )
        return {
            "registry": self.registry,
            "aliases": self.aliases,
            "references": self.references,
            "article_expressions": self.article_expressions,
        }

    def _process_paragraph(self, para: dict, para_index: int) -> None:
        pid = para["paragraph_id"]
        text = para["text"]
        art_exprs: List[Dict] = []
        for m in ART_EXPR_RE.finditer(text):
            parsed = parse_art_expr(m.group(0))
            art_exprs.append({
                "paragraph_id": pid,
                "para_index": para_index,
                "start": m.start(),
                "end": m.end(),
                "raw": m.group(0),
                "article_no": parsed["article_no"],
                "paragraph_no": parsed["paragraph_no"],
                "range_end": parsed["range_end"],
                "ref_seq": None,
            })

        citations: List[Dict] = []

        # 1) 《法规名》 + 条文号表达（允许中间夹简称声明括号）
        for m in BRACKET_LAW_CITE_RE.finditer(text):
            art_text = m.group("art")
            am = ART_EXPR_RE.search(art_text)
            art_start = m.start("art") + am.start()
            art_end = m.start("art") + am.end()
            parsed = parse_art_expr(art_text)
            law_token = m.group("law")
            law_id = self.registry.resolve_law_token(law_token)
            citations.append({
                "paragraph_id": pid,
                "para_index": para_index,
                "start": m.start(),
                "end": m.end(),
                "raw": text[m.start():m.end()],
                "kind": "bracket_cite",
                "citation_form": "explicit_full" if law_id else "unmapped_law",
                "law_token": law_token,
                "law_id": law_id,
                "law_name": self.registry.law_name(law_id) if law_id else None,
                "law_resolve": "registry" if law_id else "unmapped",
                "alias_source": None,
                "article_no": parsed["article_no"],
                "paragraph_no": parsed["paragraph_no"],
                "range_end": parsed["range_end"],
                "art_start": art_start,
                "art_end": art_end,
                "art_raw": text[art_start:art_end],
                "needs_anchor": False,
            })

        # 2) 法规回指（必须带前指词，避免把“相关规定”等普通词误判为引用）
        for m in LAW_ANAPHORA_CITE_RE.finditer(text):
            if not m.group("prefix"):
                continue
            noun = m.group("law_noun")
            art_group = m.group("art")
            art_info = None
            art_start = art_end = None
            if art_group:
                am = ART_EXPR_RE.search(art_group)
                if am:
                    parsed = parse_art_expr(am.group(0))
                    art_info = parsed
                    art_start = m.start("art") + am.start()
                    art_end = m.start("art") + am.end()
            law_id, source = self.aliases.resolve(noun, para_index)
            citations.append({
                "paragraph_id": pid,
                "para_index": para_index,
                "start": m.start(),
                "end": m.end(),
                "raw": m.group(0),
                "kind": "law_anaphora_cite",
                "citation_form": "alias_article" if art_info else "law_anaphora",
                "law_token": noun,
                "law_id": law_id,
                "law_name": self.registry.law_name(law_id) if law_id else None,
                "law_resolve": source["kind"] if source else "unmapped",
                "alias_source": source,
                "article_no": art_info["article_no"] if art_info else None,
                "paragraph_no": art_info["paragraph_no"] if art_info else None,
                "range_end": art_info["range_end"] if art_info else None,
                "art_start": art_start,
                "art_end": art_end,
                "art_raw": text[art_start:art_end] if art_start is not None else None,
                "needs_anchor": art_info is None,
            })

        # 3) 省略序号引用：同条第二款 / 该条 / 前款
        for m in OMITTED_ARTICLE_RE.finditer(text):
            kuan = cn_to_int(m.group("kuan")) if m.group("kuan") else None
            citations.append({
                "paragraph_id": pid,
                "para_index": para_index,
                "start": m.start(),
                "end": m.end(),
                "raw": m.group(0),
                "kind": "omitted_article",
                "citation_form": "omitted_same_article",
                "law_token": None,
                "law_id": None,
                "law_name": None,
                "law_resolve": "needs_anchor",
                "alias_source": None,
                "article_no": None,
                "paragraph_no": kuan,
                "range_end": None,
                "art_start": None,
                "art_end": None,
                "art_raw": None,
                "explicit_kuan": kuan,
                "needs_anchor": True,
            })

        # 4) 裸条文号表达（未被任何引用跨度包含）→ 沿最近法规上下文还原
        cited_spans = [(c["start"], c["end"]) for c in citations]
        for expr in art_exprs:
            contained = any(
                cs <= expr["start"] and expr["end"] <= ce for cs, ce in cited_spans
            )
            if contained:
                continue
            citations.append({
                "paragraph_id": pid,
                "para_index": para_index,
                "start": expr["start"],
                "end": expr["end"],
                "raw": expr["raw"],
                "kind": "bare_article",
                "citation_form": "bare_article",
                "law_token": None,
                "law_id": None,
                "law_name": None,
                "law_resolve": "context_priming",
                "alias_source": None,
                "article_no": expr["article_no"],
                "paragraph_no": expr["paragraph_no"],
                "range_end": expr["range_end"],
                "art_start": expr["start"],
                "art_end": expr["end"],
                "art_raw": expr["raw"],
                "needs_anchor": True,
            })

        citations.sort(key=lambda c: (c["start"], -(c["end"] - c["start"])))
        # 合并互相包含的候选（如“该条”误匹配“该条例”的前缀），保留跨度更大的引用
        drop_idx = set()
        for i, c in enumerate(citations):
            for j, d in enumerate(citations):
                if i == j or i in drop_idx:
                    continue
                c_len = c["end"] - c["start"]
                d_len = d["end"] - d["start"]
                contained = d["start"] <= c["start"] and c["end"] <= d["end"]
                if contained and (d_len > c_len or (d_len == c_len and j < i)):
                    drop_idx.add(i)
                    break
        citations = [c for i, c in enumerate(citations) if i not in drop_idx]
        citations.sort(key=lambda c: (c["start"], -(c["end"] - c["start"])))
        for seq, cit in enumerate(citations, start=1):
            cit["para_seq"] = seq

        # 锚点推断：省略序号 / 裸条 / 纯法规回指 → 最近的前文有条文号的引用
        for cit in citations:
            if not cit["needs_anchor"]:
                continue
            anchor = self._find_anchor(citations, cit)
            if anchor is None:
                cit["parse_notes"] = ["前文未找到可继承的条文号锚点"]
                continue
            cit["law_id"] = anchor["law_id"]
            cit["law_name"] = anchor["law_name"]
            if cit["kind"] == "bare_article":
                cit["law_resolve"] = "context_priming"
                cit["alias_source"] = {
                    "kind": "context_priming",
                    "mapping": f"裸条文号沿同段最近法规 {anchor['law_name']} 还原",
                    "source_paragraph_id": anchor["paragraph_id"],
                    "source_start": anchor["start"],
                    "source_end": anchor["end"],
                    "source_raw": anchor["raw"],
                    "scope": "同段落",
                }
            else:
                cit["law_resolve"] = "inferred_anchor"
            if cit["article_no"] is None:
                cit["article_no"] = anchor["article_no"]
                if cit.get("explicit_kuan") is not None:
                    cit["paragraph_no"] = cit["explicit_kuan"]
                elif cit["paragraph_no"] is None:
                    cit["paragraph_no"] = anchor["paragraph_no"]
            cit["inherit_anchor"] = {
                "para_seq": anchor["para_seq"],
                "start": anchor["start"],
                "end": anchor["end"],
                "raw": anchor["raw"],
                "path": (
                    f"引用“{cit['raw']}”缺少条文号 → 取本段最近锚点"
                    f"“{anchor['raw']}”（偏移 {anchor['start']}-{anchor['end']}）"
                    f"的条文标识 {article_key(anchor['law_id'], anchor['article_no'], anchor['paragraph_no'], anchor['range_end'])}"
                ),
            }
            cit["inherit_version_from"] = anchor["para_seq"]

        # 构造规范标识与版本候选
        for cit in citations:
            if cit["law_id"] and cit["article_no"] is not None:
                cit["article_key"] = article_key(
                    cit["law_id"], cit["article_no"],
                    cit["paragraph_no"], cit["range_end"],
                )
                cit["provision_candidates"] = self.registry.candidates_for_article(
                    cit["law_id"], cit["article_no"]
                )
            elif cit["article_no"] is not None and cit["law_token"]:
                cit["article_key"] = (
                    f"UNMAPPED::{strip_book_title(cit['law_token'])}#A{cit['article_no']}"
                )
                cit["provision_candidates"] = []
            elif cit["article_no"] is not None:
                cit["article_key"] = article_key(None, cit["article_no"])
                cit["provision_candidates"] = []
            else:
                cit["article_key"] = None
                cit["provision_candidates"] = []

            # 关联条文号表达
            if cit.get("art_start") is not None:
                for expr in art_exprs:
                    if expr["start"] == cit["art_start"] and expr["end"] == cit["art_end"]:
                        expr["ref_seq"] = cit["para_seq"]

        self.references.extend(citations)
        self.article_expressions.extend(art_exprs)

    @staticmethod
    def _find_anchor(citations: List[Dict], target: Dict) -> Optional[Dict]:
        """当前引用之前最近的、已解析出条文号与法规的引用。"""
        earlier = [
            c for c in citations
            if c["para_seq"] < target["para_seq"]
            and c["article_no"] is not None
            and c["law_id"]
        ]
        if earlier:
            return earlier[-1]
        # 跨段落：由 pipeline 层面补充（本数据不需要，保留接口）
        return None
