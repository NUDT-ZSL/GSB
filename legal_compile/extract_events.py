"""法律事件抽取：八类事件、触发词典 + 帧模板、四类论元与时间归一化。"""
from __future__ import annotations

import re
from typing import Dict, List, Optional

from .common import containing_span, find_dates, resolve_relative, split_clauses, split_sentences
from .lexicons import EVENT_TYPES, GENERIC_SUBJECTS, SUBJECT_PATTERN, TRIGGER_LEXICON, TRIGGER_NEGATIVE_LOOKAHEAD

NUM = r"[0-9一二两三四五六七八九十]+"


def _trigger_alternation(event_type: str) -> str:
    words = [w for w, types in TRIGGER_LEXICON.items() if event_type in types]
    words = sorted(set(words), key=len, reverse=True)
    parts = []
    for w in words:
        pat = re.escape(w)
        if w in TRIGGER_NEGATIVE_LOOKAHEAD:
            pat += TRIGGER_NEGATIVE_LOOKAHEAD[w]
        parts.append(pat)
    return "|".join(parts)


TRIG_ALT = {t: _trigger_alternation(t) for t in EVENT_TYPES}

REL_TIME_RE = re.compile(
    r"(?:合同(?:签订|订立|签署)?|协议)?(?:签订|订立|签署)后第?\s*" + NUM + r"\s*日"
    r"|(?<!月)第?\s*" + NUM + r"\s*日(?:后|之内|内)?"
    r"|" + NUM + r"\s*天(?:后)?"
    r"|" + NUM + r"\s*个月(?:后)?"
    r"|一个月后|一周后|一个星期后"
    r"|次日|第二天|翌日|当日|当天|同日|当场|当时|即日"
)

DATE_PREFIX_RE = re.compile(
    r"^\s*(?:\d{4}\s*年\s*\d{1,2}\s*月(?:\s*\d{1,2}\s*日)?\s*[晚上午凌晨]?\s*[，,、]?\s*)"
)
CONNECTIVE_LEAD_RE = re.compile(r"^\s*(?:后因|因为|由于|因|后|但|但是|却|另查明[，,]?|同时[，,]?)")


def _arg(role: str, raw: str, start: int, end: int, value: Optional[str] = None, **extra) -> Dict:
    arg = {"role": role, "raw": raw, "start": start, "end": end,
           "value": value if value is not None else raw}
    arg.update(extra)
    return arg


def _find_conjunct_subject(sentence_text: str, sent_start: int, trigger_abs: int) -> Optional[Dict]:
    """“双方”等集体主体回指同句前文的 X 与 Y 并列主体。"""
    conj_re = re.compile(rf"(?P<conj>{SUBJECT_PATTERN})")
    best = None
    for m in conj_re.finditer(sentence_text):
        abs_start = sent_start + m.start("conj")
        if abs_start < trigger_abs:
            best = {"raw": m.group("conj"), "start": abs_start,
                    "end": sent_start + m.end("conj")}
    return best


def _relative_arg(rm_raw: str, rm_start: int, rm_end: int, anchor: Dict) -> Dict:
    iso = resolve_relative(rm_raw, anchor["iso"])
    return _arg("time", rm_raw, rm_start, rm_end, iso or rm_raw,
                time_kind="relative",
                anchor={"raw": anchor["raw"], "start": anchor["start"],
                        "end": anchor["end"], "iso": anchor["iso"]})


def _absolute_arg(d: Dict) -> Dict:
    return _arg("time", d["raw"], d["start"], d["end"], d["iso"],
                time_kind="absolute", precision=d["precision"], anchor=None)


