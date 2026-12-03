"""固定种子样本生成器。

产出古籍条目库（文献号/语种/篇名/片段/版本描述）、双语术语词典、
跨语种查询集与真值标注，全部逐条落盘。同一 seed 重复运行得到完全
相同的字节级输出，不依赖外部文献库或网络。
"""
from __future__ import annotations

import json
import random
from pathlib import Path

import numpy as np

# 双语术语基表：(源语种词, 目标语种词, 基准置信度)。
# "mantra" 故意不收录，用于触发 E_DICT_MISS。
DICT_BASE = [
    ("dharma", "fa", 0.97),
    ("karma", "ye", 0.95),
    ("sutra", "jing", 0.90),
    ("nirvana", "niepan", 0.98),
    ("bodhi", "puti", 0.96),
    ("sangha", "seng", 0.93),
    ("prajna", "bore", 0.88),
    ("dukkha", "ku", 0.85),
    ("arhat", "luohan", 0.92),
    ("stupa", "ta", 0.90),
    ("mudra", "yin", 0.80),
]

# 查询集：terms 为查询词，negated_terms 为否定约束词。
# Q06 含未收录词 mantra -> E_DICT_MISS；Q07 语种对 sa->gr 不存在 -> E_LANG_PAIR。
QUERIES = [
    {"query_id": "Q01", "terms": ["dharma", "sutra"], "negated_terms": [],
     "source_lang": "sa", "target_lang": "zh", "work": "W1"},
    {"query_id": "Q02", "terms": ["karma"], "negated_terms": [],
     "source_lang": "sa", "target_lang": "zh", "work": "W2"},
    {"query_id": "Q03", "terms": ["bodhi", "prajna"], "negated_terms": [],
     "source_lang": "sa", "target_lang": "zh", "work": "W3"},
    {"query_id": "Q04", "terms": ["stupa"], "negated_terms": [],
     "source_lang": "sa", "target_lang": "zh", "work": "W5"},
    {"query_id": "Q05", "terms": ["dukkha"], "negated_terms": ["arhat"],
     "source_lang": "sa", "target_lang": "zh", "work": "W4"},
    {"query_id": "Q06", "terms": ["mantra", "mudra"], "negated_terms": [],
     "source_lang": "sa", "target_lang": "zh", "work": "W6"},
    {"query_id": "Q07", "terms": ["bodhi"], "negated_terms": [],
     "source_lang": "sa", "target_lang": "gr", "work": "W3"},
    {"query_id": "Q08", "terms": ["sangha"], "negated_terms": [],
     "source_lang": "sa", "target_lang": "zh", "work": "W5"},
]

# 每部典籍的相关文献与正确版本（权威译本）。
WORK_DOCS = {
    "W1": {"relevant": ["D001", "D002", "D003"], "correct": "D002"},
    "W2": {"relevant": ["D004", "D005"], "correct": "D005"},
    "W3": {"relevant": ["D006", "D007"], "correct": "D007"},
    "W4": {"relevant": ["D008", "D009", "D010"], "correct": "D009"},
    "W5": {"relevant": ["D011", "D012"], "correct": "D012"},
    "W6": {"relevant": ["D013", "D014"], "correct": "D014"},
}

ERAS = ["甲子", "乙丑", "丙寅", "丁卯"]
TRANSLATORS = ["玄奘", "义净", "真谛"]


def build_dictionary(rng_np: np.random.Generator) -> dict:
    """双语术语词典，置信度由固定种子的 NumPy 生成器抖动得到。"""
    entries = {}
    for src, tgt, base in DICT_BASE:
        conf = round(base - float(rng_np.uniform(0.0, 0.05)), 3)
        entries[src] = {"target": tgt, "confidence": conf}
    return {"pairs": {"sa->zh": entries}}


