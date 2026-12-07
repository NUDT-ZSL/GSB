"""纤维层级标签树、同义词归一表、牌号家族目录与文本抽取。

设计要点
--------
- 标签树为两级业务树：大类（如 ``CARBON`` 碳纤维）-> 牌号层级细类
  （如 ``CARBON_PAN_HS`` PAN 基高强碳纤维）。根节点 ``ROOT`` 仅表示
  “增强纤维”总根，不参与覆盖率统计。
- 同义词表同时覆盖中文词、英文词、品牌名与常见缩写；匹配采用最长优先的
  正则扫描，拉丁词面使用边界约束，避免 ``CF`` 之类缩写误伤。
- 牌号家族目录把牌号代号/品牌型号映射到家族与规范层级节点；牌号命中可在
  文本只写到大类（如仅出现“碳纤维 T700SC”）时把层级解析到细类。
- 抽取结果给出层级路径、命中原始词项、形态修饰、牌号代号、家族与未命中词；
  无法归一的材料返回 ``normalized=False`` 并给出待标注词项。

本模块只依赖标准库，保证抽取逻辑可被验收脚本独立对照。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

ROOT_ID = "ROOT"


@dataclass(frozen=True)
class Node:
    node_id: str
    name_zh: str
    name_en: str
    level: int  # 0=根, 1=大类, 2=牌号层级细类
    parent_id: Optional[str]
    synonyms: Tuple[str, ...] = ()


def _node(node_id: str, zh: str, en: str, level: int, parent: Optional[str],
          synonyms: Sequence[str] = ()) -> Node:
    return Node(node_id, zh, en, level, parent, tuple(synonyms))


# ---------------------------------------------------------------------------
# 层级标签树（内置规范节点；样本生成器的真值标签也使用同一套 node_id）
# ---------------------------------------------------------------------------
NODES: Dict[str, Node] = {
    ROOT_ID: _node(ROOT_ID, "增强纤维", "Reinforcement Fibers", 0, None,
                   ("增强纤维", "增强材料纤维", "reinforcement fiber",
                    "reinforcing fiber", "reinforcement fibres")),

    "CARBON": _node("CARBON", "碳纤维", "Carbon Fiber", 1, ROOT_ID, (
        "碳纤维", "炭纤维", "碳素纤维", "碳纖維", "碳纤维丝",
        "carbon fiber", "carbon fibre", "carbon fibers", "carbon fibres",
        "carbon", "CF",
        "PAN基碳纤维", "聚丙烯腈基碳纤维",
        "PAN-based carbon fiber", "PAN based carbon fiber", "PAN carbon fiber",
    )),
    "CARBON_PAN_HS": _node("CARBON_PAN_HS", "PAN基高强碳纤维",
                           "PAN-based High-Strength Carbon Fiber", 2, "CARBON", (
        "PAN基高强", "PAN基高强度", "聚丙烯腈基高强", "聚丙烯腈基高强度",
        "高强型碳纤维", "高强碳纤维", "高强度碳纤维",
        "high-strength carbon fiber", "high strength carbon fibre",
    )),
    "CARBON_PAN_HM": _node("CARBON_PAN_HM", "PAN基高模碳纤维",
                           "PAN-based High-Modulus Carbon Fiber", 2, "CARBON", (
        "PAN基高模", "聚丙烯腈基高模", "PAN基高模量", "高模型碳纤维",
        "高模碳纤维", "高模量碳纤维", "高模量碳丝",
        "high-modulus carbon fiber", "high modulus carbon fibre",
        "high modulus carbon", "HM carbon fiber",
    )),
    "CARBON_PAN_LT": _node("CARBON_PAN_LT", "PAN基大丝束碳纤维",
                           "PAN-based Large-Tow Carbon Fiber", 2, "CARBON", (
        "大丝束碳纤维", "大丝束", "大丝束碳", "large-tow carbon fiber",
        "large tow carbon fiber", "large tow carbon", "large-tow",
        "48K碳纤维", "50K碳纤维",
    )),
    "CARBON_PITCH": _node("CARBON_PITCH", "沥青基碳纤维",
                          "Pitch-based Carbon Fiber", 2, "CARBON", (
        "沥青基碳纤维", "沥青基", "沥青碳纤维", "煤沥青基碳纤维",
        "pitch-based carbon fiber", "pitch based carbon fiber",
        "pitch carbon fiber", "pitch-based carbon",
    )),

    "ARAMID": _node("ARAMID", "芳纶纤维", "Aramid Fiber", 1, ROOT_ID, (
        "芳纶纤维", "芳纶", "芳香族聚酰胺纤维", "芳香聚酰胺", "聚芳酰胺",
        "聚芳酰胺纤维", "芳族聚酰胺", "aramid fiber", "aramid fibre",
        "aramid fibers", "aramid", "aromatic polyamide",
        "凯夫拉", "凯芙拉", "Kevlar", "kevlar",
        "塔隆", "Twaron", "twaron", "泰普隆", "Taparan", "taparan",
        "诺梅克斯", "Nomex", "nomex",
    )),
    "ARAMID_PARA": _node("ARAMID_PARA", "对位芳纶",
                         "Para-aramid Fiber", 2, "ARAMID", (
        "对位芳纶", "对位芳纶纤维", "芳纶1414", "聚对苯二甲酰对苯二胺",
        "para-aramid", "p-aramid", "para aramid", "para-aramid fiber",
        "Kevlar fiber", "Kevlar aramid", "Twaron aramid",
    )),
    "ARAMID_META": _node("ARAMID_META", "间位芳纶",
                         "Meta-aramid Fiber", 2, "ARAMID", (
        "间位芳纶", "间位芳纶纤维", "芳纶1313", "聚间苯二甲酰间苯二胺",
        "meta-aramid", "m-aramid", "meta aramid", "meta-aramid fiber",
        "Nomex fiber", "Nomex aramid",
    )),

    "BASALT": _node("BASALT", "玄武岩纤维", "Basalt Fiber", 1, ROOT_ID, (
        "玄武岩纤维", "玄武岩", "玄武岩丝", "basalt fiber", "basalt fibre",
        "basalt fibers", "basalt", "BF", "basalt roving",
    )),
    "BASALT_CONT": _node("BASALT_CONT", "连续玄武岩纤维",
                         "Continuous Basalt Fiber", 2, "BASALT", (
        "连续玄武岩纤维", "连续玄武岩", "玄武岩连续纤维", "玄武岩连续长丝",
        "continuous basalt fiber", "continuous basalt",
        "basalt continuous filament", "BCF",
    )),
    "BASALT_CHOP": _node("BASALT_CHOP", "玄武岩短切纤维",
                         "Chopped Basalt Fiber", 2, "BASALT", (
        "玄武岩短切纤维", "玄武岩短切", "短切玄武岩纤维", "短切玄武岩",
        "玄武岩短纤维", "chopped basalt fiber", "chopped basalt",
        "basalt chopped strand", "chopped basalt strand",
    )),

    "UHMWPE": _node("UHMWPE", "超高分子量聚乙烯纤维",
                    "UHMWPE Fiber", 1, ROOT_ID, (
        "超高分子量聚乙烯纤维", "超高分子量聚乙烯", "超高分子量聚乙烯长丝",
        "高强聚乙烯纤维", "超高模量聚乙烯纤维",
        "UHMWPE纤维", "UHMWPE", "uhmwpe", "HPPE纤维", "HPPE", "HMPE",
        "high-performance polyethylene fiber",
        "high modulus polyethylene fiber",
        "Dyneema", "dyneema", "大力马", "迪尼玛", "戴尼马",
        "Spectra", "spectra", "光谱纤维",
    )),
    "UHMWPE_HM": _node("UHMWPE_HM", "高强高模超高分子量聚乙烯纤维",
                        "High-Strength High-Modulus UHMWPE", 2, "UHMWPE", (
        "高强高模聚乙烯纤维", "高强高模聚乙烯", "高强高模UHMWPE",
        "high-strength high-modulus polyethylene",
        "high strength high modulus UHMWPE",
        "Dyneema SK", "Dyneema fiber", "Spectra fiber",
    )),

    "GLASS": _node("GLASS", "玻璃纤维", "Glass Fiber", 1, ROOT_ID, (
        "玻璃纤维", "玻璃纖維", "玻纤", "玻璃丝", "玻璃纤维纱",
        "glass fiber", "glass fibre", "glass fibers", "fiberglass",
        "fibreglass", "glass", "GF",
    )),
    "GLASS_E": _node("GLASS_E", "无碱E玻璃纤维", "E-Glass Fiber", 2, "GLASS", (
        "无碱玻璃纤维", "无碱玻纤", "无碱E玻璃", "E玻璃纤维", "E玻璃",
        "E-glass fiber", "E-glass", "E glass fiber", "ECR玻璃",
        "ECR-glass", "ECR glass", "alkali-free glass fiber",
    )),
    "GLASS_S": _node("GLASS_S", "高强S玻璃纤维", "S-Glass Fiber", 2, "GLASS", (
        "高强玻璃纤维", "高强玻纤", "S玻璃纤维", "S玻璃", "S-2玻璃",
        "S2玻璃", "S-glass fiber", "S-glass", "S2-glass", "S glass",
        "high-strength glass fiber",
    )),
    "GLASS_C": _node("GLASS_C", "中碱C玻璃纤维", "C-Glass Fiber", 2, "GLASS", (
        "中碱玻璃纤维", "中碱玻纤", "C玻璃纤维", "C玻璃", "C-glass",
        "C glass fiber", "C glass", "alkali-containing glass fiber",
    )),

    "PBO": _node("PBO", "聚对苯撑苯并二噁唑纤维", "PBO Fiber", 1, ROOT_ID, (
        "聚对苯撑苯并二噁唑", "聚对亚苯基苯并二恶唑", "PBO纤维", "PBO",
        "pbo fiber", "poly-p-phenylene benzobisoxazole", "Zylon", "zylon",
        "柴隆",
    )),
    "PBO_HM": _node("PBO_HM", "高模PBO纤维", "High-Modulus PBO", 2, "PBO", (
        "高模PBO", "高模PBO纤维", "Zylon AS", "Zylon HM",
        "Zylon high modulus", "high-modulus PBO fiber",
    )),
}


# 树的规范遍历顺序（根 -> 大类 -> 细类），用于覆盖率曲线与快照排序
TREE_ORDER: List[str] = [
    ROOT_ID,
    "CARBON", "CARBON_PAN_HS", "CARBON_PAN_HM", "CARBON_PAN_LT", "CARBON_PITCH",
    "ARAMID", "ARAMID_PARA", "ARAMID_META",
    "BASALT", "BASALT_CONT", "BASALT_CHOP",
    "UHMWPE", "UHMWPE_HM",
    "GLASS", "GLASS_E", "GLASS_S", "GLASS_C",
    "PBO", "PBO_HM",
]

TOP_NODES: List[str] = [nid for nid in TREE_ORDER if NODES[nid].level == 1]
LEAF_NODES: List[str] = [nid for nid in TREE_ORDER if NODES[nid].level == 2]


def path_of(node_id: str) -> List[Node]:
    """返回从根之后到指定节点的规范路径节点列表。"""
    if node_id not in NODES:
        return []
    chain: List[Node] = []
    cur: Optional[str] = node_id
    while cur and cur != ROOT_ID:
        chain.append(NODES[cur])
        cur = NODES[cur].parent_id
    return list(reversed(chain))


def path_ids(node_id: str) -> List[str]:
    return [n.node_id for n in path_of(node_id)]


def subtree_leaf_ids(node_id: str) -> List[str]:
    """返回某节点子树内全部细类节点（节点本身为细类时返回自身）。"""
    node = NODES[node_id]
    if node.level == 2:
        return [node_id]
    return [nid for nid in LEAF_NODES if NODES[nid].parent_id == node_id]


# ---------------------------------------------------------------------------
# 牌号家族目录：牌号正则 -> 家族 + 规范层级细类
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class GradeFamily:
    family_id: str
    family_name_zh: str
    node_id: str
    patterns: Tuple[str, ...]


GRADE_FAMILIES: Tuple[GradeFamily, ...] = (
    GradeFamily("F_TORAY_T300", "东丽 T300 系高强碳纤维", "CARBON_PAN_HS", (
        r"T300[A-Z]?-\d+K", r"T300[A-Z]?(?![0-9])", r"东丽\s*T300",
        r"Toray\s*T300",
    )),
    GradeFamily("F_TORAY_T700", "东丽 T700 系高强碳纤维", "CARBON_PAN_HS", (
        r"T700[A-Z]{0,2}-\d+K", r"T700[A-Z]{0,2}(?![0-9S])",
        r"东丽\s*T700(?!S)", r"Toray\s*T700(?!S)",
    )),
    GradeFamily("F_TORAY_T800_T1100", "东丽 T800/T1000/T1100 超高强碳纤维",
                "CARBON_PAN_HS", (
        r"T800[A-Z]?-\d+K", r"T800[A-Z]?", r"T1000[A-Z]?", r"T1100[A-Z]?",
        r"东丽\s*T(?:800|1000|1100)",
    )),
    GradeFamily("F_HEXCEL_IM", "赫氏 IM 系高强碳纤维", "CARBON_PAN_HS", (
        r"IM\s?7(?:-\d+)?", r"IM\s?9(?:-\d+)?", r"Hexcel\s*IM", r"赫氏\s*IM",
    )),
    GradeFamily("F_ZHONGfu_SYT", "中复神鹰 SYT 系高强碳纤维", "CARBON_PAN_HS", (
        r"SYT\d+[A-Z]?", r"中复神鹰", r"神鹰\s*SYT",
    )),
    GradeFamily("F_TORAY_MJ", "东丽 M 系高模碳纤维", "CARBON_PAN_HM", (
        r"M40J(?:-\d+K)?", r"M55J(?:-\d+K)?", r"M60J(?:-\d+K)?",
        r"东丽\s*M[0-9]{2}J", r"Toray\s*M[0-9]{2}J",
    )),
    GradeFamily("F_MITSUBISHI_HR", "三菱人造丝 HR 高模碳纤维", "CARBON_PAN_HM", (
        r"HR\d{2,3}", r"三菱\s*HR", r"Mitsubishi\s*HR",
    )),
    GradeFamily("F_TORAY_LARGETOW", "东丽 T700S 大丝束碳纤维", "CARBON_PAN_LT", (
        r"T700S[-—]?\s*(?:48|50)\s?K", r"T700S", r"48\s?K\s*大丝束",
        r"50\s?K\s*大丝束", r"大丝束\s*(?:T700S|48K|50K)",
    )),
    GradeFamily("F_DOWAKSA_LT", "Dowaksa/国产大丝束碳纤维", "CARBON_PAN_LT", (
        r"A\s?42\s?[-—]?\s?(?:24|48|50)\s?K",
        r"DT?\s?[0-9]{3}\s?[-—]?\s?(?:25|48|50)K",
        r"大丝束\s*[A-Z]?\d{3}",
    )),
    GradeFamily("F_CYTEC_PITCH", "沥青基高模碳纤维", "CARBON_PITCH", (
        r"P-?25", r"P-?55", r"K-?13C?\d*", r"Thornel", r"Cytec\s*Pitch",
        r"沥青基\s*[A-Z]?\d{2,3}",
    )),
    GradeFamily("F_DUPONT_KEVLAR", "杜邦 Kevlar 对位芳纶", "ARAMID_PARA", (
        r"Kevlar\s?29", r"Kevlar\s?49", r"Kevlar\s?129", r"Kevlar\s?AP",
        r"凯夫拉\s?\d{2,3}", r"凯芙拉\s?\d{2,3}",
    )),
    GradeFamily("F_TEIJIN_TWARON", "帝人 Twaron/Taparan 对位芳纶", "ARAMID_PARA", (
        r"Twaron\s?\d{3,4}", r"Twaron\s?1000", r"Taparan\s?\d{3,4}",
        r"泰普隆\s?\d{3,4}", r"Teijin\s*(?:Twaron|Taparan)",
    )),
    GradeFamily("F_DUPONT_NOMEX", "杜邦 Nomex 间位芳纶", "ARAMID_META", (
        r"Nomex\s?T?\d{3}", r"诺梅克斯\s?\d{3}",
        r"Nomex\s*芳纶",
    )),
    GradeFamily("F_CN_META1313", "国产芳纶1313 间位芳纶", "ARAMID_META", (
        r"芳纶\s?1313", r"Aramid\s?1313", r"国产\s*1313",
    )),
    GradeFamily("F_BASALT_BCF", "连续玄武岩 BCF 系列", "BASALT_CONT", (
        r"BCF[-\s]?\d{1,3}", r"Basalt\s?[A-Z]?\d{2,3}", r"玄武岩\s?BCF",
        r"BAS[-\s]?\d{2,3}", r"BF[-\s]?\d{3,4}",
        r"玄武岩连续纤维\s*[A-Z]?\d{2,4}",
    )),
    GradeFamily("F_BASALT_CHOP", "玄武岩短切系列", "BASALT_CHOP", (
        r"玄武岩短切\s*\d{1,2}\s?mm", r"Basalt\s*Chopped\s*\d+",
        r"BSC[-\s]?\d+",
    )),
    GradeFamily("F_DSM_DYNEEMA", "DSM Dyneema 超高分子量聚乙烯", "UHMWPE_HM", (
        r"Dyneema\s?SK\s?\d{2}", r"SK\s?60", r"SK\s?75", r"SK\s?78",
        r"大力马\s*SK\s?\d{2}", r"迪尼玛\s*SK\s?\d{2}",
    )),
    GradeFamily("F_HONEYWELL_SPECTRA", "Honeywell Spectra 超高分子量聚乙烯",
                "UHMWPE_HM", (
        r"Spectra\s?\d{3,4}", r"Spectra\s?\w?\d{3}",
    )),
    GradeFamily("F_CPIC_EGLASS", "中国巨石/CPIC 无碱 E 玻璃", "GLASS_E", (
        r"ECR\s?[A-Z]?\d{0,3}", r"E-?glass\s?[A-Z]?\d{0,3}",
        r"ER\s?\d{2,4}", r"巨石\s*E", r"CPIC", r"无碱\s*ER\s?\d+",
        r"E\s?\d{1,2}(?:[-—]\d{1,4})?",
    )),
    GradeFamily("F_AGY_SGLASS", "AGY S-2 高强玻璃", "GLASS_S", (
        r"S-?2[- ]?Glass", r"S2[- ]?Glass", r"S-?glass", r"AGY",
        r"S\s?\d{1,2}(?!\d)",
    )),
    GradeFamily("F_CGLASS", "中碱 C 玻璃纤维", "GLASS_C", (
        r"C-?glass\s?[A-Z]?\d{0,3}", r"C玻璃\s*\d{0,3}", r"中碱\s*[A-Z]?\d{0,3}",
    )),
    GradeFamily("F_TOYOBO_ZYLON", "东洋纺 Zylon PBO", "PBO_HM", (
        r"Zylon\s?(?:AS|HM)", r"Zylon",
        r"东洋纺\s*Zylon",
    )),
)

FAMILY_BY_ID: Dict[str, GradeFamily] = {f.family_id: f for f in GRADE_FAMILIES}

# 通用牌号代号（用于发现“存在牌号但无法归一”的输入）。
GENERIC_GRADE_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    r"[A-Za-z]{1,5}[-]?\d{2,4}[A-Za-z0-9-]*"
    r"|SYT\d+[A-Z]?"
    r"|Kevlar\s?\d{2,3}"
    r"|Nomex\s?T?\d{3}"
    r")(?![A-Za-z0-9])"
)
# 丝束规格 3K/12K/48K/50K（形态修饰，不是牌号家族）
TOW_SIZE_RE = re.compile(r"(?<![\d.])(\d{1,3})\s?[Kk](?![A-Za-z])")
# 线密度规格
TEX_RE = re.compile(r"(\d{2,5})\s?tex", re.IGNORECASE)
DENIER_RE = re.compile(r"(\d{2,5})\s?[Dd](?![A-Za-z])")


# ---------------------------------------------------------------------------
# 形态修饰词典：规范码 -> 中文标签 -> 命中面
# ---------------------------------------------------------------------------
FORM_MODIFIERS: Tuple[Tuple[str, str, Tuple[str, ...]], ...] = (
    ("continuous_filament", "连续长丝", (
        "连续长丝", "连续纤维", "连续丝", "连续性长丝",
        "continuous filament", "continuous fiber", "continuous fibre",
        "continuous roving",
    )),
    ("chopped", "短切", (
        "短切", "短纤维", "切断纤维", "chopped", "chopped strand",
        "staple fiber", "staple fibre",
    )),
    ("filament", "长丝", ("长丝", "filament", "filaments")),
    ("roving", "粗纱/无捻粗纱", ("粗纱", "无捻粗纱", "roving", "rovings")),
    ("yarn", "纱线", ("纱线", "纱", "yarn", "yarns", "纱管")),
    ("fabric", "织物/布", (
        "织物", "织造布", "织布", "玻纤布", "纤维布", "布", "编织物",
        "平纹", "斜纹", "缎纹", "woven fabric", "fabric", "cloth",
        "plain weave", "twill", "satin",
    )),
    ("mat", "毡", ("短切毡", "毡", "mat", "chopped strand mat", "CSM")),
    ("prepreg", "预浸料", ("预浸料", "预浸布", "prepreg", "pre-impregnated")),
    ("unidirectional", "单向", ("单向", "单向布", "UD", "unidirectional",
                                "uni-directional")),
    ("powder", "粉末", ("粉末", "粉", "powder", "powdered")),
    ("pulp", "浆/纸", ("浆", "纸", "pulp", "paper", "wet-laid")),
)
FORM_BY_CODE: Dict[str, str] = {code: zh for code, zh, _ in FORM_MODIFIERS}


@dataclass
class Hit:
    raw: str
    canonical: str
    kind: str
    node_id: Optional[str] = None
    family_id: Optional[str] = None
    span: Tuple[int, int] = (0, 0)


@dataclass
class ExtractionResult:
    material_id: str
    text: str
    path: List[Dict[str, str]] = field(default_factory=list)
    path_ids: List[str] = field(default_factory=list)
    top_node_id: Optional[str] = None
    leaf_node_id: Optional[str] = None
    family_id: Optional[str] = None
    family_name_zh: Optional[str] = None
    grade_codes: List[str] = field(default_factory=list)
    form_modifiers: List[Dict[str, str]] = field(default_factory=list)
    hits: List[Dict[str, object]] = field(default_factory=list)
    hit_terms: List[str] = field(default_factory=list)
    unmatched_terms: List[str] = field(default_factory=list)
    normalized: bool = False
    grade_resolved: bool = False
    pending_annotation: bool = True

    def to_dict(self) -> Dict[str, object]:
        return {
            "material_id": self.material_id,
            "path": self.path,
            "path_ids": self.path_ids,
            "top_node_id": self.top_node_id,
            "leaf_node_id": self.leaf_node_id,
            "family_id": self.family_id,
            "family_name_zh": self.family_name_zh,
            "grade_codes": self.grade_codes,
            "form_modifiers": self.form_modifiers,
            "hits": self.hits,
            "hit_terms": self.hit_terms,
            "unmatched_terms": self.unmatched_terms,
            "normalized": self.normalized,
            "grade_resolved": self.grade_resolved,
            "pending_annotation": self.pending_annotation,
        }


# ---------------------------------------------------------------------------
# 正则构建与扫描
# ---------------------------------------------------------------------------
def _is_latin_surface(surface: str) -> bool:
    return bool(re.search(r"[A-Za-z]", surface)) and not re.search(r"[一-鿿]", surface)


def _build_surface_patterns():
    """返回 (编译正则, 规范目标, 类型, node_id) 列表，按面长度降序。"""
    entries: List[Tuple[str, str, str, Optional[str]]] = []
    for node in NODES.values():
        for surface in node.synonyms:
            entries.append((surface, node.node_id, "fiber", node.node_id))
    for code, _zh, surfaces in FORM_MODIFIERS:
        for surface in surfaces:
            entries.append((surface, code, "form", None))

    entries.sort(key=lambda e: len(e[0]), reverse=True)
    patterns = []
    for surface, target, kind, node_id in entries:
        literal = re.escape(surface)
        if _is_latin_surface(surface):
            pattern = re.compile(r"(?<![A-Za-z0-9])" + literal + r"(?![A-Za-z0-9])",
                                 re.IGNORECASE)
        else:
            pattern = re.compile(literal, re.IGNORECASE)
        patterns.append((pattern, target, kind, node_id))
    return patterns


SURFACE_PATTERNS = _build_surface_patterns()

FAMILY_PATTERNS: List[Tuple[GradeFamily, re.Pattern[str]]] = [
    (fam, re.compile("|".join(f"(?:{p})" for p in fam.patterns), re.IGNORECASE))
    for fam in GRADE_FAMILIES
]

_CJK_RUN_RE = re.compile(r"[一-鿿]+")
_LATIN_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9\-]*")


def _residual_terms(text: str, covered: Sequence[Tuple[int, int]]) -> List[str]:
    """抽取未被任何命中覆盖的中文片段与拉丁/数字词元，作为未命中词候选。"""
    def is_covered(pos: int) -> bool:
        return any(a <= pos < b for a, b in covered)

    residuals: List[str] = []
    for match in _CJK_RUN_RE.finditer(text):
        seg = match.group(0)
        start = match.start()
        cur: List[str] = []
        for offset, ch in enumerate(seg):
            pos = start + offset
            if is_covered(pos):
                if cur:
                    residuals.append("".join(cur))
                    cur = []
            else:
                cur.append(ch)
        if cur:
            residuals.append("".join(cur))
    for match in _LATIN_TOKEN_RE.finditer(text):
        if not is_covered(match.start()) and not is_covered(match.end() - 1):
            token = match.group(0)
            if len(token) >= 2 and not token.isdigit():
                residuals.append(token)
    seen: set[str] = set()
    out: List[str] = []
    for term in residuals:
        term = term.strip("-— ")
        if len(term) < 2:
            continue
        if term not in seen:
            seen.add(term)
            out.append(term)
    return out


def extract_material(material_id: str, text: str) -> ExtractionResult:
    """从合并文本抽取纤维种类、牌号与形态修饰并归一到标签树。"""
    result = ExtractionResult(material_id=material_id, text=text or "")
    if not text or not text.strip():
        return result

    hits: List[Hit] = []
    occupied: List[Tuple[int, int]] = []

    def overlaps(span: Tuple[int, int]) -> bool:
        return any(not (span[1] <= a or span[0] >= b) for a, b in occupied)

    # 1) 同义词/形态最长匹配扫描
    for pattern, target, kind, node_id in SURFACE_PATTERNS:
        for match in pattern.finditer(text):
            span = (match.start(), match.end())
            if overlaps(span):
                continue
            raw = match.group(0)
            if kind == "fiber":
                hits.append(Hit(raw=raw, canonical=target, kind="fiber",
                                node_id=node_id, span=span))
            else:
                hits.append(Hit(raw=raw, canonical=target, kind="form",
                                span=span))
            occupied.append(span)

    # 2) 牌号家族匹配。多个家族命中时：优先跨度最长（最具体型号），
    #    跨度相同则优先规范节点与文本纤维词最深节点一致的家族
    #    （例如 T700S-48K 同时命中 T700 与大丝束家族时裁决为大丝束）。
    # 文本纤维词对各细类节点的证据投票（同一词在多字段重复出现计多次）。
    fiber_leaf_votes: Dict[str, int] = {}
    for hit in hits:
        if hit.kind == "fiber" and hit.node_id and NODES[hit.node_id].level == 2:
            fiber_leaf_votes[hit.node_id] = fiber_leaf_votes.get(hit.node_id, 0) + 1
    fiber_preferred_leaf: Optional[str] = None
    if fiber_leaf_votes:
        fiber_preferred_leaf = max(
            fiber_leaf_votes,
            key=lambda nid: (fiber_leaf_votes[nid], -TREE_ORDER.index(nid)),
        )

    family_matches: List[Tuple[int, int, GradeFamily, str]] = []
    for fam, pattern in FAMILY_PATTERNS:
        for match in pattern.finditer(text):
            family_matches.append((match.start(), match.end(), fam, match.group(0)))

    def _family_rank(item: Tuple[int, int, GradeFamily, str]):
        a, b, fam, _raw = item
        agrees = 0 if (fiber_preferred_leaf is not None
                       and fam.node_id == fiber_preferred_leaf) else 1
        return (-(b - a), agrees, a)

    family_matches.sort(key=_family_rank)
    chosen_family: Optional[GradeFamily] = None
    if family_matches:
        _a, _b, chosen_family, raw_grade = family_matches[0]
        hits.append(Hit(raw=raw_grade.strip(), canonical=chosen_family.family_id,
                        kind="grade_family", family_id=chosen_family.family_id,
                        node_id=chosen_family.node_id, span=(_a, _b)))
        occupied.append((_a, _b))
        result.grade_codes.append(raw_grade.strip())

    # 3) 通用牌号代号（未归一）与规格修饰
    family_spans = [(a, b) for a, b, _fam, _raw in family_matches]
    for match in GENERIC_GRADE_RE.finditer(text):
        span = (match.start(), match.end())
        if overlaps(span) or any(
                not (span[1] <= a or span[0] >= b) for a, b in family_spans):
            continue
        raw = match.group(0).strip()
        hits.append(Hit(raw=raw, canonical="UNRESOLVED_GRADE",
                        kind="grade_unknown", span=span))
        occupied.append(span)
        result.grade_codes.append(raw)

    for regex, code, label in (
        (TOW_SIZE_RE, "tow_size", "丝束规格"),
        (TEX_RE, "tex", "线密度"),
        (DENIER_RE, "denier", "旦数"),
    ):
        for match in regex.finditer(text):
            span = (match.start(), match.end())
            if overlaps(span):
                continue
            value = match.group(1)
            canonical = f"{code}_{value}"
            hits.append(Hit(raw=match.group(0), canonical=canonical,
                            kind="spec", span=span))
            occupied.append(span)
            result.form_modifiers.append({
                "code": canonical, "label": label, "raw": match.group(0),
                "value": value,
            })

    # 4) 形态修饰汇总（去重）
    seen_forms: set[str] = set()
    for hit in hits:
        if hit.kind == "form" and hit.canonical not in seen_forms:
            seen_forms.add(hit.canonical)
            result.form_modifiers.append({
                "code": hit.canonical,
                "label": FORM_BY_CODE.get(hit.canonical, hit.canonical),
                "raw": hit.raw,
            })

    if chosen_family is not None:
        result.family_id = chosen_family.family_id
        result.family_name_zh = chosen_family.family_name_zh
        result.grade_resolved = True

    # 5) 层级节点裁决（加权证据投票）：
    #    - 细类纤维词每命中一次投 1.0；大类词（如裸“碳纤维”）投 0.25；
    #    - 牌号家族是“牌号 -> 家族 -> 规范层级”的强先验，给其规范细类 +3.0，
    #      使沥青基文本中“高模碳纤维”这类描述性词不会盖过“沥青基/P-55”真值；
    #    - 平局依次按层级更深、标签树规范顺序裁决，保证确定性。
    node_votes: Dict[str, float] = {}
    for hit in hits:
        if hit.kind == "fiber" and hit.node_id:
            weight = 1.0 if NODES[hit.node_id].level == 2 else 0.25
            node_votes[hit.node_id] = node_votes.get(hit.node_id, 0.0) + weight
    if chosen_family is not None:
        fam_node = chosen_family.node_id
        node_votes[fam_node] = node_votes.get(fam_node, 0.0) + 3.0

    resolved_node: Optional[str] = None
    if node_votes:
        resolved_node = max(
            node_votes,
            key=lambda nid: (node_votes[nid], NODES[nid].level,
                             -TREE_ORDER.index(nid)),
        )

    if resolved_node is not None:
        if NODES[resolved_node].level == 2:
            result.leaf_node_id = resolved_node
            result.top_node_id = NODES[resolved_node].parent_id
        else:
            result.leaf_node_id = None
            result.top_node_id = resolved_node
        result.path_ids = path_ids(resolved_node)
        result.path = [
            {"node_id": n.node_id, "name_zh": n.name_zh,
             "name_en": n.name_en, "level": n.level}
            for n in path_of(resolved_node)
        ]
        result.normalized = True
        result.pending_annotation = False

    # 6) 命中原始词项（去重保序）
    seen_terms: set[str] = set()
    for hit in hits:
        if hit.raw and hit.raw not in seen_terms:
            seen_terms.add(hit.raw)
            result.hit_terms.append(hit.raw)
        result.hits.append({
            "raw": hit.raw,
            "canonical": hit.canonical,
            "kind": hit.kind,
            "node_id": hit.node_id,
            "family_id": hit.family_id,
        })

    # 7) 未命中词：仅在未归一或牌号未归一时有业务意义
    if not result.normalized or not result.grade_resolved:
        result.unmatched_terms = _residual_terms(text, occupied)
        unknown_grades = [h.raw for h in hits if h.kind == "grade_unknown"]
        for grade in unknown_grades:
            if grade not in result.unmatched_terms:
                result.unmatched_terms.insert(0, grade)
    return result


def normalize_manual_label(label: Optional[str]) -> Optional[str]:
    """把人工标注标签（node_id 或中文名）归一为 node_id；非法返回 None。"""
    if label is None:
        return None
    if not isinstance(label, str):
        return None
    key = label.strip()
    if not key:
        return None
    if key in NODES:
        return key
    for node in NODES.values():
        if node.name_zh == key or node.name_en.lower() == key.lower():
            return node.node_id
        if key in node.synonyms:
            return node.node_id
    return None


def dump_taxonomy() -> Dict[str, object]:
    """供样本生成器写出 taxonomy.json 的序列化结构。"""
    return {
        "root_id": ROOT_ID,
        "tree_order": TREE_ORDER,
        "nodes": [
            {
                "node_id": n.node_id,
                "name_zh": n.name_zh,
                "name_en": n.name_en,
                "level": n.level,
                "parent_id": n.parent_id,
                "synonyms": list(n.synonyms),
            }
            for n in (NODES[nid] for nid in TREE_ORDER)
        ],
        "grade_families": [
            {
                "family_id": f.family_id,
                "family_name_zh": f.family_name_zh,
                "node_id": f.node_id,
                "patterns": list(f.patterns),
            }
            for f in GRADE_FAMILIES
        ],
        "form_modifiers": [
            {"code": code, "label_zh": zh, "surfaces": list(surfaces)}
            for code, zh, surfaces in FORM_MODIFIERS
        ],
    }
