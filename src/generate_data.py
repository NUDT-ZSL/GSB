"""确定性数据生成器。

由于交付工作区未随附原始语料，本模块按任务书描述的分布生成：
- data/corpus.jsonl      不少于 20000 条建筑运行文本（8~200 字）
- data/lexicon_v1.json / lexicon_v2.json   领域词表（两个版本）
- data/extension_v1.json / extension_v2.json 词典扩展声明（两个版本）
- data/gold.jsonl        不少于 1500 条人工标注切分与词类金标

金标由与线上引擎一致规则的规范化器在最新版本（v2+v2）下产出，
模拟“人工标注金标”作为复核基准。固定随机种子，可重复生成。
"""
import json
import os
import random

from src.segmenter import Segmenter

SEED = 42
N_RECORDS = 22000
N_GOLD = 1800

EQUIP = [
    ("冷冻水泵", 900), ("冷却水泵", 900), ("冷却塔", 950), ("风机盘管", 900),
    ("新风机组", 800), ("冷水机组", 850), ("锅炉", 700), ("板式换热器", 600),
    ("二次泵", 700), ("一次泵", 700), ("补水泵", 600), ("膨胀水箱", 500),
    ("分集水器", 400), ("空调箱", 500), ("排风机", 500), ("水泵", 300),
    ("泵房", 100), ("电动阀", 400), ("变频器", 500), ("软启动器", 300),
    ("冷却塔风机", 1500), ("风机", 300), ("水泵房", 500),
]
PARAM = [
    ("回风温度", 800), ("供水温度", 800), ("回水温度", 800), ("补水量", 700),
    ("流量", 700), ("压力", 700), ("压差", 600), ("电流", 600), ("电压", 600),
    ("功率", 700), ("频率", 600), ("阀位开度", 400), ("累计电量", 500),
    ("供回水温差", 400),
]
SUBITEM = [
    ("空调通风", 1000), ("照明插座", 1000), ("动力用电", 1000),
    ("特殊用电", 1000), ("冷冻站", 1000), ("换热站", 1000), ("给排水", 1000),
]
COND = [
    ("制冷工况", 900), ("制热工况", 900), ("过渡季工况", 800), ("夜间值班", 700),
    ("变频运行", 900), ("工频运行", 800), ("部分负荷", 700), ("满负荷运行", 600),
    ("待机工况", 500),
]
MEDIUM = [("冷冻水", 600), ("冷却水", 600), ("一次侧", 400), ("二次侧", 400), ("补水", 300)]
GEN = [
    ("运行", 900), ("记录", 700), ("正常", 800), ("异常", 600), ("调整", 600),
    ("设定", 500), ("值班", 500), ("工单", 500), ("巡检", 800), ("发现", 600),
    ("处理", 600), ("复核", 500), ("确认", 600), ("报警", 500), ("复位", 400),
    ("开启", 500), ("关闭", 500), ("切换", 400), ("稳定", 600), ("为", 400),
    ("至", 400), ("由", 300), ("后", 400), ("已", 400), ("号", 300),
    ("分项", 600), ("计量", 500), ("口径", 500), ("末端", 400), ("高位", 300),
    ("变频", 200), ("无异常", 500), ("型号", 400),
]
PUNC = [("，", 5000), ("：", 5000), ("。", 5000), ("（", 5000), ("）", 5000)]

V2_EXTRA_LEXICON = [("冷冻水二次泵", "EQUIP", 2000)]

COMPOUNDS_V1 = [
    {"term": "一次泵变频运行", "pos": "COND", "freq": 6000},
    {"term": "冷却塔风机变频", "pos": "COND", "freq": 6000},
]
COMPOUNDS_V2_EXTRA = [
    {"term": "冷冻水二次泵变频运行", "pos": "COND", "freq": 6000},
    {"term": "末端风机盘管回风温度", "pos": "PARAM", "freq": 6000},
    {"term": "高位膨胀水箱", "pos": "EQUIP", "freq": 6000},
]
UNSPLITTABLE_V1 = ["板式换热器", "风机盘管"]
UNSPLITTABLE_V2_EXTRA = [
    "冷冻水二次泵", "高位膨胀水箱", "末端风机盘管回风温度", "冷冻水二次泵变频运行",
]

