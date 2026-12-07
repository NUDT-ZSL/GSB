"""固定种子样本生成器（可直接重复运行，无需外部服务）。

写入 ``data/`` 目录的本地文件：

- ``taxonomy.json``          内置层级标签树 / 同义词 / 牌号家族目录快照
- ``query_intents.json``     查询意图及其人工构造目标向量
- ``materials.json``         新入库纤维材料（文本三字段 + 人工标签 + 内嵌真值）
- ``similarity_vectors.json`` 人工构造的跨模态相似度向量（材料维度向量）
- ``history_materials.json`` 同家族历史材料（用于牌号家族先验分布）
- ``edge_cases.json``        异常输入样本（空文本 / 牌号不可归一 / 标签缺失非法）
- ``batch_scenarios.json``   主投放、紧预算边界、零负预算、异常混批场景
- ``manifest.json``          种子、常量与文件清单（复现核对入口）

所有随机数均来自 ``numpy.random.default_rng(seed)`` 的独立流，重复运行
产出的业务数据完全一致（manifest 不写时间戳）。
"""

from __future__ import annotations

import json
import os
from typing import Dict, List, Optional, Tuple

import numpy as np

from .scoring import DIMENSIONS, DIM_LABELS_ZH, DIM_WEIGHTS, PRIOR_ALPHA, \
    SIM_WEIGHT, PRIOR_WEIGHT, SCORE_ENTRY_GATE, UCB_C, GAP_LAMBDA, \
    SATURATION_PULLS, MIN_UNCOVERED_STREAK
from .taxonomy import NODES, LEAF_NODES, path_ids, dump_taxonomy

DEFAULT_SEED = 20261208

# 各规范细类的人工构造画像（跨模态维度取值 [0,1]，顺序同 DIMENSIONS）。
# 画像只用于生成“人工构造向量”的真值中心，叠加固定种子噪声后写入文件。
NODE_PROFILES: Dict[str, List[float]] = {
    "CARBON_PAN_HS":    [0.92, 0.72, 0.85, 0.80, 0.55, 0.45],
    "CARBON_PAN_HM":    [0.78, 0.97, 0.90, 0.85, 0.45, 0.20],
    "CARBON_PAN_LT":    [0.85, 0.68, 0.80, 0.75, 0.60, 0.75],
    "CARBON_PITCH":     [0.70, 0.95, 0.88, 0.95, 0.40, 0.25],
    "ARAMID_PARA":      [0.88, 0.80, 0.92, 0.70, 0.90, 0.50],
    "ARAMID_META":      [0.55, 0.45, 0.80, 0.95, 0.85, 0.60],
    "BASALT_CONT":      [0.72, 0.62, 0.70, 0.90, 0.70, 0.85],
    "BASALT_CHOP":      [0.55, 0.50, 0.60, 0.85, 0.60, 0.95],
    "UHMWPE_HM":        [0.95, 0.82, 0.99, 0.35, 0.95, 0.35],
    "GLASS_E":          [0.55, 0.35, 0.55, 0.70, 0.55, 0.95],
    "GLASS_S":          [0.70, 0.55, 0.60, 0.75, 0.65, 0.70],
    "GLASS_C":          [0.30, 0.18, 0.38, 0.55, 0.38, 0.92],
    "PBO_HM":           [0.93, 0.92, 0.90, 0.90, 0.80, 0.15],
}

QUERY_INTENTS: List[dict] = [
    {
        "query_id": "Q_AERO_HS",
        "title_zh": "航空航天高强高模碳纤维综合选材",
        "text": "航空航天主承力结构用增强纤维，要求拉伸强度、模量、轻量化与耐温均衡",
        "target_vector": [0.95, 0.95, 0.90, 0.85, 0.60, 0.35],
    },
    {
        "query_id": "Q_PROT_ARAMID",
        "title_zh": "防弹防护用高韧性对位芳纶",
        "text": "防弹衣与装甲防护用纤维，强调强度、韧性与耐温",
        "target_vector": [0.90, 0.70, 0.80, 0.75, 0.95, 0.50],
    },
    {
        "query_id": "Q_INFRA_BASALT",
        "title_zh": "基础设施与海工增强用低成本耐候玄武岩",
        "text": "桥梁、海工与混凝土增强用纤维，强调耐候、成本可得与韧性",
        "target_vector": [0.65, 0.55, 0.55, 0.90, 0.75, 0.95],
    },
    {
        "query_id": "Q_CABLE_UHMWPE",
        "title_zh": "海洋缆绳与防弹用超高分子量聚乙烯",
        "text": "海洋系泊缆与防护用 UHMWPE，强调极高强度、模量、轻量与韧性，耐温要求低",
        "target_vector": [0.95, 0.85, 0.98, 0.30, 0.95, 0.30],
    },
]

