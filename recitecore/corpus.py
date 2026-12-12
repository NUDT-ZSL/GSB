"""校本诗词吟诵词条种子语料（锚点标注版）。

每条种子含若干小句 ``clauses``（纯汉字）与锚点标注 ``ann``。
锚点解析由生成器完成：在指定小句（``c``，缺省为全文拼接）中查找子串 ``a``，
目标字位 = 锚点起点 + ``off``（默认 0；目标为锚点末字时用 ``off=-1`` 或显式偏移）。
``all=True`` 时对锚点单字的所有出现位置生效。

标注键：
  k=rhyme/entering/neutral/mask/conflict：提示/现象；
  k=poly：多音字语境，附 ctx/std=[py,tone]/def=[py,tone]；
  k=rev：词条库初始标注缺陷，d=sandhi|neutral|poly；
  k=synth：合成录音缺陷，d=revert_tone|full_neutral|default_poly|long_entering。
"""
from __future__ import annotations

CITATION_READINGS: dict[str, list] = {
    "子": ["zi", 3], "的": ["di", 4], "了": ["liao", 3], "着": ["zhuo", 2],
    "过": ["guo", 4], "们": ["men", 2], "头": ["tou", 2], "里": ["li", 3],
    "吗": ["ma", 3], "吧": ["ba", 1], "呢": ["ni", 2], "啊": ["a", 1],
    "一": ["yi", 1], "不": ["bu", 4],
}

