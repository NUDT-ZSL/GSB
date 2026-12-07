"""分句、分词、词性标注与规则式依存句法分析。

仅使用标准库 re。依存分析为面向口述改名叙述的浅层规则树：
以改名/称谓谓词为根，地名提及按相对谓词的位置挂为前置宾语
（OBJ_PRE）或补足语（COMPL），时间词与起因从句挂到同一谓词上。
"""

import re

CONNECTORS = ("再后来", "后来", "那年", "那时候", "那会儿", "当年", "小时候")

EVENT_PREDICATES = [
    "更名为", "改名为", "改名叫", "改叫", "改成", "改为",
    "改称", "才叫", "换成", "改过",
]
CALL_PREDICATES = ["叫过", "叫作", "称作", "叫", "称"]

TIME_PATTERN = re.compile(
    r"(?:19|20)\d{2}年(?:代)?(?:前后|以前|以后)?"
    r"|[一二三四五六七八九零〇]{2,4}年(?:代)?(?:前后|以前|以后)?"
    r"|解放前|建国后|那年|那时候|那会儿|当年|小时候|再后来|后来"
)

CAUSE_KEYWORDS = ("改造", "拆", "迁", "规划", "合并", "并街")

NEGATION_PATTERN = re.compile(r"(从来没有|从未|未曾|没有|没)$")

_OOV_PLACE = re.compile(r"[一-龥]{2,5}[巷路街仓弄坊集庙桥]")
_OOV_STOP = set("的一是了在有条只把被跟从最早这都那也还就才过着们我你他她说叫改称吗呢吧")
_CN_YEAR = re.compile(r"[一二三四五六七八九零〇]{2,4}年(?:代)?(?:前后|以前|以后)?")
_AR_YEAR = re.compile(r"(?:19|20)?\d{2,4}年(?:代)?(?:前后|以前|以后)?")

_STATIC_VOCAB = {
    "我们": "PR", "大家": "PR", "他们": "PR", "父亲": "N", "祖父": "N",
    "名字": "N", "一带": "N", "仓库": "N", "民居": "N", "门面": "N",
    "街道": "N", "牌楼": "N", "房子": "N", "小时候": "ADV", "解放前": "NT",
    "在": "P", "离": "P", "跟": "P", "从": "P", "把": "P", "被": "P",
    "住": "V", "堆": "V", "拆": "V", "改造": "V", "是": "V", "有": "V",
    "说": "V", "记得": "V", "听说": "V", "改": "V",
    "的": "U", "了": "U", "着": "U", "过": "U", "得": "U",
    "就": "ADV", "才": "ADV", "都": "ADV", "也": "ADV", "还": "ADV",
    "再": "ADV", "最": "ADV", "早": "ADV", "从来": "ADV", "没有": "ADV",
    "以后": "T", "以前": "T", "前后": "T", "的时候": "T",
    "具体": "ADV", "清清楚楚": "ADV",
}

PUNCT = "，。！？；、：,"


class Token:
    __slots__ = ("idx", "form", "pos", "head", "label", "start", "end", "oov")

    def __init__(self, idx, form, pos, start, end, oov=False):
        self.idx = idx
        self.form = form
        self.pos = pos
        self.head = -1
        self.label = ""
        self.start = start
        self.end = end
        self.oov = oov

    def to_dict(self):
        return {
            "index": self.idx, "form": self.form, "pos": self.pos,
            "head": self.head, "label": self.label, "oov": self.oov,
        }


def split_sentences(text):
    """按句号/问号/叹号切句，句内逗号后若出现段首连接词则再切分。"""
    sentences = []
    for part in re.split(r"(?<=[。！？!?])", text):
        part = part.strip()
        if not part:
            continue
        current = ""
        for seg in re.split(r"[，,；;]", part):
            if not seg:
                continue
            if current and any(seg.startswith(c) for c in CONNECTORS):
                sentences.append(current.rstrip("。"))
                current = seg
            else:
                current = current + "，" + seg if current else seg
        if current:
            sentences.append(current)
    return [s for s in sentences if s]


