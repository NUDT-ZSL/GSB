"""固定种子的确定性样本工程生成器。

首次运行内核（或执行 ``generate`` 子命令）时在 ``sample/`` 下生成：

- ``queries.jsonl``：跨语言查询流（原文/目标语种、查询词原始写法、查询时刻），
  原始查询包含大小写、全半角、空白等归一化变体；
- ``queries_followup.jsonl``：重启后核对手工事件失效范围用的定向查询；
- ``documents.json``：三语文献元数据（标题 + 摘要 + 版本号）；
- ``events.json``：入库（含新增文献与既有文献修订）与索引重建事件时间线；
- ``events_manual.json``：手工编辑的事件样例，用于核对精确失效范围；
- ``dicts/dict_zh_en.json`` 等：双向双语词典；
- ``manifest.json``：样本清单与种子。

所有内容由 ``random.Random(seed)`` 与按文献号+版本派生的确定性画像生成，
重复运行写出的文件字节一致。
"""

from __future__ import annotations

import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import path_of
from .normalize import fullwidth_to_halfwidth_demo, normalize_query

CST = timezone(timedelta(hours=8))


# 15 个概念；最后一个 fusion 仅由入库事件带入，用于演示“新文献入库”。
CONCEPTS: List[Dict[str, Any]] = [
    {"key": "climate", "terms": {"zh": "气候", "en": "climate", "ja": "気候"}},
    {"key": "quantum", "terms": {"zh": "量子", "en": "quantum", "ja": "量子"}},
    {"key": "neural", "terms": {"zh": "神经", "en": "neural", "ja": "神経"}},
    {"key": "battery", "terms": {"zh": "电池", "en": "battery", "ja": "電池"}},
    {"key": "ocean", "terms": {"zh": "海洋", "en": "ocean", "ja": "海洋"}},
    {"key": "virus", "terms": {"zh": "病毒", "en": "virus", "ja": "ウイルス"}},
    {"key": "robot", "terms": {"zh": "机器人", "en": "robot", "ja": "ロボット"}},
    {"key": "blockchain", "terms": {"zh": "区块链", "en": "blockchain", "ja": "ブロックチェーン"}},
    {"key": "solar", "terms": {"zh": "太阳能", "en": "solar energy", "ja": "太陽光"}},
    {"key": "education", "terms": {"zh": "教育", "en": "education", "ja": "教育"}},
    {"key": "agriculture", "terms": {"zh": "农业", "en": "agriculture", "ja": "農業"}},
    {"key": "space", "terms": {"zh": "航天", "en": "space technology", "ja": "宇宙技術"}},
    {"key": "medicine", "terms": {"zh": "医学", "en": "medicine", "ja": "医学"}},
    {"key": "city", "terms": {"zh": "城市", "en": "city", "ja": "都市"}},
    {"key": "fusion", "terms": {"zh": "核聚变", "en": "fusion energy", "ja": "核融合"}},
]

LANGUAGES = ["zh", "en", "ja"]

TITLE_TEMPLATES: Dict[str, List[str]] = {
    "zh": [
        "{term}研究的最新进展",
        "跨语言视角下的{term}综述",
        "面向文献检索的{term}实证研究",
        "{term}领域关键问题与方法",
        "基于语料分析的{term}研究",
        "{term}与相关主题的文献计量分析",
    ],
    "en": [
        "Recent Advances in {term}",
        "A Cross-Lingual Review of {term}",
        "Empirical Study on {term}",
        "Key Problems and Methods in {term}",
        "Corpus-Based Research on {term}",
        "Bibliometric Analysis of {term} Literature",
    ],
    "ja": [
        "{term}の最新研究動向",
        "異言語間における{term}の体系的レビュー",
        "{term}に関する実証研究",
        "{term}分野の重要課題と手法",
        "コーパス分析に基づく{term}研究",
        "{term}文献の計量書誌分析",
    ],
}

