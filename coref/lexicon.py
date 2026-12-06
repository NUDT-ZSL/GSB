# -*- coding: utf-8 -*-
"""内置词典：词形 -> 词性及实体语义特征。

pos 取值：nr 人名称谓 / n 名词 / nl 地点名词 / r 代词 / v 动词 /
p 介词 / d 副词 / c 连词 / f 方位词 / t 时间词 / u 助词 / a 形容词 /
m 数词或字母数字串 / w 标点 / x 未登录字。
etype 取值：PERSON / LOCATION / VEHICLE / ORG / None。
"""

LEXICON = {
    # 人名称谓与代词
    "张先生": {"pos": "nr", "etype": "PERSON", "gender": "male", "number": "sg"},
    "李先生": {"pos": "nr", "etype": "PERSON", "gender": "male", "number": "sg"},
    "王女士": {"pos": "nr", "etype": "PERSON", "gender": "female", "number": "sg"},
    "本人": {"pos": "r", "etype": "PERSON", "number": "sg"},
    "他": {"pos": "r", "etype": "PERSON", "gender": "male", "number": "sg"},
    "她": {"pos": "r", "etype": "PERSON", "gender": "female", "number": "sg"},
    "对方": {"pos": "r", "etype": "PERSON", "number": "sg"},
    "双方": {"pos": "r", "etype": "PERSON", "number": "pl"},
    "该": {"pos": "r"},  # 指示代词，只作定语，不单独成指称
    # 地点
    "中山路口": {"pos": "nl", "etype": "LOCATION"},
    "路口": {"pos": "n", "etype": "LOCATION"},
    "现场": {"pos": "n", "etype": "LOCATION"},
    # 车辆
    "轿车": {"pos": "n", "etype": "VEHICLE"},
    "货车": {"pos": "n", "etype": "VEHICLE"},
    "电动车": {"pos": "n", "etype": "VEHICLE"},
    "车辆": {"pos": "n", "etype": "VEHICLE"},
    "车": {"pos": "n", "etype": "VEHICLE"},
    # 机构
    "保险公司": {"pos": "n", "etype": "ORG"},
    "交警": {"pos": "n", "etype": "ORG"},
    # 普通名词
    "事故": {"pos": "n"},
    "信号灯": {"pos": "n"},
    "电话": {"pos": "n"},
    "车况": {"pos": "n"},
    "方案": {"pos": "n"},
    "赔偿": {"pos": "n"},
    "全责": {"pos": "n"},
    "轻伤": {"pos": "n"},
    # 动词
    "发生": {"pos": "v"}, "驾驶": {"pos": "v"}, "驾": {"pos": "v"},
    "行驶": {"pos": "v"}, "骑": {"pos": "v"}, "逆行": {"pos": "v"},
    "受伤": {"pos": "v"}, "受": {"pos": "v"}, "报警": {"pos": "v"},
    "联系": {"pos": "v"}, "认定": {"pos": "v"}, "拒绝": {"pos": "v"},
    "接受": {"pos": "v"}, "表示": {"pos": "v"}, "需要": {"pos": "v"},
    "定损": {"pos": "v"}, "处理": {"pos": "v"}, "等待": {"pos": "v"},
    "封锁": {"pos": "v"}, "协商": {"pos": "v"}, "认为": {"pos": "v"},
    "负": {"pos": "v"}, "刹车": {"pos": "v"}, "查看": {"pos": "v"},
    "拨打": {"pos": "v"}, "发现": {"pos": "v"}, "变道": {"pos": "v"},
    "经过": {"pos": "v"}, "下车": {"pos": "v"}, "故障": {"pos": "v"},
    "相撞": {"pos": "v"},
    # 介词
    "于": {"pos": "p"}, "在": {"pos": "p"}, "由": {"pos": "p"},
    "向": {"pos": "p"}, "与": {"pos": "p"}, "和": {"pos": "p"},
    "跟": {"pos": "p"}, "被": {"pos": "p"}, "经": {"pos": "p"},
    # 副词
    "未": {"pos": "d"}, "已": {"pos": "d"}, "随即": {"pos": "d"},
    "随后": {"pos": "d"}, "最终": {"pos": "d"}, "突然": {"pos": "d"},
    "紧急": {"pos": "d"}, "应": {"pos": "d"},
    # 连词
    "并": {"pos": "c"}, "但": {"pos": "c"}, "而": {"pos": "c"},
    # 方位词 / 时间词 / 助词 / 形容词
    "前方": {"pos": "f"}, "后": {"pos": "f"}, "东": {"pos": "f"}, "西": {"pos": "f"},
    "多日": {"pos": "t"},
    "的": {"pos": "u"}, "了": {"pos": "u"},
    "严重": {"pos": "a"},
}

# 句末标点（触发断句）
SENT_END = "。！？；"
# 句内保留为标点 token 的符号
INNER_PUNCT = "，、：：（）“”‘’—…《》"
