from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Any, Iterable


# A compact, dependency-free Traditional-to-Simplified mapping covering the
# characters commonly seen in Chinese research titles. Unknown characters are
# passed through unchanged.
_TRADITIONAL_SIMPLIFIED_PAIRS = (
    "並并 網网 穩稳 統统 標标 準准 軟软 結结 題题 報报 電电 發发 "
    "風风 儲储 氫氢 態态 調调 節节 證证 檔档 項项 專专 團团 隊队 "
    "試试 驗验 數数 據据 庫库 實实 時时 監监 測测 預预 鏈链 協协 "
    "議议 評评 優优 階阶 層层 類类 資资 補补 產产 業业 轉转 換换 "
    "適适 場场 應应 該该 這这 個个 與与 為为 來来 會会 學学 術术 "
    "樣样 機机 構构 製制 執执 運运 營营 體体 係系 關关 級级 綜综 "
    "認认 識识 別别 檢检 護护 衛卫 訊讯 號号 線线 壓压 溫温 濕湿 "
    "熱热 質质 濃浓 廢废 棄弃 處处 廠厂 區区 劃划 畫画 圖图 譜谱 "
    "觀观 點点 討讨 論论 導导 航航 藥药 劑剂 農农 漁渔 環环 財财 "
    "貿贸 輸输 鐵铁 橋桥 樑梁 壩坝 樓楼 門门 開开 閉闭 裝装 備备 "
    "儀仪 錶表 軸轴 齒齿 輪轮 盤盘 鋼钢 銅铜 鋁铝 礦矿 煉炼 燒烧 "
    "爐炉 鑄铸 鍛锻 塗涂 蝕蚀 纖纤 維维 紡纺 織织 紙纸 張张 膠胶 "
    "樹树 複复 納纳 頻频 帶带 寬宽 窄窄 濾滤 編编 碼码 縮缩 傳传 "
    "遲迟 虛虚 擬拟 雲云 隱隐 鑰钥 審审 決决 異异 說说 選选 聯联 "
    "國国 際际 變变 歸归 規规 範范 繁繁 簡简 間间 醫医 麼么 華华 "
    "東东 車车 馬马 鳥鸟 龍龙 鳳凤 軍军 戰战 爭争 勝胜 敗败 員员 "
    "組组 廣广 採采 購购 約约 進进 裡里 倉仓 氣气 洩泄 孿孪 遙遥 "
    "繪绘 覺觉 語语 聲声 違违 規规 適适 確确 認认 證证 實实 現现 "
    "處处 網网 絡络 邊边 緣缘 計计 雲云 隱隐 私私 審审 風风 險险 "
    "責责 任任 預预 測测 優优 化化 穩稳 健健 彈弹 性性 擴扩 展展 "
    "夠够 嗎吗 誰谁 聞闻 閱阅 讀读 寫写 說说 講讲 詳详 細细 總总 "
    "結结 續续 斷断 連连 順顺 序序 級级 別别 標标 籤签 識识 別别 "
    "雜杂 訊讯 噪噪 聲声 來来 源源 動动 觸触 發发 啟启 "
)


def _build_traditional_map() -> dict[str, str]:
    mapping: dict[str, str] = {}
    for token in _TRADITIONAL_SIMPLIFIED_PAIRS.split():
        if len(token) != 2:
            raise ValueError(f"invalid Traditional/Simplified pair: {token!r}")
        source, target = token[0], token[1]
        if source == target:
            continue
        mapping.setdefault(source, target)
    return mapping


TRADITIONAL_TO_SIMPLIFIED = _build_traditional_map()


def to_simplified(text: str) -> str:
    return "".join(TRADITIONAL_TO_SIMPLIFIED.get(char, char) for char in text)


def _is_cjk(char: str) -> bool:
    code = ord(char)
    return (
        0x3400 <= code <= 0x4DBF
        or 0x4E00 <= code <= 0x9FFF
        or 0xF900 <= code <= 0xFAFF
        or 0x20000 <= code <= 0x2FA1F
    )


def normalize_text(text: str) -> str:
    """Normalize width, Traditional forms, and English letter case."""
    normalized = unicodedata.normalize("NFKC", str(text or ""))
    normalized = to_simplified(normalized)
    return normalized.casefold()