ABSTRACT_SENTENCES: Dict[str, List[str]] = {
    "zh": [
        "本文围绕{term}展开系统梳理，总结了近年的主要研究路径。",
        "研究团队在标题与摘要语料中多次标注{term}，并比较了不同语种文献的表述差异。",
        "{term}的核心概念、评价指标与典型应用场景在文中均有讨论。",
        "针对{term}相关查询，作者提出了词项匹配与跨语言翻译相结合的召回方案。",
        "实验表明，{term}主题文献在中文语料中的词频分布具有稳定特征。",
        "文章还讨论了{term}在跨语言索引重建后的检索表现变化。",
    ],
    "en": [
        "This paper reviews {term} and summarizes the main research paths in recent years.",
        "The authors annotate {term} repeatedly in title and abstract corpora and compare formulations across languages.",
        "Core concepts, evaluation metrics and typical applications of {term} are discussed.",
        "For queries about {term}, a recall scheme combining lexical matching and bilingual translation is proposed.",
        "Experiments show a stable term-frequency distribution for {term} documents.",
        "The paper also discusses retrieval behavior of {term} after a cross-lingual index rebuild.",
    ],
    "ja": [
        "本稿は{term}を体系的に整理し、近年の主要な研究アプローチをまとめる。",
        "著者らはタイトルと摘要コーパスで{term}を繰り返し注釈し、言語間の表現差を比較する。",
        "{term}の中核概念、評価指標、代表的な応用場面について論じる。",
        "{term}に関する検索クエリに対し、語彙一致と二言語翻訳を組み合わせたリコール方式を提案する。",
        "実験により、{term}関連文献の語頻度分布が安定していることを示す。",
        "本稿では{term}について、跨言語インデックス再構築後の検索挙動の変化も検討する。",
    ],
}

EMPHASIS_SENTENCES: Dict[str, List[str]] = {
    "zh": "{term}是本研究的核心对象，{term}相关结论可直接支持跨语言检索与缓存裁决。",
    "en": "The term {term} is the central object of this study, and findings about {term} support cross-lingual retrieval and cache adjudication.",
    "ja": "{term}は本研究の中心対象であり、{term}に関する知見は跨言語検索とキャッシュ判定に活用できる。",
}


def _dt(year: int, month: int, day: int, hour: int = 9, minute: int = 0) -> str:
    return datetime(year, month, day, hour, minute, tzinfo=CST).isoformat()


def build_document(
    *,
    doc_id: str,
    language: str,
    concept_key: str,
    term: str,
    version: int,
    seed: int,
    created_at: Optional[str] = None,
    updated_at: Optional[str] = None,
) -> Dict[str, Any]:
    """按文献号+版本派生确定性画像，构造一篇文献元数据。"""
    profile = random.Random(f"{seed}:doc:{doc_id}:v{version}")
    title_tpl = profile.choice(TITLE_TEMPLATES[language])
    title = title_tpl.format(term=term)
    sentence_count = profile.randint(3, 4)
    sentences = [profile.choice(ABSTRACT_SENTENCES[language]) for _ in range(sentence_count)]
    emphasis_count = profile.randint(1, 3) + (version - 1)  # 修订版本词频更高
    for _ in range(emphasis_count):
        sentences.append(EMPHASIS_SENTENCES[language].format(term=term))
    if language == "en":
        abstract = " ".join(sentence.format(term=term) for sentence in sentences)
    else:
        abstract = "".join(sentence.format(term=term) for sentence in sentences)
    doc: Dict[str, Any] = {
        "doc_id": doc_id,
        "language": language,
        "title": title,
        "abstract": abstract,
        "version": int(version),
        "concept": concept_key,
        "created_at": created_at or _dt(2025, 11, 1 + (len(doc_id) % 20), 9),
    }
    if updated_at:
        doc["updated_at"] = updated_at
    return doc


def _variant_raw(term: str, language: str, rng: random.Random) -> str:
    """生成一个规范化后仍等于 canonical term 的原始查询写法变体。"""
    latin = all(ord(ch) < 0x3000 or ch.isspace() for ch in term) and any(
        ch.isascii() and ch.isalpha() for ch in term
    )
    if language == "en" and latin:
        kind = rng.choice(
            ["plain", "wrap", "upper", "title", "fullwidth", "double_space", "tab_pad"]
        )
    else:
        kind = rng.choice(["plain", "wrap", "tab_pad", "wrap"])
    if kind == "plain":
        return term
    if kind == "wrap":
        return f"  {term}  "
    if kind == "tab_pad":
        return f"\t{term}\n"
    if kind == "upper":
        return term.upper()
    if kind == "title":
        return term.title()
    if kind == "fullwidth":
        return fullwidth_to_halfwidth_demo(term)
    if kind == "double_space":
        return term.replace(" ", "  ")
    return term