def build_documents(rng: random.Random) -> list[dict]:
    docs: list[dict] = []

    def add(doc_id: str, lang: str, title: str, fragments: list[str], version: str):
        docs.append({"doc_id": doc_id, "language": lang, "title": title,
                     "fragments": fragments, "version": version})

    def orig(doc_id, title, fragments):
        add(doc_id, "sa", title, fragments, f"刻本·{rng.choice(ERAS)}")

    def trans_auth(doc_id, title, fragments):
        add(doc_id, "zh", title, fragments, f"译本·权威·{rng.choice(TRANSLATORS)}")

    def trans_abbr(doc_id, title, fragments):
        add(doc_id, "zh", title, fragments, "译本·节译")

    def noise(doc_id, title, fragments):
        add(doc_id, "zh", title, fragments, f"钞本·{rng.choice(ERAS)}")

    # W1 dharma/sutra
    orig("D001", "dharma sutra shastra",
         ["dharma sutra shastra；gatha dharma pada",
          "sutra vrtti tika；dharma sutra nama",
          "pada vrtti tika；sutra gatha"])
    trans_auth("D002", "fa jing juan",
               ["fa jing juan；chao fa ben",
                "jing zhu shu；fa jing ji",
                "ben chao song；jing zhu"])
    trans_abbr("D003", "fa jing lue",
               ["fa jing lue；chao jing ben",
                "fa zhu；jing song ji",
                "lue ben chao；fa ji"])
    # W2 karma/nirvana
    orig("D004", "karma nirvana shastra",
         ["karma nirvana shastra；gatha karma pada",
          "nirvana vrtti tika；karma nirvana nama",
          "pada vrtti；karma gatha"])
    trans_auth("D005", "ye niepan juan",
               ["ye niepan juan；chao ye ben",
                "niepan zhu shu；ye niepan ji",
                "ben chao song；ye zhu"])
    # W3 bodhi/prajna
    orig("D006", "bodhi prajna shastra",
         ["bodhi prajna shastra；gatha bodhi pada",
          "prajna vrtti tika；bodhi prajna nama",
          "pada vrtti；prajna gatha"])
    trans_auth("D007", "puti bore juan",
               ["puti bore juan；chao puti ben",
                "bore zhu shu；puti bore ji",
                "ben chao song；bore zhu"])
    # W4 dukkha/arhat（含否定极性样本：NA/FEI 为否定标记）
    orig("D008", "dukkha arhat shastra",
         ["dukkha arhat shastra；NA arhat dukkha pada",
          "arhat vrtti tika；dukkha NA arhat nama",
          "pada vrtti；dukkha gatha"])
    trans_auth("D009", "ku luohan juan",
               ["ku luohan juan；FEI luohan ku ben",
                "luohan zhu shu；ku FEI luohan ji",
                "ben chao song；ku zhu"])
    trans_abbr("D010", "ku lue ben",
               ["ku FEI luohan ben；chao ku ji",
                "FEI luohan ku zhu；ben song",
                "ji ben chao；ku song"])
    # W5 stupa/sangha
    orig("D011", "stupa sangha shastra",
         ["stupa sangha shastra；gatha stupa pada",
          "sangha vrtti tika；stupa sangha nama",
          "pada vrtti；stupa gatha"])
    trans_auth("D012", "ta seng juan",
               ["ta seng juan；chao ta ben",
                "seng zhu shu；ta seng ji",
                "ben chao song；ta zhu"])
    # W6 mudra/sutra
    orig("D013", "mudra sutra shastra",
         ["mudra sutra shastra；gatha mudra pada",
          "sutra vrtti tika；mudra sutra nama",
          "pada vrtti；mudra gatha"])
    trans_auth("D014", "yin jing juan",
               ["yin jing juan；chao yin ben",
                "jing zhu shu；yin jing ji",
                "ben chao song；yin zhu"])
    # 译名噪声条目：篇名含译名 token 但内容无关；D103 片段为空 -> E_EMPTY_FRAG。
    noise("D101", "jing shan tu",
          ["shan shui hua；tu juan ben",
           "song shan ji；hua ben chao"])
    noise("D102", "fa men shi",
          ["men shi zhi；ting yuan ji",
           "shi men ka；yuan lin zhi"])
    noise("D103", "ta yuan ji", [])
    noise("D104", "seng lue zhuan",
          ["lu li zhuan；shi ji ben",
           "zhuan ji song；lu ben"])
    return docs


def build_ground_truth() -> list[dict]:
    truth = []
    for q in QUERIES:
        w = WORK_DOCS[q["work"]]
        truth.append({
            "query_id": q["query_id"],
            "lang_pair": f"{q['source_lang']}->{q['target_lang']}",
            "relevant_doc_ids": list(w["relevant"]),
            "correct_version_doc_id": w["correct"],
        })
    return truth


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def generate(seed: int, out_dir: Path) -> dict:
    """按固定种子生成全部样本并落盘，返回内存中的样本字典。"""
    rng = random.Random(seed)
    rng_np = np.random.default_rng(seed)
    documents = build_documents(rng)
    dictionary = build_dictionary(rng_np)
    queries = [dict(q) for q in QUERIES]
    ground_truth = build_ground_truth()

    out_dir.mkdir(parents=True, exist_ok=True)
    _write_jsonl(out_dir / "documents.jsonl", documents)
    _write_jsonl(out_dir / "queries.jsonl", queries)
    _write_jsonl(out_dir / "ground_truth.jsonl", ground_truth)
    (out_dir / "dictionary.json").write_text(
        json.dumps(dictionary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8")
    return {"documents": documents, "dictionary": dictionary,
            "queries": queries, "ground_truth": ground_truth}
