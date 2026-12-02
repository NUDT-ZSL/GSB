"""样本装载与一致性检查。

样本目录约定四个必备文件：
  mechanisms.json  机关定义
  clues.json       线索清单
  events.json      玩家事件序列
  scenes.json      场景与邻接关系
可选 adjustments.json / manifest.json 由生成器或调用方提供。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .conditions import validate_condition
from .errors import LoadError, LoadIssue, issue


MECHANISMS_FILE = "mechanisms.json"
CLUES_FILE = "clues.json"
EVENTS_FILE = "events.json"
SCENES_FILE = "scenes.json"
ADJUSTMENTS_FILE = "adjustments.json"

EVENT_TYPES = {"move", "pickup", "inspect", "operate", "wait"}


class Project:
    def __init__(self, root: Path, docs: dict[str, Any]):
        self.root = root
        self.docs = docs
        self.mech_doc = docs[MECHANISMS_FILE]
        self.clue_doc = docs[CLUES_FILE]
        self.event_doc = docs[EVENTS_FILE]
        self.scene_doc = docs[SCENES_FILE]

        self.mechanisms: list[dict[str, Any]] = list(self.mech_doc.get("mechanisms", []))
        self.clues: list[dict[str, Any]] = list(self.clue_doc.get("clues", []))
        self.events: list[dict[str, Any]] = list(self.event_doc.get("events", []))
        self.scenes: dict[str, dict[str, Any]] = {s["id"]: s for s in self.scene_doc.get("scenes", [])}
        self.adjacency: set[tuple[str, str]] = set()
        self.objects: dict[str, str] = {}
        self.initial_clues: list[str] = list(self.clue_doc.get("initial_held", []))
        self.seed: int | None = self.mech_doc.get("seed") or self.clue_doc.get("seed") or self.event_doc.get("seed") or self.scene_doc.get("seed")

        for a, b in self.scene_doc.get("adjacency", []):
            self.adjacency.add((a, b))
            self.adjacency.add((b, a))
        for scene in self.scene_doc.get("scenes", []):
            for obj in scene.get("objects", []):
                if isinstance(obj, str):
                    self.objects[obj] = scene["id"]
                elif isinstance(obj, dict) and obj.get("id"):
                    self.objects[obj["id"]] = scene["id"]

    @property
    def mech_map(self) -> dict[str, dict[str, Any]]:
        return {m["id"]: m for m in self.mechanisms if "id" in m}

    @property
    def clue_map(self) -> dict[str, dict[str, Any]]:
        return {c["id"]: c for c in self.clues if "id" in c}

    def move_allowed(self, a: str, b: str) -> bool:
        return (a, b) in self.adjacency or a == b


def _read_json(path: Path, code_file: str, issues: list[LoadIssue]) -> dict[str, Any] | None:
    if not path.exists():
        issues.append(issue("E_FILE_MISSING", f"缺少样本文件 {path.name}", file=path.name))
        return None
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except json.JSONDecodeError as exc:
        issues.append(issue("E_JSON_PARSE", f"{path.name} JSON 解析失败：{exc}", file=path.name, line=exc.lineno))
        return None
    if not isinstance(data, dict):
        issues.append(issue("E_SCHEMA_TYPE", f"{path.name} 顶层必须是对象", file=path.name))
        return None
    return data


def _detect_clue_cycle(clues: list[dict[str, Any]], issues: list[LoadIssue]) -> None:
    graph: dict[str, list[str]] = {}
    for clue in clues:
        cid = clue.get("id")
        prereqs = clue.get("prerequisites", [])
        graph[cid] = [p for p in prereqs if isinstance(p, str)]

    WHITE, GRAY, BLACK = 0, 1, 2
    color: dict[str, int] = {cid: WHITE for cid in graph if cid}
    stack: list[str] = []
    reported: set[tuple[str, ...]] = set()

    def dfs(node: str) -> None:
        color[node] = GRAY
        stack.append(node)
        for nxt in graph.get(node, []):
            if nxt not in color:
                continue
            if color[nxt] == GRAY:
                cycle = tuple(stack[stack.index(nxt):] + [nxt])
                key = tuple(sorted(cycle))
                if key not in reported:
                    reported.add(key)
                    issues.append(issue(
                        "E_CLUE_CYCLE",
                        f"线索前置成环：{' -> '.join(cycle)}",
                        clue_id=node,
                        cycle=list(cycle),
                    ))
            elif color[nxt] == WHITE:
                dfs(nxt)
        stack.pop()
        color[node] = BLACK

    for cid in list(color):
        if color[cid] == WHITE:
            dfs(cid)


def load_project(sample_dir: str | Path) -> Project:
    """装载并做全量一致性检查；有任何问题则抛 LoadError（拒绝推演）。"""
    root = Path(sample_dir)
    issues: list[LoadIssue] = []
    docs: dict[str, Any] = {}
    for name in (MECHANISMS_FILE, CLUES_FILE, EVENTS_FILE, SCENES_FILE):
        docs[name] = _read_json(root / name, name, issues) or {}

    mech_doc = docs[MECHANISMS_FILE]
    clue_doc = docs[CLUES_FILE]
    event_doc = docs[EVENTS_FILE]
    scene_doc = docs[SCENES_FILE]

    mechanisms = mech_doc.get("mechanisms")
    if mechanisms is not None and not isinstance(mechanisms, list):
        issues.append(issue("E_SCHEMA_TYPE", "mechanisms.json 的 mechanisms 必须是列表", file=MECHANISMS_FILE))
        mechanisms = []
    clues = clue_doc.get("clues")
    if clues is not None and not isinstance(clues, list):
        issues.append(issue("E_SCHEMA_TYPE", "clues.json 的 clues 必须是列表", file=CLUES_FILE))
        clues = []
    events = event_doc.get("events")
    if events is not None and not isinstance(events, list):
        issues.append(issue("E_SCHEMA_TYPE", "events.json 的 events 必须是列表", file=EVENTS_FILE))
        events = []
    scenes = scene_doc.get("scenes")
    if scenes is not None and not isinstance(scenes, list):
        issues.append(issue("E_SCHEMA_TYPE", "scenes.json 的 scenes 必须是列表", file=SCENES_FILE))
        scenes = []

    # ---- 场景登记 ----
    scene_ids: set[str] = set()
    object_ids: set[str] = set()
    for scene in scenes or []:
        if not isinstance(scene, dict):
            issues.append(issue("E_SCHEMA_TYPE", "场景条目必须是对象"))
            continue
        sid = scene.get("id")
        if not isinstance(sid, str) or not sid:
            issues.append(issue("E_SCENE_ID_MISSING", "存在缺少 id 的场景", scene={k: v for k, v in scene.items() if k != "objects"}))
            continue
        if sid in scene_ids:
            issues.append(issue("E_DUP_SCENE", f"场景编号重复：{sid}", scene_id=sid))
        scene_ids.add(sid)
        for obj in scene.get("objects", []) or []:
            oid = obj if isinstance(obj, str) else obj.get("id") if isinstance(obj, dict) else None
            if not isinstance(oid, str) or not oid:
                issues.append(issue("E_SCHEMA_TYPE", f"场景 {sid} 存在非法对象登记：{obj!r}", scene_id=sid))
            elif oid in object_ids:
                issues.append(issue("E_DUP_OBJECT", f"场景对象编号重复：{oid}", object_id=oid, scene_id=sid))
            else:
                object_ids.add(oid)

    for pair in scene_doc.get("adjacency", []) or []:
        if not isinstance(pair, list) or len(pair) != 2:
            issues.append(issue("E_SCHEMA_TYPE", f"邻接关系必须是 [场景A, 场景B]：{pair!r}"))
            continue
        a, b = pair
        if a not in scene_ids:
            issues.append(issue("E_SCENE_DANGLING_ADJ", f"邻接关系引用未登记场景：{a}", scene_id=a, adjacency=list(pair)))
        if b not in scene_ids:
            issues.append(issue("E_SCENE_DANGLING_ADJ", f"邻接关系引用未登记场景：{b}", scene_id=b, adjacency=list(pair)))

    # ---- 线索登记与前置图 ----
    clue_ids: set[str] = set()
    for clue in clues or []:
        if not isinstance(clue, dict):
            issues.append(issue("E_SCHEMA_TYPE", "线索条目必须是对象"))
            continue
        cid = clue.get("id")
        if not isinstance(cid, str) or not cid:
            issues.append(issue("E_CLUE_ID_MISSING", "存在缺少 id 的线索", clue=clue))
            continue
        if cid in clue_ids:
            issues.append(issue("E_DUP_CLUE", f"线索编号重复：{cid}", clue_id=cid))
        clue_ids.add(cid)
        prereqs = clue.get("prerequisites", [])
        if prereqs is None:
            prereqs = []
        if not isinstance(prereqs, list) or any(not isinstance(p, str) for p in prereqs):
            issues.append(issue("E_SCHEMA_TYPE", f"线索 {cid} 的 prerequisites 必须是字符串列表", clue_id=cid))
            continue
        for prereq in prereqs:
            if prereq not in clue_ids and prereq not in {c.get("id") for c in clues if isinstance(c, dict)}:
                # 先收集全量 id 后再判定也可；这里用全量列表兜底
                all_clue_ids = {c.get("id") for c in clues if isinstance(c, dict) and isinstance(c.get("id"), str)}
                if prereq not in all_clue_ids:
                    issues.append(issue(
                        "E_CLUE_DANGLING_PREREQ",
                        f"线索 {cid} 的前置 {prereq} 不存在",
                        clue_id=cid, missing=prereq, field="prerequisites",
                    ))
        mode = clue.get("unlock_mode", "source")
        if mode not in ("source", "prereq"):
            issues.append(issue("E_SCHEMA_TYPE", f"线索 {cid} 的 unlock_mode 非法：{mode}", clue_id=cid))
        if mode == "prereq" and not prereqs:
            issues.append(issue("E_SCHEMA_TYPE", f"prereq 模式线索 {cid} 必须声明 prerequisites", clue_id=cid))

    _detect_clue_cycle(clues or [], issues)

    # ---- 机关登记 ----
    mech_ids: set[str] = set()
    for mech in mechanisms or []:
        if not isinstance(mech, dict):
            issues.append(issue("E_SCHEMA_TYPE", "机关条目必须是对象"))
            continue
        mid = mech.get("id")
        if not isinstance(mid, str) or not mid:
            issues.append(issue("E_MECH_ID_MISSING", "存在缺少 id 的机关", mechanism=mech))
            continue
        if mid in mech_ids:
            issues.append(issue("E_DUP_MECHANISM", f"机关编号重复：{mid}", mechanism_id=mid))
        mech_ids.add(mid)

        if mech.get("scene") is not None and mech.get("scene") not in scene_ids:
            issues.append(issue("E_EVENT_UNREGISTERED_SCENE", f"机关 {mid} 引用未登记场景 {mech.get('scene')}", mechanism_id=mid, scene_id=mech.get("scene"), field="scene"))

        trigger = mech.get("trigger")
        if trigger is None:
            issues.append(issue("E_COND_BAD", f"机关 {mid} 缺少 trigger 条件", mechanism_id=mid, rule="trigger"))
        else:
            validate_condition(trigger, mid, "trigger", issues)

        reset = mech.get("reset")
        if reset is not None:
            when = reset.get("when") if isinstance(reset, dict) else None
            if not isinstance(reset, dict) or when is None:
                issues.append(issue("E_COND_BAD", f"机关 {mid} 的 reset 必须是含 when 的对象", mechanism_id=mid, rule="reset"))
            else:
                validate_condition(when, mid, "reset.when", issues)

        grants = mech.get("grants", []) or []
        if not isinstance(grants, list):
            issues.append(issue("E_SCHEMA_TYPE", f"机关 {mid} 的 grants 必须是列表", mechanism_id=mid))
        else:
            for cid in grants:
                if cid not in clue_ids:
                    issues.append(issue("E_CLUE_DANGLING_GRANT", f"机关 {mid} 授予未登记线索 {cid}", mechanism_id=mid, clue_id=cid))

        anim = mech.get("animation")
        if anim is not None:
            _validate_animation(mid, anim, issues)

    # 依赖引用合法性（需要全量机关/线索 id）
    for mech in mechanisms or []:
        if not isinstance(mech, dict) or not isinstance(mech.get("id"), str):
            continue
        mid = mech["id"]
        for rule_name, cond in (("trigger", mech.get("trigger")), ("reset.when", mech.get("reset", {}).get("when") if isinstance(mech.get("reset"), dict) else None)):
            if not isinstance(cond, dict):
                continue
            from .conditions import walk_refs
            for _path, leaf, _node_path in walk_refs(cond):
                if leaf.get("op") == "mech":
                    ref = leaf.get("mech")
                    if ref not in mech_ids:
                        issues.append(issue(
                            "E_MECH_DANGLING_DEP",
                            f"机关 {mid} 的 {rule_name} 依赖不存在的机关 {ref}（条件路径 {_path}）",
                            mechanism_id=mid, missing=ref, rule=rule_name, path=_path,
                        ))
                elif leaf.get("op") == "clue":
                    ref = leaf.get("clue")
                    if ref not in clue_ids:
                        issues.append(issue(
                            "E_CLUE_DANGLING_REF",
                            f"机关 {mid} 的 {rule_name} 引用未登记线索 {ref}（条件路径 {_path}）",
                            mechanism_id=mid, clue_id=ref, rule=rule_name, path=_path,
                        ))
                elif leaf.get("op") == "scene":
                    ref = leaf.get("scene")
                    if ref not in scene_ids:
                        issues.append(issue(
                            "E_EVENT_UNREGISTERED_SCENE",
                            f"机关 {mid} 的 {rule_name} 引用未登记场景 {ref}",
                            mechanism_id=mid, scene_id=ref, rule=rule_name,
                        ))

    # ---- 事件序列 ----
    seen_steps: set[int] = set()
    ordered_events: list[dict[str, Any]] = []
    for ev in events or []:
        if not isinstance(ev, dict):
            issues.append(issue("E_SCHEMA_TYPE", "事件条目必须是对象"))
            continue
        eid = ev.get("id", "<无编号>")
        step = ev.get("step")
        if not isinstance(step, int) or isinstance(step, bool):
            issues.append(issue("E_SCHEMA_TYPE", f"事件 {eid} 的 step 必须是整数", event_id=eid))
        elif step in seen_steps:
            issues.append(issue("E_EVENT_DUP_STEP", f"事件步号重复：{step}", event_id=eid, step=step))
        else:
            seen_steps.add(step)
        etype = ev.get("type")
        if etype not in EVENT_TYPES:
            issues.append(issue("E_EVENT_BAD_TYPE", f"事件 {eid} 类型非法：{etype!r}", event_id=eid, type=etype))

        scene = ev.get("scene")
        if scene is not None and scene not in scene_ids:
            issues.append(issue("E_EVENT_UNREGISTERED_SCENE", f"事件 {eid} 引用未登记场景 {scene}", event_id=eid, scene_id=scene))

        if etype == "move":
            src, dst = ev.get("from_scene"), ev.get("to_scene")
            if src is not None and src not in scene_ids:
                issues.append(issue("E_EVENT_UNREGISTERED_SCENE", f"移动事件 {eid} 的 from_scene 未登记：{src}", event_id=eid, scene_id=src))
            if dst is not None and dst not in scene_ids:
                issues.append(issue("E_EVENT_UNREGISTERED_SCENE", f"移动事件 {eid} 的 to_scene 未登记：{dst}", event_id=eid, scene_id=dst))
            if src in scene_ids and dst in scene_ids and src != dst:
                pairs: set[tuple[str, str]] = set()
                for pair in scene_doc.get("adjacency", []) or []:
                    if isinstance(pair, list) and len(pair) == 2:
                        pairs.add((pair[0], pair[1]))
                        pairs.add((pair[1], pair[0]))
                if (src, dst) not in pairs:
                    issues.append(issue("E_EVENT_SCENE_NOT_ADJACENT", f"移动事件 {eid}：{src} -> {dst} 不在邻接关系中", event_id=eid, from_scene=src, to_scene=dst))

        target = ev.get("target") or ev.get("object")
        if target is not None and target not in object_ids:
            issues.append(issue("E_EVENT_UNREGISTERED_OBJECT", f"事件 {eid} 引用未登记场景对象 {target}", event_id=eid, object_id=target))

        clue = ev.get("clue")
        if clue is not None and clue not in clue_ids:
            issues.append(issue("E_EVENT_UNREGISTERED_CLUE", f"事件 {eid} 引用未登记线索 {clue}", event_id=eid, clue_id=clue))

        ordered_events.append(ev)

    if seen_steps:
        expected = set(range(1, len(events or []) + 1))
        if seen_steps != expected:
            missing = sorted(expected - seen_steps)
            extra = sorted(s for s in seen_steps if s not in expected)
            issues.append(issue("E_EVENT_STEP_ORDER", f"事件步号必须从 1 连续：缺失 {missing}，越界 {extra}", missing_steps=missing, extra_steps=extra))
    ordered_events.sort(key=lambda e: e.get("step", 0) if isinstance(e.get("step"), int) else 10**9)
    docs[EVENTS_FILE]["events"] = ordered_events

    if issues:
        raise LoadError(issues)

    return Project(root=root, docs=docs)


def _validate_animation(mid: str, anim: Any, issues: list[LoadIssue]) -> None:
    if not isinstance(anim, dict):
        issues.append(issue("E_ANIM_BAD", f"机关 {mid} 的 animation 必须是对象", mechanism_id=mid))
        return
    segments = anim.get("segments")
    if not isinstance(segments, list) or not segments:
        issues.append(issue("E_ANIM_BAD", f"机关 {mid} 的 animation.segments 必须是非空列表", mechanism_id=mid))
        return
    seg_ids: set[str] = set()
    for index, seg in enumerate(segments):
        if not isinstance(seg, dict):
            issues.append(issue("E_ANIM_BAD", f"机关 {mid} 第 {index} 个动画段不是对象", mechanism_id=mid, segment_index=index))
            continue
        sid = seg.get("id")
        if not isinstance(sid, str) or not sid:
            issues.append(issue("E_ANIM_BAD", f"机关 {mid} 第 {index} 个动画段缺少 id", mechanism_id=mid, segment_index=index))
        elif sid in seg_ids:
            issues.append(issue("E_ANIM_BAD", f"机关 {mid} 动画段编号重复：{sid}", mechanism_id=mid, segment_id=sid))
        else:
            seg_ids.add(sid)
        anchor = seg.get("anchor", "migration")
        if anchor not in ("migration", "step"):
            issues.append(issue("E_ANIM_BAD", f"机关 {mid} 动画段 {sid} 的 anchor 非法：{anchor}", mechanism_id=mid, segment_id=sid))
        if anchor == "step" and not isinstance(seg.get("start_step"), int):
            issues.append(issue("E_ANIM_BAD", f"机关 {mid} 动画段 {sid} 使用 step 锚点但缺少整数 start_step", mechanism_id=mid, segment_id=sid))
        maps_to = seg.get("maps_to", "triggered")
        if maps_to not in ("triggered", "held", "reset"):
            issues.append(issue("E_ANIM_BAD", f"机关 {mid} 动画段 {sid} 的 maps_to 非法：{maps_to}", mechanism_id=mid, segment_id=sid))