# 五个查询阶段的起始时刻与每槽间隔（秒），与事件时间严格错开。
PHASE_STARTS = [
    datetime(2026, 1, 10, 9, 0, tzinfo=CST),
    datetime(2026, 1, 10, 10, 5, tzinfo=CST),
    datetime(2026, 1, 10, 11, 5, tzinfo=CST),
    datetime(2026, 1, 10, 12, 5, tzinfo=CST),
    datetime(2026, 1, 10, 12, 40, tzinfo=CST),
]
PHASE_STEP_SECONDS = 150
PHASE_JITTER_MAX = 45


def _phase_intents(pairs: List[str], rng: random.Random) -> List[List[Dict[str, str]]]:
    """构造五个阶段的查询意图（语种对 + 概念键），保证事件失效范围可核对。"""
    old = CONCEPTS[:14]
    concept_by_key = {c["key"]: c for c in CONCEPTS}

    def intent(pair: str, concept_key: str) -> Dict[str, str]:
        src, tgt = pair.split("->")
        return {"src_lang": src, "tgt_lang": tgt, "concept": concept_key}

    phases: List[List[Dict[str, str]]] = [[] for _ in range(5)]

    # 阶段 0：14 条，覆盖全部 9 个语种对；前两条强制为 climate（EVT-002 目标）。
    for i, pair in enumerate(pairs):
        if i == 0:
            phases[0].append(intent(pair, "climate"))
        elif i == 1:
            phases[0].append(intent(pair, "climate"))
        else:
            phases[0].append(intent(pair, rng.choice(old)["key"]))
    while len(phases[0]) < 14:
        phases[0].append(intent(rng.choice(pairs), rng.choice(old)["key"]))

    # 阶段 1：10 条；前 4 条为 fusion 新概念（EVT-001 入库），后 6 条重复阶段0。
    for pair in ["zh->en", "en->zh", "zh->ja", "ja->zh"]:
        phases[1].append(intent(pair, "fusion"))
    for spec in phases[0][2:8]:
        phases[1].append(dict(spec))

    # 阶段 2：12 条；6 条围绕被修订的中文 climate 文献（EVT-002），
    # 其中 5 个受影响语种对各一条 + zh->en 重复一条；其余 6 条为不受影响的重复。
    climate_pairs = ["zh->en", "zh->ja", "zh->zh", "en->zh", "ja->zh", "zh->en"]
    for pair in climate_pairs:
        phases[2].append(intent(pair, "climate"))
    unaffected_pool = [
        spec for spec in phases[0] + phases[1]
        if spec["concept"] != "climate"
    ]
    rng.shuffle(unaffected_pool)
    for spec in unaffected_pool[:6]:
        phases[2].append(dict(spec))

    # 阶段 3：12 条，索引重建（EVT-003）之后，全部使用新版本键。
    for i in range(12):
        pair = pairs[i % len(pairs)]
        phases[3].append(intent(pair, rng.choice(old)["key"]))

    # 阶段 4：16 条；8 条重复阶段3意图（产生新版本命中），8 条随机新意图。
    for spec in phases[3][:8]:
        phases[4].append(dict(spec))
    while len(phases[4]) < 16:
        phases[4].append(intent(rng.choice(pairs), rng.choice(CONCEPTS)["key"]))

    assert sum(len(p) for p in phases) == 64
    return phases


