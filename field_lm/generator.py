from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

import torch

from .config import RunConfig
from .data import build_entries, build_windows, load_corpus
from .engine import collate_windows, token_loss_batch
from .model import build_model, save_checkpoint
from .resources import write_json
from .tokenizer import FieldTokenizer, NewWord, frequency_band


SCALES: dict[str, dict[str, int]] = {
    "smoke": {"n_pairs": 120, "n_new": 40, "base_steps": 120, "adapt_steps": 260},
    "small": {"n_pairs": 1200, "n_new": 240, "base_steps": 140, "adapt_steps": 420},
    "medium": {"n_pairs": 6000, "n_new": 360, "base_steps": 160, "adapt_steps": 560},
    "full": {"n_pairs": 12000, "n_new": 480, "base_steps": 200, "adapt_steps": 1024},
}

SPECIAL_TOKENS = ["[PAD]", "[BOS]", "[EOS]", "[UNK]"]

BASE_WORDS = [
    "我们", "你们", "他们", "她们", "大家", "乡亲", "师傅", "研究员", "助手", "录音员", "老乡", "姑娘", "小伙子",
    "今天", "明天", "昨天", "现在", "时候", "一下", "一会儿", "以前", "以后", "早上", "晚上", "中午", "村里", "寨子",
    "山坡", "田埂", "大树", "老房子", "河边", "路口", "晒场", "木屋", "录音笔", "话筒", "耳机", "电脑", "工作站",
    "语料", "句子", "句对", "发音", "声调", "方言", "口语", "故事", "歌谣", "谚语", "口头语", "录音", "样本", "词表",
    "清单", "划分", "模型", "权重", "训练", "留出", "整理", "采集", "调查", "记录", "文本", "转写", "平行", "初稿",
    "说话", "讲话", "回答", "提问", "告诉", "听见", "看见", "走路", "回来", "出去", "进来", "干活", "回家", "吃饭",
    "休息", "帮忙", "看看", "听听", "讲讲", "记记", "整理整理", "采集录音", "田野调查", "语言", "声音", "语气", "说法",
    "的", "了", "吗", "呢", "吧", "啊", "呀", "嘛", "哦", "嗯", "和", "与", "在", "是", "有", "就", "都", "也", "还",
    "又", "很", "太", "真", "不", "没", "没有", "这个", "那个", "这里", "那里", "因为", "所以", "如果", "虽然", "但是",
    "然后", "已经", "正在", "把", "被", "给", "向", "从", "到", "上", "下", "里", "中", "前", "后", "着", "过", "地",
    "得", "一", "二", "三", "几", "多", "少", "好", "快", "慢", "远", "近", "长", "短", "新", "旧", "大", "小",
]

PUNCTUATION = list("，。？！、；：“”‘’…—《》（）")

OOV_FRAGMENTS = [
    "吖咩哋", "唔该晒", "咁样咯", "攞嚟用", "冇问题", "嘅话", "咗一阵", "瞓觉", "睇下", "傾計",
    "係咁", "喺度", "啲嘢", "噉样", "唔好意思", "多謝", "唔使", "點解", "邊度", "幾時",
]