def title_fragments(title: str) -> list[str]:
    """Split a mixed Chinese/English title into normalized fragments.

    Whitespace, punctuation, and symbols are separators. Adjacent Latin
    alphanumeric and CJK characters are also separated even when no explicit
    space exists, which handles titles such as ``Grid并网``.
    """
    normalized = normalize_text(title)
    fragments: list[str] = []
    buffer: list[str] = []
    buffer_kind: str | None = None

    def flush() -> None:
        nonlocal buffer, buffer_kind
        if buffer:
            fragments.append("".join(buffer))
            buffer = []
            buffer_kind = None

    for char in normalized:
        category = unicodedata.category(char)
        if category[0] in {"Z", "P", "S"}:
            flush()
            continue
        if not char.isalnum():
            flush()
            continue
        kind = "cjk" if _is_cjk(char) else "latin"
        if buffer_kind is not None and kind != buffer_kind:
            flush()
        buffer.append(char)
        buffer_kind = kind
    flush()
    return fragments


def normalize_skill_phrase(phrase: str) -> str:
    """Return a key suitable for exact alias and containment matching."""
    return "".join(title_fragments(phrase))


@dataclass(frozen=True)
class SkillFamily:
    family_id: str
    canonical: str
    aliases: tuple[str, ...] = ()
    superset_terms: tuple[str, ...] = ()

    @property
    def match_keys(self) -> tuple[str, ...]:
        return tuple(
            key
            for key in (
                normalize_skill_phrase(self.canonical),
                *(normalize_skill_phrase(alias) for alias in self.aliases),
                *(normalize_skill_phrase(term) for term in self.superset_terms),
            )
            if key
        )


class SkillLexicon:
    """Maps raw skill terms to canonical query skill families."""

    UNMAPPED_PREFIX = "__unmapped__:"

    def __init__(self, families: Iterable[SkillFamily]):
        self.families = tuple(families)
        self._family_by_id = {family.family_id: family for family in self.families}
        if len(self._family_by_id) != len(self.families):
            raise ValueError("skill family_id values must be unique")

        exact: dict[str, str] = {}
        for family in self.families:
            for key in family.match_keys:
                existing = exact.get(key)
                if existing and existing != family.family_id:
                    raise ValueError(
                        f"skill term {key!r} maps to both {existing!r} and "
                        f"{family.family_id!r}"
                    )
                exact[key] = family.family_id
        self._exact = exact
        self._containment_keys = sorted(
            ((key, family_id) for key, family_id in exact.items()),
            key=lambda item: (-len(item[0]), item[1], item[0]),
        )
        self.raw_to_family: dict[str, str] = {}
        self.unknown_terms: dict[str, str] = {}

    @classmethod
    def from_query(cls, query_intent: dict[str, Any]) -> "SkillLexicon":
        raw_families = query_intent.get("skill_terms", [])
        families: list[SkillFamily] = []
        for index, raw in enumerate(raw_families, start=1):
            if isinstance(raw, str):
                canonical = raw
                family_id = f"F{index:03d}"
                aliases: Iterable[str] = ()
                superset_terms: Iterable[str] = ()
            else:
                canonical = raw.get("canonical") or raw.get("label") or raw.get("name")
                if not canonical:
                    raise ValueError(f"skill term at index {index} lacks canonical")
                family_id = raw.get("family_id") or raw.get("id") or f"F{index:03d}"
                aliases = raw.get("aliases", ())
                superset_terms = raw.get(
                    "superset_terms",
                    raw.get("hypernym_terms", raw.get("broader_terms", ())),
                )
            families.append(
                SkillFamily(
                    family_id=str(family_id),
                    canonical=str(canonical),
                    aliases=tuple(str(alias) for alias in aliases or ()),
                    superset_terms=tuple(str(term) for term in superset_terms or ()),
                )
            )
        return cls(families)

    @property
    def query_family_ids(self) -> frozenset[str]:
        return frozenset(self._family_by_id)

    @property
    def family_descriptions(self) -> list[dict[str, Any]]:
        return [
            {
                "family_id": family.family_id,
                "canonical": family.canonical,
                "aliases": list(family.aliases),
                "superset_terms": list(family.superset_terms),
            }
            for family in self.families
        ]

    def map_term(self, raw_term: str) -> str | None:
        key = normalize_skill_phrase(raw_term)
        if not key:
            return None
        family_id = self._exact.get(key)
        if family_id is None:
            # A longer/specific term containing a declared alias is treated as
            # a superset variant and folded into that alias' family.
            for alias_key, candidate_family in self._containment_keys:
                if len(alias_key) >= 2 and alias_key in key:
                    family_id = candidate_family
                    break
        if family_id is None:
            family_id = f"{self.UNMAPPED_PREFIX}{key}"
            self.unknown_terms[key] = str(raw_term).strip()
        self.raw_to_family[str(raw_term)] = family_id
        return family_id

    def map_terms(self, raw_terms: Iterable[str]) -> tuple[str, ...]:
        families = {
            family_id
            for raw_term in raw_terms
            if (family_id := self.map_term(str(raw_term))) is not None
        }
        return tuple(sorted(families))