def _build_queries(config: Dict[str, Any]) -> List[Dict[str, Any]]:
    seed = int(config["seed"])
    gen_cfg = config.get("generation", {})
    pairs = gen_cfg.get("pairs", LANGUAGES and [f"{a}->{b}" for a in LANGUAGES for b in LANGUAGES])
    rng = random.Random(seed)
    phases = _phase_intents(pairs, rng)
    concept_by_key = {c["key"]: c for c in CONCEPTS}

    queries: List[Dict[str, Any]] = []
    seq = 0
    for phase_index, phase in enumerate(phases):
        phase_rng = random.Random(f"{seed}:queries:phase{phase_index}")
        for slot, spec in enumerate(phase):
            seq += 1
            concept = concept_by_key[spec["concept"]]
            term = concept["terms"][spec["src_lang"]]
            raw = _variant_raw(term, spec["src_lang"], phase_rng)
            queried_at = (
                PHASE_STARTS[phase_index]
                + timedelta(seconds=slot * PHASE_STEP_SECONDS)
                + timedelta(seconds=phase_rng.randint(0, PHASE_JITTER_MAX))
            )
            queries.append({
                "query_id": f"Q-{seq:04d}",
                "seq": seq,
                "query_at": queried_at.isoformat(),
                "src_lang": spec["src_lang"],
                "tgt_lang": spec["tgt_lang"],
                "concept": spec["concept"],
                "raw_query": raw,
                "norm_query": normalize_query(raw),
            })
    return queries


def _build_followup_queries(config: Dict[str, Any]) -> List[Dict[str, Any]]:
    """重启/手工事件核对用定向查询：全部依赖 DOC-EN-QUANTUM-01。"""
    seed = int(config["seed"])
    specs = [
        ("Q-F01", "en", "zh", "quantum", " Quantum ", datetime(2026, 1, 10, 13, 20, tzinfo=CST)),
        ("Q-F02", "zh", "en", "quantum", " 量子 ", datetime(2026, 1, 10, 13, 21, tzinfo=CST)),
        ("Q-F03", "ja", "en", "quantum", "量子", datetime(2026, 1, 10, 13, 22, tzinfo=CST)),
        ("Q-F04", "en", "ja", "quantum", "QUANTUM", datetime(2026, 1, 10, 13, 23, tzinfo=CST)),
    ]
    queries = []
    for query_id, src, tgt, concept_key, raw, when in specs:
        concept = next(c for c in CONCEPTS if c["key"] == concept_key)
        queries.append({
            "query_id": query_id,
            "seq": int(query_id[2:]) if query_id[2:].isdigit() else 100,
            "query_at": when.isoformat(),
            "src_lang": src,
            "tgt_lang": tgt,
            "concept": concept_key,
            "raw_query": raw,
            "norm_query": normalize_query(raw),
            "followup": True,
        })
    return queries