CURATED_NEW_WORDS: list[tuple[str, str, str]] = [
    ("咋整", "colloquial_bisyllable", "predicate"), ("啥呀", "colloquial_bisyllable", "filler"),
    ("干啥", "colloquial_bisyllable", "predicate"), ("弄啥", "colloquial_bisyllable", "predicate"),
    ("唠嗑", "colloquial_bisyllable", "predicate"), ("瞅见", "colloquial_bisyllable", "predicate"),
    ("瞅瞅", "reduplicated_form", "predicate"), ("整啥", "colloquial_bisyllable", "predicate"),
    ("嘎哈", "colloquial_bisyllable", "predicate"), ("干哈", "colloquial_bisyllable", "predicate"),
    ("咋滴", "variant_particle", "predicate"), ("咋了", "colloquial_bisyllable", "predicate"),
    ("啥嘞", "variant_particle", "filler"), ("木有", "colloquial_bisyllable", "predicate"),
    ("晓得", "colloquial_bisyllable", "predicate"), ("巴适", "trisyllabic_idiom", "predicate"),
    ("要得", "colloquial_bisyllable", "predicate"), ("得劲", "colloquial_bisyllable", "predicate"),
    ("靠谱", "colloquial_bisyllable", "object"), ("墨迹", "colloquial_bisyllable", "predicate"),
    ("忽悠", "colloquial_bisyllable", "predicate"), ("扯犊子", "trisyllabic_idiom", "predicate"),
    ("啥玩意儿", "trisyllabic_idiom", "object"), ("玩意儿", "trisyllabic_idiom", "object"),
    ("不靠谱", "trisyllabic_idiom", "predicate"), ("实打实", "trisyllabic_idiom", "adverbial"),
    ("慢悠悠", "trisyllabic_idiom", "adverbial"), ("急匆匆", "trisyllabic_idiom", "adverbial"),
    ("热乎乎", "trisyllabic_idiom", "adverbial"), ("冷飕飕", "trisyllabic_idiom", "adverbial"),
    ("亮堂堂", "trisyllabic_idiom", "adverbial"), ("黑黢黢", "trisyllabic_idiom", "adverbial"),
    ("绿油油", "trisyllabic_idiom", "adverbial"), ("红通通", "trisyllabic_idiom", "adverbial"),
    ("香喷喷", "trisyllabic_idiom", "adverbial"), ("甜丝丝", "trisyllabic_idiom", "adverbial"),
    ("苦兮兮", "trisyllabic_idiom", "adverbial"), ("乐呵呵", "trisyllabic_idiom", "adverbial"),
    ("笑眯眯", "trisyllabic_idiom", "adverbial"), ("慢吞吞", "trisyllabic_idiom", "adverbial"),
    ("磨唧唧", "trisyllabic_idiom", "adverbial"), ("咋咋呼呼", "reduplicated_form", "adverbial"),
    ("唠唠叨叨", "reduplicated_form", "adverbial"), ("絮絮叨叨", "reduplicated_form", "adverbial"),
    ("扭扭捏捏", "reduplicated_form", "adverbial"), ("磨磨蹭蹭", "reduplicated_form", "adverbial"),
    ("跌跌撞撞", "reduplicated_form", "adverbial"), ("磕磕绊绊", "reduplicated_form", "adverbial"),
    ("踉踉跄跄", "reduplicated_form", "adverbial"), ("嗯哼", "discourse_filler", "filler"),
    ("哎呀", "discourse_filler", "filler"), ("哎哟", "discourse_filler", "filler"),
    ("我的天", "discourse_filler", "filler"), ("可不是嘛", "discourse_filler", "filler"),
    ("说真的", "discourse_filler", "filler"), ("你晓得不", "discourse_filler", "filler"),
    ("我跟你说", "discourse_filler", "filler"), ("这话说的", "discourse_filler", "filler"),
    ("那可不", "discourse_filler", "filler"), ("谁知道呢", "discourse_filler", "filler"),
    ("管他呢", "discourse_filler", "filler"), ("没办法", "discourse_filler", "filler"),
    ("怎么说呢", "discourse_filler", "filler"), ("说白了", "discourse_filler", "filler"),
]

VARIANT_STEMS = ["咋", "啥", "唠", "瞅", "整", "嘎", "怼", "嗨", "哎", "嗯", "哦", "甭", "咋"]
VARIANT_SUFFIXES = ["儿", "子", "嘞", "呗", "啊", "呀", "嘛", "呢", "吧", "哟", "喽", "哒", "咧", "噻", "撒", "咯", "哈", "哇", "呐"]
REDUP_STEMS = ["瞅", "唠", "整", "慢慢", "快快", "暖暖", "凉凉", "亮亮", "黑黑", "绿绿", "红红", "香香", "甜甜", "苦苦", "乐乐", "笑笑", "慌慌", "马虎", "清楚", "明白"]

EXTRA_COLLOQUIAL_CORES = [
    "唠", "瞅", "整", "嘎", "怼", "耍", "闹", "聊", "唱", "喊", "跑", "走", "坐", "蹲", "吃", "喝",
    "睡", "醒", "笑", "哭", "问", "答", "听", "看", "想", "记", "忘", "找", "拿", "放", "带",
    "去", "来", "回", "进", "出", "上", "下", "过", "到", "住", "干", "做", "弄", "搞", "办", "帮",
    "忙", "歇", "等", "追", "赶", "绕", "钻", "爬", "跳", "晃", "摇", "摆", "推", "拉", "抬", "扛",
    "暖", "凉", "热", "冷", "亮", "黑", "白", "红", "绿", "黄", "香", "甜", "苦", "辣", "咸", "淡",
    "快", "慢", "早", "晚", "远", "近", "深", "浅", "厚", "薄", "宽", "窄", "满", "空", "新", "旧",
]

