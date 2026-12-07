"""后厨词表加载与查询。"""

import json


class Lexicon:
    def __init__(self, path):
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        self.action_verbs = dict(data["action_verbs"])
        self.state_predicates = dict(data["state_predicates"])
        self.ingredients = dict(data["ingredients"])
        self.interrogatives = dict(data["interrogatives"])
        self.measure_words = dict(data["measure_words"])
        self.time_nouns = list(data["time_nouns"])
        self.auxiliaries = list(data["auxiliaries"])
        self.demonstratives = list(data["demonstratives"])
        self.negations = list(data["negations"])
        self.particles = list(data["particles"])
        self.punctuation = list(data["punctuation"])
        self._multiword_tables = [
            self.interrogatives,
            self.action_verbs,
            self.state_predicates,
            self.ingredients,
            self.measure_words,
        ]
        self.max_word_len = max(
            len(word) for table in self._multiword_tables for word in table
        )

    def is_punct(self, char):
        return char in self.punctuation

    def lookup(self, text):
        """返回 (词性, 类别)；未登录返回 None。"""
        if text in self.interrogatives:
            return ("PRON_Q", self.interrogatives[text])
        if text in self.action_verbs:
            return ("V", self.action_verbs[text])
        if text in self.state_predicates:
            return ("ADJ", self.state_predicates[text])
        if text in self.ingredients:
            return ("N_ING", self.ingredients[text])
        if text in self.measure_words:
            return ("M", self.measure_words[text])
        if text in self.time_nouns:
            return ("N_TIME", "time_noun")
        if text in self.auxiliaries:
            return ("AUX", "auxiliary")
        if text in self.demonstratives:
            return ("DEM", "demonstrative")
        if text in self.negations:
            return ("ADV_NEG", "negation")
        if text in self.particles:
            return ("PART", "particle")
        return None

    def longest_match(self, text, start):
        """从 start 起做前向最长匹配，返回 (词长, 词性, 类别) 或 None。"""
        upper = min(len(text), start + self.max_word_len)
        for end in range(upper, start, -1):
            fragment = text[start:end]
            hit = self.lookup(fragment)
            if hit is not None:
                return (end - start, hit[0], hit[1])
        return None