def _build_documents(config: Dict[str, Any]) -> List[Dict[str, Any]]:
    seed = int(config["seed"])
    gen_cfg = config.get("generation", {})
    extra_total = int(gen_cfg.get("extra_docs_total", 6))
    rng = random.Random(f"{seed}:documents")
    documents: List[Dict[str, Any]] = []
    ordinal = 0
    for lang in LANGUAGES:
        for concept in CONCEPTS[:14]:  # fusion 由事件入库带入
            ordinal += 1
            doc_id = f"DOC-{lang.upper()}-{concept['key'].upper()}-01"
            created = _dt(2025, 10, 1 + ordinal % 27, 8 + ordinal % 10, (ordinal * 7) % 60)
            documents.append(build_document(
                doc_id=doc_id, language=lang, concept_key=concept["key"],
                term=concept["terms"][lang], version=1, seed=seed, created_at=created,
            ))
    # 追加少量同概念第二篇文献，制造同语种多候选与排序层次。
    extra_choices = rng.sample(
        [(lang, concept["key"]) for lang in LANGUAGES for concept in CONCEPTS[:14]],
        k=min(extra_total, 42),
    )
    for index, (lang, concept_key) in enumerate(extra_choices, start=2):
        concept = next(c for c in CONCEPTS if c["key"] == concept_key)
        ordinal += 1
        doc_id = f"DOC-{lang.upper()}-{concept_key.upper()}-02"
        created = _dt(2025, 11, 1 + ordinal % 27, 9, (ordinal * 11) % 60)
        documents.append(build_document(
            doc_id=doc_id, language=lang, concept_key=concept_key,
            term=concept["terms"][lang], version=1, seed=seed, created_at=created,
        ))
    documents.sort(key=lambda doc: doc["doc_id"])
    return documents


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _write_jsonl(path: Path, rows: List[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(row, ensure_ascii=False) for row in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _build_dictionaries(dict_dir: Path, seed: int) -> List[str]:
    dict_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for i, lang_a in enumerate(LANGUAGES):
        for lang_b in LANGUAGES[i + 1:]:
            path = dict_dir / f"dict_{lang_a}_{lang_b}.json"
            doc = {
                "dictionary_id": f"DICT-{lang_a.upper()}-{lang_b.upper()}",
                "seed": seed,
                "direction": "bidirectional",
                "languages": [lang_a, lang_b],
                "note": "本地双语词典；内核同时装载两个方向的规范化词映射。",
                "entries": [
                    {
                        "concept": concept["key"],
                        "terms": {
                            lang_a: concept["terms"][lang_a],
                            lang_b: concept["terms"][lang_b],
                        },
                    }
                    for concept in CONCEPTS
                ],
            }
            _write_json(path, doc)
            written.append(str(path))
    return written


def _build_events(config: Dict[str, Any]) -> Dict[str, Any]:
    seed = int(config["seed"])
    initial_index = config.get("index", {}).get("initial_version", "idx-v1-20260101")
    fusion_docs = [
        build_document(
            doc_id=f"DOC-{lang.upper()}-FUSION-01",
            language=lang, concept_key="fusion",
            term=next(c for c in CONCEPTS if c["key"] == "fusion")["terms"][lang],
            version=1, seed=seed,
            created_at=_dt(2026, 1, 10, 9, 40),
            updated_at=_dt(2026, 1, 10, 9, 55),
        )
        for lang in LANGUAGES
    ]
    climate_v2 = build_document(
        doc_id="DOC-ZH-CLIMATE-01", language="zh", concept_key="climate",
        term="气候", version=2, seed=seed,
        created_at=_dt(2025, 10, 2, 9),
        updated_at=_dt(2026, 1, 10, 10, 55),
    )
    events = [
        {
            "event_id": "EVT-20260110-001",
            "event_type": "document_ingest",
            "occurred_at": "2026-01-10T10:00:00+08:00",
            "reason": "核聚变主题三语文献入库（新增文献号，无既有缓存依赖）",
            "documents": fusion_docs,
        },
        {
            "event_id": "EVT-20260110-002",
            "event_type": "document_ingest",
            "occurred_at": "2026-01-10T11:00:00+08:00",
            "reason": "中文气候文献 DOC-ZH-CLIMATE-01 修订入库，版本 1 -> 2，摘要扩写、词频变化",
            "documents": [climate_v2],
        },
        {
            "event_id": "EVT-20260110-003",
            "event_type": "index_rebuild",
            "occurred_at": "2026-01-10T12:00:00+08:00",
            "reason": "跨语言规范化与双语词典更新后的全量索引重建",
            "from_index_version": initial_index,
            "to_index_version": "idx-v2-20260110",
            "index_name": "crosslingual-literature",
        },
    ]
    return {
        "format": "cache-freshness-events/v1",
        "seed": seed,
        "description": "确定性入库与索引重建事件时间线；按 occurred_at 与查询时刻交错回放。",
        "events": events,
    }


def _build_manual_events(config: Dict[str, Any]) -> Dict[str, Any]:
    """手工编辑的事件样例：刻意保留人工可读结构，供管理员核对失效范围。"""
    seed = int(config["seed"])
    quantum_v3 = build_document(
        doc_id="DOC-EN-QUANTUM-01", language="en", concept_key="quantum",
        term="quantum", version=3, seed=seed,
        created_at=_dt(2025, 10, 4, 9),
        updated_at=_dt(2026, 1, 10, 13, 20),
    )
    education_manual = build_document(
        doc_id="DOC-ZH-EDUCATION-MANUAL-01", language="zh", concept_key="education",
        term="教育", version=1, seed=seed,
        created_at=_dt(2026, 1, 10, 13, 25),
        updated_at=_dt(2026, 1, 10, 13, 29),
    )
    return {
        "_hand_edited": True,
        "_usage": (
            "手工编辑的事件样例：可直接修改 event_id / occurred_at / documents 中的 "
            "doc_id 与 version，然后运行 "
            "`python3 main.py --config config/kernel.json apply-events "
            "--events sample/events_manual.json` 核对精确失效范围。"
        ),
        "format": "cache-freshness-events/v1",
        "events": [
            {
                "event_id": "EVT-MANUAL-001",
                "event_type": "document_ingest",
                "occurred_at": "2026-01-10T13:25:00+08:00",
                "reason": "管理员手工触发：英文量子文献 DOC-EN-QUANTUM-01 修订至版本 3",
                "documents": [quantum_v3],
            },
            {
                "event_id": "EVT-MANUAL-002",
                "event_type": "document_ingest",
                "occurred_at": "2026-01-10T13:30:00+08:00",
                "reason": "管理员手工触发：新增中文教育文献 DOC-ZH-EDUCATION-MANUAL-01",
                "documents": [education_manual],
            },
        ],
    }


def generate_bundle(config: Dict[str, Any], force: bool = True) -> Dict[str, Any]:
    """生成整套样本；返回写入文件清单与计数。"""
    del force  # 生成器确定性且幂等，重复运行写出一致内容
    seed = int(config["seed"])
    sample_dir = path_of(config, "sample_dir")
    sample_dir.mkdir(parents=True, exist_ok=True)

    queries = _build_queries(config)
    followup = _build_followup_queries(config)
    documents = _build_documents(config)
    dict_files = _build_dictionaries(path_of(config, "dictionary_dir"), seed)
    events_doc = _build_events(config)
    manual_doc = _build_manual_events(config)

    queries_path = path_of(config, "queries")
    followup_path = path_of(config, "followup_queries")
    documents_path = path_of(config, "documents")
    events_path = path_of(config, "events")
    manual_path = path_of(config, "manual_events")

    _write_jsonl(queries_path, queries)
    _write_jsonl(followup_path, followup)
    _write_json(documents_path, {
        "format": "cache-freshness-documents/v1",
        "seed": seed,
        "count": len(documents),
        "documents": documents,
    })
    _write_json(events_path, events_doc)
    # 手工编辑事件样例是留给管理员核对失效范围的固定夹具：已存在时保留
    # 人工修改，生成器不覆盖；仅在全新样本目录中写入默认样例。
    manual_preserved = manual_path.is_file()
    if not manual_preserved:
        _write_json(manual_path, manual_doc)
    try:
        manual_count = len(json.loads(manual_path.read_text(encoding="utf-8")).get("events", []))
    except (json.JSONDecodeError, OSError):
        manual_count = len(manual_doc["events"])
    manifest = {
        "format": "cache-freshness-manifest/v1",
        "seed": seed,
        "generated_by": "cache_freshness.generator",
        "files": {
            "queries": str(queries_path),
            "followup_queries": str(followup_path),
            "documents": str(documents_path),
            "events": str(events_path),
            "manual_events": str(manual_path),
            "dictionaries": dict_files,
        },
        "counts": {
            "queries": len(queries),
            "followup_queries": len(followup),
            "documents": len(documents),
            "events": len(events_doc["events"]),
            "manual_events": manual_count,
            "dictionaries": len(dict_files),
            "concepts": len(CONCEPTS),
        },
        "manual_events_preserved": manual_preserved,
        "timeline": {
            "phase_starts": [dt.isoformat() for dt in PHASE_STARTS],
            "events": [
                {"event_id": e["event_id"], "occurred_at": e["occurred_at"],
                 "event_type": e["event_type"]}
                for e in events_doc["events"]
            ],
            "manual_events": [
                {"event_id": e["event_id"], "occurred_at": e["occurred_at"]}
                for e in manual_doc["events"]
            ],
        },
    }
    _write_json(sample_dir / "manifest.json", manifest)
    return manifest


def ensure_sample_bundle(config: Dict[str, Any]) -> Dict[str, Any]:
    """样本缺失时自动生成（“程序首次运行”语义）。"""
    manifest_path = path_of(config, "sample_dir") / "manifest.json"
    if manifest_path.is_file():
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    return generate_bundle(config)