# 材料名册：(规范细类, 家族, 名称, 牌号, 供应商描述)
# 文本均按真实业务写法构造，抽取结果必须回到内嵌真值（验收逐条核对）。
ROSTER: List[Tuple[str, str, str, str, str]] = [
    # ---- PAN 基高强碳纤维（热门层级） ----
    ("CARBON_PAN_HS", "F_TORAY_T300",
     "东丽 T300B-3K 碳纤维", "T300B-3K",
     "日本东丽 Toray T300 系列 PAN基高强碳纤维，连续长丝，3K 丝束，通用航空结构用"),
    ("CARBON_PAN_HS", "F_TORAY_T700",
     "东丽 T700SC-12K 碳纤维", "T700SC-12K",
     "日本东丽 T700SC PAN基高强碳纤维，连续长丝，12K 丝束，用于风电叶片与航空结构"),
    ("CARBON_PAN_HS", "F_TORAY_T800_T1100",
     "东丽 T800H-12K 碳纤维", "T800H-12K",
     "东丽 T800H 超高强 PAN基碳纤维，高强型，连续长丝，12K，航空航天主承力结构"),
    ("CARBON_PAN_HS", "F_TORAY_T800_T1100",
     "东丽 T1000G-12K 碳纤维", "T1000G-12K",
     "Toray T1000G 超高强碳纤维，PAN基高强，连续长丝，航天结构与压力容器"),
    ("CARBON_PAN_HS", "F_HEXCEL_IM",
     "赫氏 Hexcel IM7-12K 碳纤维", "IM7-12K",
     "美国赫氏 Hexcel IM7 高强碳纤维，PAN基，连续长丝，12K，航空复合材料"),
    ("CARBON_PAN_HS", "F_HEXCEL_IM",
     "赫氏 IM9 碳纤维", "IM9",
     "Hexcel IM9 新一代高强 PAN基碳纤维，连续长丝，压力容器与航天"),
    ("CARBON_PAN_HS", "F_ZHONGfu_SYT",
     "中复神鹰 SYT49S-12K 碳纤维", "SYT49S-12K",
     "中复神鹰 SYT49S 国产高强碳纤维，PAN基，连续长丝，12K，风电与航空"),
    ("CARBON_PAN_HS", "F_TORAY_T700",
     "东丽 T700G-24K 碳纤维", "T700G-24K",
     "Toray T700G PAN基高强碳纤维，连续长丝，24K 丝束，工业通用增强"),
    # ---- PAN 基高模碳纤维（热门层级） ----
    ("CARBON_PAN_HM", "F_TORAY_MJ",
     "东丽 M40J-6K 高模碳纤维", "M40J-6K",
     "日本东丽 M40J PAN基高模碳纤维，高模量，连续长丝，6K，卫星结构件"),
    ("CARBON_PAN_HM", "F_TORAY_MJ",
     "东丽 M55J-6K 高模碳纤维", "M55J-6K",
     "Toray M55J 高模 PAN基碳纤维，高模量碳丝，6K，航天天线与桁架"),
    ("CARBON_PAN_HM", "F_TORAY_MJ",
     "东丽 M60J 高模碳纤维", "M60J",
     "东丽 M60J 超高模 PAN基高模碳纤维，连续长丝，卫星平台结构"),
    ("CARBON_PAN_HM", "F_MITSUBISHI_HR",
     "三菱 HR40 高模碳纤维", "HR40",
     "三菱人造丝 Mitsubishi HR40 高模碳纤维，PAN基高模，连续长丝，高刚性构件"),
    # ---- PAN 基大丝束碳纤维 ----
    ("CARBON_PAN_LT", "F_TORAY_LARGETOW",
     "东丽 T700S-48K 大丝束碳纤维", "T700S-48K",
     "日本东丽 T700S 48K 大丝束 PAN基碳纤维，大丝束，低成本风电主梁"),
    ("CARBON_PAN_LT", "F_TORAY_LARGETOW",
     "东丽 T700S-50K 大丝束碳纤维", "T700S-50K",
     "T700S 50K 大丝束碳纤维，PAN基，连续长丝，风电拉挤板材"),
    ("CARBON_PAN_LT", "F_DOWAKSA_LT",
     "Dowaksa A42-48K 大丝束碳纤维", "A42-48K",
     "土耳其 Dowaksa A42 48K 大丝束 PAN基碳纤维，低成本，风电叶片"),
    ("CARBON_PAN_LT", "F_DOWAKSA_LT",
     "国产 DT500-50K 大丝束碳纤维", "DT500-50K",
     "国产大丝束 DT500 50K PAN基碳纤维，连续长丝，风电叶片拉挤"),
    # ---- 沥青基碳纤维 ----
    ("CARBON_PITCH", "F_CYTEC_PITCH",
     "Cytec Thornel P-25 沥青基碳纤维", "P-25",
     "美国 Cytec Thornel P-25 沥青基碳纤维，高模，连续长丝，高导热用途"),
    ("CARBON_PITCH", "F_CYTEC_PITCH",
     "三菱 K13C2U 沥青基碳纤维", "K13C2U",
     "三菱化学 K-13C 沥青基碳纤维，超高模，导热复合材料"),
    ("CARBON_PITCH", "F_CYTEC_PITCH",
     "沥青基 P-55S 碳纤维", "P-55S",
     "国产沥青基 P-55 高模碳纤维，连续纤维，高导热与耐磨"),
    # ---- 对位芳纶（热门层级） ----
    ("ARAMID_PARA", "F_DUPONT_KEVLAR",
     "杜邦 Kevlar 29 芳纶纤维", "Kevlar 29",
     "美国杜邦 DuPont Kevlar 29 对位芳纶，芳纶1414，高强，织造布与绳索"),
    ("ARAMID_PARA", "F_DUPONT_KEVLAR",
     "杜邦 Kevlar 49 芳纶纤维", "Kevlar 49",
     "DuPont Kevlar 49 对位芳纶，高强高模，连续长丝，装甲与光缆增强"),
    ("ARAMID_PARA", "F_DUPONT_KEVLAR",
     "杜邦 Kevlar 129 芳纶", "Kevlar 129",
     "Kevlar 129 高韧对位芳纶，芳纶1414，织物，防弹装备"),
    ("ARAMID_PARA", "F_TEIJIN_TWARON",
     "帝人 Twaron 1000 对位芳纶", "Twaron 1000",
     "荷兰 Teijin Twaron 1000 对位芳纶纤维，长丝，防护织物"),
    ("ARAMID_PARA", "F_TEIJIN_TWARON",
     "帝人 Twaron 2000 芳纶", "Twaron 2000",
     "Teijin Twaron 2000 高强对位芳纶，纱线，光缆加强芯"),
    ("ARAMID_PARA", "F_TEIJIN_TWARON",
     "中化 Taparan 1000 对位芳纶", "Taparan 1000",
     "国产泰普隆 Taparan 1000 对位芳纶，芳纶1414，长丝"),
    ("ARAMID_PARA", "F_DUPONT_KEVLAR",
     "杜邦 Kevlar AP 芳纶纤维", "Kevlar AP",
     "DuPont Kevlar AP 对位芳纶，新型高韧，织物与防护"),
    # ---- 间位芳纶 ----
    ("ARAMID_META", "F_DUPONT_NOMEX",
     "杜邦 Nomex T410 间位芳纶", "Nomex T410",
     "DuPont Nomex T410 间位芳纶，芳纶1313，纸，蜂窝芯材，耐温"),
    ("ARAMID_META", "F_DUPONT_NOMEX",
     "杜邦 Nomex T430 芳纶纸", "Nomex T430",
     "Nomex T430 间位芳纶，芳纶1313，芳纶纸，电气绝缘"),
    ("ARAMID_META", "F_CN_META1313",
     "国产芳纶1313 间位芳纶纤维", "FA-1313",
     "国产芳纶1313 间位芳纶纤维，短切，阻燃面料与高温过滤"),
    # ---- 连续玄武岩纤维（冷门类层级） ----
    ("BASALT_CONT", "F_BASALT_BCF",
     "玄武岩连续纤维 BCF13-2400", "BCF13-2400",
     "浙江石金连续玄武岩纤维 BCF13，2400tex，无捻粗纱，13μm，耐候增强"),
    ("BASALT_CONT", "F_BASALT_BCF",
     "玄武岩纤维 BCF17-4800", "BCF17-4800",
     "连续玄武岩 BCF17，4800tex 粗纱，17μm，桥梁与海工增强"),
    ("BASALT_CONT", "F_BASALT_BCF",
     "Basalt BAS-16 连续纤维", "BAS-16",
     "玄武岩连续纤维 Basalt BAS-16，连续长丝，防火与隔热"),
    ("BASALT_CONT", "F_BASALT_BCF",
     "玄武岩连续长丝 BCF9-1200", "BCF9-1200",
     "玄武岩连续纤维 BCF9，1200tex 细旦，连续长丝，纺织增强"),
    ("BASALT_CONT", "F_BASALT_BCF",
     "玄武岩粗纱 BF2400", "BF2400",
     "国产玄武岩纤维，玄武岩连续纤维，无捻粗纱，2400tex，海工增强"),
    # ---- 玄武岩短切 ----
    ("BASALT_CHOP", "F_BASALT_CHOP",
     "玄武岩短切纤维 6mm", "BSC-6",
     "玄武岩短切 6mm，短切玄武岩纤维，增强混凝土，分散性好"),
    ("BASALT_CHOP", "F_BASALT_CHOP",
     "玄武岩短切 12mm", "BSC-12",
     "Chopped basalt fiber 12mm，玄武岩短切纤维，注塑增强"),
    ("BASALT_CHOP", "F_BASALT_CHOP",
     "Basalt Chopped Strand BSC-3", "BSC-3",
     "Basalt chopped strand 3mm，玄武岩短切纤维，热塑性增强"),
    # ---- 超高分子量聚乙烯（冷门类层级） ----
    ("UHMWPE_HM", "F_DSM_DYNEEMA",
     "DSM Dyneema SK75 超高分子量聚乙烯纤维", "Dyneema SK75",
     "荷兰 DSM Dyneema SK75 超高分子量聚乙烯，高强高模，长丝，防弹与缆绳"),
    ("UHMWPE_HM", "F_DSM_DYNEEMA",
     "Dyneema SK78 纤维", "Dyneema SK78",
     "DSM Dyneema SK78 高强高模UHMWPE，超高分子量聚乙烯长丝，海洋系泊"),
    ("UHMWPE_HM", "F_DSM_DYNEEMA",
     "Dyneema SK60 纤维", "Dyneema SK60",
     "Dyneema SK60 超高分子量聚乙烯纤维，轻质高强，渔线与绳索"),
    ("UHMWPE_HM", "F_HONEYWELL_SPECTRA",
     "Honeywell Spectra 1000", "Spectra 1000",
     "美国 Honeywell Spectra 1000 超高分子量聚乙烯纤维，高强高模，防护"),
    ("UHMWPE_HM", "F_HONEYWELL_SPECTRA",
     "Honeywell Spectra 900 纤维", "Spectra 900",
     "Spectra 900 HMPE 超高分子量聚乙烯，长丝，缆绳与防弹"),
    # ---- 无碱 E 玻璃 ----
    ("GLASS_E", "F_CPIC_EGLASS",
     "中国巨石 ER17-2400 无碱玻璃纤维", "ER17-2400",
     "中国巨石 CPIC ECR 无碱E玻璃纤维，2400tex，无捻粗纱，风电用"),
    ("GLASS_E", "F_CPIC_EGLASS",
     "泰山玻纤 ECR-13 无碱玻纤", "ECR-13",
     "泰山玻纤无碱E玻璃，ECR玻璃纤维，13μm，无捻粗纱"),
    ("GLASS_E", "F_CPIC_EGLASS",
     "OCV E-glass 2400tex 无碱玻纤", "E-glass 2400",
     "欧文斯科宁 OCV E-glass 无碱玻璃纤维，2400tex，粗纱"),
    ("GLASS_E", "F_CPIC_EGLASS",
     "重庆国际 CPIC ER2400 玻纤", "ER2400",
     "CPIC 无碱玻璃纤维 ER2400，无捻粗纱，管道缠绕"),
    ("GLASS_E", "F_CPIC_EGLASS",
     "无碱玻纤 E6-22 短切毡", "E6-22",
     "国产无碱玻璃纤维，E玻璃 E6，短切毡，汽车内饰基材"),
    ("GLASS_E", "F_CPIC_EGLASS",
     "巨石 ECR4600 无碱玻璃纤维", "ECR4600",
     "中国巨石 ECR 无碱E玻璃纤维，ECR4600，4600tex 直接纱"),
    # ---- 高强 S 玻璃 ----
    ("GLASS_S", "F_AGY_SGLASS",
     "AGY S-2 Glass 高强玻璃纤维", "S-2 Glass",
     "美国 AGY S-2 Glass，S玻璃，高强玻璃纤维，连续长丝，航空"),
    ("GLASS_S", "F_AGY_SGLASS",
     "AGY S2-Glass 粗纱", "S2-Glass",
     "AGY S2 glass 高强S玻璃纤维，无捻粗纱，防弹装甲"),
    ("GLASS_S", "F_AGY_SGLASS",
     "国产 S玻璃 S9 高强玻纤", "S9",
     "国产高强玻璃纤维，S玻璃 S9，连续纤维，航天结构"),
    # ---- 中碱 C 玻璃（画像偏低，用于分数门槛归因） ----
    ("GLASS_C", "F_CGLASS",
     "中碱 C玻璃纤维 C-3 短切", "C-3",
     "国产中碱玻璃纤维，C玻璃 C-glass，短切纤维，沥青屋面材料"),
    ("GLASS_C", "F_CGLASS",
     "C-glass 中碱玻纤 C6 短切毡", "C6",
     "中碱 C玻璃纤维，C-glass C6，短切毡，防水基材"),
    ("GLASS_C", "F_CGLASS",
     "中碱玻璃纤维 C12 短切纱", "C12",
     "C玻璃，中碱玻纤 C12，短切，增强石膏与防水材料"),
    # ---- PBO ----
    ("PBO_HM", "F_TOYOBO_ZYLON",
     "东洋纺 Zylon HM PBO纤维", "Zylon HM",
     "日本东洋纺 Toyobo Zylon HM 高模PBO纤维，聚对苯撑苯并二噁唑，长丝"),
    ("PBO_HM", "F_TOYOBO_ZYLON",
     "Zylon AS PBO 纤维", "Zylon AS",
     "东洋纺 Zylon AS 型 PBO纤维，高强，绳索与防弹"),
    ("PBO_HM", "F_TOYOBO_ZYLON",
     "Toyobo Zylon PBO 长丝", "Zylon",
     "东洋纺 Zylon 柴隆 PBO纤维，聚对亚苯基苯并二恶唑，连续长丝"),
]