COLLOQUIAL_PREFIXES = [
    "老", "小", "大", "怪", "挺", "最", "真", "好", "瞎", "乱", "干", "傻", "憨", "愣", "懵", "晕",
    "爽", "憋", "闷", "热", "凉", "快", "慢", "稳", "急", "软", "硬",
]

GENERATED_SUFFIXES = VARIANT_SUFFIXES + ["头", "气", "劲", "样", "声", "味", "色", "感", "法", "话"]


TEMPLATE_FRAMES: dict[str, dict[str, list[str]]] = {
    "predicate": {
        "source": [
            "今天大伙就在晒场{w}了好一阵子。",
            "他放下话筒，回头跟老乡{w}起来。",
            "你别站着，过来一起{w}嘛。",
            "那天傍晚，村里的人都在老树下{w}。",
            "录音员把笔一放，也跟着{w}。",
            "说到这段歌谣，爷爷就忍不住{w}。",
            "咱们先把句子记下来，再慢慢{w}。",
            "她说话带着口音，常常{w}得很自然。",
        ],
        "target": [
            "今天大家在晒场用这个口语词表达了很久。",
            "他放下录音设备，回头和当地合作者使用该说法。",
            "请过来一起使用这个已经登记的口语词。",
            "那天傍晚，村民在老树下反复使用这个说法。",
            "记录员停止记录后，也参与了同样的口语表达。",
            "提到这段歌谣时，老人自然地使用了该词。",
            "先记录句对，再在整理时保留这个词形。",
            "她的发音和语气中经常出现这个口语形式。",
        ],
    },
    "object": {
        "source": [
            "他总爱说那个{w}，我们都听熟了。",
            "录音里反复出现{w}，助手把它标成新词。",
            "这个{w}在寨子里很常见，意思要结合上下文。",
            "我把{w}写进清单，旁边记了出现的句对编号。",
            "老乡笑着解释了{w}的用法和语气。",
            "这句转写里的{w}不能切成单个字。",
            "她问我有没有听懂{w}，我点头说听过。",
            "田野笔记专门记下了{w}和它的变体。",
        ],
        "target": [
            "他经常使用这个对象性口语词，研究者已经熟悉。",
            "录音中多次出现该词，整理助手将其加入新词表。",
            "这个词在村寨中常见，含义依赖具体语境。",
            "该词被写入清单，并关联到相应句对编号。",
            "合作发音人解释了这个词的用法和语气。",
            "转写句中的该词必须作为完整词元保留。",
            "发音人询问是否理解这个词，记录者表示听过。",
            "田野笔记记录了该词及其词形变体。",
        ],
    },
    "adverbial": {
        "source": [
            "他{w}地走过田埂，手里还拿着录音笔。",
            "大家{w}地笑起来，录音里全是笑声。",
            "老人{w}地讲起以前的故事。",
            "窗外的风吹过木屋，声音{w}的。",
            "她{w}地把每一句都重复了两遍。",
            "孩子们{w}地跟在调查组后面。",
            "那段口语音调{w}，很有地方特点。",
            "整理时要保留{w}这种重叠词形。",
        ],
        "target": [
            "他以该副词形式走过田埂，手中拿着录音设备。",
            "大家以这种状态笑起来，录音包含明显笑声。",
            "老人用该状态讲述过去的故事。",
            "风吹过木屋，录音中的声音带有这种形容形式。",
            "她以这种方式把每个句子重复两遍。",
            "孩子们以同样的状态跟随调查组成员。",
            "这段口语音调具有该词形所表示的特点。",
            "词表整理需要保留这一重叠加词形式。",
        ],
    },
    "filler": {
        "source": [
            "嗯，{w}，这话我以前也听老人说过。",
            "{w}，你先别急，慢慢把录音放一遍。",
            "他清了清嗓子说，{w}，今天就讲到这里。",
            "{w}，这个语气词在句首最常见。",
            "她点点头：{w}，确实是这样说的。",
            "录音开头常有{w}，后面才进入正题。",
            "{w}，我记得那天就在河边录的。",
            "助手把{w}单独标成话语标记。",
        ],
        "target": [
            "这是一个话语填充形式，说话人以前也听过。",
            "该话语标记提醒对方先放慢录音速度。",
            "说话人使用这个填充语后结束当天讲述。",
            "该话语标记通常出现在句子开头。",
            "发音人确认这个话语形式确实用于肯定。",
            "录音开头常出现该标记，随后进入主要内容。",
            "调查者记得该录音拍摄于河边。",
            "整理助手将该话语标记单独分类。",
        ],
    },
    "subject": {
        "source": [
            "{w}这事儿在村里可不少见。",
            "{w}听起来简单，实际用法很讲究。",
            "说起{w}，几位老乡都有自己的说法。",
            "{w}常常出现在饭桌和晒场的谈话里。",
            "这个{w}背后连着一段歌谣。",
            "{w}不是生造的词，是当地人天天说的。",
        ],
        "target": [
            "这个语言现象在村寨中并不少见。",
            "该词听起来简单，实际使用规则细致。",
            "提到该词，多位合作发音人给出不同说法。",
            "该词常出现在日常交谈场景。",
            "这个词与一段地方歌谣有关。",
            "该词是当地日常使用的口语形式。",
        ],
    },
}

