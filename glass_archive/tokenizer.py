from __future__ import annotations

import re
from typing import Dict, List

from .knowledge import Knowledge
from .models import Sentence, Token


_PUNCTUATION = set("，。！？；：、,.!?;:…—–-（）()[]{}\"“”‘’《》【】「」『』〈〉/\\|")
_PUNCTUATION.update("　")

_BASE_LEXICON: Dict[str, str] = {
    "的": "u",
    "地": "u",
    "得": "u",
    "了": "u",
    "着": "u",
    "过": "u",
    "之": "u",
    "所": "u",
    "而": "c",
    "且": "c",
    "并": "c",
    "但": "c",
    "或": "c",
    "及": "c",
    "与": "c",
    "和": "c",
    "以及": "c",
    "因为": "c",
    "所以": "c",
    "如果": "c",
    "虽然": "c",
    "但是": "c",
    "在": "p",
    "于": "p",
    "从": "p",
    "向": "p",
    "对": "p",
    "将": "p",
    "被": "p",
    "把": "p",
    "由": "p",
    "按": "p",
    "沿着": "p",
    "沿": "p",
    "处": "n",
    "后": "f",
    "前": "f",
    "中": "f",
    "上": "f",
    "下": "f",
    "内": "f",
    "外": "f",
    "旁": "f",
    "内壁": "n",
    "外缘": "n",
    "边缘": "n",
    "表面": "n",
    "内部": "n",
    "是": "v",
    "有": "v",
    "为": "v",
    "作为": "v",
    "成为": "v",
    "发现": "v",
    "出现": "v",
    "使用": "v",
    "采用": "v",
    "加入": "v",
    "添加": "v",
    "调制": "v",
    "调成": "v",
    "降低": "v",
    "提高": "v",
    "保持": "v",
    "压平": "v",
    "填缝": "v",
    "粘接": "v",
    "焊接": "v",
    "修复": "v",
    "更换": "v",
    "记录": "v",
    "标注": "v",
    "依据": "v",
    "熔融": "v",
    "析晶": "v",
    "布置": "v",
    "嵌入": "v",
    "说明": "v",
    "检索": "v",
    "回填": "v",
    "归档": "v",
    "确认": "v",
    "核对": "v",
    "判断": "v",
    "成立": "v",
    "调整": "v",
    "处理": "v",
    "导入": "v",
    "沿用": "v",
    "移出": "v",
    "检查": "v",
    "选择": "v",
    "形成": "v",
    "位于": "v",
    "进行": "v",
    "覆盖": "v",
    "贴合": "v",
    "拼接": "v",
    "切割": "v",
    "打磨": "v",
    "清洁": "v",
    "安装": "v",
    "固定": "v",
    "拆除": "v",
    "测量": "v",
    "需要": "v",
    "共同": "d",
    "球磨": "v",
    "固化": "v",
    "核实": "v",
    "注明": "v",
    "替代": "v",
    "登记": "v",
    "试验": "v",
    "交叉": "v",
    "待": "v",
    "另需": "v",
    "尚未": "d",
    "连续": "a",
    "细微": "a",
    "范围": "n",
    "用途": "n",
    "工序": "n",
    "段": "n",
    "时": "f",
    "可": "v",
    "可以": "v",
    "应": "v",
    "不得": "v",
    "先": "d",
    "再": "d",
    "已": "d",
    "未": "d",
    "不": "d",
    "较": "d",
    "很": "d",
    "最": "d",
    "均": "d",
    "只": "d",
    "也": "d",
    "仍": "d",
    "釉料": "n",
    "釉色": "n",
    "釉浆": "n",
    "配方": "n",
    "助熔": "n",
    "助熔剂": "n",
    "熔剂": "n",
    "组分": "n",
    "成分": "n",
    "基体": "n",
    "玻璃": "n",
    "玻璃基体": "n",
    "化学成分": "n",
    "化学": "n",
    "硅酸盐": "n",
    "氧化钠": "n",
    "氧化钙": "n",
    "氧化铅": "n",
    "氧化锡": "n",
    "色片": "n",
    "彩色玻璃": "n",
    "编号": "n",
    "档案": "n",
    "记录": "n",
    "图样": "n",
    "图注": "n",
    "说明": "n",
    "金属条": "n",
    "金属条带": "n",
    "条带": "n",
    "嵌条": "n",
    "焊料": "n",
    "焊边": "n",
    "焊缝": "n",
    "接缝": "n",
    "工艺": "n",
    "温度": "n",
    "裂纹": "n",
    "破损": "a",
    "完整": "a",
    "规范": "a",
    "正确": "a",
    "错误": "a",
    "低": "a",
    "高": "a",
    "相同": "a",
    "不同": "a",
    "疑似": "a",
    "未登录": "a",
    "多个": "m",
    "最终": "a",
    "首选": "a",
    "次选": "a",
    "历史": "n",
    "样本": "n",
    "词典": "n",
    "缩略语": "n",
    "缩写": "n",
    "全称": "n",
    "展开式": "n",
    "语境": "n",
    "候选": "n",
    "目录": "n",
    "位置": "n",
    "偏移": "n",
    "句子": "n",
    "分词": "n",
    "词性": "n",
    "数据库": "n",
    "置信": "n",
    "阈值": "n",
    "证据": "n",
    "上下文": "n",
    "邻接": "n",
    "依存": "n",
    "文本": "n",
    "原文": "n",
    "标点": "n",
    "字符": "n",
    "索引": "n",
    "结论": "n",
    "人工": "n",
    "清单": "n",
    "得分": "n",
    "颜色": "n",
    "釉": "n",
    "钴蓝": "n",
    "红色": "n",
    "绿色": "n",
    "黄色": "n",
    "蓝色": "n",
    "紫色": "n",
    "透明": "a",
    "乳白": "a",
    "色": "n",
    "号": "q",
    "一": "m",
    "二": "m",
    "三": "m",
    "四": "m",
    "五": "m",
    "六": "m",
    "七": "m",
    "八": "m",
    "九": "m",
    "十": "m",
    "两": "m",
    "每": "r",
    "各": "r",
    "若干": "m",
    "个": "q",
    "条": "q",
    "块": "q",
    "片": "q",
    "次": "q",
    "份": "q",
    "批": "q",
    "毫米": "q",
    "厘米": "q",
    "摄氏度": "n",
    "度": "q",
}