SEEDS: list[dict] = [
    {
        "eid": "SHI-001", "title": "静夜思", "author": "李白",
        "clauses": ["床前明月光", "疑是地上霜", "举头望明月", "低头思故乡"],
        "ann": [
            {"a": "月", "k": "entering", "all": True},
            {"a": "地", "k": "entering"},
            {"a": "光", "k": "rhyme"}, {"a": "霜", "k": "rhyme"}, {"a": "乡", "k": "rhyme"},
        ],
    },
    {
        "eid": "SHI-002", "title": "春晓", "author": "孟浩然",
        "clauses": ["春眠不觉晓", "处处闻啼鸟", "夜来风雨声", "花落知多少"],
        "ann": [
            {"a": "晓", "k": "rhyme"}, {"a": "鸟", "k": "rhyme"}, {"a": "少", "k": "rhyme"},
            {"a": "夜", "k": "entering"}, {"a": "落", "k": "entering"},
            {"a": "少", "k": "poly", "ctx": "duoshao", "std": ["shao", 3], "def": ["shao", 1]},
        ],
    },
    {
        "eid": "SHI-003", "title": "登鹳雀楼", "author": "王之涣",
        "clauses": ["白日依山尽", "黄河入海流", "欲穷千里目", "更上一层楼"],
        "ann": [
            {"a": "白", "k": "entering"}, {"a": "日", "k": "entering"},
            {"a": "入", "k": "entering"}, {"a": "流", "k": "rhyme"},
            {"a": "目", "k": "entering"},
            {"a": "更", "k": "poly", "ctx": "geng_add", "std": ["geng", 4], "def": ["geng", 1]},
            {"a": "层", "k": "entering"}, {"a": "楼", "k": "rhyme"},
            {"a": "一", "c": 3, "k": "rev", "d": "sandhi"},
        ],
    },
    {
        "eid": "SHI-004", "title": "江雪", "author": "柳宗元",
        "clauses": ["千山鸟飞绝", "万径人踪灭", "孤舟蓑笠翁", "独钓寒江雪"],
        "ann": [
            {"a": "绝", "k": "entering"}, {"a": "绝", "k": "rhyme"},
            {"a": "灭", "k": "entering"}, {"a": "灭", "k": "rhyme"},
            {"a": "笠", "k": "entering"}, {"a": "独", "k": "entering"},
            {"a": "雪", "k": "entering"}, {"a": "雪", "k": "rhyme"},
            {"a": "绝", "k": "synth", "d": "long_entering"},
            {"a": "灭", "k": "synth", "d": "long_entering"},
        ],
    },
    {
        "eid": "SHI-005", "title": "山行", "author": "杜牧",
        "clauses": ["远上寒山石径斜", "白云生处有人家", "停车坐爱枫林晚", "霜叶红于二月花"],
        "ann": [
            {"a": "石", "k": "entering"},
            {"a": "斜", "k": "poly", "ctx": "rhyme_xa", "std": ["xia", 2], "def": ["xie", 2]},
            {"a": "斜", "k": "rhyme"},
            {"a": "白", "c": 1, "k": "entering"}, {"a": "家", "k": "rhyme"},
            {"a": "叶", "k": "entering"}, {"a": "月", "c": 3, "k": "entering"},
            {"a": "花", "k": "rhyme"},
            {"a": "斜", "k": "rev", "d": "poly"},
            {"a": "斜", "k": "synth", "d": "default_poly", "payload": ["xie", 2]},
        ],
    },
    {
        "eid": "SHI-006", "title": "清明", "author": "杜牧",
        "clauses": ["清明时节雨纷纷", "路上行人欲断魂", "借问酒家何处有", "牧童遥指杏花村"],
        "ann": [
            {"a": "节", "k": "entering"},
            {"a": "行", "c": 1, "k": "poly", "ctx": "xingren", "std": ["xing", 2], "def": ["hang", 2]},
            {"a": "魂", "k": "rhyme"},
            {"a": "处", "c": 2, "k": "poly", "ctx": "hechu", "std": ["chu", 4], "def": ["chu", 3]},
            {"a": "童", "k": "entering"}, {"a": "村", "k": "rhyme"},
            {"a": "行", "c": 1, "k": "synth", "d": "default_poly", "payload": ["hang", 2]},
        ],
    },
    {
        "eid": "SHI-007", "title": "绝句", "author": "杜甫",
        "clauses": ["两个黄鹂鸣翠柳", "一行白鹭上青天", "窗含西岭千秋雪", "门泊东吴万里船"],
        "ann": [
            {"a": "行", "c": 1, "k": "poly", "ctx": "yihang_row", "std": ["hang", 2], "def": ["xing", 2]},
            {"a": "白", "c": 1, "k": "entering"},
            {"a": "雪", "k": "entering"}, {"a": "泊", "k": "entering"},
            {"a": "船", "k": "rhyme"},
            {"a": "行", "c": 1, "k": "synth", "d": "default_poly", "payload": ["xing", 2]},
        ],
    },
    {
        "eid": "SHI-008", "title": "春夜喜雨", "author": "杜甫",
        "clauses": ["好雨知时节", "当春乃发生", "随风潜入夜", "润物细无声",
                    "野径云俱黑", "江船火独明", "晓看红湿处", "花重锦官城"],
        "ann": [
            {"a": "好", "c": 0, "k": "rev", "d": "sandhi"},
            {"a": "时", "k": "entering"}, {"a": "生", "k": "entering"}, {"a": "生", "k": "rhyme"},
            {"a": "入", "c": 2, "k": "entering"}, {"a": "夜", "c": 2, "k": "entering"},
            {"a": "声", "k": "rhyme"},
            {"a": "黑", "k": "entering"},
            {"a": "独", "k": "entering"}, {"a": "明", "k": "entering"}, {"a": "明", "k": "rhyme"},
            {"a": "看", "k": "poly", "ctx": "xiaokan", "std": ["kan", 4], "def": ["kan", 1]},
            {"a": "重", "c": 7, "k": "poly", "ctx": "huazhong_heavy", "std": ["zhong", 4], "def": ["chong", 2]},
            {"a": "城", "k": "entering"}, {"a": "城", "k": "rhyme"},
            {"a": "好", "c": 0, "k": "synth", "d": "revert_tone"},
        ],
    },
    {
        "eid": "SHI-009", "title": "寻隐者不遇", "author": "贾岛",
        "clauses": ["松下问童子", "言师采药去", "只在此山中", "云深不知处"],
        "ann": [
            {"a": "子", "c": 0, "k": "poly", "ctx": "tongzi_classical", "std": ["zi", 3], "def": ["zi", 0]},
            {"a": "去", "k": "rhyme"},
            {"a": "只", "c": 2, "k": "poly", "ctx": "zhizai", "std": ["zhi", 3], "def": ["zhi", 1]},
            {"a": "处", "c": 3, "k": "poly", "ctx": "buchuzhu", "std": ["chu", 4], "def": ["chu", 3]},
            {"a": "处", "c": 3, "k": "rhyme"},
        ],
    },
    {
        "eid": "SHI-010", "title": "芙蓉楼送辛渐", "author": "王昌龄",
        "clauses": ["寒雨连江夜入吴", "平明送客楚山孤", "洛阳亲友如相问", "一片冰心在玉壶"],
        "ann": [
            {"a": "入", "c": 0, "k": "entering"},
            {"a": "玉", "k": "entering"}, {"a": "壶", "k": "rhyme"},
        ],
    },
    {
        "eid": "SHI-011", "title": "出塞", "author": "王昌龄",
        "clauses": ["秦时明月汉时关", "万里长征人未还", "但使龙城飞将在", "不教胡马度阴山"],
        "ann": [
            {"a": "月", "c": 0, "k": "entering"}, {"a": "关", "k": "rhyme"},
            {"a": "还", "c": 1, "k": "poly", "ctx": "huan_return", "std": ["huan", 2], "def": ["hai", 2]},
            {"a": "将", "c": 2, "k": "poly", "ctx": "feijiang_general", "std": ["jiang", 4], "def": ["jiang", 1]},
            {"a": "教", "c": 3, "k": "poly", "ctx": "jiao_make", "std": ["jiao", 4], "def": ["jiao", 1]},
            {"a": "度", "c": 3, "k": "poly", "ctx": "du_cross", "std": ["du", 4], "def": ["duo", 2]},
            {"a": "山", "c": 3, "k": "rhyme"},
            {"a": "教", "c": 3, "k": "rev", "d": "poly"},
        ],
    },
    {
        "eid": "SHI-012", "title": "题西林壁", "author": "苏轼",
        "clauses": ["横看成岭侧成峰", "远近高低各不同", "不识庐山真面目", "只缘身在此山中"],
        "ann": [
            {"a": "横", "k": "poly", "ctx": "hengkan", "std": ["heng", 2], "def": ["heng", 4]},
            {"a": "侧", "k": "entering"}, {"a": "峰", "k": "rhyme"},
            {"a": "各", "k": "entering"},
            {"a": "识", "c": 2, "k": "poly", "ctx": "bushi_shi", "std": ["shi", 2], "def": ["zhi", 4]},
            {"a": "目", "k": "entering"}, {"a": "中", "c": 3, "k": "rhyme"},
        ],
    },
    {
        "eid": "SHI-013", "title": "泊船瓜洲", "author": "王安石",
        "clauses": ["京口瓜洲一水间", "钟山只隔数重山", "春风又绿江南岸", "明月何时照我还"],
        "ann": [
            {"a": "间", "c": 0, "k": "poly", "ctx": "yishuijian_separate", "std": ["jian", 4], "def": ["jian", 1]},
            {"a": "间", "c": 0, "k": "rhyme"},
            {"a": "隔", "k": "entering"},
            {"a": "重", "c": 1, "k": "poly", "ctx": "shuchong_several", "std": ["chong", 2], "def": ["zhong", 4]},
            {"a": "山", "c": 1, "k": "rhyme"},
            {"a": "绿", "c": 2, "k": "poly", "ctx": "lv_green", "std": ["lv", 4], "def": ["lu", 4]},
            {"a": "月", "c": 3, "k": "entering"},
            {"a": "还", "c": 3, "k": "poly", "ctx": "huan_return", "std": ["huan", 2], "def": ["hai", 2]},
            {"a": "还", "c": 3, "k": "rhyme"},
            {"a": "间", "c": 0, "k": "rev", "d": "poly"},
        ],
    },
    {
        "eid": "SHI-014", "title": "元日", "author": "王安石",
        "clauses": ["爆竹声中一岁除", "春风送暖入屠苏", "千门万户曈曈日", "总把新桃换旧符"],
        "ann": [
            {"a": "竹", "k": "entering"},
            {"a": "除", "k": "rhyme"},
            {"a": "入", "c": 1, "k": "entering"}, {"a": "苏", "k": "rhyme"},
            {"a": "日", "c": 2, "k": "entering"},
            {"a": "符", "k": "rhyme"},
        ],
    },
    {
        "eid": "SHI-015", "title": "小池", "author": "杨万里",
        "clauses": ["泉眼无声惜细流", "树阴照水爱晴柔", "小荷才露尖尖角", "早有蜻蜓立上头"],
        "ann": [
            {"a": "惜", "k": "entering"}, {"a": "流", "k": "rhyme"},
            {"a": "柔", "k": "rhyme"},
            {"a": "露", "c": 2, "k": "poly", "ctx": "cai_lu", "std": ["lu", 4], "def": ["lou", 4]},
            {"a": "角", "c": 2, "k": "poly", "ctx": "jianjiao", "std": ["jiao", 3], "def": ["jue", 2]},
            {"a": "立", "c": 3, "k": "entering"}, {"a": "头", "c": 3, "k": "rhyme"},
        ],
    },
    {
        "eid": "SHI-016", "title": "晓出净慈寺送林子方", "author": "杨万里",
        "clauses": ["毕竟西湖六月中", "风光不与四时同", "接天莲叶无穷碧", "映日荷花别样红"],
        "ann": [
            {"a": "毕", "k": "entering"}, {"a": "六", "k": "entering"}, {"a": "月", "c": 0, "k": "entering"},
            {"a": "同", "k": "rhyme"},
            {"a": "接", "k": "entering"}, {"a": "叶", "k": "entering"}, {"a": "碧", "k": "entering"},
            {"a": "日", "c": 3, "k": "entering"}, {"a": "别", "k": "entering"}, {"a": "红", "k": "rhyme"},
        ],
    },
    {
        "eid": "SHI-017", "title": "示儿", "author": "陆游",
        "clauses": ["死去元知万事空", "但悲不见九州同", "王师北定中原日", "家祭无忘告乃翁"],
        "ann": [
            {"a": "空", "c": 0, "k": "poly", "ctx": "wanshikong", "std": ["kong", 1], "def": ["kong", 4]},
            {"a": "空", "c": 0, "k": "rhyme"},
            {"a": "不见", "c": 1, "off": 0, "k": "synth", "d": "revert_tone"},
            {"a": "同", "k": "rhyme"},
            {"a": "王", "c": 2, "k": "poly", "ctx": "wangshi", "std": ["wang", 2], "def": ["wang", 4]},
            {"a": "日", "c": 2, "k": "entering"},
            {"a": "忘", "c": 3, "k": "poly", "ctx": "wuwang", "std": ["wang", 4], "def": ["wang", 1]},
            {"a": "翁", "k": "rhyme"},
        ],
    },
    {
        "eid": "SHI-018", "title": "己亥杂诗", "author": "龚自珍",
        "clauses": ["九州生气恃风雷", "万马齐喑究可哀", "我劝天公重抖擞", "不拘一格降人材"],
        "ann": [
            {"a": "雷", "k": "rhyme"}, {"a": "哀", "k": "rhyme"},
            {"a": "重", "c": 2, "k": "poly", "ctx": "chong_dousou", "std": ["chong", 2], "def": ["zhong", 4]},
            {"a": "格", "k": "entering"},
            {"a": "降", "c": 3, "k": "poly", "ctx": "jiang_rencai", "std": ["jiang", 4], "def": ["xiang", 2]},
            {"a": "材", "k": "rhyme"},
        ],
    },
    {
        "eid": "SHI-019", "title": "竹石", "author": "郑燮",
        "clauses": ["咬定青山不放松", "立根原在破岩中", "千磨万击还坚劲", "任尔东西南北风"],
        "ann": [
            {"a": "不放", "c": 0, "off": 0, "k": "rev", "d": "sandhi"},
            {"a": "松", "k": "rhyme"},
            {"a": "立", "c": 1, "k": "entering"}, {"a": "中", "c": 1, "k": "rhyme"},
            {"a": "磨", "c": 2, "k": "poly", "ctx": "qianmo", "std": ["mo", 2], "def": ["mo", 4]},
            {"a": "击", "k": "entering"},
            {"a": "还", "c": 2, "k": "poly", "ctx": "hai_jianjin", "std": ["hai", 2], "def": ["huan", 2]},
            {"a": "劲", "c": 2, "k": "poly", "ctx": "jianjing", "std": ["jing", 4], "def": ["jin", 1]},
            {"a": "任", "c": 3, "k": "poly", "ctx": "ren_er", "std": ["ren", 4], "def": ["ren", 2]},
            {"a": "北", "c": 3, "k": "entering"}, {"a": "风", "c": 3, "k": "rhyme"},
        ],
    },
    {
        "eid": "SHI-020", "title": "咏鹅", "author": "骆宾王",
        "clauses": ["鹅鹅鹅", "曲项向天歌", "白毛浮绿水", "红掌拨清波"],
        "ann": [
            {"a": "曲", "c": 1, "k": "poly", "ctx": "quxiang", "std": ["qu", 1], "def": ["qu", 3]},
            {"a": "歌", "k": "rhyme"},
            {"a": "白", "c": 2, "k": "entering"},
            {"a": "绿", "c": 2, "k": "poly", "ctx": "lvshui", "std": ["lv", 4], "def": ["lu", 4]},
            {"a": "拨", "k": "entering"}, {"a": "波", "k": "entering"}, {"a": "波", "k": "rhyme"},
        ],
    },
    {
        "eid": "SHI-021", "title": "悯农", "author": "李绅",
        "clauses": ["锄禾日当午", "汗滴禾下土", "谁知盘中餐", "粒粒皆辛苦"],
        "ann": [
            {"a": "日", "c": 0, "k": "entering"},
            {"a": "当", "c": 0, "k": "poly", "ctx": "dangwu", "std": ["dang", 1], "def": ["dang", 4]},
            {"a": "午", "k": "rhyme"},
            {"a": "滴", "c": 1, "k": "entering"}, {"a": "土", "k": "rhyme"},
            {"a": "粒", "c": 3, "k": "entering", "all": True},
            {"a": "苦", "k": "rhyme"},
        ],
    },
    {
        "eid": "SHI-022", "title": "游子吟", "author": "孟郊",
        "clauses": ["慈母手中线", "游子身上衣", "临行密密缝", "意恐迟迟归",
                    "谁言寸草心", "报得三春晖"],
        "ann": [
            {"a": "子", "c": 1, "k": "poly", "ctx": "youzi_classical", "std": ["zi", 3], "def": ["zi", 0]},
            {"a": "衣", "k": "rhyme"},
            {"a": "密", "c": 2, "k": "entering"},
            {"a": "缝", "c": 2, "k": "poly", "ctx": "mifeng", "std": ["feng", 2], "def": ["feng", 4]},
            {"a": "归", "k": "rhyme"},
            {"a": "得", "c": 5, "k": "entering"}, {"a": "晖", "c": 5, "k": "rhyme"},
        ],
    },
    {
        "eid": "SHI-023", "title": "山村咏怀", "author": "邵雍",
        "clauses": ["一去二三里", "烟村四五家", "亭台六七座", "八九十枝花"],
        "ann": [
            {"a": "一", "c": 0, "k": "rev", "d": "sandhi"},
            {"a": "一", "c": 0, "k": "synth", "d": "revert_tone"},
            {"a": "家", "c": 1, "k": "rhyme"}, {"a": "座", "c": 2, "k": "rhyme"},
            {"a": "六", "c": 2, "k": "entering"}, {"a": "七", "c": 2, "k": "entering"},
            {"a": "八", "c": 3, "k": "entering"}, {"a": "十", "c": 3, "k": "entering"},
            {"a": "花", "c": 3, "k": "rhyme"},
        ],
    },
    {
        "eid": "SHI-024", "title": "画鸡", "author": "唐寅",
        "clauses": ["头上红冠不用裁", "满身雪白走将来", "平生不敢轻言语", "一叫千门万户开"],
        "ann": [
            {"a": "冠", "c": 0, "k": "poly", "ctx": "hongguan", "std": ["guan", 1], "def": ["guan", 4]},
            {"a": "裁", "k": "rhyme"},
            {"a": "雪", "c": 1, "k": "entering"}, {"a": "白", "c": 1, "k": "entering"},
            {"a": "不", "c": 2, "k": "sandhi_note"},
            {"a": "开", "k": "rhyme"},
        ],
    },
    {
        "eid": "SHI-025", "title": "锦瑟", "author": "李商隐",
        "clauses": ["锦瑟无端五十弦", "一弦一柱思华年", "庄生晓梦迷蝴蝶", "望帝春心托杜鹃"],
        "ann": [
            {"a": "瑟", "k": "entering"}, {"a": "十", "c": 0, "k": "entering"},
            {"a": "弦", "c": 0, "k": "rhyme"},
            {"a": "一柱", "c": 1, "off": 0, "k": "rev", "d": "sandhi"},
            {"a": "思", "c": 1, "k": "poly", "ctx": "sihuonian", "std": ["si", 1], "def": ["si", 4]},
            {"a": "年", "c": 1, "k": "rhyme"},
            {"a": "蝶", "c": 2, "k": "entering"},
            {"a": "鹃", "k": "rhyme"},
        ],
    },
    {
        "eid": "SHI-026", "title": "登幽州台歌", "author": "陈子昂",
        "clauses": ["前不见古人", "后不见来者", "念天地之悠悠", "独怆然而涕下"],
        "ann": [
            {"a": "不", "c": 0, "k": "synth", "d": "revert_tone"},
            {"a": "独", "c": 3, "k": "entering"}, {"a": "下", "c": 3, "k": "rhyme"},
        ],
    },
    {
        "eid": "SHI-027", "title": "使至塞上", "author": "王维",
        "clauses": ["单车欲问边", "属国过居延", "征蓬出汉塞", "归雁入胡天",
                    "大漠孤烟直", "长河落日圆", "萧关逢候骑", "都护在燕然"],
        "ann": [
            {"a": "边", "c": 0, "k": "rhyme"},
            {"a": "国", "c": 1, "k": "entering"},
            {"a": "延", "c": 1, "k": "rhyme"},
            {"a": "出", "c": 2, "k": "entering"},
            {"a": "入", "c": 3, "k": "entering"}, {"a": "天", "c": 3, "k": "rhyme"},
            {"a": "直", "c": 4, "k": "entering"},
            {"a": "落", "c": 5, "k": "entering"}, {"a": "日", "c": 5, "k": "entering"},
            {"a": "圆", "c": 5, "k": "rhyme"},
            {"a": "骑", "c": 6, "k": "poly", "ctx": "houqi_cavalry", "std": ["ji", 4], "def": ["qi", 2]},
            {"a": "燕", "c": 7, "k": "poly", "ctx": "yanran", "std": ["yan", 1], "def": ["yan", 4]},
            {"a": "然", "c": 7, "k": "rhyme"},
        ],
    },
    {
        "eid": "SHI-028", "title": "钱塘湖春行", "author": "白居易",
        "clauses": ["孤山寺北贾亭西", "水面初平云脚低", "几处早莺争暖树", "谁家新燕啄春泥",
                    "乱花渐欲迷人眼", "浅草才能没马蹄", "最爱湖东行不足", "绿杨阴里白沙堤"],
        "ann": [
            {"a": "西", "c": 0, "k": "rhyme"},
            {"a": "脚", "c": 1, "k": "poly", "ctx": "yunjiao", "std": ["jiao", 3], "def": ["jue", 2]},
            {"a": "低", "c": 1, "k": "rhyme"},
            {"a": "几", "c": 2, "k": "poly", "ctx": "jichu", "std": ["ji", 3], "def": ["ji", 1]},
            {"a": "啄", "c": 3, "k": "entering"}, {"a": "泥", "c": 3, "k": "rhyme"},
            {"a": "没", "c": 5, "k": "poly", "ctx": "mo_mat", "std": ["mo", 4], "def": ["mei", 2]},
            {"a": "蹄", "c": 5, "k": "rhyme"},
            {"a": "行", "c": 6, "k": "poly", "ctx": "xingbuzu", "std": ["xing", 2], "def": ["hang", 2]},
            {"a": "足", "c": 6, "k": "entering"},
            {"a": "绿", "c": 7, "k": "poly", "ctx": "lyuyang", "std": ["lv", 4], "def": ["lu", 4]},
            {"a": "白", "c": 7, "k": "entering"}, {"a": "堤", "c": 7, "k": "rhyme"},
        ],
    },
    {
        "eid": "SHI-029", "title": "西江月·夜行黄沙道中", "author": "辛弃疾",
        "clauses": ["明月别枝惊鹊", "清风半夜鸣蝉", "稻花香里说丰年", "听取蛙声一片",
                    "七八个星天外", "两三点雨山前", "旧时茅店社林边", "路转溪桥忽见"],
        "ann": [
            {"a": "别", "c": 0, "k": "entering"}, {"a": "鹊", "c": 0, "k": "entering"},
            {"a": "夜", "c": 1, "k": "entering"}, {"a": "蝉", "c": 1, "k": "rhyme"},
            {"a": "年", "c": 2, "k": "rhyme"},
            {"a": "片", "c": 3, "k": "rhyme"},
            {"a": "七", "c": 4, "k": "entering"}, {"a": "八", "c": 4, "k": "entering"},
            {"a": "前", "c": 5, "k": "rhyme"},
            {"a": "见", "c": 7, "k": "poly", "ctx": "hujian_appear", "std": ["xian", 4], "def": ["jian", 4]},
            {"a": "见", "c": 7, "k": "rhyme"},
        ],
    },
    {
        "eid": "SHI-030", "title": "如梦令", "author": "李清照",
        "clauses": ["昨夜雨疏风骤", "浓睡不消残酒", "试问卷帘人", "却道海棠依旧",
                    "知否知否", "应是绿肥红瘦"],
        "ann": [
            {"a": "昨", "c": 0, "k": "entering"}, {"a": "夜", "c": 0, "k": "entering"},
            {"a": "酒", "c": 1, "k": "rhyme"},
            {"a": "却", "c": 3, "k": "entering"}, {"a": "旧", "c": 3, "k": "rhyme"},
            {"a": "否", "c": 4, "k": "poly", "ctx": "zhifou", "std": ["fou", 3], "def": ["pi", 3], "all": True},
            {"a": "绿", "c": 5, "k": "poly", "ctx": "lvfei", "std": ["lv", 4], "def": ["lu", 4]},
            {"a": "瘦", "c": 5, "k": "rhyme"},
        ],
    },
    # ---------------- 校本吟诵练习：轻声后缀与冲突格式 ----------------
    {
        "eid": "PRC-001", "title": "吟诵练习·轻声词（一）", "author": "教研组",
        "clauses": ["桌子上放着椅子", "孩子指着儿子笑", "红色的桌子干净", "我们坐在院子里"],
        "boundary": "all_monosyllabic",
        "ann": [
            {"a": "子", "c": 0, "k": "neutral"}, {"a": "着", "c": 0, "k": "neutral"},
            {"a": "子", "c": 0, "k": "neutral"},
            {"a": "子", "c": 1, "k": "neutral"}, {"a": "着", "c": 1, "k": "neutral"},
            {"a": "子", "c": 1, "k": "neutral"},
            {"a": "的", "c": 2, "k": "neutral"},
            {"a": "们", "c": 3, "k": "neutral"}, {"a": "子", "c": 3, "k": "neutral"},
            {"a": "里", "c": 3, "k": "neutral"},
            {"a": "桌子", "c": 0, "off": 1, "k": "rev", "d": "neutral"},
            {"a": "的", "c": 2, "k": "synth", "d": "full_neutral"},
        ],
    },
    {
        "eid": "PRC-002", "title": "吟诵练习·一不冲突格式", "author": "教研组",
        "clauses": ["是不是春天来了", "看一看山听一听水", "行不行好不好", "他不是不要去"],
        "ann": [
            {"a": "不", "c": 0, "k": "conflict"},
            {"a": "一", "c": 1, "k": "conflict", "all": True},
            {"a": "不", "c": 2, "k": "conflict", "all": True},
            {"a": "不", "c": 0, "k": "rev", "d": "neutral"},
            {"a": "看一看", "c": 1, "off": 1, "k": "synth", "d": "revert_tone"},
        ],
    },
    {
        "eid": "PRC-003", "title": "吟诵练习·上声连读", "author": "教研组",
        "clauses": ["小马吃草", "我有五把伞", "洗钱不如洗马", "美好理想"],
        "ann": [
            {"a": "小马", "c": 0, "off": 0, "k": "rev", "d": "sandhi"},
            {"a": "有", "c": 1, "k": "synth", "d": "revert_tone"},
        ],
    },
    {
        "eid": "PRC-004", "title": "吟诵练习·多音字语境", "author": "教研组",
        "clauses": ["银行行长爱行走", "音乐快乐乐融融", "还书还是还人情", "重老师重检查"],
        "ann": [
            {"a": "银行", "c": 0, "off": 1, "k": "poly", "ctx": "yinhang", "std": ["hang", 2], "def": ["xing", 2]},
            {"a": "行长", "c": 0, "off": 0, "k": "poly", "ctx": "hangzhang", "std": ["hang", 2], "def": ["xing", 2]},
            {"a": "行走", "c": 0, "off": 0, "k": "poly", "ctx": "xingzou", "std": ["xing", 2], "def": ["hang", 2]},
            {"a": "音乐", "c": 1, "off": 1, "k": "poly", "ctx": "yinyue", "std": ["yue", 4], "def": ["le", 4]},
            {"a": "快乐", "c": 1, "off": 1, "k": "poly", "ctx": "kuaile", "std": ["le", 4], "def": ["yue", 4]},
            {"a": "还书", "c": 2, "off": 0, "k": "poly", "ctx": "huanshu", "std": ["huan", 2], "def": ["hai", 2]},
            {"a": "还是", "c": 2, "off": 0, "k": "poly", "ctx": "haishi", "std": ["hai", 2], "def": ["huan", 2]},
            {"a": "重老师", "c": 3, "off": 0, "k": "poly", "ctx": "zhonglaoshi", "std": ["zhong", 4], "def": ["chong", 2]},
            {"a": "重检查", "c": 3, "off": 0, "k": "poly", "ctx": "chongjiancha", "std": ["chong", 2], "def": ["zhong", 4]},
            {"a": "银行", "c": 0, "off": 1, "k": "rev", "d": "poly"},
            {"a": "音乐", "c": 1, "off": 1, "k": "synth", "d": "default_poly", "payload": ["le", 4]},
        ],
    },
    # ---------------- 边界条目 ----------------
    {"eid": "BND-ONE-01", "title": "一字词条·月", "author": "教研组",
     "clauses": ["月"], "boundary": "single_char", "ann": []},
    {"eid": "BND-ONE-02", "title": "一字词条·山", "author": "教研组",
     "clauses": ["山"], "boundary": "single_char", "ann": []},
    {"eid": "BND-MONO-01", "title": "单音节字词条·江山", "author": "教研组",
     "clauses": ["江山"], "boundary": "all_monosyllabic", "ann": []},
    {"eid": "BND-MONO-02", "title": "单音节字词条·风云", "author": "教研组",
     "clauses": ["风云"], "boundary": "all_monosyllabic", "ann": []},
    {"eid": "BND-NOPAUSE-01", "title": "无停顿标记词条·连读句", "author": "教研组",
     "clauses": ["春眠不觉晓处处闻啼鸟"], "boundary": "no_pause_marker",
     "ann": [{"a": "觉", "k": "entering"}]},
    {"eid": "BND-MASK-01", "title": "掩蔽边界词条·噪声段", "author": "教研组",
     "clauses": ["明月松间照清泉石上流"], "boundary": "no_pause_marker",
     "ann": [{"a": "月", "k": "entering"}, {"a": "石", "k": "entering"},
             {"a": "流", "k": "mask"}]},
]


def all_seed_text() -> str:
    return "\n".join("".join(s["clauses"]) for s in SEEDS)


def seed_by_id(eid: str) -> dict | None:
    for s in SEEDS:
        if s["eid"] == eid:
            return s
    return None