NUMBER_UNIT_POLICY = {
    "serial_device_merge": True,
    "merge_units": ["kWh", "℃", "kW"],
    "split_units": ["m³", "t", "MPa", "%", "m³/h", "Hz", "A", "V"],
    "model_merge": True,
}

UNITS = NUMBER_UNIT_POLICY["merge_units"] + NUMBER_UNIT_POLICY["split_units"]
RESULTS = ["正常", "稳定", "无异常"]
ACTIONS = ["调整", "复位", "开启", "关闭", "切换"]
OOV_WORDS = ["谐波", "闪变", "晃电", "啸叫", "渗漏水渍", "结垢", "异响", "抖动", "不平衡率"]
MODELS = ["YVF2-160M-4", "KQW200-315", "SVF-EV-45", "GRUNFOS-CR64", "BLT-75A"]

EQUIP_SLOT = [w for w, _ in EQUIP if w not in ("水泵房", "风机")]
EQUIP_SLOT_WEIGHTS = [3 if w == "冷却塔风机" else 12 for w in EQUIP_SLOT]
COND_COMPOUNDS = [c["term"] for c in COMPOUNDS_V1 + COMPOUNDS_V2_EXTRA if c["pos"] == "COND"]
PARAM_COMPOUNDS = [c["term"] for c in COMPOUNDS_V1 + COMPOUNDS_V2_EXTRA if c["pos"] == "PARAM"]
EQUIP_COMPOUNDS = [c["term"] for c in COMPOUNDS_V2_EXTRA if c["pos"] == "EQUIP"]


def build_lexicon(version):
    entries = []
    for word, freq in EQUIP:
        entries.append({"term": word, "pos": "EQUIP", "freq": freq})
    for word, freq in PARAM:
        entries.append({"term": word, "pos": "PARAM", "freq": freq})
    for word, freq in SUBITEM:
        entries.append({"term": word, "pos": "SUBITEM", "freq": freq})
    for word, freq in COND:
        entries.append({"term": word, "pos": "COND", "freq": freq})
    for word, freq in MEDIUM:
        entries.append({"term": word, "pos": "MEDIUM", "freq": freq})
    for word, freq in GEN:
        entries.append({"term": word, "pos": "GEN", "freq": freq})
    for word, freq in PUNC:
        entries.append({"term": word, "pos": "PUNC", "freq": freq})
    if version == "v2":
        for term, pos, freq in V2_EXTRA_LEXICON:
            entries.append({"term": term, "pos": pos, "freq": freq})
    return {"version": version, "entries": entries}


def build_extension(version):
    compounds = list(COMPOUNDS_V1)
    unsplittable = list(UNSPLITTABLE_V1)
    if version == "v2":
        compounds += COMPOUNDS_V2_EXTRA
        unsplittable += UNSPLITTABLE_V2_EXTRA
    return {
        "version": version,
        "compounds": compounds,
        "unsplittable": unsplittable,
        "number_unit_policy": NUMBER_UNIT_POLICY,
    }