_ENGLISH_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[-_./][A-Za-z0-9]+)*")
_NUMBER_RE = re.compile(r"(?:\d+(?:\.\d+)?|\.\d+)")


class ChineseTokenizer:
    def __init__(self, knowledge: Knowledge) -> None:
        self.lexicon: Dict[str, str] = dict(_BASE_LEXICON)
        for entry in knowledge.dictionary_entries:
            self._add(entry.abbreviation, "nz", force=True)
            for alias in entry.aliases:
                self._add(
                    alias,
                    "eng" if re.search(r"[A-Za-z]", alias) else "nz",
                    force=True,
                )
            for sense in entry.senses:
                for term in sense.context_terms:
                    self._add(term, self._infer_pos(term))
        for entry in knowledge.catalog_entries:
            self._add(entry.code, "nz", force=True)
            self._add(entry.canonical_name, "n")
            for alias in entry.aliases:
                self._add(alias, "nz")
            for term in entry.terms:
                self._add(term, self._infer_pos(term))
        for term in knowledge.terms:
            self._add(term, self._infer_pos(term))
        self.max_word_length = max(len(term) for term in self.lexicon)

    def _add(self, term: str, pos: str, force: bool = False) -> None:
        term = term.strip()
        if not term:
            return
        if force or term not in self.lexicon:
            self.lexicon[term] = pos

    @staticmethod
    def _infer_pos(term: str) -> str:
        if re.search(r"[A-Za-z]", term):
            return "eng"
        if term.endswith(("性", "度", "力", "法", "量", "剂", "料", "片", "条", "缝", "体")):
            return "n"
        if term.endswith(("化", "熔", "接", "平", "加", "入", "现", "布", "复")):
            return "v"
        return "n"

    def sentence(self, text: str, start: int, index: int) -> Sentence:
        sentence = Sentence(index=index, text=text, start=start, end=start + len(text))
        tokens: List[Token] = []
        cursor = 0
        while cursor < len(text):
            char = text[cursor]
            if char.isspace():
                cursor += 1
                continue
            token_start = cursor
            token_text = ""
            token_pos = ""

            english_match = _ENGLISH_RE.match(text, cursor)
            if english_match:
                token_text = english_match.group(0)
                token_pos = "eng" if token_text[0].islower() else "nz"
                cursor = english_match.end()
            else:
                number_match = _NUMBER_RE.match(text, cursor)
                if number_match:
                    token_text = number_match.group(0)
                    token_pos = "m"
                    cursor = number_match.end()
                elif char in _PUNCTUATION:
                    token_text = char
                    token_pos = "w"
                    cursor += 1
                elif "\u4e00" <= char <= "\u9fff":
                    matched = ""
                    for end in range(
                        min(len(text), cursor + self.max_word_length),
                        cursor,
                        -1,
                    ):
                        candidate = text[cursor:end]
                        if candidate in self.lexicon:
                            matched = candidate
                            break
                    if matched:
                        token_text = matched
                        token_pos = self.lexicon[matched]
                        cursor += len(matched)
                    else:
                        token_text = char
                        token_pos = "n"
                        cursor += 1
                else:
                    token_text = char
                    token_pos = "x"
                    cursor += 1

            token = Token(
                index=len(tokens),
                text=token_text,
                pos=token_pos,
                start=token_start,
                end=cursor,
                abs_start=start + token_start,
                abs_end=start + cursor,
            )
            tokens.append(token)
        sentence.tokens = tokens
        return sentence
