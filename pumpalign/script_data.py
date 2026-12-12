"""泵房巡检语料的确定性场景脚本与术语表内容。

这里定义“人工校对转写稿”的书面词序列、每个词实际采用的读法变体、
故意设置的词头掩蔽/长停顿/插入口令与设备动作事件。生成器据此合成
录音与“人工标注片段”；对齐器只消费渲染后的转写文本与术语表。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass
class Spec:
    text: str
    variant: str | None = None
    hard: bool = False
    anchor: bool = False
    cond: str = ""


@dataclass
class Item:
    kind: str                       # 'token' | 'insert' | 'pause'
    sid: int = 0
    spec: Spec | None = None
    insert_text: str = ""
    insert_reading: str = ""
    insert_kind: str = "command"
    pause_s: float = 0.0


@dataclass
class EventSpec:
    kind: str                       # valve_switch / pump_start / pump_stop / valve_close
    label: str
    attach_item: int                # Item 在 FileScript.items 中的下标
    offset_s: float = 0.0


@dataclass
class FileScript:
    stem: str
    date_text: str
    operator: str
    voice: int
    seed: int
    items: list[Item] = field(default_factory=list)
    punct_by_sid: dict[int, str] = field(default_factory=dict)
    events: list[EventSpec] = field(default_factory=list)
    target_min_s: float = 300.0


# ---------------------------------------------------------------------------
# 术语表（写入 data/glossary/pump_terms.json）
# ---------------------------------------------------------------------------

CN_DIGIT = "零一二三四五六七八九"


def cn_decimal(value: str) -> str:
    whole, frac = value.split(".", 1)
    whole_cn = "零" if whole == "0" else _cn_int(whole)
    return whole_cn + "点" + "".join(CN_DIGIT[int(ch)] for ch in frac)


def _cn_int(text: str) -> str:
    digits = "零一二三四五六七八九"
    units = ["", "十", "百", "千"]
    s = str(int(text))
    out = []
    pending_zero = False
    for idx, ch in enumerate(s):
        d = int(ch)
        unit = units[len(s) - 1 - idx]
        if d == 0:
            pending_zero = True
        else:
            if pending_zero and out:
                out.append("零")
            pending_zero = False
            if d == 1 and unit == "十":
                out.append("十")
            else:
                out.append(digits[d])
            if unit:
                out.append({"十": "十", "百": "百", "千": "千"}[unit])
    return "".join(out)


def _pressure_term(value: str) -> dict:
    from .phonology import decimal_reading
    reading = " ".join(decimal_reading(value))
    cn = cn_decimal(value)
    return {
        "canonical": f"{value} MPa",
        "category": "pressure",
        "value": float(value),
        "unit": "MPa",
        "variants": [
            {"surface": f"{value} MPa", "reading": f"{reading} zhao4 pa4",
             "default": True, "note": "书面全读"},
            {"surface": f"{cn}兆帕", "reading": f"{reading} zhao4 pa4",
             "note": "口语全读"},
            {"surface": cn, "reading": reading, "omits": "MPa",
             "note": "省略兆帕/单位的常读"},
        ],
    }


def build_glossary() -> dict:
    terms = [
        {
            "canonical": "三号泵", "category": "well_section",
            "variants": [
                {"surface": "三号泵", "reading": "san1 hao4 beng4", "default": True},
                {"surface": "三零三泵", "reading": "san1 ling2 san1 beng4",
                 "note": "井段号按位读"},
                {"surface": "三号机组", "reading": "san1 hao4 ji1 zu3",
                 "note": "机组别称"},
            ],
        },
        {
            "canonical": "二号泵", "category": "well_section",
            "variants": [
                {"surface": "二号泵", "reading": "er4 hao4 beng4", "default": True},
                {"surface": "二零二泵", "reading": "er4 ling2 er4 beng4"},
                {"surface": "二号机组", "reading": "er4 hao4 ji1 zu3"},
            ],
        },
        {
            "canonical": "一号泵", "category": "well_section",
            "variants": [
                {"surface": "一号泵", "reading": "yi1 hao4 beng4", "default": True},
                {"surface": "一零一泵", "reading": "yi1 ling2 yi1 beng4"},
                {"surface": "一号机组", "reading": "yi1 hao4 ji1 zu3"},
            ],
        },
        {
            "canonical": "四号泵", "category": "well_section",
            "variants": [
                {"surface": "四号泵", "reading": "si4 hao4 beng4", "default": True},
                {"surface": "四零四泵", "reading": "si4 ling2 si4 beng4"},
            ],
        },
        {
            "canonical": "三号井段", "category": "well_section",
            "variants": [
                {"surface": "三号井段", "reading": "san1 hao4 jing3 duan4", "default": True},
                {"surface": "三零三井段", "reading": "san1 ling2 san1 jing3 duan4"},
            ],
        },
        {
            "canonical": "303井段", "category": "well_section",
            "variants": [
                {"surface": "303井段", "reading": "san1 ling2 san1 jing3 duan4",
                 "default": True},
                {"surface": "三零三井段", "reading": "san1 ling2 san1 jing3 duan4"},
            ],
        },
        {
            "canonical": "二号井段", "category": "well_section",
            "variants": [
                {"surface": "二号井段", "reading": "er4 hao4 jing3 duan4", "default": True},
                {"surface": "二零二井段", "reading": "er4 ling2 er4 jing3 duan4"},
            ],
        },
        {
            "canonical": "202井段", "category": "well_section",
            "variants": [
                {"surface": "202井段", "reading": "er4 ling2 er4 jing3 duan4", "default": True},
            ],
        },
    ]
    for value in ["0.28", "0.31", "0.36", "0.38", "0.40", "0.42", "0.45"]:
        terms.append(_pressure_term(value))
    terms.extend([
        {
            "canonical": "出口压力骤降", "category": "abnormal_event",
            "variants": [
                {"surface": "出口压力骤降",
                 "reading": "chu1 kou3 ya1 li4 zhou4 jiang4", "default": True},
                {"surface": "出口压力突然下降",
                 "reading": "chu1 kou3 ya1 li4 tu1 ran2 xia4 jiang4"},
            ],
        },
        {
            "canonical": "压力骤降", "category": "abnormal_event",
            "variants": [
                {"surface": "压力骤降", "reading": "ya1 li4 zhou4 jiang4", "default": True},
            ],
        },
        {
            "canonical": "渗漏", "category": "abnormal_event",
            "variants": [
                {"surface": "渗漏", "reading": "shen4 lou4", "default": True},
                {"surface": "渗漏轻声", "reading": "shen4 lou0", "note": "专业词口语变读"},
            ],
        },
        {
            "canonical": "汽蚀", "category": "abnormal_event",
            "variants": [
                {"surface": "汽蚀", "reading": "qi4 shi2", "default": True},
                {"surface": "气蚀", "reading": "qi4 shi2", "note": "同音异写变读"},
            ],
        },
        {
            "canonical": "泵体异响", "category": "abnormal_event",
            "variants": [
                {"surface": "泵体异响", "reading": "beng4 ti3 yi4 xiang3", "default": True},
                {"surface": "泵有异响", "reading": "beng4 you3 yi4 xiang3"},
            ],
        },
        {
            "canonical": "阀门内漏", "category": "abnormal_event",
            "variants": [
                {"surface": "阀门内漏", "reading": "fa2 men2 nei4 lou4", "default": True},
            ],
        },
        {
            "canonical": "电流波动", "category": "abnormal_event",
            "variants": [
                {"surface": "电流波动", "reading": "dian4 liu2 bo1 dong4", "default": True},
            ],
        },
        {
            "canonical": "汽蚀声", "category": "abnormal_event",
            "variants": [
                {"surface": "汽蚀声", "reading": "qi4 shi2 sheng1", "default": True},
            ],
        },
    ])
    word_readings = _word_readings()
    return {
        "version": "1.0",
        "domain": "城市供水二次增压泵房",
        "description": "泵房巡检术语表：书面规范词、关键词类别与现场读法变体",
        "keyword_groups": {
            "well_section": "井段号",
            "pressure": "出口压力数值",
            "abnormal_event": "异常事件",
        },
        "terms": terms,
        "word_readings": word_readings,
    }


def _word_readings() -> dict[str, str]:
    pairs = {
        "二〇二六年十二月十二日": "er4 ling2 er4 liu4 nian2 shi2 er4 yue4 shi2 er4 ri4",
        "夜班巡检记录": "ye4 ban1 xun2 jian3 ji4 lu4",
        "值班员": "zhi1 ban1 yuan2",
        "王建国": "wang2 jian4 guo2", "李卫东": "li3 wei4 dong1",
        "张海涛": "zhang1 hai1 tao2", "刘志强": "liu2 zhi4 qiang2",
        "陈立新": "chen2 li4 xin1", "赵永平": "zhao4 yong3 ping2",
        "周明远": "zhou1 ming2 yuan3", "吴桂芳": "wu2 gui4 fang1",
        "天气": "tian1 qi4", "晴": "qing2", "气温": "qi4 wen1",
        "十二度": "shi2 er4 du4", "泵房": "beng4 fang2",
        "二次增压": "er4 ci4 zeng1 ya1", "运行": "yun4 xing2",
        "状态": "zhuang4 tai4", "二十时整": "er4 shi2 shi2 zheng3",
        "二十二时十五分": "er4 shi2 er4 shi2 wu3 fen1",
        "零时十分": "ling2 shi2 shi2 fen1", "二时三十分": "er4 shi2 san1 shi2 fen1",
        "四时零五分": "si4 shi2 ling2 wu3 fen1", "六时整": "liu4 shi2 zheng3",
        "巡检路线": "xun2 jian3 lu4 xian4", "第一站": "di4 yi1 zhan4",
        "第二站": "di4 er4 zhan4", "第三站": "di4 san1 zhan4",
        "第四站": "di4 si4 zhan4", "出口母管": "chu1 kou3 mu3 guan3",
        "阀门组": "fa2 men2 zu3", "配电间": "pei4 dian4 jian1",
        "集水井": "ji2 shui3 jing3", "压力表": "ya1 li4 biao3",
        "电流柜": "dian4 liu2 gui4", "控制柜": "kong4 zhi4 gui4",
        "水位": "shui3 wei4", "水温": "shui3 wen1", "振动": "zhen4 dong4",
        "温度": "wen1 du4", "电流": "dian4 liu2", "电压": "dian4 ya1",
        "频率": "pin2 lv4", "开度": "kai1 du4", "流量": "liu2 liang4",
        "水质": "shui3 zhi4", "正常": "zheng4 chang2", "平稳": "ping2 wen3",
        "稳定": "wen3 ding4", "正常运行": "zheng4 chang2 yun4 xing2",
        "运行正常": "yun4 xing2 zheng4 chang2", "待机": "dai4 ji1",
        "备用": "bei4 yong4", "主用": "zhu3 yong4", "切换": "qie1 huan4",
        "完成": "wan2 cheng2", "到位": "dao4 wei4", "开启": "kai1 qi3",
        "关闭": "guan1 bi4", "全开": "quan2 kai1", "全关": "quan2 guan1",
        "半开": "ban4 kai1", "无异常": "wu2 yi4 chang2",
        "未见异常": "wei4 jian4 yi4 chang2", "轻微": "qing1 wei1",
        "明显": "ming2 xian3", "持续": "chi2 xu4", "间歇": "jian4 xie4",
        "恢复": "hui1 fu4", "下降": "xia4 jiang4", "上升": "shang4 sheng1",
        "偏低": "pian1 di1", "偏高": "pian1 gao1", "达标": "da2 biao1",
        "符合要求": "fu2 he2 yao1 qiu2", "泵体": "beng4 ti3",
        "轰鸣": "hong1 ming2", "声响": "sheng1 xiang3", "异响": "yi4 xiang3",
        "杂音": "za2 yin1", "震动": "zhen4 dong4", "发热": "fa1 re4",
        "漏油": "lou4 you2", "漏水": "lou3 shui3", "渗水": "shen4 shui3",
        "潮湿": "chao2 shi1", "积水": "ji1 shui3", "油污": "you2 wu1",
        "记录": "ji4 lu4", "核对": "he2 dui4", "复核": "fu4 he2",
        "签字": "qian1 zi4", "交班": "jiao1 ban1", "接班": "jie1 ban1",
        "完毕": "wan2 bi4", "结束": "jie2 shu4", "开始": "kai1 shi3",
        "继续": "ji4 xu4", "观察": "guan1 cha2", "巡视": "xun2 shi4",
        "检查": "jian3 cha2", "复查": "fu4 cha2", "确认": "que4 ren4",
        "报告": "bao4 gao4", "通知": "tong1 zhi1", "维修": "wei2 xiu1",
        "处理": "chu3 li3", "上报": "shang4 bao4", "值班": "zhi1 ban1",
        "本轮": "ben3 lun2", "本次": "ben3 ci4", "各台": "ge4 tai2",
        "各": "ge4", "所有": "suo3 you3", "全部": "quan2 bu4", "台": "tai2",
        "号": "hao4", "段": "duan4", "处": "chu4", "次": "ci4",
        "分钟": "fen1 zhong1", "小时": "xiao3 shi2", "左右": "zuo3 you4",
        "大约": "da4 yue1", "约": "yue1", "已": "yi3", "了": "le0",
        "的": "de0", "在": "zai4", "与": "yu3", "和": "he2", "及": "ji2",
        "按": "an4", "照": "zhao4", "对": "dui4", "向": "xiang4",
        "从": "cong2", "到": "dao4", "再": "zai4", "又": "you4",
        "也": "ye3", "都": "dou1", "还": "hai2", "仍": "reng2",
        "正在": "zheng4 zai4", "已经": "yi3 jing1", "马上": "ma3 shang4",
        "立即": "li4 ji2", "先后": "xian1 hou4", "同时": "tong2 shi2",
        "随后": "sui2 hou4", "然后": "ran2 hou4", "最后": "zui4 hou4",
        "中间": "zhong1 jian1", "附近": "fu4 jin4", "周围": "zhou1 wei2",
        "三号": "san1 hao4", "二号": "er4 hao4", "一号": "yi1 hao4",
        "四号": "si4 hao4", "出口阀": "chu1 kou3 fa2", "进口阀": "jin4 kou3 fa2",
        "止回阀": "zhi3 hui2 fa2", "压力表读数": "ya1 li4 biao3 du2 shu4",
        "柜内温度": "gui4 nei4 wen1 du4", "运行电流": "yun4 xing2 dian4 liu2",
        "一号阀": "yi1 hao4 fa2", "二号阀": "er4 hao4 fa2",
        "三号阀": "san1 hao4 fa2", "四号阀": "si4 hao4 fa2",
        "井底": "jing3 di3", "管压": "guan3 ya1", "工频": "gong1 pin2",
        "巡检员": "xun2 jian3 yuan2", "班组长": "ban1 zu3 zhang3",
        "交接班": "jiao1 ban1 jie1 ban1", "现场": "xian4 chang3",
        "备注": "bei4 zhu4", "请": "qing3", "注意": "zhu4 yi4",
        "加强": "jia1 qiang2", "监视": "jian1 shi4", "每隔": "mei3 ge2",
        "半小时": "ban4 xiao3 shi2", "复查一次": "fu4 cha2 yi1 ci4",
        "情况": "qing2 kuang4", "如下": "ru2 xia4", "以上": "yi3 shang4",
        "记录人": "ji4 lu4 ren2", "复核人": "fu4 he2 ren2",
        "巡检": "xun2 jian3", "阀门": "fa2 men2", "动作": "dong4 zuo4",
        "井段号": "jing3 duan4 hao4", "一致": "yi1 zhi4",
        "出口压力": "chu1 kou3 ya1 li4", "压力": "ya1 li4",
        "读数": "du2 shu4", "清楚": "qing1 chu3", "当前": "dang1 qian2",
        "由": "you2", "降到": "jiang4 dao4", "发现": "fa1 xian4",
        "位置": "wei4 zhi0", "法兰": "fa2 lan2", "班组": "ban1 zu3",
        "出现": "chu1 xian4", "伴有": "ban4 you3", "间歇性": "jian4 xie4 xing4",
        "降负荷": "jiang4 fu4 he4", "参数": "can1 shu4", "两分钟": "liang3 fen1 zhong1",
        "来水": "lai2 shui3", "井段": "jing3 duan4", "较大": "jiao4 da4",
        "密封": "mi4 feng1", "待": "dai4", "更换": "geng1 huan4",
        "设备": "she4 bei4", "接班员": "jie1 ban1 yuan2", "泵组": "beng4 zu3",
        "各处": "ge4 chu4", "良好": "liang2 hao3", "泵体周围": "beng4 ti3 zhou1 wei2",
        "清理": "qing1 li3", "已清理": "yi3 qing1 li3", "指示": "zhi3 shi4",
        "准确": "zhun3 que4", "无积水": "wu2 ji1 shui3", "无渗漏": "wu2 shen4 lou4",
        "四十一度": "si4 shi2 yi1 du4", "四十四度": "si4 shi2 si4 du4",
        "四十七度": "si4 shi2 qi1 du4", "四十九度": "si4 shi2 jiu3 du4",
        "运行平稳": "yun4 xing2 ping2 wen3", "状态正常": "zhuang4 tai4 zheng4 chang2",
        "状态稳定": "zhuang4 tai4 wen3 ding4",
        "巡检记录": "xun2 jian3 ji4 lu4",
        "三号出口阀": "san1 hao4 chu1 kou3 fa2",
        "微小": "wei1 xiao3",
    }
    return pairs


# ---------------------------------------------------------------------------
# 八个班次的脚本计划
# ---------------------------------------------------------------------------

FILE_PLANS = [
    {"stem": "shift_20261212_night_01", "operator": "王建国", "voice": 0, "seed": 101},
    {"stem": "shift_20261212_night_02", "operator": "李卫东", "voice": 1, "seed": 202},
    {"stem": "shift_20261212_night_03", "operator": "张海涛", "voice": 0, "seed": 303},
    {"stem": "shift_20261212_night_04", "operator": "刘志强", "voice": 2, "seed": 404},
    {"stem": "shift_20261212_night_05", "operator": "陈立新", "voice": 1, "seed": 505},
    {"stem": "shift_20261212_night_06", "operator": "赵永平", "voice": 0, "seed": 606},
    {"stem": "shift_20261212_night_07", "operator": "周明远", "voice": 2, "seed": 707},
    {"stem": "shift_20261212_night_08", "operator": "吴桂芳", "voice": 1, "seed": 808},
]

TIME_MARKERS = ["二十时整", "二十二时十五分", "零时十分", "二时三十分",
               "四时零五分", "六时整"]
PUMP_TERMS = ["一号泵", "二号泵", "三号泵", "四号泵"]
PUMP_VARIANTS = {
    "三号泵": [None, "三零三泵", "三号机组"],
    "二号泵": [None, "二零二泵", "二号机组"],
    "一号泵": [None, "一零一泵", "一号机组"],
    "四号泵": [None, "四零四泵"],
}
PRESSURE_VALUES = ["0.38", "0.42", "0.40", "0.36", "0.45", "0.31", "0.28"]
PRESSURE_VARIANTS = [None, "零点四二兆帕", "零点四二"]

COMMANDS = [
    ("起泵", "qi3 beng4", "pump_start"),
    ("启动三号泵", "qi3 dong4 san1 hao4 beng4", "pump_start"),
    ("停泵", "ting2 beng4", "pump_stop"),
    ("停二号泵", "ting2 er4 hao4 beng4", "pump_stop"),
    ("切换三号出口阀门", "qie1 huan4 san1 hao4 chu1 kou3 fa2 men2", "valve_switch"),
    ("打开一号阀", "da3 kai1 yi1 hao4 fa2", "valve_switch"),
    ("关闭四号阀", "guan1 bi4 si4 hao4 fa2", "valve_close"),
    ("切换二号机组", "qie1 huan4 er4 hao4 ji1 zu3", "pump_switch"),
]


class ScriptBuilder:
    def __init__(self, plan: dict, level: str):
        self.plan = plan
        self.level = level
        self.rng = np.random.default_rng(plan["seed"])
        self.script = FileScript(stem=plan["stem"],
                                date_text="二〇二六年十二月十二日",
                                operator=plan["operator"], voice=plan["voice"],
                                seed=plan["seed"])
        self.sid = 0
        self.token_item_count = 0

    def _add_token(self, spec: Spec, sid: int) -> int:
        idx = len(self.script.items)
        self.script.items.append(Item(kind="token", sid=sid, spec=spec))
        self.token_item_count += 1
        return idx

    def sentence(self, specs: list[Spec], punct: str = "。") -> list[int]:
        sid = self.sid
        self.sid += 1
        self.script.punct_by_sid[sid] = punct
        return [self._add_token(sp, sid) for sp in specs]

    def insert(self, text: str, reading: str, kind: str = "command") -> int:
        idx = len(self.script.items)
        self.script.items.append(Item(kind="insert", insert_text=text,
                                     insert_reading=reading, insert_kind=kind))
        return idx

    def pause(self, seconds: float) -> int:
        idx = len(self.script.items)
        self.script.items.append(Item(kind="pause", pause_s=seconds))
        return idx

    def event(self, kind: str, label: str, attach_item: int, offset: float = 0.0):
        self.script.events.append(EventSpec(kind, label, attach_item, offset))

    def w(self, text: str, **kw) -> Spec:
        return Spec(text=text, **kw)


def _status_sentence(sb: ScriptBuilder, station: str, rng: np.random.Generator):
    statuses = ["运行正常", "运行平稳", "状态正常", "运行正常", "状态稳定"]
    extras = [
        [sb.w("电流"), sb.w(f"{rng.choice(['11.6','12.1','12.6','13.2'])} A"),
         sb.w("正常")],
        [sb.w("运行电流"), sb.w(f"{rng.choice(['42','43','45','46'])} A"),
         sb.w("平稳")],
        [sb.w("柜内温度"), sb.w(f"{rng.choice(['41','44','47','49'])}度") if False
         else sb.w(rng.choice(["四十一度", "四十四度", "四十七度", "四十九度"])),
         sb.w("正常")],
        [sb.w("泵体"), sb.w("轰鸣"), sb.w("平稳"), sb.w("无异常")],
        [sb.w("振动"), sb.w("微小"), sb.w("正常")],
    ]
    extra = extras[int(rng.integers(0, len(extras)))]
    sb.sentence([sb.w(station), sb.w(rng.choice(statuses))] + extra, punct="。")


def _pressure_variant_label(value: str, role: int) -> str | None:
    if role == 0:
        return f"{value} MPa"
    cn = cn_decimal(value)
    return f"{cn}兆帕" if role == 1 else cn


def _pressure_sentence(sb: ScriptBuilder, value: str, variant=None, hard=False,
                       anchor=False, cond=""):
    if isinstance(variant, int):
        variant = _pressure_variant_label(value, variant)
    spec = sb.w(f"{value} MPa", variant=variant, hard=hard, anchor=anchor, cond=cond)
    tail = [sb.w("压力"), sb.w("稳定"), sb.w("正常")]
    if sb.rng.random() < 0.5:
        tail = [sb.w("压力表读数"), sb.w("正常")]
    sb.sentence([sb.w("出口压力"), spec] + tail, punct="。")


def _build_generic_round(sb: ScriptBuilder, round_no: int):
    rng = sb.rng
    marker = TIME_MARKERS[round_no % len(TIME_MARKERS)]
    sb.sentence([sb.w(marker), sb.w("巡检"), sb.w("开始")], punct="。")
    sb.pause(float(rng.uniform(1.2, 2.6)))
    station_order = PUMP_TERMS if sb.level == "full" else ["三号泵", "二号泵"]
    for pump in station_order:
        variants = PUMP_VARIANTS.get(pump, [None])
        variant = variants[int(rng.integers(0, len(variants)))]
        is_flag = pump == "三号泵" and round_no in (0, 2)
        spec = sb.w(pump, variant=variant,
                    hard=is_flag and sb.plan["seed"] % 2 == 1,
                    anchor=is_flag)
        sb.sentence([sb.w("第一站") if round_no == 0 else sb.w("巡检"),
                     spec, sb.w(rng.choice(["运行正常", "运行平稳"]))],
                    punct="，" if rng.random() < 0.3 else "。")
        if rng.random() < 0.55:
            _status_sentence(sb, pump, rng)
        # 井段号核对
        if rng.random() < 0.7:
            well = rng.choice(["三号井段", "303井段", "二号井段", "202井段"])
            wv = None
            if well == "303井段" and rng.random() < 0.5:
                wv = "三零三井段"
            sb.sentence([sb.w("井段号"), sb.w(well, variant=wv),
                         sb.w("核对"), sb.w("一致")], punct="。")
        # 压力读数
        if rng.random() < 0.8:
            value = str(rng.choice(PRESSURE_VALUES))
            role = int(rng.integers(0, 3))
            _pressure_sentence(sb, value, role)
        # 阀门动作与插入口令
        if rng.random() < 0.45:
            cmd = rng.choice(COMMANDS)
            item_idx = sb.insert(cmd[0], cmd[1], cmd[2])
            if cmd[2] in ("valve_switch", "valve_close"):
                sb.event(cmd[2], cmd[0], item_idx, offset=0.9)
            sb.sentence([sb.w("阀门"), sb.w("动作"), sb.w("到位"),
                         sb.w("确认")], punct="。")
        if sb.level == "full" and rng.random() < 0.3:
            sb.pause(float(rng.uniform(1.5, 3.5)))


def build_file_script(idx: int, level: str = "full") -> FileScript:
    plan = FILE_PLANS[idx % len(FILE_PLANS)]
    sb = ScriptBuilder(plan, level)
    rng = sb.rng

    # 抬头
    sb.sentence([sb.w("二〇二六年十二月十二日"), sb.w("夜班巡检记录")], punct="，")
    sb.sentence([sb.w("值班员"), sb.w(plan["operator"]),
                 sb.w("天气"), sb.w("晴"), sb.w("气温"), sb.w("十二度")], punct="。")
    sb.sentence([sb.w("泵房"), sb.w("二次增压"), sb.w("各台"),
                 sb.w("泵组"), sb.w("运行"), sb.w("状态正常")], punct="。")
    sb.pause(1.4)

    if level == "dev":
        _build_generic_round(sb, 0)
        _signature(sb, idx)
        _closing(sb)
        return sb.script

    n_rounds = 4
    for r in range(n_rounds):
        _build_generic_round(sb, r)
        if r == 1:
            _signature(sb, idx)
        sb.pause(float(rng.uniform(2.0, 4.5)))

    # 额外巡视观察，保证时长与标注密度
    extra_observations = [
        [sb.w("集水井"), sb.w("水位"), sb.w("正常"), sb.w("无积水")],
        [sb.w("配电间"), sb.w("电流柜"), sb.w("温度"), sb.w("正常")],
        [sb.w("出口母管"), sb.w("压力"), sb.w("稳定"), sb.w("无渗漏")],
        [sb.w("阀门组"), sb.w("各处"), sb.w("密封"), sb.w("良好")],
        [sb.w("泵体周围"), sb.w("油污"), sb.w("已清理")],
        [sb.w("压力表"), sb.w("在校验有效期内") if False else sb.w("压力表"),
         sb.w("指示"), sb.w("准确")],
    ]
    for obs in extra_observations:
        sb.sentence(obs, punct="。")
        if rng.random() < 0.6:
            sb.pause(float(rng.uniform(1.0, 2.8)))

    _closing(sb)
    return sb.script


def _signature(sb: ScriptBuilder, idx: int):
    """每个班次注入必须覆盖的关键词/变体/难点（均标记为标注锚点）。"""
    if idx == 0:
        sb.sentence([sb.w("三号泵", variant="三零三泵", hard=True, anchor=True,
                          cond="masked_head"),
                     sb.w("当前"), sb.w("运行正常"),
                     sb.w("轰鸣"), sb.w("持续")], punct="。")
        sb.insert("启动三零三泵", "qi3 dong4 san1 ling2 san1 beng4", "pump_start")
    elif idx == 1:
        _pressure_sentence(sb, "0.42", "零点四二", hard=True, anchor=True,
                           cond="masked_head_short_reading")
        sb.sentence([sb.w("出口压力"), sb.w("读数"), sb.w("清楚")], punct="。")
    elif idx == 2:
        # 旗舰叙事：阀门切换口令/动作在前，“出口压力骤降”报读在后
        cmd_idx = sb.insert("切换三号出口阀门",
                            "qie1 huan4 san1 hao4 chu1 kou3 fa2 men2",
                            "valve_switch")
        sb.event("valve_switch", "三号出口阀门切换", cmd_idx, offset=0.9)
        sb.sentence([sb.w("三号出口阀"), sb.w("切换"), sb.w("完成")], punct="。")
        sb.pause(2.2)
        sb.sentence([sb.w("出口压力"), sb.w("由"), sb.w("0.42 MPa"),
                     sb.w("降到"), sb.w("0.28 MPa")], punct="。")
        _pressure_sentence(sb, "0.28", "零点二八", anchor=False)
        sb.sentence([sb.w("出口压力骤降", hard=True, anchor=True,
                          cond="flagship_after_valve"),
                     sb.w("立即"), sb.w("检查"), sb.w("阀门"), sb.w("开度")],
                    punct="。")
        sb.insert("注意压力", "zhu4 yi4 ya1 li4", "reminder")
    elif idx == 3:
        sb.sentence([sb.w("三号泵"), sb.w("附近"), sb.w("发现"),
                     sb.w("渗漏", variant="渗漏轻声", hard=True, anchor=True,
                          cond="masked_head_neutral_variant"),
                     sb.w("位置"), sb.w("在"), sb.w("法兰"), sb.w("处")], punct="。")
        sb.sentence([sb.w("已"), sb.w("通知"), sb.w("维修"),
                     sb.w("班组"), sb.w("处理")], punct="。")
    elif idx == 4:
        sb.sentence([sb.w("二号泵"), sb.w("出现"),
                     sb.w("汽蚀", variant="气蚀", hard=True, anchor=True,
                          cond="masked_head_homophone_variant"),
                     sb.w("伴有"), sb.w("振动"), sb.w("声响")], punct="。")
        sb.sentence([sb.w("汽蚀声", anchor=True), sb.w("间歇性"),
                     sb.w("明显"), sb.w("已"), sb.w("降负荷")], punct="。")
    elif idx == 5:
        sb.sentence([sb.w("三号泵", variant="三号机组", anchor=True,
                          cond="alias_variant"),
                     sb.w("运行"), sb.w("参数"), sb.w("正常")], punct="。")
        sb.sentence([sb.w("出口压力骤降", variant="出口压力突然下降",
                          anchor=True, cond="paraphrase_variant"),
                     sb.w("持续"), sb.w("约"), sb.w("两分钟")], punct="。")
        sb.insert("停三号机组", "ting2 san1 hao4 ji1 zu3", "pump_stop")
    elif idx == 6:
        _pressure_sentence(sb, "0.42", "零点四二兆帕", anchor=True,
                           cond="full_reading")
        sb.sentence([sb.w("303井段", variant="三零三井段", anchor=True,
                          cond="digit_well_variant"),
                     sb.w("来水"), sb.w("正常"), sb.w("井段"), sb.w("无异常")],
                    punct="。")
    elif idx == 7:
        sb.sentence([sb.w("四号泵"), sb.w("泵体异响", anchor=True,
                          cond="abnormal_alias"),
                     sb.w("较大"), sb.w("电流波动", hard=False, anchor=True)],
                    punct="。")
        sb.sentence([sb.w("阀门内漏", hard=True, anchor=True,
                          cond="masked_head"),
                     sb.w("出口阀"), sb.w("密封"), sb.w("待"), sb.w("更换")],
                    punct="。")
        cmd_idx = sb.insert("关闭四号阀", "guan1 bi4 si4 hao4 fa2", "valve_close")
        sb.event("valve_close", "四号出口阀关闭", cmd_idx, offset=0.8)


def _closing(sb: ScriptBuilder):
    sb.pause(1.6)
    sb.sentence([sb.w("本轮"), sb.w("巡检"), sb.w("结束"),
                 sb.w("各"), sb.w("设备"), sb.w("运行正常")], punct="。")
    sb.sentence([sb.w("巡检记录"), sb.w("核对"), sb.w("完毕"),
                 sb.w("值班员"), sb.w(sb.plan["operator"]),
                 sb.w("交班"), sb.w("接班员"), sb.w("李卫东"),
                 sb.w("复核"), sb.w("签字")], punct="。")
    sb.pause(1.0)


def build_all_scripts(level: str = "full") -> list[FileScript]:
    return [build_file_script(i, level) for i in range(len(FILE_PLANS))]


def render_transcript(script: FileScript) -> str:
    """把脚本渲染为人工校对转写稿文本（书面规范写法 + 标点）。"""
    out: list[str] = []
    last_token_index_by_sid: dict[int, int] = {}
    token_positions = [idx for idx, item in enumerate(script.items) if item.kind == "token"]
    for pos, idx in enumerate(token_positions):
        sid = script.items[idx].sid
        last_token_index_by_sid[sid] = pos
    token_ordinal = 0
    for idx, item in enumerate(script.items):
        if item.kind == "token":
            out.append(item.spec.text)
            sid = item.sid
            if token_ordinal == last_token_index_by_sid[sid]:
                out.append(script.punct_by_sid.get(sid, "。"))
            token_ordinal += 1
        # insert/pause 不进入转写稿
    return "".join(out) + "\n"