# 异常输入样本：每条携带 expect_code 作为验收真值
EDGE_RECORDS: List[dict] = [
    {
        "material_id": "E-EMPTY",
        "name": "   ",
        "grade": "",
        "supplier_desc": "   ",
        "manual_label": None,
        "expect_code": "E_EMPTY_TEXT",
        "note": "名称/牌号/描述全部空白",
    },
    {
        "material_id": "",
        "name": "某无名材料",
        "grade": "X1",
        "supplier_desc": "缺少 material_id 的输入",
        "manual_label": None,
        "expect_code": "E_MISSING_ID",
        "note": "material_id 为空",
    },
    {
        "material_id": "E-GRADE",
        "name": "碳纤维新型号 GX-9999",
        "grade": "GX-9999",
        "supplier_desc": "某厂试制碳纤维，牌号 GX-9999，高强级，尚未进入家族目录",
        "manual_label": None,
        "expect_code": "E_GRADE_UNRESOLVED",
        "note": "有纤维大类但牌号无法归一到家族且无人工细类标签",
    },
    {
        "material_id": "E-HIER",
        "name": "新型智能合金纤维 ZXQ-0001",
        "grade": "ZXQ-0001",
        "supplier_desc": "新型智能合金纤维 ZXQ-0001，特种增强材料，未归类",
        "manual_label": None,
        "expect_code": "E_HIERARCHY_MISSING",
        "note": "文本无法归一到标签树且无有效人工标签",
    },
    {
        "material_id": "E-LABEL",
        "name": "东丽 T700SC-12K 碳纤维",
        "grade": "T700SC-12K",
        "supplier_desc": "日本东丽 T700SC PAN基高强碳纤维，连续长丝，12K",
        "manual_label": "待标注层级-不明",
        "expect_code": "E_HIERARCHY_LABEL_INVALID",
        "note": "文本可归一但人工层级标签非法",
    },
]