def build_lexicon(place_names):
    lexicon = dict(_STATIC_VOCAB)
    for name in place_names:
        lexicon[name] = "NH"
    for w in EVENT_PREDICATES + CALL_PREDICATES:
        lexicon[w] = "V"
    for c in CONNECTORS:
        lexicon[c] = "ADV"
    return lexicon


def tokenize(sentence, lexicon):
    tokens = []
    forms = sorted(lexicon, key=len, reverse=True)
    i, n = 0, len(sentence)

    def emit(form, pos, start, oov=False):
        tokens.append(Token(len(tokens), form, pos, start, start + len(form), oov))

    while i < n:
        ch = sentence[i]
        if ch.isspace():
            i += 1
            continue
        if ch in PUNCT:
            emit(ch, "PU", i)
            i += 1
            continue
        matched = None
        for f in forms:
            if sentence.startswith(f, i):
                matched = f
                break
        if matched:
            emit(matched, lexicon[matched], i)
            i += len(matched)
            continue
        m = _AR_YEAR.match(sentence, i) or _CN_YEAR.match(sentence, i)
        if m:
            emit(m.group(), "NT", i)
            i = m.end()
            continue
        m = _OOV_PLACE.match(sentence, i)
        if m and len(m.group()) >= 3 and not (set(m.group()) & _OOV_STOP):
            emit(m.group(), "NH", i, oov=True)
            i = m.end()
            continue
        emit(ch, "N", i)
        i += 1
    return tokens


def parse(tokens, sentence_text):
    """规则式依存分析：谓词为根，地名/时间/起因挂到谓词上。"""
    root = -1
    for t in tokens:
        if t.form in EVENT_PREDICATES + CALL_PREDICATES:
            root = t.idx
            break
    if root < 0:
        for t in tokens:
            if t.pos == "V":
                root = t.idx
                break
    if root < 0 and tokens:
        root = 0

    for t in tokens:
        if t.idx == root:
            t.head, t.label = -1, "ROOT"
        elif t.pos == "PU":
            t.head, t.label = root, "P"
        elif t.pos == "NH":
            t.head = root
            t.label = "OBJ_PRE" if t.idx < root else "COMPL"
        elif t.pos in ("NT", "T") or t.form in CONNECTORS:
            t.head, t.label = root, "TIME"
        else:
            t.head = min(t.idx + 1, len(tokens) - 1)
            t.label = "ATT"

    clauses = re.split(r"[，,；;。！？]", sentence_text)
    cause_spans = []
    offset = 0
    for clause in clauses:
        if any(k in clause for k in CAUSE_KEYWORDS):
            cause_spans.append((offset, offset + len(clause)))
        offset += len(clause) + 1
    for t in tokens:
        if t.pos in ("NH", "PU") or t.idx == root:
            continue
        if t.form in EVENT_PREDICATES + CALL_PREDICATES:
            continue
        for s, e in cause_spans:
            if s <= t.start < e:
                t.head, t.label = root, "CAUSE"
                break
    return root


def _dep_path(tokens, token):
    path = []
    cur = token
    while cur.head >= 0:
        path.append({"index": cur.idx, "form": cur.form, "label": cur.label})
        cur = tokens[cur.head]
    path.append({"index": cur.idx, "form": cur.form, "label": "ROOT"})
    return path


def analyze_sentence(sentence, lexicon, transcript_id, sentence_index):
    tokens = tokenize(sentence, lexicon)
    root = parse(tokens, sentence) if tokens else -1
    mentions = []
    for t in tokens:
        if t.pos == "NH":
            mentions.append({
                "name": t.form,
                "token_index": t.idx,
                "oov": t.oov,
                "head": t.head,
                "label": t.label,
                "dep_path": _dep_path(tokens, t),
            })
    return {
        "transcript_id": transcript_id,
        "sentence_index": sentence_index,
        "text": sentence,
        "root": root,
        "tokens": [t.to_dict() for t in tokens],
        "mentions": mentions,
    }
