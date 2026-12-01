"""需求 7：逐条回看引用原始上下文窗口（引用所在句及前后各一句）。"""
from __future__ import annotations

import json
from typing import Dict, List, Optional

from .common import containing_span, split_sentences


def build_context(result: dict, ref_id: str) -> Optional[Dict]:
    ref = next((r for r in result["references"] if r["ref_id"] == ref_id), None)
    if ref is None:
        return None
    para = next(p for p in result["paragraphs"] if p["paragraph_id"] == ref["paragraph_id"])
    text = para["text"]
    sentences = split_sentences(text)
    ref_sent = containing_span(sentences, ref["start"]) or sentences[0]
    i = ref_sent["index"]
    lo_i = max(0, i - 1)
    hi_i = min(len(sentences) - 1, i + 1)
    window_start = sentences[lo_i]["start"]
    window_end = sentences[hi_i]["end"]
    window_text = text[window_start:window_end]

    truncated_before = i - 1 < 0
    truncated_after = i + 1 >= len(sentences)
    boundary_note = {
        "window_start": window_start,
        "window_end": window_end,
        "truncated_before": truncated_before,
        "truncated_after": truncated_after,
        "before_boundary": "段落起点（首句即引用句，前一句不存在，按段落边界截断）"
        if truncated_before else f"前一句起点偏移 {sentences[i-1]['start']}",
        "after_boundary": "段落末尾（引用句为末句，后一句不存在，按段落边界截断）"
        if truncated_after else f"后一句终点偏移 {sentences[i+1]['end']}",
    }

    marks: List[Dict] = [
        {"kind": "reference", "label": f"引用 {ref['ref_id']} {ref['raw']}",
         "start": ref["start"], "end": ref["end"]}
    ]
    attr_event_id = ref["attribution"]["event_id"]
    events_in_window = []
    for ev in result["events"]:
        if ev["paragraph_id"] != ref["paragraph_id"]:
            continue
        if ev["trigger"]["start"] >= window_start and ev["trigger"]["end"] <= window_end:
            events_in_window.append(ev)
            marks.append({"kind": "trigger", "label": f"触发词 {ev['type']}·{ev['trigger']['raw']}",
                          "start": ev["trigger"]["start"], "end": ev["trigger"]["end"],
                          "event_id": ev["event_id"]})
            for role, arg in ev["arguments"].items():
                if isinstance(arg, dict) and "start" in arg:
                    marks.append({
                        "kind": "argument", "role": role,
                        "label": f"论元-{role}: {arg['raw']}（归一值 {arg.get('value')}）",
                        "start": arg["start"], "end": arg["end"],
                        "event_id": ev["event_id"],
                    })

    marked_text = _render_marked(text, window_start, window_end, marks)
    return {
        "ref_id": ref_id,
        "paragraph_id": ref["paragraph_id"],
        "paragraph_text": text,
        "window": {"text": window_text, **boundary_note},
        "sentence_index": i,
        "reference": {"raw": ref["raw"], "start": ref["start"], "end": ref["end"],
                      "article_key": ref["article"]["article_key"],
                      "version_id": ref["version"]["version_id"],
                      "attribution_event": attr_event_id,
                      "basis": ref["attribution"]["basis"]},
        "events_in_window": [
            {"event_id": e["event_id"], "type": e["type"],
             "trigger": e["trigger"], "arguments": e["arguments"]}
            for e in events_in_window
        ],
        "marks": sorted(marks, key=lambda m: (m["start"], m["end"])),
        "marked_text": marked_text,
    }


def _render_marked(text: str, ws: int, we: int, marks: List[Dict]) -> str:
    """在窗口原文上插入标注括号（偏移为段落绝对偏移）。"""
    active = [m for m in marks if m["end"] > ws and m["start"] < we]
    inserts = []
    for m in active:
        tag = m["kind"]
        inserts.append((max(ws, m["start"]), "before", f"〔{tag}@{m['start']}-{m['end']}〕"))
        inserts.append((min(we, m["end"]), "after", f"〔/{tag}〕"))
    # 按位置倒序插入，避免偏移失效
    inserts.sort(key=lambda x: (x[0], 0 if x[1] == "after" else 1), reverse=True)
    out = text[ws:we]
    shift = 0
    pieces = []
    # 简单做法：从后往前在原窗口坐标插入
    events = sorted(
        [(pos, side, tag) for pos, side, tag in inserts],
        key=lambda x: (x[0], 0 if x[1] == "after" else 1),
        reverse=True,
    )
    for pos, side, tag in events:
        rel = pos - ws
        out = out[:rel] + tag + out[rel:]
    return out


def render_context_text(ctx: Dict) -> str:
    w = ctx["window"]
    lines = []
    lines.append(f"===== 逐条回看 {ctx['ref_id']}（段落 {ctx['paragraph_id']}）=====")
    lines.append(f"引用：{ctx['reference']['raw']}  偏移 {ctx['reference']['start']}-{ctx['reference']['end']}")
    lines.append(f"条文标识：{ctx['reference']['article_key']}  版本：{ctx['reference']['version_id']}")
    lines.append(f"归属事件：{ctx['reference']['attribution_event']}（依据：{ctx['reference']['basis']}）")
    trunc = []
    trunc.append("前边界=" + ("段落起点截断" if w["truncated_before"] else "前一句边界"))
    trunc.append("后边界=" + ("段落末尾截断" if w["truncated_after"] else "后一句边界"))
    lines.append("窗口范围：字符 " + f"{w['window_start']}-{w['window_end']}；" + "，".join(trunc))
    lines.append("-" * 72)
    lines.append("标注窗口（〔kind@起-止〕为段落绝对偏移标注）：")
    lines.append(ctx["marked_text"])
    lines.append("-" * 72)
    lines.append("偏移清单：")
    for m in ctx["marks"]:
        lines.append(f"  - [{m['kind']}] {m['label']} @ {m['start']}-{m['end']}")
    if ctx["events_in_window"]:
        lines.append("窗口内事件论元范围：")
        for ev in ctx["events_in_window"]:
            args = ev["arguments"]
            lines.append(
                f"  * {ev['event_id']} {ev['type']} 触发“{ev['trigger']['raw']}”"
                f"@{ev['trigger']['start']}-{ev['trigger']['end']}"
            )
            for role in ("subject", "action", "object", "time"):
                arg = args.get(role)
                if arg:
                    extra = ""
                    if role == "time" and arg.get("anchor"):
                        extra = f"；相对锚点“{arg['anchor']['raw']}”@{arg['anchor']['start']}-{arg['anchor']['end']}"
                    lines.append(
                        f"      {role}: “{arg['raw']}” @ {arg['start']}-{arg['end']} "
                        f"→ {arg.get('value')}{extra}"
                    )
    return "\n".join(lines)


def context_json(ctx: Dict) -> str:
    return json.dumps(ctx, ensure_ascii=False, indent=2)
