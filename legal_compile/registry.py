"""汇编输入中的条文版本片段索引与法规名称解析。"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from .common import strip_book_title


class Registry:
    def __init__(self, data: dict):
        self.data = data
        self.statutes: List[dict] = data.get("statutes", [])
        self.paragraphs: List[dict] = data.get("paragraphs", [])
        self.by_law_id: Dict[str, dict] = {s["law_id"]: s for s in self.statutes}
        self.name_to_law: Dict[str, str] = {}
        for statute in self.statutes:
            self.name_to_law[strip_book_title(statute["law_name"])] = statute["law_id"]
            for short in statute.get("short_names", []):
                self.name_to_law[strip_book_title(short)] = statute["law_id"]
        # (law_id, article_no) -> [(version, article)]
        self.article_index: Dict[Tuple[str, int], List[Tuple[dict, dict]]] = {}
        for statute in self.statutes:
            for version in statute["versions"]:
                for article in version.get("articles", []):
                    self.article_index.setdefault(
                        (statute["law_id"], article["article_no"]), []
                    ).append((version, article))

    def resolve_law_token(self, token: Optional[str]) -> Optional[str]:
        """把《合同法》/合同法/中华人民共和国合同法 解析为 law_id；失败返回 None。"""
        if not token:
            return None
        key = strip_book_title(token)
        if not key:
            return None
        if key in self.name_to_law:
            return self.name_to_law[key]
        for name, law_id in self.name_to_law.items():
            if len(key) >= 2 and (key in name or name in key):
                return law_id
        return None

    def law_name(self, law_id: Optional[str]) -> Optional[str]:
        if not law_id or law_id not in self.by_law_id:
            return None
        return self.by_law_id[law_id]["law_name"]

    def candidates_for_article(
        self, law_id: Optional[str], article_no: Optional[int]
    ) -> List[dict]:
        """返回同一条文标识在全部版本中的候选片段。"""
        if not law_id or article_no is None:
            return []
        out = []
        for version, article in self.article_index.get((law_id, article_no), []):
            out.append({
                "law_id": law_id,
                "law_name": self.law_name(law_id),
                "version_id": version["version_id"],
                "version_no": version.get("version_no"),
                "year": version.get("year"),
                "label": version.get("label", ""),
                "current": bool(version.get("current", False)),
                "article_id": article.get("article_id"),
                "content": article.get("content", ""),
                "keywords": article.get("keywords", []),
                "kuan": article.get("kuan", []),
            })
        return out

    def paragraph_by_id(self, pid: str) -> Optional[dict]:
        for p in self.paragraphs:
            if p["paragraph_id"] == pid:
                return p
        return None