SCENARIOS: List[dict] = [
    {
        "scenario_id": "MAIN",
        "title_zh": "主投放序列：UCB + 层级覆盖缺口加权（6 批）",
        "query_id": "Q_AERO_HS",
        "pool": "materials",
        "batches": [
            {"batch_no": "MAIN-B01", "budget": 10, "display_slots": 16},
            {"batch_no": "MAIN-B02", "budget": 10, "display_slots": 16},
            {"batch_no": "MAIN-B03", "budget": 8, "display_slots": 14},
            {"batch_no": "MAIN-B04", "budget": 8, "display_slots": 14},
            {"batch_no": "MAIN-B05", "budget": 6, "display_slots": 12},
            {"batch_no": "MAIN-B06", "budget": 6, "display_slots": 12},
        ],
    },
    {
        "scenario_id": "TIGHT",
        "title_zh": "预算边界样本：每批仅 1 个探索额度（6 批）",
        "query_id": "Q_AERO_HS",
        "pool": "materials",
        "batches": [
            {"batch_no": "TIGHT-B01", "budget": 1, "display_slots": 3},
            {"batch_no": "TIGHT-B02", "budget": 1, "display_slots": 3},
            {"batch_no": "TIGHT-B03", "budget": 1, "display_slots": 3},
            {"batch_no": "TIGHT-B04", "budget": 1, "display_slots": 3},
            {"batch_no": "TIGHT-B05", "budget": 1, "display_slots": 3},
            {"batch_no": "TIGHT-B06", "budget": 1, "display_slots": 3},
        ],
    },
    {
        "scenario_id": "BUDGET_EDGE",
        "title_zh": "零预算/负预算拒绝与极小正预算边界",
        "query_id": "Q_AERO_HS",
        "pool": "materials",
        "batches": [
            {"batch_no": "EDGE-B00", "budget": 0, "display_slots": 5},
            {"batch_no": "EDGE-BN1", "budget": -3, "display_slots": 5},
            {"batch_no": "EDGE-B01", "budget": 2, "display_slots": 6},
        ],
    },
    {
        "scenario_id": "INGEST_FAULTS",
        "title_zh": "异常输入混批：单材料异常不中断整批",
        "query_id": "Q_AERO_HS",
        "pool": "materials+edge_cases",
        "batches": [
            {"batch_no": "FAULT-B01", "budget": 8, "display_slots": 24},
        ],
    },
]