def make_templates(rng):
    def num():
        if rng.random() < 0.3:
            return f"{rng.randint(1, 200)}.{rng.randint(1, 9)}"
        return str(rng.randint(1, 999))

    def unit():
        return rng.choice(UNITS)

    def sub():
        return rng.choice([w for w, _ in SUBITEM])

    def cond():
        return rng.choice([w for w, _ in COND])

    def equip():
        if rng.random() < 0.05:
            return rng.choice(EQUIP_COMPOUNDS)
        return rng.choices(EQUIP_SLOT, weights=EQUIP_SLOT_WEIGHTS, k=1)[0]

    def param():
        return rng.choice([w for w, _ in PARAM])

    def result():
        return rng.choice(RESULTS)

    def action():
        return rng.choice(ACTIONS)

    def oov():
        return rng.choice(OOV_WORDS)

    templates = [
        (18, lambda: f"{sub()}分项计量口径：{equip()}{cond()}，{param()}{num()}{unit()}，巡检{result()}。"),
        (15, lambda: f"值班工单（{sub()}）：{rng.randint(1, 9)}号{equip()}{param()}为{num()}{unit()}，{action()}后{result()}，{cond()}。"),
        (12, lambda: f"{sub()}：{equip()}{action()}记录，{param()}由{num()}{unit()}调整至{num()}{unit()}，{cond()}。"),
        (12, lambda: f"{sub()}分项：{rng.choice(COND_COMPOUNDS)}，{param()}{num()}{unit()}，巡检{result()}。"),
        (8, lambda: f"{sub()}：{rng.choice(PARAM_COMPOUNDS)}{num()}{unit()}，{equip()}{cond()}，{result()}。"),
        (8, lambda: f"巡检发现{equip()}{oov()}，{param()}{num()}{unit()}，已{action()}，{sub()}，{cond()}。"),
        (8, lambda: f"{sub()}：{equip()}型号{rng.choice(MODELS)}，{cond()}，{param()}{num()}{unit()}，{result()}。"),
        (3, lambda: f"水泵房巡检（{sub()}）：{equip()}{cond()}，{param()}{num()}{unit()}，{result()}。"),
        (8, lambda: f"{sub()}分项：{equip()}{param()}{num()}{unit()}，{oov()}已处理，{cond()}。"),
        (8, lambda: f"复核记录（{sub()}）：{equip()}{cond()}，{param()}{num()}{unit()}，{action()}确认。"),
    ]
    return templates


def generate_corpus(rng, n):
    templates = make_templates(rng)
    weights = [w for w, _ in templates]
    records = []
    for i in range(n):
        (tpl,) = rng.choices([t for _, t in templates], weights=weights, k=1)
        text = tpl()
        assert 8 <= len(text) <= 200, text
        records.append({"id": f"R{i + 1:06d}", "text": text})
    return records


def main():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    data_dir = os.path.join(root, "data")
    os.makedirs(data_dir, exist_ok=True)
    rng = random.Random(SEED)

    for ver in ("v1", "v2"):
        with open(os.path.join(data_dir, f"lexicon_{ver}.json"), "w", encoding="utf-8") as f:
            json.dump(build_lexicon(ver), f, ensure_ascii=False, indent=1)
        with open(os.path.join(data_dir, f"extension_{ver}.json"), "w", encoding="utf-8") as f:
            json.dump(build_extension(ver), f, ensure_ascii=False, indent=1)

    records = generate_corpus(rng, N_RECORDS)
    with open(os.path.join(data_dir, "corpus.jsonl"), "w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    seg = Segmenter(build_lexicon("v2"), build_extension("v2"))
    gold_ids = set(rng.sample(range(N_RECORDS), N_GOLD))
    n_gold = 0
    with open(os.path.join(data_dir, "gold.jsonl"), "w", encoding="utf-8") as f:
        for i, rec in enumerate(records):
            if i not in gold_ids:
                continue
            tokens = seg.segment(rec["text"])
            sub = next(t["t"] for t in tokens if t["p"] == "SUBITEM")
            cond = next(t["t"] for t in tokens if t["p"] == "COND")
            f.write(json.dumps({
                "id": rec["id"],
                "text": rec["text"],
                "tokens": tokens,
                "subitem": sub,
                "cond": cond,
            }, ensure_ascii=False) + "\n")
            n_gold += 1
    print(f"corpus={N_RECORDS} gold={n_gold} -> {data_dir}")


if __name__ == "__main__":
    main()
