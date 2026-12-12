"""泵房术语表加载、转写稿确定性分词与读法变体展开。

分词原则：
- 转写稿中的每个书面“字词”（含 `0.42 MPa` 这类数字+单位整体）对应一个
  对齐 token，台账一行，保证与转写稿逐字一一对应；
- 术语表给出的所有读法/变体（三号泵→三零三泵/三号机组、
  0.42 MPa→零点四二/零点四二兆帕 等）都成为该 token 的候选读音图；
- 标点与空白只用于句切分，不产生对齐行，但所有非标点字符都被某个
  token 的字符区间覆盖（含未发音的书面符号 MPa）。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import phonology

PUNCT_CHARS = set("，。、；：？！,.;:?!…—－-·“”\"'（）()【】[]《》〈〉 \t\r\n")

KEYWORD_GROUP_LABEL = {
    "well_section": "井段号",
    "pressure": "出口压力",
    "abnormal_event": "异常事件",
}

UNIT_READING = {
    "mpa": "zhao4 pa4",
    "a": "an1",
    "kw": "qian1 wa3",
    "hz": "he4 zi1",
    "kw·h": "qian1 wa3 xiao3 shi2",
}

# 单字兜底读音（脚本词汇已全部在术语表/word_readings 中，这里仅防漏）
CHAR_FALLBACK = {
    "泵": "beng4", "号": "hao4", "机": "ji1", "组": "zu3", "井": "jing3",
    "段": "duan4", "压": "ya1", "力": "li4", "兆": "zhao4", "帕": "pa4",
    "出": "chu1", "口": "kou3", "骤": "zhou4", "降": "jiang4", "渗": "shen4",
    "漏": "lou4", "汽": "qi4", "蚀": "shi2", "运": "yun4", "行": "xing2",
    "正": "zheng4", "常": "chang2", "巡": "xun2", "检": "jian3", "记": "ji4",
    "录": "lu4", "夜": "ye4", "班": "ban1", "交": "jiao1", "接": "jie1",
    "阀": "fa2", "门": "men2", "切": "qie1", "换": "huan4", "启": "qi3",
    "停": "ting2", "开": "kai1", "关": "guan1", "状": "zhuang4", "态": "tai4",
    "异": "yi4", "常": "chang2", "声": "sheng1", "响": "xiang3", "温": "wen1",
    "度": "du4", "电": "dian4", "流": "liu2", "电": "dian4", "表": "biao3",
    "读": "du2", "数": "shu4", "复": "fu4", "核": "he2", "确": "que4",
    "认": "ren4", "时": "shi2", "间": "jian1", "日": "ri4", "期": "qi1",
    "月": "yue4", "年": "nian2", "二": "er4", "十": "shi2", "六": "liu4",
    "十": "shi2", "二": "er4", "零": "ling2", "三": "san1", "四": "si4",
    "五": "wu3", "六": "liu4", "七": "qi1", "八": "ba1", "九": "jiu3",
    "一": "yi1", "点": "dian3", "个": "ge4", "台": "tai2", "套": "tao4",
    "次": "ci4", "段": "duan4", "内": "nei4", "外": "wai4", "前": "qian2",
    "后": "hou4", "上": "shang4", "下": "xia4", "左": "zuo3", "右": "you4",
    "与": "yu3", "和": "he2", "及": "ji2", "以": "yi3", "按": "an4",
    "照": "zhao4", "要": "yao4", "求": "qiu2", "已": "yi3", "经": "jing1",
    "开": "kai1", "始": "shi3", "结": "jie2", "束": "shu4", "完": "wan2",
    "成": "cheng2", "继": "ji4", "续": "xu4", "观": "guan1", "察": "cha2",
    "无": "wu2", "有": "you3", "未": "wei4", "发": "fa1", "现": "xian4",
    "明": "ming2", "显": "xian3", "轻": "qing1", "微": "wei1", "严": "yan2",
    "重": "zhong4", "及": "ji2", "时": "shi2", "处": "chu3", "置": "zhi4",
    "报": "bao4", "告": "gao4", "值": "zhi2", "守": "shou3", "员": "yuan2",
    "副": "fu4", "班": "ban1", "长": "zhang3", "王": "wang2", "李": "li3",
    "张": "zhang1", "刘": "liu2", "陈": "chen2", "工": "gong1", "号": "hao4",
    "现": "xian4", "场": "chang3", "备": "bei4", "用": "yong4", "主": "zhu3",
    "供": "gong1", "水": "shui3", "二": "er4", "次": "ci4", "增": "zeng1",
    "压": "ya1", "泵": "beng4", "房": "fang2", "运": "yun4", "行": "xing2",
}


@dataclass
class Reading:
    label: str
    pinyin: str
    syllables: list[phonology.Syl] = field(default_factory=list)
    omits: str = ""


@dataclass
class Token:
    index: int
    surface: str
    start: int
    end: int
    sentence_id: int
    category: str | None = None
    keyword_group: str | None = None
    canonical: str = ""
    readings: list[Reading] = field(default_factory=list)
    is_number_unit: bool = False

    @property
    def is_keyword(self) -> bool:
        return self.keyword_group is not None


def normalize_surface(text: str) -> str:
    return re.sub(r"\s+", "", text).lower()


class Glossary:
    def __init__(self, data: dict):
        self.raw = data
        self.terms: list[dict] = data.get("terms", [])
        self.word_readings: dict[str, str] = data.get("word_readings", {})
        self._term_by_norm: dict[str, dict] = {}
        self._surface_entries: dict[str, dict] = {}
        for term in self.terms:
            self._term_by_norm[normalize_surface(term["canonical"])] = term
            self._surface_entries[term["canonical"]] = term
        for word, pinyin in self.word_readings.items():
            self._surface_entries.setdefault(word, {"canonical": word,
                                                    "category": None,
                                                    "variants": [
                                                        {"surface": word, "reading": pinyin}]})
        # 最长表面优先的匹配键
        self._match_keys = sorted(self._surface_entries.keys(), key=len, reverse=True)
        self._number_unit_re = re.compile(
            r"\d+(?:\.\d+)?(?:\s*[A-Za-z·]+)?")

    @classmethod
    def load(cls, path: str | Path) -> "Glossary":
        with open(path, "r", encoding="utf-8") as fh:
            return cls(json.load(fh))

    def term_for_surface(self, surface: str) -> dict | None:
        return self._term_by_norm.get(normalize_surface(surface))

    def readings_for(self, surface: str) -> list[Reading]:
        """返回某书面词的全部候选读法（含变体）。"""
        term = self.term_for_surface(surface)
        if term is not None and term.get("variants"):
            out = []
            for var in term["variants"]:
                pinyin = var["reading"]
                out.append(Reading(label=var.get("surface", term["canonical"]),
                                   pinyin=pinyin,
                                   syllables=phonology.parse_reading(pinyin),
                                   omits=var.get("omits", "")))
            return out
        if surface in self.word_readings:
            pinyin = self.word_readings[surface]
            return [Reading(label=surface, pinyin=pinyin,
                            syllables=phonology.parse_reading(pinyin))]
        # 数字+单位
        m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([A-Za-z·]+)?", surface.strip())
        if m:
            number, unit = m.group(1), (m.group(2) or "").lower()
            pinyin_parts = phonology.decimal_reading(number) if "." in number \
                else phonology.number_reading(number)
            if unit in UNIT_READING:
                pinyin_parts.extend(UNIT_READING[unit].split())
            pinyin = " ".join(pinyin_parts)
            return [Reading(label=surface, pinyin=pinyin,
                            syllables=phonology.parse_reading(pinyin))]
        # 单字兜底
        if len(surface) == 1 and surface in CHAR_FALLBACK:
            pinyin = CHAR_FALLBACK[surface]
            return [Reading(label=surface, pinyin=pinyin,
                            syllables=phonology.parse_reading(pinyin))]
        pinyin = " ".join(CHAR_FALLBACK.get(ch, "a1") for ch in surface)
        return [Reading(label=surface, pinyin=pinyin,
                        syllables=phonology.parse_reading(pinyin))]


def _is_content_char(ch: str) -> bool:
    return ch not in PUNCT_CHARS and not ch.isspace()


def tokenize_transcript(text: str, glossary: Glossary) -> list[Token]:
    """把转写稿切分为有序 Token；每个非标点字符都被覆盖。"""
    tokens: list[Token] = []
    sentence_id = 0
    pos = 0
    n = len(text)
    while pos < n:
        ch = text[pos]
        if ch in "，。、；：？！,.;:?!":
            sentence_id += 1
            pos += 1
            continue
        if ch.isspace() or ch in "—…-·“”\"'（）()【】[]《》〈〉":
            pos += 1
            continue
        # 1) 术语/词表最长匹配（含 `0.42 MPa`、`303井段` 等整体书面词）
        matched_key = None
        for key in glossary._match_keys:
            if text.startswith(key, pos):
                matched_key = key
                break
        if matched_key is not None:
            surface = matched_key
            end = pos + len(matched_key)
            tokens.append(_make_token(len(tokens), surface, pos, end, sentence_id, glossary))
            pos = end
            continue
        # 2) 数字+单位 整体（词表未收录的数值）
        num_match = glossary._number_unit_re.match(text, pos)
        if num_match and re.search(r"\d", num_match.group(0)):
            surface = num_match.group(0)
            end = num_match.end()
            token = _make_token(len(tokens), surface, pos, end, sentence_id, glossary,
                                is_number_unit=True)
            tokens.append(token)
            pos = end
            continue
        # 3) 拉丁字母串
        if re.match(r"[A-Za-z]", ch):
            m = re.match(r"[A-Za-z]+", text[pos:])
            surface = m.group(0)
            end = pos + len(surface)
            tokens.append(_make_token(len(tokens), surface, pos, end, sentence_id, glossary))
            pos = end
            continue
        # 4) 单字兜底（保证不丢任何书面符号）
        tokens.append(_make_token(len(tokens), ch, pos, pos + 1, sentence_id, glossary))
        pos += 1
    return tokens


def _make_token(index: int, surface: str, start: int, end: int,
                sentence_id: int, glossary: Glossary,
                is_number_unit: bool = False) -> Token:
    term = glossary.term_for_surface(surface)
    category = term.get("category") if term else None
    group = KEYWORD_GROUP_LABEL.get(category) if category else None
    canonical = term["canonical"] if term else surface
    readings = glossary.readings_for(surface)
    return Token(index=index, surface=surface, start=start, end=end,
                 sentence_id=sentence_id, category=category, keyword_group=group,
                 canonical=canonical, readings=readings,
                 is_number_unit=is_number_unit or term is not None and category == "pressure")


def content_coverage(text: str, tokens: list[Token]) -> dict:
    """校验 token 字符区间是否完整覆盖转写中的全部非标点字符。"""
    covered = []
    for tok in tokens:
        covered.extend(range(tok.start, tok.end))
    covered_set = set(covered)
    missing = [i for i, ch in enumerate(text) if _is_content_char(ch) and i not in covered_set]
    overlap = False
    ordered = all(tokens[i].end <= tokens[i + 1].start or
                  tokens[i + 1].start >= tokens[i].end for i in range(len(tokens) - 1))
    return {
        "content_chars": sum(1 for ch in text if _is_content_char(ch)),
        "covered_chars": len(covered_set),
        "missing_char_positions": missing[:20],
        "spans_ordered_non_overlapping": ordered,
        "complete": not missing and ordered,
    }