def _write_json(path: str, payload: object) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def build_materials(seed: int) -> Tuple[List[dict], List[dict]]:
    """构造材料记录与对应向量（同一种子下确定性）。"""
    rng = np.random.default_rng(seed)
    materials: List[dict] = []
    vectors: List[dict] = []
    for index, (node_id, family_id, name, grade, desc) in enumerate(ROSTER):
        material_id = f"M-{index + 1:04d}"
        manual_label = node_id if index % 3 != 0 else None
        materials.append({
            "material_id": material_id,
            "name": name,
            "grade": grade,
            "supplier_desc": desc,
            "manual_label": manual_label,
            "truth": {
                "node_id": node_id,
                "path_ids": path_ids(node_id),
                "family_id": family_id,
                "family_name_zh": NODES[family_id].name_zh if family_id in NODES else None,
            },
        })
        profile = np.asarray(NODE_PROFILES[node_id], dtype=float)
        noise = rng.normal(0.0, 0.035, size=len(DIMENSIONS))
        vector = np.clip(profile + noise, 0.03, 0.97)
        vectors.append({
            "material_id": material_id,
            "vector": [round(float(v), 6) for v in vector],
        })
    return materials, vectors


def build_history(seed: int) -> List[dict]:
    """为每个牌号家族生成同家族历史材料及其层级分布标签。"""
    rng = np.random.default_rng(seed + 1009)
    history: List[dict] = []
    seq = 0
    for family in _family_catalog():
        family_id = family["family_id"]
        canonical_node = family["node_id"]
        top_id = NODES[canonical_node].parent_id
        siblings = [nid for nid in LEAF_NODES
                    if NODES[nid].parent_id == top_id and nid != canonical_node]
        n_family = int(rng.integers(10, 17))
        for k in range(n_family):
            seq += 1
            if rng.random() < 0.78 or not siblings:
                node_id = canonical_node
            else:
                node_id = siblings[int(rng.integers(0, len(siblings)))]
            history.append({
                "history_id": f"H-{seq:04d}",
                "family_id": family_id,
                "node_id": node_id,
                "node_name_zh": NODES[node_id].name_zh,
                "source": "historical_material_batch",
                "year": int(2022 + rng.integers(0, 4)),
            })
    return history


