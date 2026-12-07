"""切句、分词与词性标注。

口语连写（如“发多久”）按词表切成最小词片段，保留原始字符与原文偏移，
不做合并改写；词表未命中的字符按单字切分并标注 UNK（未登录），保留原形。
"""

from .errors import E_EMPTY, E_OVERLONG, E_PUNCT, MAX_SENTENCE_LEN, PipelineError

SENTENCE_TERMINATORS = "。？?！!；;"
CLAUSE_SEPARATORS = "，、：: \t\n"


def split_sentences(text, lexicon):
    """按标点切句，保留每个片段在原文中的字符偏移。

    返回 (sentences, failures)。空句、纯标点句与超长句作为隔离失败记录返回。
    """
    sentences = []
    failures = []
    start = 0
    index = 0
    length = len(text)
    while start < length:
        while start < length and text[start] in CLAUSE_SEPARATORS:
            start += 1
        if start >= length:
            break
        end = start
        while end < length and text[end] not in SENTENCE_TERMINATORS:
            end += 1
        raw = text[start:end]
        terminator = text[end] if end < length else ""
        index += 1
        if len(raw.strip()) == 0:
            failures.append((index, raw, E_EMPTY))
        elif all(lexicon.is_punct(char) for char in raw):
            failures.append((index, raw, E_PUNCT))
        elif len(raw) > MAX_SENTENCE_LEN:
            failures.append((index, raw, E_OVERLONG))
        else:
            sentences.append(
                {
                    "segment_index": index,
                    "text": raw,
                    "start": start,
                    "end": end,
                    "terminator": terminator,
                }
            )
        start = end + 1 if terminator else end
    if length == 0 or all(
        lexicon.is_punct(char) or char.isspace() for char in text
    ):
        code = E_EMPTY if length == 0 else E_PUNCT
        if not sentences and not failures:
            failures.append((1, text, code))
    return sentences, failures


def tokenize(sentence_text, lexicon):
    """前向最长匹配分词，逐词输出词形、词性、类别与原文起止偏移。"""
    tokens = []
    position = 0
    token_index = 0
    while position < len(sentence_text):
        char = sentence_text[position]
        if lexicon.is_punct(char):
            position += 1
            continue
        match = lexicon.longest_match(sentence_text, position)
        if match is None:
            form = sentence_text[position]
            tokens.append(
                {
                    "id": token_index,
                    "form": form,
                    "pos": "UNK",
                    "category": "未登录",
                    "start": position,
                    "end": position + 1,
                }
            )
            position += 1
        else:
            span, pos, category = match
            form = sentence_text[position:position + span]
            tokens.append(
                {
                    "id": token_index,
                    "form": form,
                    "pos": pos,
                    "category": category,
                    "start": position,
                    "end": position + span,
                }
            )
            position += span
        token_index += 1
    if not tokens:
        raise PipelineError(E_PUNCT, "切词后没有有效词语")
    return tokens
