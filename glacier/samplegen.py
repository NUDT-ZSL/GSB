"""固定种子的高山站点断报观测流生成器。

设计要点（对应业务要求 1）：
- 12 个站点共享前缀 ``GLAC-ALP-``，记录密度高度偏斜（3200 -> 12）。
- 初始观测落在 2024-06..2024-08，按 6 个到达批次（通信窗口）入库，批次号即到达次序。
- 构造 2 个迟到批次（B07/B08），为头部站点在 6 月上旬的较早时段追加记录。
- 查询模板为确定性的 13 条典型查询，覆盖前缀/时段/要素的各种分支与退化形状。
- 全程只使用一个 ``random.Random(seed)`` 顺序取数，同一种子逐字节复现。
"""

from __future__ import annotations

import math
import random
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Any

from .config import DEFAULT_SEED

STATION_PREFIX = "GLAC-ALP-"
STATION_COUNT = 12
STATION_CODES = [f"{STATION_PREFIX}{index:03d}" for index in range(1, STATION_COUNT + 1)]

# 各站点初始记录数：头部站点占比极高，尾部仅零星几条（明显偏斜）。
STATION_INITIAL_COUNTS = [3200, 1500, 900, 620, 430, 300, 210, 150, 105, 60, 28, 12]

ELEMENTS = ("ice_temp", "air_temp", "snow_depth", "wind_speed")
ELEMENT_WEIGHTS = (68, 14, 10, 8)
LATE_ELEMENT_WEIGHTS = (85, 8, 4, 3)

# 各站点 6/7/8 月的时间密度权重：头部站点集中在 7 月，且 6 月已有稀疏记录（供迟到批次重叠）。
STATION_MONTH_WEIGHTS = [
    (18, 62, 20),  # GLAC-ALP-001 核心站
    (22, 55, 23),  # GLAC-ALP-002
    (20, 58, 22),  # GLAC-ALP-003
    (32, 42, 26),
    (32, 42, 26),
    (30, 44, 26),
    (30, 44, 26),
    (28, 46, 26),
    (28, 46, 26),
    (34, 40, 26),
    (34, 40, 26),
    (36, 38, 26),
]

MONTH_RANGES = [
    (datetime(2024, 6, 1, 0, 0), datetime(2024, 7, 1, 0, 0)),
    (datetime(2024, 7, 1, 0, 0), datetime(2024, 8, 1, 0, 0)),
    (datetime(2024, 8, 1, 0, 0), datetime(2024, 9, 1, 0, 0)),
]

# 6 个初始到达批次的通信窗口时间；观测时间早于到达时间，批次按观测时间归入首个可达窗口。
INITIAL_ARRIVALS = [
    datetime(2024, 7, 3, 18, 0),
    datetime(2024, 7, 15, 18, 0),
    datetime(2024, 7, 28, 18, 0),
    datetime(2024, 8, 10, 18, 0),
    datetime(2024, 8, 24, 18, 0),
    datetime(2024, 9, 7, 18, 0),
]

TIME_FORMAT = "%Y-%m-%dT%H:%M"


def iso_mm(value: datetime) -> str:
    return value.strftime(TIME_FORMAT)


@dataclass
class Record:
    record_id: int
    station_code: str
    obs_time: str
    element: str
    reading: float
    batch_no: int
    seq_in_batch: int = 0


@dataclass
class Batch:
    batch_no: int
    phase: str  # 'initial' | 'late'
    label: str
    arrival_at: str
    note: str
    records: list[Record] = field(default_factory=list)