def _family_catalog() -> List[dict]:
    from .taxonomy import GRADE_FAMILIES
    return [
        {"family_id": f.family_id, "node_id": f.node_id,
         "family_name_zh": f.family_name_zh}
        for f in GRADE_FAMILIES
    ]


def generate_samples(seed: int = DEFAULT_SEED,
                     data_dir: Optional[str] = None) -> Dict[str, str]:
    """生成全部样本文件，返回 文件名 -> 绝对路径 映射。"""
    if data_dir is None:
        data_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "data")
    os.makedirs(data_dir, exist_ok=True)

    materials, vectors = build_materials(seed)
    history = build_history(seed)

    files: Dict[str, str] = {}

    def emit(filename: str, payload: object) -> str:
        path = os.path.join(data_dir, filename)
        _write_json(path, payload)
        files[filename] = path
        return path

    emit("taxonomy.json", dump_taxonomy())
    emit("query_intents.json", {
        "seed": seed,
        "dimensions": list(DIMENSIONS),
        "dim_labels_zh": DIM_LABELS_ZH,
        "dim_weights": [float(w) for w in DIM_WEIGHTS],
        "queries": QUERY_INTENTS,
    })
    emit("materials.json", {"seed": seed, "count": len(materials),
                            "materials": materials})
    emit("similarity_vectors.json", {
        "seed": seed,
        "vector_kind": "人工构造跨模态相似度向量（各维度归一化画像+固定种子噪声）",
        "dimensions": list(DIMENSIONS),
        "vectors": vectors,
    })
    emit("history_materials.json", {"seed": seed, "count": len(history),
                                    "history": history})
    emit("edge_cases.json", {"seed": seed, "records": EDGE_RECORDS})
    emit("batch_scenarios.json", {"seed": seed, "scenarios": SCENARIOS})
    emit("manifest.json", {
        "generator": "fiberplatform.sample_generator",
        "generator_version": "1.0.0",
        "seed": seed,
        "reproducible": True,
        "files": sorted(files.keys()),
        "counts": {
            "materials": len(materials),
            "similarity_vectors": len(vectors),
            "history_materials": len(history),
            "edge_records": len(EDGE_RECORDS),
            "scenarios": len(SCENARIOS),
            "query_intents": len(QUERY_INTENTS),
        },
        "constants": {
            "dimensions": list(DIMENSIONS),
            "dim_weights": [float(w) for w in DIM_WEIGHTS],
            "sim_weight": SIM_WEIGHT,
            "prior_weight": PRIOR_WEIGHT,
            "prior_alpha": PRIOR_ALPHA,
            "score_entry_gate": SCORE_ENTRY_GATE,
            "ucb_c": UCB_C,
            "gap_lambda": GAP_LAMBDA,
            "saturation_pulls": SATURATION_PULLS,
            "min_uncovered_streak": MIN_UNCOVERED_STREAK,
        },
    })
    return files


def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="固定种子生成纤维平台样本文件")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--data-dir", default=None)
    args = parser.parse_args(argv)
    files = generate_samples(args.seed, args.data_dir)
    print(f"样本生成完成（seed={args.seed}），共写入 {len(files)} 个文件：")
    for name in sorted(files):
        print(f"  data/{name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