BASE_CLAUSES = [
    "调查组在工作站整理当天的录音", "助手核对词表和留出划分", "录音笔放在老房子的木桌上",
    "老乡坐在大树下讲述故事", "田埂边的风把话筒线吹得轻轻晃动", "每一条句对都标注了来源编号",
    "研究员检查分词结果和字符偏移", "电脑里保存着基础模型和分词器", "傍晚的寨子慢慢安静下来",
    "孩子们在晒场旁边玩耍", "河水声和说话声一起录了进去", "整理流程要求所有未登录片段口径一致",
    "训练配置固定打包长度和随机种子", "报告需要同时给出新词和旧词指标", "版本清单记录词表和划分标识",
]

BASE_SLOT_WORDS = {
    "predicate": ["说话", "记录", "整理", "回家", "帮忙", "看看", "听听", "讲故事", "采集录音"],
    "object": ["录音", "词表", "句子", "歌谣", "样本", "清单", "话筒", "故事"],
    "adverbial": ["慢慢", "认真", "轻轻", "清楚", "高兴", "安静", "仔细"],
    "filler": ["嗯", "哦", "啊", "对吧", "你看", "其实"],
    "subject": ["田野调查", "语言记录", "句对整理", "录音资料", "发音合作"],
}


def static_text_characters() -> set[str]:
    characters: set[str] = set(PUNCTUATION)
    for sequence in (
        BASE_WORDS,
        OOV_FRAGMENTS,
        [word for word, _, _ in CURATED_NEW_WORDS],
        VARIANT_STEMS,
        VARIANT_SUFFIXES,
        REDUP_STEMS,
        BASE_CLAUSES,
        [word for words in BASE_SLOT_WORDS.values() for word in words],
    ):
        for text in sequence:
            characters.update(text)
    for frames in TEMPLATE_FRAMES.values():
        for side_frames in frames.values():
            for frame in side_frames:
                characters.update(frame)
    return characters


def _build_new_word_specs(count: int, rng: random.Random, base_words: list[str] = BASE_WORDS) -> list[dict[str, str]]:
    specs: list[dict[str, str]] = []
    seen: set[str] = set(base_words)
    for word, form_class, position in CURATED_NEW_WORDS:
        if word not in seen and len(specs) < count:
            seen.add(word)
            specs.append({"word": word, "form_class": form_class, "syntactic_position": position})
    candidates: list[dict[str, str]] = []
    stems = list(dict.fromkeys(VARIANT_STEMS + EXTRA_COLLOQUIAL_CORES + REDUP_STEMS))
    for stem in stems:
        for suffix in GENERATED_SUFFIXES:
            word = stem + suffix
            candidates.append({
                "word": word,
                "form_class": "variant_particle",
                "syntactic_position": rng.choice(["predicate", "filler", "adverbial", "object"]),
            })
    for prefix in COLLOQUIAL_PREFIXES:
        for core in EXTRA_COLLOQUIAL_CORES:
            word = prefix + core
            candidates.append({
                "word": word,
                "form_class": "colloquial_compound",
                "syntactic_position": rng.choice(["predicate", "object", "adverbial", "subject"]),
            })
    for stem in REDUP_STEMS:
        candidates.append({"word": stem * 2 if len(stem) == 1 else stem + stem, "form_class": "reduplicated_form", "syntactic_position": "adverbial"})
        candidates.append({"word": f"{stem}乎乎", "form_class": "trisyllabic_idiom", "syntactic_position": "adverbial"})
    rng.shuffle(candidates)
    for candidate in candidates:
        if len(specs) >= count:
            break
        word = candidate["word"]
        if word in seen or len(word) > 8:
            continue
        seen.add(word)
        specs.append(candidate)
    if len(specs) < count:
        raise RuntimeError(f"could not generate {count} unique new words; generated {len(specs)}")
    rng.shuffle(specs)
    return specs