class EventExtractor:
    def __init__(self, paragraph: dict):
        self.pid = paragraph["paragraph_id"]
        self.text = paragraph["text"]
        self.events: List[Dict] = []

    def run(self) -> List[Dict]:
        for sent in split_sentences(self.text):
            self._extract_from_sentence(sent)
        self._dedupe()
        self.events.sort(key=lambda e: (e["trigger"]["start"], e["trigger"]["end"]))
        for seq, ev in enumerate(self.events, start=1):
            ev["seq"] = seq
            ev["event_id"] = f"EV-{self.pid}-{seq:02d}"
        return self.events

    def _extract_from_sentence(self, sent: Dict) -> None:
        clauses = split_clauses(sent["text"], base=sent["start"])
        self._frame_contract_formation(sent)
        self._frame_performance(sent, clauses)
        self._frame_breach(sent, clauses)
        self._frame_termination(sent)
        self._frame_tort(sent)
        self._frame_litigation(sent, clauses)
        self._frame_arbitration(sent, clauses)
        self._frame_mediation(sent)

    def _anchor_for_relative(self, expr: str, rel_abs_start: int, dates: List[Dict]) -> Optional[Dict]:
        """相对时间锚点：“签订后第N日”锚定合同订立事件时间；其余取最近绝对日期。"""
        if re.search(r"签订|订立|签署", expr):
            for ev in self.events:
                if ev["type"] == "合同订立":
                    t = ev["arguments"]["time"]
                    if t.get("time_kind") == "absolute" and t.get("start") is not None:
                        return {"raw": t["raw"], "start": t["start"],
                                "end": t["end"], "iso": t["value"]}
        anchor_dates = [d for d in dates if d["end"] <= rel_abs_start]
        if anchor_dates:
            d = anchor_dates[-1]
            return {"raw": d["raw"], "start": d["start"], "end": d["end"], "iso": d["iso"]}
        return None

    def _extract_time(self, sent: Dict, trigger_start: int) -> Optional[Dict]:
        """时间论元优先级：触发块内相对时间 → 块内绝对日期 → 句内相对 → 句内绝对 → 段落最近绝对。"""
        dates = find_dates(self.text)
        clauses = split_clauses(sent["text"], base=sent["start"])
        trig_clause = containing_span(clauses, trigger_start) or sent

        def overlaps_date(abs_start: int, abs_end: int) -> bool:
            return any(not (abs_end <= d["start"] or abs_start >= d["end"]) for d in dates)

        rel_in_clause = [
            m for m in REL_TIME_RE.finditer(trig_clause["text"])
            if not overlaps_date(trig_clause["start"] + m.start(), trig_clause["start"] + m.end())
        ]
        if rel_in_clause:
            rm = rel_in_clause[-1]
            rstart = trig_clause["start"] + rm.start()
            anchor = self._anchor_for_relative(rm.group(0), rstart, dates)
            if anchor:
                return _relative_arg(rm.group(0), rstart, trig_clause["start"] + rm.end(), anchor)

        for d in dates:
            if trig_clause["start"] <= d["start"] and d["end"] <= trigger_start:
                return _absolute_arg(d)

        rel_in_sent = [
            m for m in REL_TIME_RE.finditer(sent["text"])
            if not overlaps_date(sent["start"] + m.start(), sent["start"] + m.end())
        ]
        if rel_in_sent and not rel_in_clause:
            rm = rel_in_sent[-1]
            rstart = sent["start"] + rm.start()
            anchor = self._anchor_for_relative(rm.group(0), rstart, dates)
            if anchor:
                return _relative_arg(rm.group(0), rstart, sent["start"] + rm.end(), anchor)

        before_in_sent = [d for d in dates if sent["start"] <= d["start"] and d["end"] <= trigger_start]
        if before_in_sent:
            return _absolute_arg(before_in_sent[-1])
        before_all = [d for d in dates if d["end"] <= trigger_start]
        if before_all:
            return _absolute_arg(before_all[-1])
        return None

    def _emit(self, etype: str, sent: Dict, trigger_raw: str, t_start: int, t_end: int,
              subject: Optional[Dict], obj: Optional[Dict]) -> None:
        if subject is None:
            return
        if subject["raw"] in GENERIC_SUBJECTS and not subject.get("resolved"):
            if subject["raw"] in ("双方", "两方"):
                resolved = _find_conjunct_subject(sent["text"], sent["start"], t_start)
                if resolved:
                    subject = _arg("subject", subject["raw"], subject["start"], subject["end"],
                                    value=resolved["raw"], resolved=resolved)
                else:
                    return
            else:
                return
        time_arg = self._extract_time(sent, t_start)
        if time_arg is None:
            return
        self.events.append({
            "paragraph_id": self.pid,
            "type": etype,
            "trigger": {"raw": trigger_raw, "start": t_start, "end": t_end},
            "arguments": {
                "subject": subject,
                "action": _arg("action", trigger_raw, t_start, t_end),
                "object": obj or _arg("object", "未明示", t_end, t_end, value="未明示"),
                "time": time_arg,
            },
            "sentence_index": sent["index"],
        })

    @staticmethod
    def _span(m: re.Match, group: str, base: int) -> Dict:
        return {"raw": m.group(group), "start": base + m.start(group), "end": base + m.end(group)}

    def _frame_contract_formation(self, sent: Dict) -> None:
        pat = re.compile(
            rf"(?P<subject>{SUBJECT_PATTERN})"
            rf"(?:在[^，,。；;]{{0,12}})?\s*"
            rf"(?P<trigger>签订|签署|订立|签约|签定)(?:了)?\s*"
            rf"(?P<object>《[^》]{{1,40}}》|[^，,。；;]{{2,24}}?(?:合同|协议|契约))"
        )
        for m in pat.finditer(sent["text"]):
            t = self._span(m, "trigger", sent["start"])
            s = self._span(m, "subject", sent["start"])
            o = self._span(m, "object", sent["start"])
            self._emit("合同订立", sent, m.group("trigger"), t["start"], t["end"],
                       _arg("subject", s["raw"], s["start"], s["end"]),
                       _arg("object", o["raw"], o["start"], o["end"]))

    def _frame_performance(self, sent: Dict, clauses: List[Dict]) -> None:
        trigger = r"交付(?!的)|交货|支付|付款|赔付|清偿|返还"
        pat = re.compile(
            rf"^\s*(?P<lead>(?:已于?|已|已经|曾|遂|随后|随即|当场|当时|后来|后|"
            rf"于[^，,。；;]{{0,14}}|在[^，,。；;]{{0,14}}|依[^，,。；;]{{0,10}}|按[^，,。；;]{{0,10}})*)"
            rf"\s*(?P<subject>{SUBJECT_PATTERN})\s*"
            rf"(?P<middle>[^，,。；;]{{0,30}}?)"
            rf"(?P<trigger>{trigger})(?:了)?\s*"
            rf"(?P<object>[^，,。；;]{{1,24}})"
        )
        for cl in clauses:
            for m in pat.finditer(cl["text"]):
                prefix = cl["text"][:m.start("trigger")]
                if re.search(r"(?:要求|请求|判令|主张|希望|诉请)[^，,。；;]{0,12}$", prefix):
                    continue  # “要求/请求 X 支付/返还”是请求内容而非已发生履行事件
                if re.search(r"(?:未|不|没|拒绝|逾期|未能|延期|迟延)[^，,。；;]{0,6}$", prefix):
                    continue  # 否定/迟延语境的交付支付归违约事件
                if re.search(r"(?:应当?|须|必须|需|约定|承诺|将于?|拟)[^，,。；;]{0,14}$", prefix):
                    continue  # 合同义务条款（“应于…交付”）而非已发生履行
                t = self._span(m, "trigger", cl["start"])
                s = self._span(m, "subject", cl["start"])
                o_raw = m.group("object").strip("。.")
                o_start = cl["start"] + m.start("object")
                o_arg = _arg("object", o_raw, o_start, o_start + len(o_raw))
                self._emit("履行", sent, m.group("trigger"), t["start"], t["end"],
                           _arg("subject", s["raw"], s["start"], s["end"]), o_arg)

    def _frame_breach(self, sent: Dict, clauses: List[Dict]) -> None:
        trigger = (
            r"逾期未履行|逾期未按约定返还|逾期拒付|逾期支付|逾期付款|逾期交货|逾期交付|逾期履行|"
            r"未按约定交付|未按约定返还|拒不办理|拒不履行|拒不支付|拒不付款|拒不交货|"
            r"拒不交付|延期交货|延期交付|迟延履行|拒绝履行|未履行|构成违约|逾期|违约(?!金|责任|条款|的)"
        )
        pat = re.compile(
            rf"^\s*(?:{DATE_PREFIX_RE.pattern})?\s*(?:{CONNECTIVE_LEAD_RE.pattern})?\s*"
            rf"(?P<subject>{SUBJECT_PATTERN})\s*[^，,。；;]{{0,16}}?\s*"
            rf"(?P<trigger>{trigger})(?:了)?\s*(?P<object>[^，,。；;]{{1,20}})?"
        )
        for cl in clauses:
            for m in pat.finditer(cl["text"]):
                t = self._span(m, "trigger", cl["start"])
                s = self._span(m, "subject", cl["start"])
                obj_arg = None
                if m.group("object"):
                    o_raw = m.group("object").strip("。.")
                    o_start = cl["start"] + m.start("object")
                    obj_arg = _arg("object", o_raw, o_start, o_start + len(o_raw))
                if obj_arg is None:
                    obj_arg = self._fallback_object(
                        sent,
                        (r"交付的(?P<o>[^，,。；;]{2,8}?)(?:存在|有|质量|缺陷|问题|，|。)",))
                self._emit("违约", sent, m.group("trigger"), t["start"], t["end"],
                           _arg("subject", s["raw"], s["start"], s["end"]), obj_arg)

    def _frame_termination(self, sent: Dict) -> None:
        pat = re.compile(
            rf"(?P<subject>{SUBJECT_PATTERN})[^。；]{{0,40}}?"
            rf"(?P<trigger>解除合同|通知解除|解除)(?!通知)?(?:了)?\s*"
            rf"(?P<object>《[^》]{{1,40}}》)"
        )
        for m in pat.finditer(sent["text"]):
            t = self._span(m, "trigger", sent["start"])
            s = self._span(m, "subject", sent["start"])
            o = self._span(m, "object", sent["start"])
            self._emit("解除", sent, m.group("trigger"), t["start"], t["end"],
                       _arg("subject", s["raw"], s["start"], s["end"]),
                       _arg("object", o["raw"], o["start"], o["end"]))

    def _frame_tort(self, sent: Dict) -> None:
        pat = re.compile(
            rf"(?P<subject>{SUBJECT_PATTERN})[^。；]{{0,30}}?"
            rf"(?P<trigger>损毁(?!赔偿|费|的)|损坏(?!赔偿|费|的)|打伤|撞伤|侵害|侵犯)(?:了)?\s*"
            rf"(?P<object>[^，,。；;]{{2,20}})"
        )
        for m in pat.finditer(sent["text"]):
            t = self._span(m, "trigger", sent["start"])
            s = self._span(m, "subject", sent["start"])
            o_raw = m.group("object").strip("。.")
            o_start = sent["start"] + m.start("object")
            self._emit("侵权", sent, m.group("trigger"), t["start"], t["end"],
                       _arg("subject", s["raw"], s["start"], s["end"]),
                       _arg("object", o_raw, o_start, o_start + len(o_raw)))

    def _frame_litigation(self, sent: Dict, clauses: List[Dict]) -> None:
        pat = re.compile(
            rf"^\s*(?:{DATE_PREFIX_RE.pattern})?\s*(?P<subject>{SUBJECT_PATTERN})\s*"
            rf"(?P<middle>[^，,。；;]{{0,28}}?)"
            rf"(?P<trigger>提起诉讼|起诉(?!状|书)|诉讼(?!请求|时效|费用|代理人|法))"
            rf"(?:\s*(?P<object>{SUBJECT_PATTERN}))?"
        )
        for cl in clauses:
            for m in pat.finditer(cl["text"]):
                t = self._span(m, "trigger", cl["start"])
                s = self._span(m, "subject", cl["start"])
                obj_arg = None
                if m.group("object"):
                    o = self._span(m, "object", cl["start"])
                    obj_arg = _arg("object", o["raw"], o["start"], o["end"])
                if obj_arg is None:
                    obj_arg = self._fallback_object(
                        sent,
                        (rf"要求(?P<o>{SUBJECT_PATTERN})(?:赔偿|承担)",
                         rf"请求(?P<o>{SUBJECT_PATTERN})(?:支付|赔偿|承担)"),
                    )
                self._emit("诉讼", sent, m.group("trigger"), t["start"], t["end"],
                           _arg("subject", s["raw"], s["start"], s["end"]), obj_arg)

    def _frame_arbitration(self, sent: Dict, clauses: List[Dict]) -> None:
        pat = re.compile(
            rf"^\s*(?P<subject>{SUBJECT_PATTERN})\s*(?P<middle>[^，,。；;]{{0,42}}?)"
            rf"(?P<trigger>申请仲裁|提起仲裁|仲裁)(?!委员会|机构|员|条款|协议|申请|请求|庭)\s*[。，,；;.]?\s*$"
        )
        for cl in clauses:
            for m in pat.finditer(cl["text"]):
                t = self._span(m, "trigger", cl["start"])
                s = self._span(m, "subject", cl["start"])
                obj_arg = self._fallback_object(
                    sent,
                    (rf"就(?P<o>《[^》]{{1,40}}》)纠纷",
                     rf"请求(?P<o>{SUBJECT_PATTERN})(?:支付|赔偿|承担)"),
                )
                self._emit("仲裁", sent, m.group("trigger"), t["start"], t["end"],
                           _arg("subject", s["raw"], s["start"], s["end"]), obj_arg)

    def _frame_mediation(self, sent: Dict) -> None:
        pat_deal = re.compile(
            rf"(?P<subject>{SUBJECT_PATTERN})[^，,。；;]{{0,22}}?"
            rf"(?P<trigger>达成调解协议|达成调解|调解成功)"
        )
        for m in pat_deal.finditer(sent["text"]):
            t = self._span(m, "trigger", sent["start"])
            s = self._span(m, "subject", sent["start"])
            o_start = sent["start"] + m.end("trigger") - len("调解协议")
            obj_arg = _arg("object", "调解协议", o_start, o_start + 4)
            self._emit("调解", sent, m.group("trigger"), t["start"], t["end"],
                       _arg("subject", s["raw"], s["start"], s["end"]), obj_arg)

        pat_act = re.compile(
            rf"(?P<subject>{SUBJECT_PATTERN}|双方|两方)[^。；]{{0,70}}?"
            rf"(?P<trigger>申请调解|请求调解|进行调解|主持调解|调解)(?!委员会|组织|员|室|中心)"
        )
        for m in pat_act.finditer(sent["text"]):
            t = self._span(m, "trigger", sent["start"])
            s = self._span(m, "subject", sent["start"])
            obj_arg = self._fallback_object(
                sent,
                (rf"因(?P<o>《[^》]{{1,40}}》|[^，,。；;]{{2,10}}?)(?:发生)?争议",
                 rf"就(?P<o>[^，,。；;]{{2,12}}?)(?:赔偿|纠纷|争议)",
                 rf"对(?P<o>[^，,。；;]{{2,10}})进行调解",
                 rf"要求(?P<o>{SUBJECT_PATTERN})(?:赔偿|承担)"),
            )
            self._emit("调解", sent, m.group("trigger"), t["start"], t["end"],
                       _arg("subject", s["raw"], s["start"], s["end"]), obj_arg)

    def _fallback_object(self, sent: Dict, patterns: tuple) -> Optional[Dict]:
        """句内补充模板找对象；否则回退到本段最近的《...》法规/合同名。"""
        for pat in patterns:
            m = re.search(pat, sent["text"])
            if m:
                raw = m.group("o")
                start = sent["start"] + m.start("o")
                return _arg("object", raw, start, start + len(raw))
        contracts = list(re.finditer(r"《[^》]{2,40}》", self.text))
        before = [c for c in contracts if c.end() <= sent["start"]]
        if before:
            c = before[-1]
            return _arg("object", c.group(0), c.start(), c.end())
        return None

    def _dedupe(self) -> None:
        """重叠触发去重：保留触发跨度更长者。"""
        kept: List[Dict] = []
        ordered = sorted(self.events,
                         key=lambda e: (e["trigger"]["start"], -len(e["trigger"]["raw"])))
        for ev in ordered:
            overlap = None
            for k in kept:
                if not (ev["trigger"]["end"] <= k["trigger"]["start"]
                        or ev["trigger"]["start"] >= k["trigger"]["end"]):
                    overlap = k
                    break
            if overlap is None:
                kept.append(ev)
            elif len(ev["trigger"]["raw"]) > len(overlap["trigger"]["raw"]):
                kept.remove(overlap)
                kept.append(ev)
        self.events = kept


def extract_events(paragraph: dict) -> List[Dict]:
    return EventExtractor(paragraph).run()
