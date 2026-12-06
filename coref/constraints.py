# -*- coding: utf-8 -*-
"""指称相容性约束：性别、单复数、实体类型、句内/跨句距离四类，
外加姓氏互斥、"对方"句内主语排斥与照应词继承加分。
"""

# 聚类得分阈值
THRESHOLD = 0.30

LOCATIVE_ANAPHORS = {"现场", "该路口", "该地", "此地", "该处"}
SELF_PRONOUNS = {"本人", "自己"}


def check_pair(ana, ant):
    """判定后指 ana 是否可指向前指 ant。

    返回 (ok, score, vetoes)：ok=False 时 vetoes 给出被触发的硬约束名。
    """
    vetoes = []
    # 约束一：性别
    if ana.get("gender") and ant.get("gender") and ana["gender"] != ant["gender"]:
        vetoes.append("性别冲突(%s≠%s)" % (ana["gender"], ant["gender"]))
    # 约束二：单复数
    if ana.get("number") and ant.get("number") and ana["number"] != ant["number"]:
        vetoes.append("单复数冲突(%s≠%s)" % (ana["number"], ant["number"]))
    # 约束三：实体类型互斥
    if ana.get("etype") and ant.get("etype") and ana["etype"] != ant["etype"]:
        vetoes.append("实体类型互斥(%s≠%s)" % (ana["etype"], ant["etype"]))
    # 约束三补充：同段内不同姓氏的具体人名互斥
    if (ana["kind"] == "np" and ant["kind"] == "np"
            and ana.get("etype") == "PERSON" and ant.get("etype") == "PERSON"
            and ana["surface"][0] != ant["surface"][0]):
        vetoes.append("姓氏冲突(%s≠%s)" % (ana["surface"][0], ant["surface"][0]))
    # 约束四补充："对方"不与本句主语同指
    if (ana["surface"] == "对方" and ana["sent"] == ant["sent"]
            and ant["role"] == "subject"):
        vetoes.append("句内主语排斥(对方)")
    if vetoes:
        return False, 0.0, vetoes

    dist = abs(ana["sent"] - ant["sent"])
    score = 0.0
    if ana["surface"] == ant["surface"]:
        score += 0.40
    if ana.get("head") and ana["head"] == ant.get("head"):
        score += 0.20
    if ana.get("etype") and ana["etype"] == ant.get("etype"):
        score += 0.15
    if ana.get("gender") and ana["gender"] == ant.get("gender"):
        score += 0.10
    if ana.get("number") and ana["number"] == ant.get("number"):
        score += 0.05
    # 简称/包含关系（如 中山路口 ⊃ 路口）；词形相同或短于 2 字不计
    if ana["surface"] != ant["surface"]:
        shorter = min(ana["surface"], ant["surface"], key=len)
        longer = max(ana["surface"], ant["surface"], key=len)
        if shorter != longer and len(shorter) >= 2 and shorter in longer:
            score += 0.30
    # 约束四：句内/跨句距离衰减
    score += 0.10 * max(0.0, (4.0 - dist) / 4.0)
    # 照应词继承加分
    if (ana["kind"] == "zero" or ana["surface"] in SELF_PRONOUNS) \
            and ant["role"] == "subject":
        score += 0.30
    if ana["surface"] == "对方" and ant.get("etype") == "PERSON" \
            and ant["role"] != "subject":
        score += 0.20
    if ana["surface"] in LOCATIVE_ANAPHORS and ant.get("etype") == "LOCATION":
        score += 0.30
    # 具体人名确认前指代词（如 王女士 确认 对方 所属链）
    if ana["kind"] == "np" and ana.get("etype") == "PERSON" \
            and ant["kind"] == "pronoun":
        score += 0.10
    return True, round(min(1.0, score), 4), []
