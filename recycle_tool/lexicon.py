"""词表与规则加载：构件类别、状态情感、提交方类型、再利用判定规则。"""

import json
import os


class Lexicon:
    def __init__(self, data_dir):
        self.data_dir = data_dir
        with open(os.path.join(data_dir, "component_lexicon.json"), encoding="utf-8") as f:
            comp = json.load(f)
        with open(os.path.join(data_dir, "sentiment_lexicon.json"), encoding="utf-8") as f:
            sent = json.load(f)
        with open(os.path.join(data_dir, "submitter_types.json"), encoding="utf-8") as f:
            subm = json.load(f)
        with open(os.path.join(data_dir, "reuse_rules.json"), encoding="utf-8") as f:
            rules = json.load(f)

        self.categories = comp["categories"]
        self.category_material = {c["category"]: c["material"] for c in self.categories}
        # 别名 -> (类别, 材料)，按别名长度降序以支持最长匹配
        self.alias_map = {}
        for c in self.categories:
            for alias in c["aliases"]:
                self.alias_map[alias] = (c["category"], c["material"])
        self.aliases_sorted = sorted(self.alias_map, key=len, reverse=True)

        self.opinions = {o["word"]: o for o in sent["opinions"]}
        self.negations = set(sent["negations"])
        self.degree_adverbs = dict(sent["degree_adverbs"])

        self.submitter_types = subm["types"]
        self.unknown_label = subm.get("unknown_label", "来源不明")
        # 提交方别名 -> 归一类型，长别名优先
        self.submitter_alias = {}
        for norm, aliases in self.submitter_types.items():
            for a in aliases:
                self.submitter_alias[a] = norm
        self.submitter_alias_sorted = sorted(self.submitter_alias, key=len, reverse=True)

        self.intensity_clip = tuple(rules.get("intensity_clip", [0.0, 1.0]))
        self.rules = rules["rules"]

    def normalize_submitter(self, raw):
        for alias in self.submitter_alias_sorted:
            if alias in raw:
                return self.submitter_alias[alias]
        return self.unknown_label

    def all_custom_words(self):
        """需注入 jieba 用户词典的词：别名、评价词、否定词、程度副词。"""
        words = []
        for alias in self.aliases_sorted:
            words.append((alias, "n"))
        for w, o in self.opinions.items():
            tag = "n" if o["kind"] == "defect_noun" else ("v" if o["kind"] in ("defect_verb", "recommend") else "a")
            words.append((w, tag))
        for w in self.negations:
            words.append((w, "d"))
        for w in self.degree_adverbs:
            words.append((w, "d"))
        return words
