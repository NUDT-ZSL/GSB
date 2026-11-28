from __future__ import annotations

import random
from typing import Any

from .model import (
    Canvas,
    InsertSlot,
    Project,
    Scene,
    SfxPoint,
    Style,
    Subtitle,
    VersionTrack,
    Voiceover,
)


ARABIC_TEXTS = (
    "مرحبًا بكم في نشرة الإذاعة الدولية، حيث نتابع أهم الأخبار من المنطقة والعالم مع تقارير ميدانية مباشرة.",
    "قال المتحدث باسم البعثة: «(النسخة العربية) تعمل 24/7 بالتعاون مع BBC عربي» في تغطية مشتركة.",
    "تغطية خاصة من [القدس) عند الساعة 08:30 صباحًا، مع مراسلنا في الميدان وشهادة شهود عيان.",
    "نستمع الآن إلى تقرير خاص عن المهرجان الثقافي الدولي في العاصمة، بمشاركة 18 فرقة من 11 دولة.",
    "تحذير: رياح قوية متوقعة مساء اليوم، يرجى توخي الحذر أثناء التنقل على الطرق الرئيسية والفرعية.",
    "في مقابلة حصرية، تحدث الوزير عن خطة التنمية الجديدة حتى عام 2030، وعن مشروعات الطاقة المتجددة.",
    "نعود إليكم بعد فاصل قصير لمتابعة النشرة الاقتصادية والتقارير المحلية، إضافة إلى أسعار العملات.",
    "افتتاح الاستوديو الجديد \U0010ffff في تمام الساعة 10:15، مع بث مباشر يغطي فعاليات الافتتاح.",
    "ختامًا، نشكركم على متابعة النشرة، ونلتقي بكم غدًا في الموعد نفسه مع آخر المستجدات .",
)

HEBREW_TEXTS = (
    "שלום וברוכים הבאים למהדורת החדשות הבינלאומית, עם דיווחים חיים מהשטח ומהערים המרכזיות.",
    "דובר המשלחת אמר: «(הגרסה העברית) פועלת 24/7 בשיתוף עם BBC עברית» בסיקור משותף.",
    "סיקור מיוחד מירושלים בשעה 08:30, עם כתבנו ועדויות של תושבים מהאזור.",
    "נשמע כעת כתבה על הפסטיבל התרבותי הבינלאומי בבירה, בהשתתפות 18 להקות מ-11 מדינות.",
    "אזהרה: רוחות חזקות צפויות הערב. יש לנקוט משנה זהירות בכבישים הראשיים והמשניים.",
    "בראיון בלעדי דיבר השר על תוכנית הפיתוח החדשה עד שנת 2030 ועל פרויקטי האנרגיה המתחדשת.",
    "נחזור אליכם לאחר הפסקה קצרה עם המהדורה הכלכלית והדיווחים המקומיים, וגם שערי המטבע.",
    "האולפן החדש נפתח בשעה 10:15, עם שידור חי שמכסה את אירועי הפתיחה והדיונים המקצועיים.",
    "בסיום, תודה שצפיתם. ניפגש מחר בשעה הקבועה עם כל העדכונים וההתפתחויות האחרונות.",
)

ENGLISH_TEXTS = (
    "Welcome to the International Broadcasting news desk, with live reports from the region and the world.",
    "The delegation spokesperson said: \"(The English edition) operates 24/7 with BBC Arabic\" in a joint broadcast.",
    "Special coverage from Jerusalem at 08:30, with our correspondent in the field and eyewitness testimony.",
    "We now hear a special report on the international cultural festival, featuring 18 ensembles from 11 countries.",
    "Weather warning: strong winds are expected this evening. Please take care on major and secondary roads.",
    "In an exclusive interview, the minister discussed the new development plan through 2030 and renewable energy projects.",
    "We return after a short break with the economic bulletin, local reports, and the latest currency rates.",
    "The new studio opens at 10:15 with a live broadcast covering the opening events and professional panels.",
    "Thank you for watching. Join us again tomorrow at the same time for the latest updates and developments .",
)

CHINESE_TEXTS = (
    "欢迎收看国际广播新闻，我们将连线本地区和世界各地，带来最新现场报道与深度分析。",
    "代表团发言人表示：“阿拉伯语版本每周七天、每天二十四小时与BBC阿拉伯语团队联合播出。”",
    "上午08:30从耶路撒冷带来特别报道，前方记者将介绍现场情况并转述目击者证词。",
    "接下来请听国际文化节专题报道，来自11个国家的18个艺术团体将参加本届活动。",
    "天气预警：今晚预计出现强风，请在主干道和支路出行时注意安全，并及时关注最新预报。",
    "在独家专访中，部长介绍了到2030年的新发展计划，以及可再生能源项目的推进安排。",
    "短暂休息后，我们将继续播出经济简报、本地报道以及最新外汇牌价，欢迎持续关注。",
    "新演播室将于10:15正式启用，现场直播将覆盖开幕活动、技术展示和专家讨论。",
    "感谢收看本期节目。明天同一时间，我们将继续为您带来最新消息和后续进展 。",
)


def _tracks_from_texts(
    texts: dict[str, tuple[str, ...]],
    starts: list[int],
    durations: list[int],
    voiceover_ids: list[str],
    styles: dict[str, str],
) -> dict[str, VersionTrack]:
    labels = {"ar": "العربية", "he": "עברית", "en": "English", "zh": "中文"}
    versions: dict[str, VersionTrack] = {}
    for language, language_texts in texts.items():
        subtitles = []
        for number, (text, start, duration, voiceover_id) in enumerate(
            zip(language_texts, starts, durations, voiceover_ids), start=1
        ):
            subtitles.append(
                Subtitle(
                    id=f"cue_{number:02d}",
                    start_ms=start,
                    end_ms=start + duration,
                    text=text,
                    style_id=styles[language],
                    language=language,
                    speaker="anchor",
                    voiceover_id=voiceover_id,
                )
            )
        versions[language] = VersionTrack(
            language=language, label=labels[language], subtitles=tuple(subtitles)
        )
    return versions