def _build_base_vocab(
    out: Path,
    seed: int,
    extra_characters: set[str] | None = None,
    extra_tokens: list[str] | None = None,
) -> tuple[dict[str, int], dict[str, str], dict[str, int]]:
    mapping: dict[str, int] = {}
    sources: dict[str, str] = {}
    for index, token in enumerate(SPECIAL_TOKENS):
        mapping[token] = index
        sources[token] = "special"
    next_id = len(SPECIAL_TOKENS)
    word_tokens: list[dict[str, Any]] = []
    for token in BASE_WORDS:
        if token in mapping:
            continue
        mapping[token] = next_id
        sources[token] = "base_word"
        word_tokens.append({"token": token, "id": next_id, "source": "base_word"})
        next_id += 1
    for token in extra_tokens or []:
        if token in mapping:
            continue
        mapping[token] = next_id
        sources[token] = "base_cue"
        word_tokens.append({"token": token, "id": next_id, "source": "base_cue"})
        next_id += 1
    char_to_id: dict[str, int] = {}
    char_tokens: list[dict[str, Any]] = []
    required_chars = set(PUNCTUATION)
    for fragment in OOV_FRAGMENTS:
        required_chars.update(fragment)
    for token in BASE_WORDS:
        if len(token) == 1:
            required_chars.add(token)
    required_chars.update(static_text_characters())
    if extra_characters:
        required_chars.update(extra_characters)
    if extra_tokens:
        required_chars.update("".join(extra_tokens))
    for char in sorted(required_chars):
        if char in mapping:
            char_to_id[char] = mapping[char]
            continue
        mapping[char] = next_id
        sources[char] = "base_char"
        char_to_id[char] = next_id
        char_tokens.append({"token": char, "id": next_id, "source": "base_char"})
        next_id += 1
    vocab = {
        "format": "field-base-vocab-v1",
        "version": f"field-base-vocab-seed{seed}",
        "token_to_id": mapping,
        "token_sources": sources,
        "char_to_id": char_to_id,
        "word_tokens": word_tokens,
        "char_tokens": char_tokens,
    }
    write_json(out / "base_vocab.json", vocab)
    (out / "base_vocab.txt").write_text("\n".join(token for token, _ in sorted(mapping.items(), key=lambda item: item[1])) + "\n", encoding="utf-8")
    return mapping, sources, char_to_id


def _fill_frame(rng: random.Random, slot: str, side: str, word: str, cue: str = "") -> str:
    frame = rng.choice(TEMPLATE_FRAMES[slot][side])
    surface = f"{cue}{word}" if cue else word
    return frame.format(w=surface)


def _generate_side(rng: random.Random, word_specs: list[dict[str, str]], side: str, pair_index: int) -> str:
    clauses: list[str] = []
    ordered = list(word_specs)
    rng.shuffle(ordered)
    for spec in ordered:
        clauses.append(_fill_frame(rng, spec["syntactic_position"], side, spec["word"], spec.get("cue", "")))
    extra_count = rng.randint(1, 3)
    for _ in range(extra_count):
        clause = rng.choice(BASE_CLAUSES)
        if rng.random() < 0.35:
            clause += rng.choice(["。", "，", "！"])
        clauses.append(clause)
    if rng.random() < 0.22:
        fragment = rng.choice(OOV_FRAGMENTS)
        clauses.insert(rng.randrange(len(clauses) + 1), f"{rng.choice(['', '对了，', '比如，'])} {fragment}")
    text = "".join(clauses)
    if len(text) > 560:
        text = text[:560].rstrip("，。、；：") + "。"
    if len(text) < 15:
        text = text + rng.choice(BASE_CLAUSES) + "。"
    return text


