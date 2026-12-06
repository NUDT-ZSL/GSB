"""Deterministic synthetic oral-history corpus generator.

The generator intentionally creates the difficult properties required by the
task: dense spoken fillers, obsolete place names, nicknames reused by people
from different periods, multiple linked catalogue entries per paragraph, and
a small set of generator-marked pseudo negatives.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .config import canonical_json
from .utils import stable_rng


SURNAMES = [
    "赵", "钱", "孙", "李", "周", "吴", "郑", "王", "冯", "陈",
    "褚", "卫", "蒋", "沈", "韩", "杨", "朱", "秦", "尤", "许",
]
GIVEN_NAMES = [
    "桂芬", "建国", "秀兰", "志强", "海生", "玉梅", "德顺", "秀英",
    "国庆", "春华", "长海", "淑珍", "文斌", "小燕", "根生", "凤霞",
]
NICKNAMES = [
    "阿海", "老周", "小满", "阿珍", "大勇", "兰姐", "铁头", "阿福",
    "三儿", "老蔫", "阿芹", "顺子", "小琴", "二柱", "阿庆", "毛毛",
    "阿良", "桂姐", "阿春", "石头", "老蔡", "小辫儿", "阿香", "大梁",
]
ROLES = [
    "纺织厂工人", "码头搬运工", "小学教师", "供销社售货员", "机械厂钳工",
    "街道医生", "剧团演员", "粮站司磅员", "砖厂烧窑工", "邮递员",
    "居委会干事", "货车司机", "照相馆技师", "食堂厨师", "赤脚医生",
]
PLACES = [
    ("东门大街", "东关街", "城东片区"),
    ("河西码头", "下河湾", "河西片区"),
    ("红星机械厂", "旧机器局", "北门片区"),
    ("南关小学", "文庙学堂", "南关片区"),
    ("胜利桥", "永济桥", "河沿片区"),
    ("人民剧院", "同乐戏园", "中心片区"),
    ("城北粮站", "北仓", "城北片区"),
    ("工人文化宫", "老商会", "中心片区"),
    ("西郊砖厂", "西窑", "西郊片区"),
    ("青年路", "跑马街", "新城片区"),
    ("第一医院", "博爱医院", "东门片区"),
    ("柳树巷", "柳巷口", "老城片区"),
    ("红旗供销社", "公记商号", "南街片区"),
    ("火车站东货场", "铁路机务段", "车站片区"),
    ("北关铁匠铺", "北炉坊", "北关片区"),
]
ACTIVITIES = [
    "夜班交接", "防汛抢险", "扫盲班", "排演新戏", "春季招工",
    "运输调度", "街道义诊", "粮食盘点", "砖窑出窑", "电影放映",
    "民兵训练", "缝纫互助组", "黑板报比赛", "冬储白菜", "河堤巡守",
]
OBJECTS = [
    "一只铝饭盒", "一面旧铜锣", "半张粮票", "一本借书证", "三封家信",
    "一辆板车", "两盏马灯", "一捆纱线", "一张合影", "一只搪瓷缸",
    "一把木尺", "一卷施工图", "一块红袖章", "一册值班簿", "一只煤油炉",
    "一台手摇电话", "一包水泥", "一叠戏谱", "一把铁锤", "一张地图",
]
OUTCOMES = [
    "大家才把心放下来", "这件事后来传遍街坊", "队里专门开了会",
    "老邻居多年后还念叨", "档案上只留下一行字", "两家人从此走动更勤",
    "那晚一直忙到天亮", "年轻人第一次见识到阵仗", "厂里贴出了表扬信",
    "这条规矩沿用了好些年",
]
FILLERS = [
    "嗯", "呃", "啊", "那个", "就是说", "然后", "反正", "你晓得吧",
    "后来呢", "这么着", "是吧", "唉", "哟", "其实吧", "怎么说呢",
]


def _insert_fillers(text: str, rng, rate: float) -> str:
    clauses = [part for part in text.replace("。", "。|").replace("，", "，|").split("|") if part]
    output: list[str] = []
    for clause in clauses:
        if rng.random() < rate:
            output.append(rng.choice(FILLERS) + "，")
        output.append(clause)
        if rng.random() < rate:
            output.append(rng.choice(FILLERS))
    noisy = "".join(output)
    # Extra interjections ensure the tokenizer's filler-removal path is exercised.
    if rng.random() < rate:
        noisy = rng.choice(FILLERS) + "，" + noisy
    if rng.random() < rate:
        noisy += "，" + rng.choice(FILLERS) + "。"
    return noisy


def _assign_paragraph_splits(
    paragraphs: list[dict[str, Any]],
    sources: list[dict[str, Any]],
    config: dict[str, Any],
) -> None:
    """Hold out paragraphs while keeping every catalogue entry observable.

    The catalogue is an existing archive, not a set of labels to predict. Each
    event therefore contributes at least one training paragraph; the remaining
    paragraph budget follows the configured train/validation/test ratios.
    """

    rng = stable_rng(config["seed"], "split-paragraphs")
    first_paragraph_by_event: dict[str, int] = {}
    for index, paragraph in enumerate(paragraphs):
        first_paragraph_by_event.setdefault(paragraph["event_id"], index)
    forced_train = set(first_paragraph_by_event.values())
    remaining = [index for index in range(len(paragraphs)) if index not in forced_train]
    rng.shuffle(remaining)

    total = len(paragraphs)
    train_target = max(len(forced_train), int(round(total * float(config["data"]["train_ratio"]))))
    val_target = int(round(total * float(config["data"]["val_ratio"])))
    train_extra = max(0, train_target - len(forced_train))
    # Reserve all remaining rows for test if the requested ratios do not sum to 1.
    val_target = min(val_target, max(0, len(remaining) - train_extra))

    split_by_index: dict[int, str] = {index: "train" for index in forced_train}
    for index in remaining[:train_extra]:
        split_by_index[index] = "train"
    for index in remaining[train_extra : train_extra + val_target]:
        split_by_index[index] = "val"
    for index in remaining[train_extra + val_target :]:
        split_by_index[index] = "test"
    for index, (paragraph, source) in enumerate(zip(paragraphs, sources)):
        split = split_by_index[index]
        paragraph["split"] = split
        source["split"] = split


def generate_corpus(config: dict[str, Any]) -> dict[str, Any]:
    """Generate people, places, event entries, paragraphs and source records."""

    seed = int(config["seed"])
    data_cfg = config["data"]
    person_rng = stable_rng(seed, "people")
    place_rng = stable_rng(seed, "places")
    event_rng = stable_rng(seed, "events")
    paragraph_rng = stable_rng(seed, "paragraphs")
    pseudo_rng = stable_rng(seed, "pseudo-negatives")
    files_rng = stable_rng(seed, "fillers")

    num_people = int(data_cfg["num_people"])
    num_places = int(data_cfg["num_places"])
    num_events = int(data_cfg["num_events"])

    people: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for person_index in range(num_people):
        while True:
            canonical = person_rng.choice(SURNAMES) + person_rng.choice(GIVEN_NAMES)
            if canonical not in seen_names:
                seen_names.add(canonical)
                break
        era_start = 1938 + (person_index % 11) * 4
        aliases = [
            NICKNAMES[person_index % len(NICKNAMES)],
            NICKNAMES[(person_index * 7 + 5) % len(NICKNAMES)],
        ]
        if aliases[0] == aliases[1]:
            aliases[1] = NICKNAMES[(person_index * 11 + 3) % len(NICKNAMES)]
        people.append(
            {
                "person_id": f"PER-{person_index + 1:04d}",
                "canonical_name": canonical,
                "aliases": aliases,
                "era_start": era_start,
                "era": f"{era_start}年代",
                "role": ROLES[person_index % len(ROLES)],
            }
        )

    places: list[dict[str, Any]] = []
    for place_index in range(num_places):
        standard, old_name, district = PLACES[place_index % len(PLACES)]
        places.append(
            {
                "place_id": f"PLC-{place_index + 1:04d}",
                "canonical_name": standard,
                "old_names": [old_name],
                "district": district,
            }
        )

    events: list[dict[str, Any]] = []
    for event_index in range(num_events):
        person = people[event_index % num_people]
        # Each person has several events; places cycle with a small offset so
        # every anchor has both same-place/other-person and same-person/other-event
        # candidates in the catalogue.
        place = places[(event_index // num_people + event_index * 5) % num_places]
        activity = ACTIVITIES[(event_index * 3) % len(ACTIVITIES)]
        obj = OBJECTS[(event_index * 7 + event_index // 7) % len(OBJECTS)]
        outcome = OUTCOMES[(event_index * 5 + 3) % len(OUTCOMES)]
        year = person["era_start"] + (event_index // num_people) + event_rng.randint(0, 4)
        event = {
            "event_id": f"EVT-{event_index + 1:04d}",
            "person_id": person["person_id"],
            "place_id": place["place_id"],
            "activity": activity,
            "object": obj,
            "outcome": outcome,
            "year": year,
            "summary": f"{year}年在{place['canonical_name']}进行{activity}，牵涉{obj}，{outcome}。",
            "entry_id": f"EVT-{event_index + 1:04d}",
        }
        events.append(event)

    entries: list[dict[str, Any]] = []
    person_by_id = {row["person_id"]: row for row in people}
    place_by_id = {row["place_id"]: row for row in places}

    for person in people:
        entries.append(
            {
                "entry_id": person["person_id"],
                "entry_type": "person",
                "text": (
                    f"人物标准条目。标准姓名：{person['canonical_name']}。"
                    f"时代：{person['era']}。绰号：{'、'.join(person['aliases'])}。"
                    f"职业身份：{person['role']}。"
                ),
                "person_id": person["person_id"],
                "place_id": None,
                "event_id": None,
            }
        )
    for place in places:
        entries.append(
            {
                "entry_id": place["place_id"],
                "entry_type": "place",
                "text": (
                    f"地点标准条目。现名：{place['canonical_name']}。"
                    f"废弃旧称：{'、'.join(place['old_names'])}。"
                    f"所在片区：{place['district']}。"
                ),
                "person_id": None,
                "place_id": place["place_id"],
                "event_id": None,
            }
        )

    pseudo_ids_by_event: dict[str, list[str]] = {}
    pseudo_entries: list[dict[str, Any]] = []
    for event in events:
        person = person_by_id[event["person_id"]]
        place = place_by_id[event["place_id"]]
        entries.append(
            {
                "entry_id": event["entry_id"],
                "entry_type": "event",
                "text": (
                    f"事件档案条目：{event['activity']}；{event['object']}；{event['outcome']}。"
                    f"标准人物：{person['canonical_name']}（绰号：{person['aliases'][0]}）。"
                    f"标准地点：{place['canonical_name']}（旧称：{place['old_names'][0]}）。"
                    f"年份：{event['year']}。"
                ),
                "person_id": event["person_id"],
                "place_id": event["place_id"],
                "event_id": event["event_id"],
            }
        )
        if pseudo_rng.random() < float(data_cfg["pseudo_negative_rate"]):
            pseudo_id = f"EVT-P-{event['event_id'][4:]}"
            pseudo_ids_by_event[event["event_id"]] = [pseudo_id]
            pseudo_entries.append(
                {
                    "entry_id": pseudo_id,
                    "entry_type": "event",
                    "text": (
                        f"事件档案异文登记：{event['activity']}；{event['object']}；{event['outcome']}。"
                        f"标准人物：{person['canonical_name']}。地点：{place['canonical_name']}。"
                        f"年份：{event['year']}。"
                    ),
                    "person_id": event["person_id"],
                    "place_id": event["place_id"],
                    "event_id": event["event_id"],
                    "generator_pseudo_negative": True,
                    "duplicate_of": event["entry_id"],
                }
            )
    entries.extend(pseudo_entries)
    entry_by_id = {row["entry_id"]: row for row in entries}

    paragraph_templates = [
        (
            "{nickname}那时候在{old_place}，{year}年的{activity}我记着。"
            "{object}一直放在手边，后来{outcome}。"
        ),
        (
            "说起{nickname}，是在{old_place}碰见的。那年{year}，"
            "正赶上{activity}，{object}的事大家都记得，{outcome}。"
        ),
        (
            "{year}年前后，{old_place}那边办{activity}。"
            "我跟着{nickname}跑前跑后，{object}都经了手，{outcome}。"
        ),
    ]
    paragraphs: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    paragraph_number = 0
    for event in events:
        person = person_by_id[event["person_id"]]
        place = place_by_id[event["place_id"]]
        for para_index in range(int(data_cfg["paragraphs_per_event"])):
            paragraph_number += 1
            nickname = person["aliases"][para_index % len(person["aliases"])]
            old_place = place["old_names"][para_index % len(place["old_names"])]
            template = paragraph_templates[(event_rng.randrange(len(paragraph_templates)) + para_index) % len(paragraph_templates)]
            base_text = template.format(
                nickname=nickname,
                old_place=old_place,
                year=event["year"],
                activity=event["activity"],
                object=event["object"],
                outcome=event["outcome"],
            )
            noisy_text = _insert_fillers(base_text, files_rng, float(data_cfg["filler_rate"]))
            related = [
                person["person_id"],
                place["place_id"],
                event["entry_id"],
            ]
            pseudo_ids = pseudo_ids_by_event.get(event["event_id"], [])
            paragraph_id = f"PAR-{paragraph_number:06d}"
            paragraph = {
                "paragraph_id": paragraph_id,
                "text": noisy_text,
                "event_id": event["event_id"],
                "primary_entry_id": event["entry_id"],
                "related_entry_ids": related,
                "generator_pseudo_negative_entry_ids": pseudo_ids,
                "person_id": person["person_id"],
                "place_id": place["place_id"],
                "year": event["year"],
                "nickname": nickname,
                "old_place": old_place,
                "activity": event["activity"],
                "source_record_id": f"SRC-{paragraph_number:06d}",
            }
            paragraphs.append(paragraph)
            sources.append(
                {
                    "source_record_id": paragraph["source_record_id"],
                    "paragraph_id": paragraph_id,
                    "event_id": event["event_id"],
                    "person_id": person["person_id"],
                    "place_id": place["place_id"],
                    "related_entry_ids": related,
                    "template": template,
                    "generator_pseudo_negative_entry_ids": pseudo_ids,
                    "seed": seed,
                }
            )
    _assign_paragraph_splits(paragraphs, sources, config)

    corpus_payload = {
        "people": people,
        "places": places,
        "events": events,
        "entries": entries,
        "paragraphs": paragraphs,
        "sources": sources,
    }
    manifest = {
        "seed": seed,
        "generation_parameters": data_cfg,
        "counts": {
            "people": len(people),
            "places": len(places),
            "events": len(events),
            "catalogue_entries": len(entries),
            "paragraphs": len(paragraphs),
            "pseudo_negative_entries": len(pseudo_entries),
        },
        "split_counts": {
            split: sum(1 for row in paragraphs if row["split"] == split)
            for split in ("train", "val", "test")
        },
        "related_ids_per_paragraph": 3,
        "alias_collision_people": _alias_collision_count(people),
        "content_sha256": hashlib.sha256(corpus_bytes(corpus_payload)).hexdigest(),
    }
    return {
        "people": people,
        "places": places,
        "events": events,
        "entries": entries,
        "entry_by_id": entry_by_id,
        "paragraphs": paragraphs,
        "sources": sources,
        "manifest": manifest,
    }


def _alias_collision_count(people: list[dict[str, Any]]) -> int:
    owners: dict[str, set[str]] = {}
    for person in people:
        for alias in person["aliases"]:
            owners.setdefault(alias, set()).add(person["person_id"])
    return sum(1 for ids in owners.values() if len(ids) > 1)


def write_corpus(corpus: dict[str, Any], output_dir: str | Path) -> None:
    """Write stable manifests with sorted JSON and one row per line."""

    from .utils import append_jsonl, dump_json

    target = Path(output_dir)
    target.mkdir(parents=True, exist_ok=True)
    append_jsonl(target / "paragraphs.jsonl", corpus["paragraphs"])
    append_jsonl(target / "entries.jsonl", corpus["entries"])
    append_jsonl(target / "sources.jsonl", corpus["sources"])
    append_jsonl(target / "people.jsonl", corpus["people"])
    append_jsonl(target / "places.jsonl", corpus["places"])
    append_jsonl(target / "events.jsonl", corpus["events"])
    dump_json(target / "generation_manifest.json", corpus["manifest"])


def corpus_bytes(corpus: dict[str, Any]) -> bytes:
    """Canonical serialized payload used to prove byte-level reproducibility."""

    payload = {
        "people": corpus["people"],
        "places": corpus["places"],
        "events": corpus["events"],
        "entries": corpus["entries"],
        "paragraphs": corpus["paragraphs"],
        "sources": corpus["sources"],
    }
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")