def generate_project(seed: int = 20261129) -> Project:
    rng = random.Random(seed)

    scene_titles = [
        "Opening / 开场",
        "Regional desk / 地区新闻",
        "Culture & economy / 文化与经济",
        "Weather & closing / 天气与收播",
    ]
    scene_bounds = [(0, 34_000), (34_000, 72_000), (72_000, 112_000), (112_000, 230_000)]
    scenes = tuple(
        Scene(f"scene_{index:02d}", start, end, title)
        for index, ((start, end), title) in enumerate(
            zip(scene_bounds, scene_titles), start=1
        )
    )

    base_starts = [6_000, 22_000, 38_000, 55_000, 72_000, 89_000, 109_000, 127_000, 146_000]
    durations = [6_500, 7_000, 6_500, 7_000, 6_500, 7_000, 6_500, 7_500, 6_000]
    jittered_starts = [
        start + rng.choice((-250, 0, 250)) for start in base_starts
    ]
    voiceover_ids = [f"vo_{index:02d}" for index in range(1, len(base_starts) + 1)]
    voiceovers = tuple(
        Voiceover(
            id=voiceover_id,
            start_ms=start,
            end_ms=start + duration,
            scene_id=scenes[min(index * len(scenes) // len(base_starts), len(scenes) - 1)].id,
            speaker=rng.choice(("anchor_a", "anchor_b")),
        )
        for index, (voiceover_id, start, duration) in enumerate(
            zip(voiceover_ids, jittered_starts, durations)
        )
    )
    sfx_points = tuple(
        SfxPoint(f"sfx_{index:02d}", time_ms, name)
        for index, (time_ms, name) in enumerate(
            (
                (4_500, "station_id"),
                (31_000, "news_sting"),
                (68_000, "transition"),
                (104_000, "weather_bed"),
                (160_000, "closing_sting"),
            ),
            start=1,
        )
    )
    inserts = (
        InsertSlot("ad_a", 52_000, 7_000, "regional promo A", True),
        InsertSlot("ad_b", 98_000, 8_000, "regional promo B", True),
    )

    styles = {
        "style_ar": Style(
            id="style_ar",
            font_family="DejaVu Sans",
            font_size=42,
            line_height=58,
            safe_area=(100, 448, 1080, 228),
            alignment="right",
            direction="rtl",
            text_color=(255, 255, 255, 255),
            outline_color=(0, 0, 0, 235),
            outline_width=2,
        ),
        "style_he": Style(
            id="style_he",
            font_family="DejaVu Sans",
            font_size=40,
            line_height=56,
            safe_area=(100, 448, 1080, 228),
            alignment="right",
            direction="rtl",
            text_color=(255, 255, 255, 255),
            outline_color=(0, 0, 0, 235),
            outline_width=2,
        ),
        "style_en": Style(
            id="style_en",
            font_family="DejaVu Sans",
            font_size=36,
            line_height=50,
            safe_area=(100, 448, 1080, 228),
            alignment="left",
            direction="ltr",
            text_color=(255, 255, 255, 255),
            outline_color=(0, 0, 0, 235),
            outline_width=2,
        ),
        "style_zh": Style(
            id="style_zh",
            font_family="DejaVu Sans",
            font_size=38,
            line_height=54,
            safe_area=(100, 448, 1080, 228),
            alignment="left",
            direction="ltr",
            text_color=(255, 255, 255, 255),
            outline_color=(0, 0, 0, 235),
            outline_width=2,
        ),
    }
    versions = _tracks_from_texts(
        {
            "ar": ARABIC_TEXTS,
            "he": HEBREW_TEXTS,
            "en": ENGLISH_TEXTS,
            "zh": CHINESE_TEXTS,
        },
        jittered_starts,
        durations,
        voiceover_ids,
        {
            "ar": "style_ar",
            "he": "style_he",
            "en": "style_en",
            "zh": "style_zh",
        },
    )

    changes: tuple[dict[str, Any], ...] = (
        {
            "id": "chg_001",
            "type": "insert_add",
            "insert": InsertSlot(
                "ad_c", 86_000, 6_000, "late market promo", True
            ).to_dict(),
        },
        {
            "id": "chg_002",
            "type": "insert_modify",
            "insert_id": "ad_b",
            "duration_ms": 15_000,
            "label": "extended regional promo B",
        },
        {
            "id": "chg_003",
            "type": "insert_remove",
            "insert_id": "ad_a",
        },
        {
            "id": "chg_004",
            "type": "version_switch",
            "version": "he",
        },
        {
            "id": "chg_005",
            "type": "version_switch",
            "version": "ar",
        },
        {
            "id": "chg_006",
            "type": "insert_add",
            "insert": InsertSlot(
                "ad_d", 140_000, 7_000, "evening programme promo", True
            ).to_dict(),
        },
    )
    return Project(
        name="International Broadcasting Multilingual Master",
        seed=seed,
        duration_ms=230_000,
        canvas=Canvas(1280, 720),
        scenes=scenes,
        voiceovers=voiceovers,
        sfx_points=sfx_points,
        inserts=inserts,
        styles=styles,
        versions=versions,
        active_version="ar",
        changes=changes,
    )