@dataclass
class SampleBundle:
    seed: int
    stations: list[dict[str, Any]]
    initial_batches: list[Batch]
    late_batches: list[Batch]
    templates: list[dict[str, Any]]

    @property
    def initial_records(self) -> list[Record]:
        return [record for batch in self.initial_batches for record in batch.records]

    @property
    def late_records(self) -> list[Record]:
        return [record for batch in self.late_batches for record in batch.records]

    def manifest_dict(self) -> dict[str, Any]:
        return {
            "format": "glacier-obs-sample/v1",
            "seed": self.seed,
            "station_prefix": STATION_PREFIX,
            "station_count": STATION_COUNT,
            "stations": self.stations,
            "observation_window": {
                "start": iso_mm(MONTH_RANGES[0][0]),
                "end": "2024-08-31T23:59",
            },
            "initial_batch_arrivals": [iso_mm(value) for value in INITIAL_ARRIVALS],
            "batches": [asdict(batch) for batch in self.initial_batches + self.late_batches],
            "query_templates": self.templates,
        }


def _random_month_time(rng: random.Random, month_index: int) -> datetime:
    start, end = MONTH_RANGES[month_index]
    minutes = int((end - start).total_seconds() // 60)
    return start + timedelta(minutes=rng.randrange(0, minutes))


def _make_reading(rng: random.Random, element: str, when: datetime, station_index: int) -> float:
    day_of_year = when.timetuple().tm_yday
    seasonal = math.sin((day_of_year / 365.0) * 2.0 * math.pi)
    station_offset = (station_index % 4) * 0.18
    if element == "ice_temp":
        # 冰温剖面读数：约 -9..-1 ℃，夏季略高，带站点偏移与观测噪声。
        return round(rng.gauss(-6.4 + 0.9 * seasonal + station_offset, 0.7), 2)
    if element == "air_temp":
        return round(rng.gauss(13.5 + 9.0 * seasonal + station_offset * 2.0, 1.8), 2)
    if element == "snow_depth":
        return round(max(0.0, rng.gauss(160.0 - 70.0 * seasonal, 42.0)), 1)
    return round(max(0.1, rng.uniform(1.2, 13.6)), 1)


def _batch_for_observation(when: datetime) -> int:
    for batch_no, arrival in enumerate(INITIAL_ARRIVALS, start=1):
        if when <= arrival:
            return batch_no
    return len(INITIAL_ARRIVALS)


def _generate_late_records(
    rng: random.Random,
    batch_no: int,
    station_code: str,
    start: datetime,
    end: datetime,
    count: int,
    first_record_id: int,
) -> list[Record]:
    span_minutes = int((end - start).total_seconds() // 60)
    records: list[Record] = []
    for seq in range(1, count + 1):
        when = start + timedelta(minutes=rng.randrange(0, span_minutes + 1))
        element = rng.choices(ELEMENTS, weights=LATE_ELEMENT_WEIGHTS, k=1)[0]
        station_index = STATION_CODES.index(station_code)
        reading = _make_reading(rng, element, when, station_index)
        records.append(
            Record(
                record_id=first_record_id + seq - 1,
                station_code=station_code,
                obs_time=iso_mm(when),
                element=element,
                reading=reading,
                batch_no=batch_no,
                seq_in_batch=seq,
            )
        )
    return records


def build_query_templates() -> list[dict[str, Any]]:
    """13 条观测员典型查询模板（确定性常量，与种子无关但随样本一起固化）。"""
    return [
        {
            "query_id": "Q01-S001-JULY-ICE",
            "title": "核心站 001 七月冰温",
            "station_prefix": "GLAC-ALP-001",
            "time_from": "2024-07-01T00:00",
            "time_to": "2024-07-31T23:59",
            "element": "ice_temp",
        },
        {
            "query_id": "Q02-PREFIX00-JULY-ICE",
            "title": "前缀 00 九站七月冰温",
            "station_prefix": "GLAC-ALP-00",
            "time_from": "2024-07-01T00:00",
            "time_to": "2024-07-31T23:59",
            "element": "ice_temp",
        },
        {
            "query_id": "Q03-PREFIX01-SEASON-ICE",
            "title": "稀疏站 01 组全季冰温（时段覆盖全表）",
            "station_prefix": "GLAC-ALP-01",
            "time_from": "2024-06-01T00:00",
            "time_to": "2024-08-31T23:59",
            "element": "ice_temp",
        },
        {
            "query_id": "Q04-EMPTY-PREFIX-NARROW",
            "title": "空前缀窄时段冰温（退化：站点无约束）",
            "station_prefix": "",
            "time_from": "2024-07-10T00:00",
            "time_to": "2024-07-20T23:59",
            "element": "ice_temp",
        },
        {
            "query_id": "Q05-S001-YEAR-ICE",
            "title": "核心站全年冰温（退化：时段覆盖全表）",
            "station_prefix": "GLAC-ALP-001",
            "time_from": "2024-01-01T00:00",
            "time_to": "2024-12-31T23:59",
            "element": "ice_temp",
        },
        {
            "query_id": "Q06-S002-JUL-AUG-SNOW",
            "title": "002 站七月至八月雪深",
            "station_prefix": "GLAC-ALP-002",
            "time_from": "2024-07-01T00:00",
            "time_to": "2024-08-15T23:59",
            "element": "snow_depth",
        },
        {
            "query_id": "Q07-PREFIX00-MIDJUN-AUG-AIR",
            "title": "前缀 00 六月中至八月中气温",
            "station_prefix": "GLAC-ALP-00",
            "time_from": "2024-06-15T00:00",
            "time_to": "2024-08-15T23:59",
            "element": "air_temp",
        },
        {
            "query_id": "Q08-S004-MIDJULY-ICE",
            "title": "004 站七月上半月冰温",
            "station_prefix": "GLAC-ALP-004",
            "time_from": "2024-07-01T00:00",
            "time_to": "2024-07-15T23:59",
            "element": "ice_temp",
        },
        {
            "query_id": "Q09-S001-JUN-ICE-LATE",
            "title": "001 站六月冰温（迟到批次 B07 影响）",
            "station_prefix": "GLAC-ALP-001",
            "time_from": "2024-06-01T00:00",
            "time_to": "2024-06-30T23:59",
            "element": "ice_temp",
        },
        {
            "query_id": "Q10-S002-JUN-ICE-LATE",
            "title": "002 站六月上中旬冰温（迟到批次 B08 影响）",
            "station_prefix": "GLAC-ALP-002",
            "time_from": "2024-06-01T00:00",
            "time_to": "2024-06-25T23:59",
            "element": "ice_temp",
        },
        {
            "query_id": "Q11-ALL-PREFIX-MIDJULY-ICE",
            "title": "全前缀七月中旬冰温（宽前缀窄时段）",
            "station_prefix": STATION_PREFIX,
            "time_from": "2024-07-15T00:00",
            "time_to": "2024-07-25T23:59",
            "element": "ice_temp",
        },
        {
            "query_id": "Q12-S005-SUMMER-WIND",
            "title": "005 站夏季风速（稀疏要素）",
            "station_prefix": "GLAC-ALP-005",
            "time_from": "2024-07-01T00:00",
            "time_to": "2024-08-31T23:59",
            "element": "wind_speed",
        },
        {
            "query_id": "Q13-ALL-PREFIX-BROAD-ICE",
            "title": "全前缀六月中至八月下旬冰温（宽范围）",
            "station_prefix": STATION_PREFIX,
            "time_from": "2024-06-10T00:00",
            "time_to": "2024-08-20T23:59",
            "element": "ice_temp",
        },
        {
            "query_id": "Q14-PREFIX01-JULY-ICE",
            "title": "稀疏站 01 组七月冰温（窄时段）",
            "station_prefix": "GLAC-ALP-01",
            "time_from": "2024-07-01T00:00",
            "time_to": "2024-07-31T23:59",
            "element": "ice_temp",
        },
    ]


def generate_sample(seed: int = DEFAULT_SEED) -> SampleBundle:
    """用给定种子生成完整样本（初始批次 + 迟到批次 + 查询模板）。"""
    rng = random.Random(seed)
    records: list[Record] = []
    next_record_id = 1

    for station_index, station_code in enumerate(STATION_CODES):
        count = STATION_INITIAL_COUNTS[station_index]
        month_weights = STATION_MONTH_WEIGHTS[station_index]
        for _ in range(count):
            month_index = rng.choices((0, 1, 2), weights=month_weights, k=1)[0]
            when = _random_month_time(rng, month_index)
            element = rng.choices(ELEMENTS, weights=ELEMENT_WEIGHTS, k=1)[0]
            reading = _make_reading(rng, element, when, station_index)
            batch_no = _batch_for_observation(when)
            records.append(
                Record(
                    record_id=next_record_id,
                    station_code=station_code,
                    obs_time=iso_mm(when),
                    element=element,
                    reading=reading,
                    batch_no=batch_no,
                )
            )
            next_record_id += 1

    # 批次内序号按记录主键（生成顺序）稳定分配。
    seq_counters: dict[int, int] = {}
    for record in records:
        seq_counters[record.batch_no] = seq_counters.get(record.batch_no, 0) + 1
        record.seq_in_batch = seq_counters[record.batch_no]

    initial_batches: list[Batch] = []
    for batch_no in range(1, len(INITIAL_ARRIVALS) + 1):
        batch_records = [record for record in records if record.batch_no == batch_no]
        initial_batches.append(
            Batch(
                batch_no=batch_no,
                phase="initial",
                label=f"初始上报批次 B{batch_no:02d}",
                arrival_at=iso_mm(INITIAL_ARRIVALS[batch_no - 1]),
                note=f"通信窗口断续上报，本批 {len(batch_records)} 条记录",
                records=batch_records,
            )
        )

    initial_total = len(records)
    late_batches: list[Batch] = []

    b07_records = _generate_late_records(
        rng,
        batch_no=7,
        station_code="GLAC-ALP-001",
        start=datetime(2024, 6, 3, 0, 0),
        end=datetime(2024, 6, 20, 23, 59),
        count=220,
        first_record_id=initial_total + 1,
    )
    late_batches.append(
        Batch(
            batch_no=7,
            phase="late",
            label="迟到补报批次 B07",
            arrival_at="2024-09-20T10:00",
            note="核心站 GLAC-ALP-001 六月上旬冰温剖面迟到补传 220 条",
            records=b07_records,
        )
    )

    b08_s002 = _generate_late_records(
        rng,
        batch_no=8,
        station_code="GLAC-ALP-002",
        start=datetime(2024, 6, 8, 0, 0),
        end=datetime(2024, 6, 24, 23, 59),
        count=55,
        first_record_id=initial_total + 221,
    )
    b08_s003 = _generate_late_records(
        rng,
        batch_no=8,
        station_code="GLAC-ALP-003",
        start=datetime(2024, 6, 5, 0, 0),
        end=datetime(2024, 6, 18, 23, 59),
        count=25,
        first_record_id=initial_total + 221 + 55,
    )
    for seq, record in enumerate(b08_s002 + b08_s003, start=1):
        record.seq_in_batch = seq
    late_batches.append(
        Batch(
            batch_no=8,
            phase="late",
            label="迟到补报批次 B08",
            arrival_at="2024-09-28T10:00",
            note="GLAC-ALP-002/003 六月上中旬记录迟到补传 55+25 条",
            records=b08_s002 + b08_s003,
        )
    )

    stations = [
        {"code": code, "initial_record_count": count}
        for code, count in zip(STATION_CODES, STATION_INITIAL_COUNTS)
    ]
    return SampleBundle(
        seed=seed,
        stations=stations,
        initial_batches=initial_batches,
        late_batches=late_batches,
        templates=build_query_templates(),
    )
