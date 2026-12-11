"""输入数据模型与本地文件加载。

输入目录结构：
  publishes.jsonl   每行一个发布事件：
                    {"version": int, "ltime": int, "key": str,
                     "op": "set"|"del", "value": str|null, "source": str}
  snapshot.json     初始全量快照：{"base_version": int, "entries": {key: value}}
  subscribers.json  订阅者清单：{"subscribers": [{"id", "confirmed_version",
                    "pull_position"}]}
  acks.jsonl        确认回执事件流（按文件顺序处理）：
                    {"subscriber": str, "ltime": int, "version": int}
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

OP_SET = "set"
OP_DEL = "del"


@dataclass(frozen=True, slots=True)
class Event:
    version: int
    ltime: int
    key: str
    op: str
    value: str | None
    source: str


@dataclass(frozen=True, slots=True)
class Subscriber:
    id: str
    confirmed_version: int
    pull_position: int


@dataclass(slots=True)
class Inputs:
    snapshot: dict
    base_version: int
    events: list
    subscribers: dict  # sid -> Subscriber，保持清单顺序
    acks: list  # (ltime, subscriber_id, version)，保持文件顺序


def load_inputs(root) -> Inputs:
    root = Path(root)
    snap_doc = json.loads((root / "snapshot.json").read_text(encoding="utf-8"))
    snapshot = dict(snap_doc["entries"])
    base_version = int(snap_doc.get("base_version", 0))

    events = []
    with (root / "publishes.jsonl").open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            op = d["op"]
            value = d.get("value")
            if op == OP_SET and value is None:
                raise ValueError(f"set 事件缺少 value: {line}")
            if op not in (OP_SET, OP_DEL):
                raise ValueError(f"未知 op: {op}")
            events.append(
                Event(int(d["version"]), int(d["ltime"]), d["key"], op, value, d["source"])
            )
    # 按 (version, ltime) 稳定排序，保证同版本内顺序确定
    events.sort(key=lambda e: (e.version, e.ltime))

    sub_doc = json.loads((root / "subscribers.json").read_text(encoding="utf-8"))
    subscribers = {}
    for s in sub_doc["subscribers"]:
        sid = s["id"]
        confirmed = int(s["confirmed_version"])
        position = int(s["pull_position"])
        if position < confirmed:
            raise ValueError(f"订阅者 {sid} 拉取位点 {position} 早于已确认版本 {confirmed}")
        subscribers[sid] = Subscriber(sid, confirmed, position)

    acks = []
    with (root / "acks.jsonl").open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            acks.append((int(d["ltime"]), d["subscriber"], int(d["version"])))

    return Inputs(snapshot, base_version, events, subscribers, acks)
