"""离线中文运行用语切分与规范化引擎。

DAG + Viterbi 切分，支持：
- 版本化领域词表与词典扩展声明（复合用语 / 不可切开固定搭配）；
- 序号+设备名、数值+单位、型号字母数字串的声明式处置；
- 未登录词识别与词类推测；
- 域内切分歧义检测（候选均带原文真实连续字符区间）。
"""
import math
import re

TOKEN_PENALTY = 6.0
OOV_CHAR_SCORE = -20.0
DOMAIN_POS = {"EQUIP", "PARAM"}


def guess_oov_pos(word):
    if word.endswith("率") or word.endswith("量"):
        return "PARAM"
    return "X"


class Segmenter:
    def __init__(self, lexicon, extension):
        self.lexicon_version = lexicon["version"]
        self.extension_version = extension["version"]
        self.word_info = {}
        for entry in lexicon["entries"]:
            self.word_info[entry["term"]] = (entry["pos"], float(entry.get("freq", 100)))
        for comp in extension.get("compounds", []):
            self.word_info[comp["term"]] = (comp["pos"], float(comp.get("freq", 3000)))
        self.compound_terms = {c["term"] for c in extension.get("compounds", [])}
        self.unsplittable = set(extension.get("unsplittable", []))
        for term in self.unsplittable:
            self.word_info.setdefault(term, ("EQUIP", 2500.0))

        policy = extension.get("number_unit_policy", {})
        self.serial_device_merge = policy.get("serial_device_merge", True)
        self.merge_units = set(policy.get("merge_units", []))
        self.split_units = set(policy.get("split_units", []))
        self.model_merge = policy.get("model_merge", True)
        self.units = sorted(self.merge_units | self.split_units, key=len, reverse=True)

        self.trie = {}
        for word, (pos, freq) in self.word_info.items():
            node = self.trie
            for ch in word:
                node = node.setdefault(ch, {})
            node[""] = (pos, freq)

        equips = sorted(
            (t for t, (p, _) in self.word_info.items() if p == "EQUIP"),
            key=len, reverse=True,
        )
        equip_alt = "|".join(re.escape(e) for e in equips)
        unit_alt = "|".join(re.escape(u) for u in self.units)
        self.prescan = re.compile(
            r"(?P<SERIAL>\d+号(?:" + equip_alt + r"))"
            r"|(?P<NUMUNIT>\d+(?:\.\d+)?(?:" + unit_alt + r"))"
            r"|(?P<MODEL>[A-Za-z]{1,8}\d[A-Za-z0-9]*(?:-[A-Za-z0-9]+)*)"
            r"|(?P<NUM>\d+(?:\.\d+)?)"
        )

    def segment(self, text):
        """返回带字符偏移的词语序列：[{s,e,t,p,kind}, ...]"""
        tokens = []
        cursor = 0
        for m in self.prescan.finditer(text):
            if m.start() > cursor:
                tokens.extend(self._viterbi(text, cursor, m.start()))
            s, e = m.start(), m.end()
            frag = text[s:e]
            kind = m.lastgroup
            if kind == "SERIAL":
                if self.serial_device_merge:
                    tokens.append({"s": s, "e": e, "t": frag, "p": "EQUIP", "kind": "SERIAL_EQUIP"})
                else:
                    mm = re.match(r"(\d+)(号)(.+)", frag)
                    tokens.append({"s": s, "e": s + len(mm.group(1)), "t": mm.group(1), "p": "NUM", "kind": "NUM"})
                    tokens.append({"s": s + len(mm.group(1)), "e": e, "t": mm.group(2) + mm.group(3), "p": "EQUIP", "kind": "LEX"})
            elif kind == "NUMUNIT":
                mm = re.match(r"(\d+(?:\.\d+)?)(.+)", frag)
                num, unit = mm.group(1), mm.group(2)
                if unit in self.merge_units:
                    tokens.append({"s": s, "e": e, "t": frag, "p": "NUMUNIT", "kind": "NUMUNIT"})
                else:
                    tokens.append({"s": s, "e": s + len(num), "t": num, "p": "NUM", "kind": "NUM"})
                    tokens.append({"s": s + len(num), "e": e, "t": unit, "p": "UNIT", "kind": "UNIT"})
            elif kind == "MODEL":
                tokens.append({"s": s, "e": e, "t": frag, "p": "MODEL", "kind": "MODEL"})
            else:
                tokens.append({"s": s, "e": e, "t": frag, "p": "NUM", "kind": "NUM"})
            cursor = e
        if cursor < len(text):
            tokens.extend(self._viterbi(text, cursor, len(text)))
        return tokens

    def _viterbi(self, text, i0, i1):
        n = i1 - i0
        neg = float("-inf")
        dp = [neg] * (n + 1)
        dp[0] = 0.0
        back = [None] * (n + 1)
        for i in range(n):
            if dp[i] == neg:
                continue
            node = self.trie
            for j in range(i, n):
                nxt = node.get(text[i0 + j])
                if nxt is None:
                    break
                node = nxt
                info = node.get("")
                if info:
                    pos, freq = info
                    sc = dp[i] + math.log(freq) - TOKEN_PENALTY
                    if sc > dp[j + 1]:
                        dp[j + 1] = sc
                        back[j + 1] = (i, pos)
            sc = dp[i] + OOV_CHAR_SCORE
            if sc > dp[i + 1]:
                dp[i + 1] = sc
                back[i + 1] = (i, None)
        toks = []
        j = n
        while j > 0:
            i, pos = back[j]
            s, e = i0 + i, i0 + j
            toks.append({"s": s, "e": e, "t": text[s:e], "p": pos if pos else "OOV"})
            j = i
        toks.reverse()
        merged = []
        for t in toks:
            if t["p"] == "OOV" and merged and merged[-1]["p"] == "OOV":
                merged[-1]["e"] = t["e"]
                merged[-1]["t"] += t["t"]
            else:
                merged.append(t)
        for t in merged:
            if t["p"] == "OOV":
                t["p"] = guess_oov_pos(t["t"])
                t["kind"] = "OOV"
            else:
                t["kind"] = "LEX"
        return merged

    def find_ambiguity(self, text, tokens):
        """检测域内切分歧义，返回歧义条目（含 >=2 个候选及真实字符区间）。"""
        entries = []
        for tok in tokens:
            if tok.get("kind") != "LEX":
                continue
            w = tok["t"]
            if tok["p"] not in DOMAIN_POS or len(w) < 2 or w in self.unsplittable:
                continue
            decomp = self._decompose(w)
            if not decomp:
                continue
            cand1 = [{"s": tok["s"], "e": tok["e"], "t": w, "p": tok["p"]}]
            cand2 = []
            pos = tok["s"]
            for part in decomp:
                p, _ = self.word_info[part]
                cand2.append({"s": pos, "e": pos + len(part), "t": part, "p": p})
                pos += len(part)
            entries.append({
                "span": [tok["s"], tok["e"]],
                "text": w,
                "candidates": [cand1, cand2],
                "chosen": 0,
            })
        return entries

    def _decompose(self, word):
        """若 word 可拆为 >=2 个域内（EQUIP/PARAM）词表词，返回该拆分，否则 None。"""
        n = len(word)
        memo = {}

        def f(i):
            if i == n:
                return []
            if i in memo:
                return memo[i]
            node = self.trie
            for j in range(i, n):
                node = node.get(word[j])
                if node is None:
                    break
                info = node.get("")
                if info:
                    pos, _ = info
                    w = word[i:j + 1]
                    if pos in DOMAIN_POS and w != word:
                        rest = f(j + 1)
                        if rest is not None:
                            memo[i] = [w] + rest
                            return memo[i]
            memo[i] = None
            return None

        r = f(0)
        if r and len(r) >= 2:
            return r
        return None