def _pretrain_base_model(
    out: Path,
    mapping: dict[str, int],
    config: RunConfig,
    scale_name: str,
    seed: int,
    cue_tokens: list[str] | None = None,
) -> Path:
    rng = random.Random(seed + 909)
    base_tokenizer = FieldTokenizer(
        mapping,
        [],
        base_token_sources={token: ("special" if index < 4 else "base_word") for token, index in mapping.items()},
        char_to_id={char: token_id for char, token_id in mapping.items() if len(char) == 1},
        pad_id=config.pad_id,
        bos_id=config.bos_id,
        eos_id=config.eos_id,
        unk_id=config.unk_id,
        vocab_version=config.vocab_version + "-base",
    )
    pretrain_path = out / "base_pretrain.jsonl"
    count = min(3000, max(300, SCALES[scale_name]["n_pairs"] // 4))
    rows = []
    for index in range(count):
        clauses = []
        for _ in range(rng.randint(2, 5)):
            slot = rng.choice(list(BASE_SLOT_WORDS))
            word = rng.choice(BASE_SLOT_WORDS[slot])
            frame = rng.choice(TEMPLATE_FRAMES[slot]["source"])
            clauses.append(frame.format(w=word))
        clauses.append(rng.choice(BASE_CLAUSES))
        text = "".join(clauses)[:500]
        rows.append({"id": f"BASE{index:06d}", "text": text})
    for cue_index, cue in enumerate(cue_tokens or []):
        for repeat in range(3):
            slot = rng.choice(list(BASE_SLOT_WORDS))
            frame = rng.choice(TEMPLATE_FRAMES[slot]["source"])
            text = frame.format(w=cue) + rng.choice(BASE_CLAUSES)
            rows.append({"id": f"CUEPRE{cue_index:06d}-{repeat}", "text": text[:500]})
    pretrain_path.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8")

    records = load_corpus(pretrain_path)
    split_map = {record.pair_id: "train" for record in records}
    entries = build_entries(records, split_map, base_tokenizer)
    windows = build_windows(entries, base_tokenizer, config.pack_length, seed=seed, split=None)
    model = build_model(base_tokenizer, config.model_config(), n_new_words=0)
    model.train()
    optimizer = torch.optim.AdamW(model.parameters(), lr=3.0e-3, weight_decay=0.01)
    batches = [windows[index : index + config.batch_windows] for index in range(0, len(windows), config.batch_windows)]
    steps = SCALES[scale_name]["base_steps"]
    for step in range(steps):
        batch = collate_windows(batches[step % len(batches)])
        optimizer.zero_grad(set_to_none=True)
        loss, _, _ = token_loss_batch(model, batch)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        optimizer.step()
        if step % 25 == 0 or step == steps - 1:
            print(f"base pretrain {step:03d} loss {float(loss):.4f}", flush=True)
    path = out / "base_model.pt"
    save_checkpoint(path, model, extra={"vocab_version": config.vocab_version, "pretrain_steps": steps, "seed": seed})
    return path


def generate_fixture(
    output_dir: str | Path,
    scale: str = "full",
    seed: int = 20261212,
) -> dict[str, Any]:
    if scale not in SCALES:
        raise ValueError(f"unknown scale {scale}; choose from {sorted(SCALES)}")
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    n_pairs = SCALES[scale]["n_pairs"]
    n_new = SCALES[scale]["n_new"]

    specs = _build_new_word_specs(n_new, rng)
    for cue_index, spec in enumerate(specs):
        spec["cue"] = f"CUE{cue_index:04d}"
    cue_tokens = [spec["cue"] for spec in specs]
    extra_chars = {char for spec in specs for char in spec["word"]}
    mapping, sources, char_to_id = _build_base_vocab(out, seed, extra_chars, cue_tokens)
    for spec in specs:
        if spec["word"] in mapping:
            raise RuntimeError(f"generated new word collides with base vocab: {spec['word']}")

    holdout_indices = {index for index in range(n_pairs) if index % 10 == 9}
    train_indices = [index for index in range(n_pairs) if index not in holdout_indices]
    holdout_list = sorted(holdout_indices)
    events_by_pair: dict[int, list[str]] = {index: [] for index in range(n_pairs)}
    pair_ids_by_word: dict[str, set[str]] = {spec["word"]: set() for spec in specs}
    counts_by_word: dict[str, int] = {spec["word"]: 0 for spec in specs}
    band_quota = [
        ("freq_1_4", max(1, n_new // 4), lambda r: rng.randint(1, 4)),
        ("freq_5_19", max(1, n_new // 4), lambda r: rng.randint(5, 19)),
        ("freq_20_99", max(1, n_new // 4), lambda r: rng.randint(20, 80)),
        ("freq_100_399", max(1, n_new - 3 * (n_new // 4)), lambda r: rng.randint(100, 260)),
    ]
    spec_band: dict[str, str] = {}
    spec_frequency: dict[str, int] = {}
    cursor = 0
    for band, quota, frequency_fn in band_quota:
        for spec in specs[cursor : cursor + quota]:
            word = spec["word"]
            frequency = frequency_fn(rng)
            spec_band[word] = band
            spec_frequency[word] = frequency
            train_count = max(1, int(round(frequency * 0.88))) if frequency > 1 else frequency
            train_count = min(train_count, len(train_indices), frequency)
            holdout_count = min(frequency - train_count, len(holdout_list))
            chosen_train = rng.sample(train_indices, train_count)
            chosen_holdout = rng.sample(holdout_list, holdout_count) if holdout_count else []
            for pair_index in chosen_train + chosen_holdout:
                events_by_pair[pair_index].append(word)
                pair_id = f"P{pair_index:06d}"
                pair_ids_by_word[word].add(pair_id)
                counts_by_word[word] += 2
        cursor += quota

    corpus_path = out / "corpus.jsonl"
    with corpus_path.open("w", encoding="utf-8") as handle:
        for pair_index in range(n_pairs):
            pair_id = f"P{pair_index:06d}"
            words = [next(spec for spec in specs if spec["word"] == word) for word in events_by_pair[pair_index]]
            source = _generate_side(rng, words, "source", pair_index)
            target = _generate_side(rng, words, "target", pair_index)
            record = {"id": pair_id, "source": source, "target": target, "scale": scale, "seed": seed}
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")

    config = RunConfig(
        seed=seed,
        vocab_version=f"field-vocab-{scale}-{seed:08d}",
        split_id=f"split-{scale}-{n_pairs}-seed{seed}-mod10",
        pack_length=256,
        param_tier="cpu-small",
        max_steps=SCALES[scale]["adapt_steps"],
        batch_windows=8,
        eval_batch_entries=4,
        torch_threads=4,
    )
    config.write_json(out / "model_config.json")

    new_words_payload = []
    for spec in sorted(specs, key=lambda item: item["word"]):
        word = spec["word"]
        actual_frequency = counts_by_word[word]
        word_payload = NewWord(
                word=word,
                frequency=actual_frequency,
                pair_ids=tuple(sorted(pair_ids_by_word[word])),
                frequency_band=frequency_band(max(1, actual_frequency // 2)),
                form_class=spec["form_class"],
                syntactic_position=spec["syntactic_position"],
        ).to_dict()
        word_payload["cue"] = spec["cue"]
        new_words_payload.append(word_payload)
    write_json(out / "new_words.json", new_words_payload)

    split_payload = {
        "split_id": config.split_id,
        "method": "deterministic_index_mod_10",
        "seed": seed,
        "holdout_ratio": 0.1,
        "rule": "pair_index % 10 == 9",
        "holdout_ids": [f"P{i:06d}" for i in sorted(holdout_indices)],
        "train_ids": [f"P{i:06d}" for i in train_indices],
    }
    write_json(out / "split.json", split_payload)

    base_model_path = _pretrain_base_model(out, mapping, config, scale, seed, cue_tokens)
    manifest = {
        "format": "field-language-fixture-v1",
        "scale": scale,
        "seed": seed,
        "n_pairs": n_pairs,
        "n_new_words": n_new,
        "paths": {
            "corpus": "corpus.jsonl",
            "new_words": "new_words.json",
            "base_vocab": "base_vocab.json",
            "base_model": "base_model.pt",
            "split": "split.json",
            "model_config": "model_config.json",
        },
        "generator_version": "1.0.0",
    }
    write_json(out / "data_manifest.json", manifest)
    return manifest


def os_cpu_count() -> int:
    import os

    return max(1, os.cpu_count() or 1)
