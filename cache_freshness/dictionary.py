"""本地双语词典装载与查询翻译。

样本目录 ``sample/dicts/`` 下每个 ``dict_<a>_<b>.json`` 是一份双向双语词典，
条目形如 ``{"concept": "climate", "terms": {"zh": "气候", "en": "climate"}}``。
装载后构造 ``(源语种, 目标语种) -> {规范化词: 规范化译词}`` 的双向映射，
并对键和译词都做查询规范化，保证大小写/全半角变体也能命中词典。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, Optional, Tuple

from .normalize import normalize_text

TranslationMap = Dict[Tuple[str, str], Dict[str, str]]


class BilingualDictionary:
    """从词典目录加载的双向双语词典。"""

    def __init__(self, directory: str | Path):
        self.directory = Path(directory)
        self._maps: TranslationMap = {}
        self._sources: Dict[Tuple[str, str], str] = {}
        self.load()

    def load(self) -> int:
        """加载目录下全部 ``dict_*.json``，返回词典文件数。"""
        self._maps.clear()
        self._sources.clear()
        if not self.directory.is_dir():
            return 0
        file_count = 0
        for path in sorted(self.directory.glob("dict_*.json")):
            with path.open("r", encoding="utf-8") as handle:
                doc = json.load(handle)
            languages = doc.get("languages") or []
            entries = doc.get("entries") or []
            if len(languages) >= 2:
                lang_a, lang_b = languages[0], languages[1]
                self._register_pair(lang_a, lang_b, entries)
            file_count += 1
        return file_count

    def _register_pair(self, lang_a: str, lang_b: str, entries: list[dict]) -> None:
        forward = self._maps.setdefault((lang_a, lang_b), {})
        backward = self._maps.setdefault((lang_b, lang_a), {})
        for entry in entries:
            terms = entry.get("terms", {})
            term_a = normalize_text(terms.get(lang_a, ""))
            term_b = normalize_text(terms.get(lang_b, ""))
            if term_a and term_b:
                forward[term_a] = term_b
                backward[term_b] = term_a
        self._sources[(lang_a, lang_b)] = "bilingual_dict"
        self._sources[(lang_b, lang_a)] = "bilingual_dict"

    def translate(self, normalized_query: str, src_lang: str, tgt_lang: str) -> Optional[str]:
        """把已规范化的查询词译为目标语种；无法翻译时返回 ``None``。

        - 同语种对直接恒等返回（翻译召回路与原文召回路扫描同一语种文献）。
        - 先做整词精确查词典；多词短语若整词未命中，再逐词翻译并用空格连接。
        """
        query = normalize_text(normalized_query)
        if not query:
            return None
        if src_lang == tgt_lang:
            return query
        mapping = self._maps.get((src_lang, tgt_lang))
        if not mapping:
            return None
        if query in mapping:
            return mapping[query]
        tokens = query.split(" ")
        translated_tokens = []
        for token in tokens:
            translated = mapping.get(token)
            if translated is None:
                return None
            translated_tokens.append(translated)
        return " ".join(translated_tokens)

    def pair_coverage(self, src_lang: str, tgt_lang: str) -> bool:
        if src_lang == tgt_lang:
            return True
        return (src_lang, tgt_lang) in self._maps

    def stats(self) -> Dict[str, int]:
        return {
            f"{src}->{tgt}": len(table)
            for (src, tgt), table in sorted(self._maps.items())
        }
