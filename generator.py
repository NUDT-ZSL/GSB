#!/usr/bin/env python3
"""固定种子确定性生成器：产出 data/compile_input.json 与 data/compile_truth.json。

数据为人工设计的模板化场景（同一固定种子下字节级稳定），内嵌：
- 多部法规的多个修订版本，同一条文号在不同版本内容/关键词不同；
- 16 个案例段落，覆盖八类事件、四类论元、绝对/相对时间；
- 显式条文号、款、区间、简称映射、省略序号、法规回指、跨句共指；
- 正常归属与两类“归属歧义”、版本消解/冲突/未定/映射缺失。

用法：python3 generator.py [--seed 20261202] [--outdir data]
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from legal_compile.common import article_key  # noqa: E402

SEED_DEFAULT = 20261202


def art(no, content, keywords, kuan=None, article_id=None):
    return {
        "article_id": article_id or f"A{no}",
        "article_no": no,
        "content": content,
        "keywords": keywords,
        "kuan": kuan or [],
    }


def ver(vid, no, year, label, articles, current=False):
    return {
        "version_id": vid,
        "version_no": str(no),
        "year": year,
        "label": label,
        "current": current,
        "articles": articles,
    }


STATUTES = [
    {
        "law_id": "HTF",
        "law_name": "中华人民共和国合同法",
        "short_names": ["合同法"],
        "versions": [
            ver("HTF-1999", 1999, 1999, "1999年版", [
                art(8, "依法成立的合同，对当事人具有法律约束力。当事人应当按照约定履行自己的义务，不得擅自变更或者解除合同。",
                    ["法律约束力", "依法成立", "按照约定履行", "不得擅自变更", "解除合同"]),
                art(12, "合同的内容由当事人约定，一般包括当事人的名称或者姓名、标的、数量、质量、价款或者报酬、履行期限、履行地点和方式、违约责任和解决争议的方法等条款。",
                    ["合同的内容", "当事人约定", "履行期限", "违约责任", "解决争议"]),
                art(60, "当事人应当按照约定全面履行自己的义务。当事人应当遵循诚实信用原则，根据合同的性质、目的和交易习惯履行通知、协助、保密等义务。",
                    ["全面履行", "诚实信用", "通知", "协助", "保密", "履行义务"]),
                art(107, "当事人一方不履行合同义务或者履行合同义务不符合约定的，应当承担继续履行、采取补救措施或者赔偿损失等违约责任。",
                    ["不履行合同义务", "不符合约定", "继续履行", "补救措施", "赔偿损失", "违约责任"]),
                art(114, "当事人可以约定一方违约时应当根据违约情况向对方支付一定数额的违约金，也可以约定因违约产生的损失赔偿额的计算方法。",
                    ["违约金", "损失赔偿", "计算方法", "约定", "违约情况"]),
            ]),
            ver("HTF-2019", 2019, 2019, "2019年修订", [
                art(8, "依法成立的合同受法律保护，任何单位和个人不得非法干预。当事人应当依照合同约定行使权利、履行义务。",
                    ["受法律保护", "非法干预", "行使权利", "依照合同约定", "履行义务"]),
                art(12, "合同的内容由当事人约定，通常包括标的、数量、质量、价款、履行期限与方式、违约责任以及争议解决方式；鼓励当事人采用绿色低碳的履行方式。",
                    ["合同内容", "标的", "绿色低碳", "履行方式", "争议解决"]),
                art(60, "当事人应当按照约定全面履行义务，并应当根据合同性质、目的和交易习惯履行通知、协助、保密、节约资源等义务。",
                    ["全面履行", "通知", "协助", "保密", "节约资源", "履行义务"]),
                art(107, "当事人一方不履行合同义务或者履行不符合约定的，应当承担继续履行、修理、重作、更换、退货、减少价款或者赔偿损失等违约责任。",
                    ["修理", "重作", "更换", "退货", "减少价款", "赔偿损失", "违约责任"]),
                art(114, "约定的违约金低于造成的损失的，人民法院或者仲裁机构可以根据当事人的请求予以增加；约定的违约金过分高于造成的损失的，当事人可以请求适当减少。",
                    ["违约金", "增加", "减少", "过分高于", "人民法院", "仲裁机构"]),
            ], current=True),
        ],
    },
    {
        "law_id": "ARB",
        "law_name": "中华人民共和国仲裁法",
        "short_names": ["仲裁法"],
        "versions": [
            ver("ARB-1994", 1994, 1994, "1994年版", [
                art(4, "当事人采用仲裁方式解决纠纷，应当双方自愿，达成仲裁协议。没有仲裁协议，一方申请仲裁的，仲裁委员会不予受理。",
                    ["仲裁协议", "双方自愿", "申请仲裁", "不予受理"]),
                art(16, "仲裁协议包括合同中订立的仲裁条款和以其他书面方式在纠纷发生前或者纠纷发生后达成的请求仲裁的协议。仲裁协议应当具有请求仲裁的意思表示、仲裁事项和选定的仲裁委员会等内容。",
                    ["仲裁条款", "仲裁事项", "选定的仲裁委员会", "请求仲裁的意思表示"]),
                art(21, "当事人申请仲裁应当符合下列条件：（一）有仲裁协议；（二）有具体的仲裁请求和事实、理由；（三）属于仲裁委员会的受理范围。",
                    ["仲裁协议", "仲裁请求", "具体的仲裁请求", "受理范围", "申请仲裁"]),
            ]),
            ver("ARB-2017", 2017, 2017, "2017年修正", [
                art(4, "仲裁协议独立存在，合同的变更、解除、终止或者无效，不影响仲裁协议的效力。当事人采用仲裁方式解决纠纷，应当双方自愿。",
                    ["仲裁协议独立存在", "合同的解除", "不影响仲裁协议的效力", "双方自愿"]),
                art(16, "仲裁协议应当载明请求仲裁的意思表示、仲裁事项和选定的仲裁委员会。仲裁机构对仲裁事项约定不明又不能达成补充协议的，仲裁协议无效。",
                    ["仲裁事项", "仲裁委员会", "约定不明", "补充协议"]),
                art(21, "当事人申请仲裁，应当向仲裁委员会递交仲裁协议、仲裁申请书及副本，并提供身份证明等材料；仲裁委员会收到申请书之日起五日内决定是否受理。",
                    ["仲裁申请书", "副本", "身份证明", "受理"]),
            ], current=True),
        ],
    },
    {
        "law_id": "TORT",
        "law_name": "中华人民共和国侵权责任法",
        "short_names": ["侵权责任法"],
        "versions": [
            ver("TORT-2010", 2010, 2010, "2010年版", [
                art(6, "行为人因过错侵害他人民事权益，应当承担侵权责任。根据法律规定推定行为人有过错，行为人不能证明自己没有过错的，应当承担侵权责任。",
                    ["因过错侵害他人民事权益", "推定行为人有过错", "不能证明自己没有过错"]),
                art(16, "侵害他人造成人身损害的，应当赔偿医疗费、护理费、交通费等为治疗和康复支出的合理费用，以及因误工减少的收入。",
                    ["人身损害", "医疗费", "护理费", "交通费", "误工"]),
            ]),
            ver("TORT-2021", 2021, 2021, "2021年修订", [
                art(6, "行为人因过错侵害他人民事权益造成损害的，应当承担侵权责任。依照法律规定推定行为人有过错，其不能证明自己没有过错的，应当承担侵权责任。",
                    ["民事权益造成损害", "依照法律规定推定", "其不能证明自己没有过错"]),
                art(16, "侵害他人造成人身损害的，应当赔偿医疗费、护理费、交通费、营养费、住院伙食补助费等为治疗和康复支出的合理费用。",
                    ["人身损害", "医疗费", "护理费", "交通费", "营养费", "住院伙食补助费"]),
            ], current=True),
        ],
    },
    {
        "law_id": "CPL",
        "law_name": "中华人民共和国民事诉讼法",
        "short_names": ["民事诉讼法", "民诉法"],
        "versions": [
            ver("CPL-2017", 2017, 2017, "2017年版", [
                art(24, "因合同纠纷提起的诉讼，由被告住所地或者合同履行地人民法院管辖。",
                    ["合同纠纷", "被告住所地", "合同履行地", "管辖"],
                    kuan=["因合同纠纷提起的诉讼，由被告住所地或者合同履行地人民法院管辖。",
                          "因保险合同纠纷提起的诉讼，由被告住所地或者保险标的物所在地人民法院管辖。"]),
                art(122, "当事人起诉到人民法院的民事纠纷，适宜调解的，先行调解，但当事人拒绝调解的除外。",
                    ["先行调解", "适宜调解", "拒绝调解", "民事纠纷"]),
                art(125, "人民法院应当在立案之日起五日内将起诉状副本发送被告，被告应当在收到之日起十五日内提出答辩状。",
                    ["立案之日起五日", "起诉状副本", "发送被告", "答辩状", "十五日"]),
            ]),
            ver("CPL-2023", 2023, 2023, "2023年修正", [
                art(24, "因合同纠纷提起的诉讼，由被告住所地或者合同履行地人民法院管辖；以信息网络方式订立的合同，收货地可以作为合同履行地。",
                    ["合同纠纷", "被告住所地", "合同履行地", "信息网络", "收货地"],
                    kuan=["因合同纠纷提起的诉讼，由被告住所地或者合同履行地人民法院管辖。",
                          "以信息网络方式订立的合同，通过信息网络交付标的的，买受人住所地为合同履行地。"]),
                art(122, "起诉应当向人民法院递交起诉状，并按照被告人数提出副本。书写起诉状确有困难的，可以口头起诉，由人民法院记入笔录。",
                    ["起诉状", "副本", "口头起诉", "记入笔录"]),
                art(125, "人民法院对受理的案件，分别情形予以处理：当事人没有争议、符合督促程序规定条件的，可以转入督促程序；开庭前可以调解的，采取调解方式及时解决纠纷。",
                    ["督促程序", "转入督促", "开庭前可以调解", "分流", "受理"]),
            ], current=True),
        ],
    },
    {
        "law_id": "CCL",
        "law_name": "中华人民共和国民法典",
        "short_names": ["民法典"],
        "versions": [
            ver("CCL-2020", 2020, 2020, "2020年", [
                art(469, "当事人订立合同，可以采用书面形式、口头形式或者其他形式。书面形式是合同书、信件、电报、电传、传真等可以有形地表现所载内容的形式。",
                    ["订立合同", "书面形式", "口头形式", "其他形式", "电子数据交换"]),
                art(563, "有下列情形之一的，当事人可以解除合同：因不可抗力致使不能实现合同目的；在履行期限届满前，当事人一方明确表示或者以自己的行为表明不履行主要债务；当事人一方迟延履行主要债务，经催告后在合理期限内仍未履行。",
                    ["解除合同", "不可抗力", "合同目的", "预期违约", "催告"]),
                art(577, "当事人一方不履行合同义务或者履行合同义务不符合约定的，应当承担继续履行、采取补救措施或者赔偿损失等违约责任。",
                    ["不履行合同义务", "不符合约定", "继续履行", "补救措施", "赔偿损失"]),
                art(1165, "行为人因过错侵害他人民事权益造成损害的，应当承担侵权责任。依照法律规定推定行为人有过错的，行为人不能证明自己没有过错的，应当承担侵权责任。",
                    ["过错", "侵害", "民事权益", "造成损害", "侵权责任", "人身权益"]),
            ], current=True),
        ],
    },
    {
        "law_id": "MED",
        "law_name": "中华人民共和国人民调解法",
        "short_names": ["人民调解法", "调解法"],
        "versions": [
            ver("MED-2010", 2010, 2010, "2010年", [
                art(17, "当事人可以向人民调解委员会申请调解；人民调解委员会也可以主动调解。当事人一方明确拒绝调解的，不得调解。",
                    ["申请调解", "主动调解", "明确拒绝", "人民调解委员会"]),
            ], current=True),
        ],
    },
    {
        "law_id": "REG",
        "law_name": "合同争议处理条例",
        "short_names": ["条例"],
        "versions": [
            ver("REG-2018", 2018, 2018, "2018年公布", [
                art(3, "合同争议的处理应当遵循自愿、平等、公平和诚实信用原则，依法保护当事人的合法权益。",
                    ["自愿", "平等", "公平", "诚实信用", "合法权益"]),
                art(5, "合同争议处理机构受理争议后，应当指定调解员进行调解，调解程序简便、及时，不得收取费用。",
                    ["受理", "指定调解员", "调解程序", "不得收取费用"]),
                art(7, "经调解达成的调解协议，对当事人具有法律约束力，当事人应当按照约定履行。",
                    ["调解协议", "法律约束力", "全面履行", "司法确认"],
                    kuan=["调解协议应当载明当事人的基本情况、争议主要事实、调解结果和履行方式。",
                          "调解协议具有法律约束力，当事人应当按照约定全面履行；一方不履行的，另一方可依法申请司法确认或者提起诉讼。"]),
            ], current=True),
        ],
    },
]


def _find_nth(text: str, needle: str, occ: int = 0) -> int:
    if occ < 0:
        idx = text.rfind(needle)
        return idx
    start = 0
    for _ in range(occ + 1):
        idx = text.find(needle, start)
        if idx < 0:
            return -1
        start = idx + len(needle)
    return idx


class ParaBuilder:
    """按句子块拼接段落，并在拼接时计算所有引用/事件/论元的精确偏移。"""

    def __init__(self, pid: str, index: int):
        self.pid = pid
        self.index = index
        self.text = ""
        self.refs = []
        self.events = []
        self._keys = {}

    def chunk(self, text: str, marks):
        base = len(self.text)
        self.text += text
        parsed = []
        for mark in marks:
            if mark["kind"] == "ref":
                idx = _find_nth(text, mark["surface"], mark.get("occ", 0))
                assert idx >= 0, f"{self.pid} 引用片段未找到: {mark['surface']!r} in {text!r}"
                parsed.append({"sort": idx, "kind": "ref", "start": base + idx,
                               "end": base + idx + len(mark["surface"]), "mark": mark})
            else:
                ti = _find_nth(text, mark["trigger"], mark.get("trigger_occ", 0))
                assert ti >= 0, f"{self.pid} 触发词未找到: {mark['trigger']!r} in {text!r}"
                args = []
                for a in mark["args"]:
                    if a.get("para_level"):
                        ai = _find_nth(self.text, a["raw"], a.get("para_occ", 0))
                        assert ai >= 0, f"{self.pid} 段落级论元未找到: {a['raw']!r}"
                        astart, aend = ai, ai + len(a["raw"])
                    else:
                        ai = _find_nth(text, a["raw"], a.get("occ", 0))
                        assert ai >= 0, f"{self.pid} 论元未找到: {a['raw']!r} in {text!r}"
                        astart, aend = base + ai, base + ai + len(a["raw"])
                    arg_rec = {
                        "role": a["role"], "raw": a["raw"], "start": astart, "end": aend,
                        "value": a.get("value", a["raw"]),
                    }
                    if a["role"] == "time":
                        arg_rec["time_kind"] = a.get("time_kind") or "absolute"
                    if a.get("time_kind"):
                        arg_rec["time_kind"] = a["time_kind"]
                    if a.get("anchor_raw"):
                        ai2 = self.text.find(a["anchor_raw"])
                        assert ai2 >= 0, f"{self.pid} 时间锚点未找到: {a['anchor_raw']!r}"
                        arg_rec["anchor"] = {
                            "raw": a["anchor_raw"], "start": ai2,
                            "end": ai2 + len(a["anchor_raw"]),
                            "iso": a.get("anchor_iso"),
                        }
                    if a.get("resolved"):
                        arg_rec["resolved"] = a["resolved"]
                    args.append(arg_rec)
                parsed.append({"sort": ti, "kind": "event",
                               "tstart": base + ti, "tend": base + ti + len(mark["trigger"]),
                               "mark": mark, "args": args})
        parsed.sort(key=lambda p: p["sort"])
        for p in parsed:
            mark = p["mark"]
            if p["kind"] == "ref":
                seq = len(self.refs) + 1
                rid = f"R-{self.pid}-{seq:02d}"
                self.refs.append({
                    "ref_key": rid,
                    "paragraph_id": self.pid,
                    "start": p["start"], "end": p["end"],
                    "raw": mark["surface"],
                    "law_id": mark.get("law_id"),
                    "law_token": mark.get("law_token"),
                    "article_no": mark.get("article_no"),
                    "paragraph_no": mark.get("paragraph_no"),
                    "range_end": mark.get("range_end"),
                    "article_key": mark.get("article_key"),
                    "resolve": mark.get("resolve", "explicit"),
                    "expected_version_status": mark.get("vstatus", "resolved"),
                    "expected_version": mark.get("version"),
                    "expected_candidates": mark.get("candidates", []),
                    "attr_key": mark.get("attr"),
                    "candidate_keys": mark.get("cand_keys"),
                    "expected_basis": mark.get("basis"),
                    "note": mark.get("note", ""),
                })
                if mark.get("key"):
                    self._keys[mark["key"]] = rid
            else:
                seq = len(self.events) + 1
                eid = f"E-{self.pid}-{seq:02d}"
                arg_dict = {arg["role"]: arg for arg in p["args"]}
                arg_dict["action"] = {
                    "role": "action", "raw": mark["trigger"],
                    "start": p["tstart"], "end": p["tend"], "value": mark["trigger"],
                }
                self.events.append({
                    "event_id": eid,
                    "paragraph_id": self.pid,
                    "type": mark["type"],
                    "trigger": {"raw": mark["trigger"], "start": p["tstart"], "end": p["tend"]},
                    "arguments": arg_dict,
                })
                if mark.get("key"):
                    self._keys[mark["key"]] = eid
        return self

    def finalize(self):
        for ref in self.refs:
            attr_key = ref.pop("attr_key")
            if attr_key == "歧义":
                ref["attribution_event"] = "歧义"
            elif attr_key:
                ref["attribution_event"] = self._keys[attr_key]
            else:
                ref["attribution_event"] = None
            cand_keys = ref.pop("candidate_keys")
            if cand_keys:
                ref["candidate_events"] = [self._keys[k] for k in cand_keys]
            else:
                ref["candidate_events"] = [e["event_id"] for e in self.events]
        return {
            "paragraph_id": self.pid,
            "index": self.index,
            "text": self.text,
        }


def ref_mark(surface, law_id, no, *, attr, basis, vstatus="resolved", version=None,
             candidates=None, pno=None, range_end=None, resolve="explicit", token=None,
             key=None, cand_keys=None, note="", occ=0):
    return {
        "kind": "ref", "surface": surface, "occ": occ, "key": key,
        "law_id": law_id, "law_token": token if token is not None else (law_id and None),
        "article_no": no, "paragraph_no": pno, "range_end": range_end,
        "article_key": article_key(law_id, no, pno, range_end) if law_id else (
            f"UNMAPPED::{token}#A{no}" if token else None),
        "vstatus": vstatus, "version": version,
        "candidates": candidates or ([version] if version else []),
        "attr": attr, "basis": basis, "resolve": resolve,
        "cand_keys": cand_keys, "note": note,
    }


def ev_mark(etype, trigger, key, args, trigger_occ=0):
    return {"kind": "event", "type": etype, "trigger": trigger, "key": key,
            "args": args, "trigger_occ": trigger_occ}


def a(role, raw, value=None, **kw):
    d = {"role": role, "raw": raw}
    if value is not None:
        d["value"] = value
    d.update(kw)
    return d


def build_paragraphs():
    builders = []

    # P000 订立 + 履行（显式年份线索）+ 违约（同句跨块共现）
    b = ParaBuilder("P000", 0)
    b.chunk("2018年3月1日，甲公司与乙公司在XX市签订《设备买卖合同》，约定甲公司向乙公司采购生产线一套，价款120万元。", [
        ev_mark("合同订立", "签订", "e1", [
            a("subject", "甲公司与乙公司"), a("object", "《设备买卖合同》"),
            a("time", "2018年3月1日", "2018-03-01")]),
    ])
    b.chunk("2018年4月10日，乙公司依据2019年修订的《合同法》第60条向甲公司交付了生产线设备。", [
        ref_mark("《合同法》第60条", "HTF", 60, attr="e2", basis="共现",
                 version="HTF-2019", candidates=["HTF-1999", "HTF-2019"]),
        ev_mark("履行", "交付", "e2", [
            a("subject", "乙公司"), a("object", "生产线设备"),
            a("time", "2018年4月10日", "2018-04-10")]),
    ])
    b.chunk("2018年6月1日，因甲公司逾期支付货款，乙公司依《合同法》第107条（1999年版）要求其赔偿损失。", [
        ref_mark("《合同法》第107条", "HTF", 107, attr="e3", basis="共现",
                 version="HTF-1999", candidates=["HTF-1999", "HTF-2019"]),
        ev_mark("违约", "逾期支付", "e3", [
            a("subject", "甲公司"), a("object", "货款"),
            a("time", "2018年6月1日", "2018-06-01")]),
    ])
    builders.append(b)

    # P001 条例简称声明 + 第X条第Y款 + 同条第二款省略 + 调解/履行
    b = ParaBuilder("P001", 1)
    b.chunk("2020年5月12日，丙公司与丁商店因《供货协议》发生争议，随后共同前往辖区人民调解委员会申请调解。", [
        ev_mark("调解", "申请调解", "e1", [
            a("subject", "丙公司与丁商店"), a("object", "《供货协议》"),
            a("time", "2020年5月12日", "2020-05-12")]),
    ])
    b.chunk("调解员首先出示《合同争议处理条例》（以下简称《条例》）第7条第2款，说明调解协议具有法律约束力。", [
        ref_mark("《合同争议处理条例》（以下简称《条例》）第7条第2款", "REG", 7,
                 pno=2, attr="e2", basis="作用域", version="REG-2018",
                 candidates=["REG-2018"], resolve="alias_declaration"),
    ])
    b.chunk("在调解员主持下，丙公司与丁商店于2020年5月15日达成调解协议，丁商店当场支付了拖欠的货款3万元。", [
        ev_mark("调解", "达成调解协议", "e2", [
            a("subject", "丙公司与丁商店"), a("object", "调解协议"),
            a("time", "2020年5月15日", "2020-05-15")]),
        ev_mark("履行", "支付", "e3", [
            a("subject", "丁商店", occ=1), a("object", "拖欠的货款3万元"),
            a("time", "当场", "2020-05-15", time_kind="relative",
              anchor_raw="2020年5月15日", anchor_iso="2020-05-15")]),
    ])
    b.chunk("对上述调解协议，依照同条第二款，双方均可申请司法确认。", [
        ref_mark("同条第二款", "REG", 7, pno=2, attr="e2", basis="共指",
                 version="REG-2018", candidates=["REG-2018"], resolve="inferred_anchor",
                 note="锚点：P001 R1《合同争议处理条例》第7条第2款"),
    ])
    builders.append(b)

    # P002 仲裁法内容消歧（2017）+ 解除事件 + “对此”跨句回指 + A16 内容消歧（1994）
    b = ParaBuilder("P002", 2)
    b.chunk("另查明，2021年3月，戊公司就《设备采购合同》纠纷向XX仲裁委员会申请仲裁。", [
        ev_mark("仲裁", "申请仲裁", "e1", [
            a("subject", "戊公司"), a("object", "《设备采购合同》"),
            a("time", "2021年3月", "2021-03")]),
    ])
    b.chunk("《仲裁法》第4条规定，仲裁协议独立存在，合同的解除不影响仲裁协议的效力。", [
        ref_mark("《仲裁法》第4条", "ARB", 4, attr="e1", basis="作用域",
                 version="ARB-2017", candidates=["ARB-1994", "ARB-2017"],
                 note="内容关键词“仲裁协议独立存在/合同的解除/不影响效力”命中2017版"),
    ])
    b.chunk("2021年4月2日，己公司向戊公司发出通知，解除《设备采购合同》。", [
        ev_mark("解除", "解除", "e2", [
            a("subject", "己公司"), a("object", "《设备采购合同》"),
            a("time", "2021年4月2日", "2021-04-02")]),
    ])
    b.chunk("对此，戊公司依据《仲裁法》第16条提出异议，认为仲裁条款的效力不受合同解除影响。", [
        ref_mark("《仲裁法》第16条", "ARB", 16, attr="e2", basis="共指",
                 version="ARB-1994", candidates=["ARB-1994", "ARB-2017"],
                 note="“对此”回指解除事件；“仲裁条款”关键词命中1994版A16"),
    ])
    builders.append(b)

    # P003 侵权 + “该行为/该条”回指 + 诉讼 + 民诉法版本线索与内容消歧 + 相邻句共指链
    b = ParaBuilder("P003", 3)
    b.chunk("2022年7月9日晚，钱某驾驶货车追尾孙某的轿车，损毁了孙某的车辆。", [
        ev_mark("侵权", "损毁", "e1", [
            a("subject", "钱某"), a("object", "孙某的车辆"),
            a("time", "2022年7月9日", "2022-07-09")]),
    ])
    b.chunk("该行为违反了《侵权责任法》第6条，依该条规定，行为人因过错侵害他人民事权益即应承担侵权责任。", [
        ref_mark("《侵权责任法》第6条", "TORT", 6, attr="e1", basis="共指",
                 version="TORT-2010", candidates=["TORT-2010", "TORT-2021"],
                 note="“该行为”回指侵权事件；条文转述与2010版A6原文高度重合"),
        ref_mark("该条", "TORT", 6, attr="e1", basis="共指",
                 version="TORT-2010", candidates=["TORT-2010", "TORT-2021"],
                 resolve="inferred_anchor", note="省略条号，锚点为本句《侵权责任法》第6条"),
    ])
    b.chunk("李某于2022年8月2日向XX区人民法院提起诉讼，要求张某赔偿医疗费等损失。", [
        ev_mark("诉讼", "提起诉讼", "e2", [
            a("subject", "李某"), a("object", "张某"),
            a("time", "2022年8月2日", "2022-08-02")]),
    ])
    b.chunk("在该案审理中，李某依据2023年修正的《民事诉讼法》第122条递交起诉状副本。", [
        ref_mark("《民事诉讼法》第122条", "CPL", 122, attr="e2", basis="共指",
                 version="CPL-2023", candidates=["CPL-2017", "CPL-2023"],
                 note="“该案”回指诉讼事件；显式线索2023年修正"),
    ])
    b.chunk("法院依据《民事诉讼法》第125条在立案之日起五日内将起诉状副本发送张某。", [
        ref_mark("《民事诉讼法》第125条", "CPL", 125, attr="e2", basis="共指",
                 version="CPL-2017", candidates=["CPL-2017", "CPL-2023"],
                 note="相邻句“该案”共指链；“立案之日起五日/起诉状副本”命中2017版A125"),
    ])
    builders.append(b)

    # P004 违约 + 解除 + “该违约行为”回指 + A114 内容消歧（1999）
    b = ParaBuilder("P004", 4)
    b.chunk("2019年9月1日，E公司与F公司签订《办公用品采购合同》，约定F公司应于2019年10月1日前交付办公家具一批。", [
        ev_mark("合同订立", "签订", "e1", [
            a("subject", "E公司与F公司"), a("object", "《办公用品采购合同》"),
            a("time", "2019年9月1日", "2019-09-01")]),
    ])
    b.chunk("2019年11月20日，F公司逾期未履行交付义务。", [
        ev_mark("违约", "逾期未履行", "e2", [
            a("subject", "F公司"), a("object", "交付义务"),
            a("time", "2019年11月20日", "2019-11-20")]),
    ])
    b.chunk("2019年11月25日，E公司向F公司发出通知，解除《办公用品采购合同》。", [
        ev_mark("解除", "解除", "e3", [
            a("subject", "E公司"), a("object", "《办公用品采购合同》"),
            a("time", "2019年11月25日", "2019-11-25")]),
    ])
    b.chunk("就该违约行为，E公司根据《合同法》第114条，要求F公司依约定的损失赔偿额计算方法承担违约金责任。", [
        ref_mark("《合同法》第114条", "HTF", 114, attr="e2", basis="共指",
                 version="HTF-1999", candidates=["HTF-1999", "HTF-2019"],
                 note="“该违约行为”类型回指违约事件；“损失赔偿额计算方法”命中1999版A114"),
    ])
    builders.append(b)

    # P005 侵权→相对时间调解→履行→诉讼；版本线索冲突（2010 与 2021 并存）
    b = ParaBuilder("P005", 5)
    b.chunk("2022年5月1日，钱某驾驶货车追尾孙某的轿车，损毁了孙某的车辆。", [
        ev_mark("侵权", "损毁", "e1", [
            a("subject", "钱某"), a("object", "孙某的车辆"),
            a("time", "2022年5月1日", "2022-05-01")]),
    ])
    b.chunk("次日，钱某与孙某就车辆损毁赔偿向人民调解委员会申请调解。", [
        ev_mark("调解", "申请调解", "e2", [
            a("subject", "钱某与孙某"), a("object", "车辆损毁"),
            a("time", "次日", "2022-05-02", time_kind="relative",
              anchor_raw="2022年5月1日", anchor_iso="2022-05-01")]),
    ])
    b.chunk("经调解，钱某与孙某于2022年5月3日达成调解协议，钱某当场赔付车辆维修费8000元。", [
        ev_mark("调解", "达成调解协议", "e3", [
            a("subject", "钱某与孙某"), a("object", "调解协议"),
            a("time", "2022年5月3日", "2022-05-03")]),
        ev_mark("履行", "赔付", "e4", [
            a("subject", "钱某", occ=1), a("object", "车辆维修费8000元"),
            a("time", "当场", "2022-05-03", time_kind="relative",
              anchor_raw="2022年5月3日", anchor_iso="2022-05-03")]),
    ])
    b.chunk("后因钱某反悔，孙某于2022年5月20日向法院起诉钱某。", [
        ev_mark("诉讼", "起诉", "e5", [
            a("subject", "孙某"), a("object", "钱某", occ=1),
            a("time", "2022年5月20日", "2022-05-20")]),
    ])
    b.chunk("本案适用2010年《侵权责任法》与2021年修订的《侵权责任法》第16条的相关规定。", [
        ref_mark("《侵权责任法》第16条", "TORT", 16, attr="e5", basis="共指",
                 vstatus="version_conflict", version=None,
                 candidates=["TORT-2010", "TORT-2021"],
                 note="同句并存2010年与2021年修订两条冲突线索；“本案”回指诉讼"),
    ])
    builders.append(b)

    # P006 多事件 + 中性引用句：归属歧义 + 版本未定
    b = ParaBuilder("P006", 6)
    b.chunk("2020年1月10日，周某与吴某签订《借款合同》，周某向吴某借款5万元，约定2020年7月10日返还。", [
        ev_mark("合同订立", "签订", "e1", [
            a("subject", "周某与吴某"), a("object", "《借款合同》"),
            a("time", "2020年1月10日", "2020-01-10")]),
    ])
    b.chunk("2020年7月11日，周某逾期未按约定返还借款，吴某多次催讨未果。", [
        ev_mark("违约", "逾期未按约定返还", "e2", [
            a("subject", "周某"), a("object", "借款"),
            a("time", "2020年7月11日", "2020-07-11")]),
    ])
    b.chunk("2020年8月，吴某向法院起诉周某要求返还借款。", [
        ev_mark("诉讼", "起诉", "e3", [
            a("subject", "吴某"), a("object", "周某"),
            a("time", "2020年8月", "2020-08")]),
    ])
    b.chunk("《合同法》第8条的相关规定亦有适用余地。", [
        ref_mark("《合同法》第8条", "HTF", 8, attr="歧义", basis="歧义",
                 vstatus="version_undetermined", version=None,
                 candidates=["HTF-1999", "HTF-2019"],
                 cand_keys=["e2", "e3", "e1"],
                 note="引用句无触发词、无回指、条文内容无命中；候选按违约/诉讼/订立排序待人工判定"),
    ])
    builders.append(b)

    # P007 相对时间（签订后第10日）+ 违约 + 区间条文 + “该违约行为”
    b = ParaBuilder("P007", 7)
    b.chunk("2021年2月1日，G公司与H研究所签订《技术开发合同》，约定开发费用80万元，交付期限为2021年12月1日。", [
        ev_mark("合同订立", "签订", "e1", [
            a("subject", "G公司与H研究所"), a("object", "《技术开发合同》"),
            a("time", "2021年2月1日", "2021-02-01")]),
    ])
    b.chunk("G公司于合同签订后第10日向H研究所支付首期款20万元。", [
        ev_mark("履行", "支付", "e2", [
            a("subject", "G公司"), a("object", "首期款20万元"),
            a("time", "合同签订后第10日", "2021-02-11", time_kind="relative",
              anchor_raw="2021年2月1日", anchor_iso="2021-02-01")]),
    ])
    b.chunk("2021年12月5日，因H研究所未按约定交付技术成果，G公司发函催告。", [
        ev_mark("违约", "未按约定交付", "e3", [
            a("subject", "H研究所"), a("object", "技术成果"),
            a("time", "2021年12月5日", "2021-12-05")]),
    ])
    b.chunk("针对该违约行为，G公司依据2019年修订的《合同法》第8条至第12条主张合同项下权利。", [
        ref_mark("《合同法》第8条至第12条", "HTF", 8, range_end=12, attr="e3", basis="共指",
                 version="HTF-2019", candidates=["HTF-1999", "HTF-2019"],
                 note="区间表达第8条至第12条；显式2019年修订线索"),
    ])
    builders.append(b)

    # P008 条例全称+简称声明，调解组织调解（共现）
    b = ParaBuilder("P008", 8)
    b.chunk("2021年3月12日，I公司与J商行签订《供货合同》。", [
        ev_mark("合同订立", "签订", "e1", [
            a("subject", "I公司与J商行"), a("object", "《供货合同》"),
            a("time", "2021年3月12日", "2021-03-12")]),
    ])
    b.chunk("2021年6月3日，I公司与J商行因货物质量问题发生争议，向调解组织申请调解。", [
        ev_mark("调解", "申请调解", "e2", [
            a("subject", "I公司与J商行"), a("object", "货物质量问题"),
            a("time", "2021年6月3日", "2021-06-03")]),
    ])
    b.chunk("2021年6月3日，调解组织按照《合同争议处理条例》（以下简称《条例》）第3条，对前述争议进行调解。", [
        ref_mark("《合同争议处理条例》（以下简称《条例》）第3条", "REG", 3,
                 attr="e3", basis="共现", version="REG-2018", candidates=["REG-2018"],
                 resolve="alias_declaration"),
        ev_mark("调解", "进行调解", "e3", [
            a("subject", "调解组织"), a("object", "前述争议"),
            a("time", "2021年6月3日", "2021-06-03")]),
    ])
    builders.append(b)

    # P009 相邻段落简称“前述条例”、该条例第5条、裸“该条例”锚点继承
    b = ParaBuilder("P009", 9)
    b.chunk("依据前述条例第3条确立的自愿原则，I公司与J商行于2021年6月10日达成调解协议。", [
        ref_mark("前述条例第3条", "REG", 3, attr="e1", basis="共现",
                 version="REG-2018", candidates=["REG-2018"], resolve="alias_adjacent",
                 token="条例", note="简称“条例”由相邻P008全称+声明映射还原"),
        ev_mark("调解", "达成调解协议", "e1", [
            a("subject", "I公司与J商行"), a("object", "调解协议"),
            a("time", "2021年6月10日", "2021-06-10")]),
    ])
    b.chunk("该条例第5条还规定了调解协议的履行方式，J商行已于2021年6月12日支付赔偿款2万元。", [
        ref_mark("该条例第5条", "REG", 5, attr="e2", basis="共现",
                 version="REG-2018", candidates=["REG-2018"], resolve="alias_anaphora",
                 token="条例"),
        ev_mark("履行", "支付", "e2", [
            a("subject", "J商行"), a("object", "赔偿款2万元"),
            a("time", "2021年6月12日", "2021-06-12")]),
    ])
    b.chunk("双方均表示将遵守该条例。", [
        ref_mark("该条例", "REG", 5, attr="e2", basis="作用域",
                 version="REG-2018", candidates=["REG-2018"], resolve="law_anaphora_inherit",
                 token="条例", note="纯法规回指，条文沿最近锚点“该条例第5条”继承"),
    ])
    builders.append(b)

    # P010 映射缺失法规候选 + 歧义归属
    b = ParaBuilder("P010", 10)
    b.chunk("2022年10月8日，K公司与L工厂签订《承揽加工合同》，约定L工厂为K公司加工零部件1000件。", [
        ev_mark("合同订立", "签订", "e1", [
            a("subject", "K公司与L工厂"), a("object", "《承揽加工合同》"),
            a("time", "2022年10月8日", "2022-10-08")]),
    ])
    b.chunk("2022年11月2日，L工厂因设备故障延期交付加工零部件。", [
        ev_mark("违约", "延期交付", "e2", [
            a("subject", "L工厂"), a("object", "加工零部件"),
            a("time", "2022年11月2日", "2022-11-02")]),
    ])
    b.chunk("因协商不成，K公司于2022年11月20日起诉L工厂，案件由人民法院受理。", [
        ev_mark("诉讼", "起诉", "e3", [
            a("subject", "K公司"), a("object", "L工厂"),
            a("time", "2022年11月20日", "2022-11-20")]),
    ])
    b.chunk("审理中，法官还参照《行业惯例若干规定》第2条就加工损失的计算进行释明。", [
        ref_mark("《行业惯例若干规定》第2条", None, 2, token="行业惯例若干规定",
                 attr="歧义", basis="歧义", vstatus="unmapped", version=None,
                 candidates=[], cand_keys=["e3", "e2", "e1"],
                 resolve="unmapped_law",
                 note="法规不在条文集，输出名称候选；引用无事件共现/回指，归属歧义"),
    ])
    builders.append(b)

    # P011 订立→解除→申请调解→申请仲裁（同一“申请”不同类型）+ 仲裁法 A21 内容消歧
    b = ParaBuilder("P011", 11)
    b.chunk("2023年2月14日，马某与N公司签订《房屋租赁合同》，租期一年。", [
        ev_mark("合同订立", "签订", "e1", [
            a("subject", "马某与N公司"), a("object", "《房屋租赁合同》"),
            a("time", "2023年2月14日", "2023-02-14")]),
    ])
    b.chunk("2023年8月15日，N公司通知马某解除《房屋租赁合同》。", [
        ev_mark("解除", "解除", "e2", [
            a("subject", "N公司"), a("object", "《房屋租赁合同》"),
            a("time", "2023年8月15日", "2023-08-15")]),
    ])
    b.chunk("马某拒绝解除，并于2023年8月20日向人民调解委员会申请调解。", [
        ev_mark("调解", "申请调解", "e3", [
            a("subject", "马某"),
            a("object", "《房屋租赁合同》", para_level=True, para_occ=-1),
            a("time", "2023年8月20日", "2023-08-20")]),
    ])
    b.chunk("调解不成，马某遂于2023年9月1日向XX仲裁委员会申请仲裁，请求N公司支付租金。", [
        ev_mark("仲裁", "申请仲裁", "e4", [
            a("subject", "马某"), a("object", "N公司"),
            a("time", "2023年9月1日", "2023-09-01")]),
    ])
    b.chunk("仲裁庭在该案中依据《仲裁法》第21条，审查是否存在仲裁协议及具体的仲裁请求。", [
        ref_mark("《仲裁法》第21条", "ARB", 21, attr="e4", basis="共指",
                 version="ARB-1994", candidates=["ARB-1994", "ARB-2017"],
                 note="“该案”回指仲裁；“仲裁协议/具体的仲裁请求”命中1994版A21"),
    ])
    builders.append(b)

    # P012 侵权→调解→履行；人民调解法现行线索；民法典577“该协议”共指；裸1165主题作用域
    b = ParaBuilder("P012", 12)
    b.chunk("2023年5月6日，B餐厅因地面湿滑未尽清理义务，侵害了用餐人A某的人身权益，致其摔伤。", [
        ev_mark("侵权", "侵害", "e1", [
            a("subject", "B餐厅"), a("object", "用餐人A某的人身权益"),
            a("time", "2023年5月6日", "2023-05-06")]),
    ])
    b.chunk("A某向人民调解委员会申请调解，要求B餐厅赔偿医疗费。", [
        ev_mark("调解", "申请调解", "e2", [
            a("subject", "A某"), a("object", "B餐厅"),
            a("time", "2023年5月6日", "2023-05-06", para_level=True)]),
    ])
    b.chunk("调解员就该纠纷依据现行有效的《中华人民共和国人民调解法》第17条向双方说明调解的启动方式。", [
        ref_mark("《中华人民共和国人民调解法》第17条", "MED", 17, attr="e2", basis="共指",
                 version="MED-2010", candidates=["MED-2010"],
                 note="“该纠纷”回指调解申请；“现行有效”线索对应唯一现行版本"),
    ])
    b.chunk("经调解，A某与B餐厅于2023年5月20日达成调解协议，B餐厅支付A某医疗费8000元。", [
        ev_mark("调解", "达成调解协议", "e3", [
            a("subject", "A某与B餐厅"), a("object", "调解协议"),
            a("time", "2023年5月20日", "2023-05-20")]),
        ev_mark("履行", "支付", "e4", [
            a("subject", "B餐厅", occ=1), a("object", "A某医疗费8000元"),
            a("time", "2023年5月20日", "2023-05-20")]),
    ])
    b.chunk("若B餐厅不履行该协议，A某可依据《民法典》第577条主张违约责任；同时，第1165条关于过错侵权责任的规定亦可参照。", [
        ref_mark("《民法典》第577条", "CCL", 577, attr="e3", basis="共指",
                 version="CCL-2020", candidates=["CCL-2020"],
                 note="“该协议”回指调解协议事件"),
        ref_mark("第1165条", "CCL", 1165, attr="e1", basis="作用域",
                 version="CCL-2020", candidates=["CCL-2020"], resolve="bare_context",
                 note="裸条号沿同段《民法典》还原；侵权条文主题跨句作用域归属侵权事件"),
    ])
    builders.append(b)

    # P013 订立→瑕疵违约→诉讼；民诉法第24条第2款 + 2023修正线索 + 本案回指
    b = ParaBuilder("P013", 13)
    b.chunk("2023年10月1日，O公司与P公司签订《软件服务合同》。", [
        ev_mark("合同订立", "签订", "e1", [
            a("subject", "O公司与P公司"), a("object", "《软件服务合同》"),
            a("time", "2023年10月1日", "2023-10-01")]),
    ])
    b.chunk("2023年12月15日，P公司交付的软件存在严重缺陷，P公司构成违约。", [
        ev_mark("违约", "构成违约", "e2", [
            a("subject", "P公司", occ=1), a("object", "软件"),
            a("time", "2023年12月15日", "2023-12-15")]),
    ])
    b.chunk("2024年1月10日，O公司向XX市中级人民法院起诉P公司。", [
        ev_mark("诉讼", "起诉", "e3", [
            a("subject", "O公司"), a("object", "P公司"),
            a("time", "2024年1月10日", "2024-01-10")]),
    ])
    b.chunk("根据2023年修正的《民事诉讼法》第24条第2款，本案由合同履行地人民法院管辖。", [
        ref_mark("《民事诉讼法》第24条第2款", "CPL", 24, pno=2, attr="e3", basis="共指",
                 version="CPL-2023", candidates=["CPL-2017", "CPL-2023"],
                 note="第X条第Y款解析；2023年修正线索；“本案”回指诉讼"),
    ])
    builders.append(b)

    # P014 引用先于事件（作用域）+ 订立/履行/违约/诉讼 + “该案”回指
    b = ParaBuilder("P014", 14)
    b.chunk("《民法典》第469条规定，当事人订立合同可以采用书面形式、口头形式或者其他形式。", [
        ref_mark("《民法典》第469条", "CCL", 469, attr="e1", basis="作用域",
                 version="CCL-2020", candidates=["CCL-2020"],
                 note="引用在事件之前；条文主题（合同形式/订立）跨句作用域归属订立事件"),
    ])
    b.chunk("2024年3月1日，张某与王某签订《二手房屋买卖合同》。", [
        ev_mark("合同订立", "签订", "e1", [
            a("subject", "张某与王某"), a("object", "《二手房屋买卖合同》"),
            a("time", "2024年3月1日", "2024-03-01")]),
    ])
    b.chunk("2024年3月20日，王某依约支付购房款180万元。", [
        ev_mark("履行", "支付", "e2", [
            a("subject", "王某"), a("object", "购房款180万元"),
            a("time", "2024年3月20日", "2024-03-20")]),
    ])
    b.chunk("2024年4月5日，张某拒不办理房屋过户手续。", [
        ev_mark("违约", "拒不办理", "e3", [
            a("subject", "张某"), a("object", "房屋过户手续"),
            a("time", "2024年4月5日", "2024-04-05")]),
    ])
    b.chunk("2024年4月10日，王某向法院起诉张某。", [
        ev_mark("诉讼", "起诉", "e4", [
            a("subject", "王某"), a("object", "张某"),
            a("time", "2024年4月10日", "2024-04-10")]),
    ])
    b.chunk("在该案审理中，王某依据《民法典》第563条请求法院依法裁判。", [
        ref_mark("《民法典》第563条", "CCL", 563, attr="e4", basis="共指",
                 version="CCL-2020", candidates=["CCL-2020"],
                 note="“该案”回指诉讼事件"),
    ])
    builders.append(b)

    # P015 引用夹在履行与违约之间，主题/邻近信号并存 → 作用域归属履行（内容主题）
    b = ParaBuilder("P015", 15)
    b.chunk("2024年5月1日，Q公司与R公司签订《仓储合同》。", [
        ev_mark("合同订立", "签订", "e1", [
            a("subject", "Q公司与R公司"), a("object", "《仓储合同》"),
            a("time", "2024年5月1日", "2024-05-01")]),
    ])
    b.chunk("2024年6月1日，R公司向Q公司交付仓储货物。", [
        ev_mark("履行", "交付", "e2", [
            a("subject", "R公司"), a("object", "仓储货物"),
            a("time", "2024年6月1日", "2024-06-01")]),
    ])
    b.chunk("2019年修订的《合同法》第60条关于全面履行义务的规定，在双方争议中被援引。", [
        ref_mark("《合同法》第60条", "HTF", 60, attr="e2", basis="作用域",
                 version="HTF-2019", candidates=["HTF-1999", "HTF-2019"],
                 note="条文主题“全面履行”与前一履行事件直接衔接，显式线索定版本"),
    ])
    b.chunk("2024年7月1日，Q公司逾期拒付仓储费。", [
        ev_mark("违约", "逾期拒付", "e3", [
            a("subject", "Q公司"), a("object", "仓储费"),
            a("time", "2024年7月1日", "2024-07-01")]),
    ])
    b.chunk("R公司于2024年7月10日向XX仲裁委员会申请仲裁，请求Q公司支付仓储费。", [
        ev_mark("仲裁", "申请仲裁", "e4", [
            a("subject", "R公司"), a("object", "Q公司"),
            a("time", "2024年7月10日", "2024-07-10")]),
    ])
    builders.append(b)

    return builders


def build_dataset(seed: int = SEED_DEFAULT):
    rng = random.Random(seed)
    builders = build_paragraphs()
    paragraphs = []
    truth_refs = []
    truth_events = []
    for b in builders:
        p = b.finalize()
        paragraphs.append(p)
        truth_refs.extend(b.refs)
        truth_events.extend(b.events)
    input_data = {
        "meta": {
            "schema": "legal-compile-input/1.0",
            "generator": "generator.py",
            "seed": seed,
            "seed_tag": f"LC-{rng.randint(100000, 999999)}",
            "statute_count": len(STATUTES),
            "paragraph_count": len(paragraphs),
        },
        "statutes": STATUTES,
        "paragraphs": paragraphs,
    }
    truth = {
        "meta": {
            "schema": "legal-compile-truth/1.0",
            "generator": "generator.py",
            "seed": seed,
            "reference_count": len(truth_refs),
            "event_count": len(truth_events),
        },
        "references": truth_refs,
        "events": truth_events,
    }
    return input_data, truth


def main(argv=None):
    parser = argparse.ArgumentParser(description="固定种子确定性汇编数据生成器")
    parser.add_argument("--seed", type=int, default=SEED_DEFAULT)
    parser.add_argument("--outdir", default="data")
    args = parser.parse_args(argv)
    os.makedirs(args.outdir, exist_ok=True)
    input_data, truth = build_dataset(args.seed)
    input_path = os.path.join(args.outdir, "compile_input.json")
    truth_path = os.path.join(args.outdir, "compile_truth.json")
    with open(input_path, "w", encoding="utf-8") as f:
        json.dump(input_data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    with open(truth_path, "w", encoding="utf-8") as f:
        json.dump(truth, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"[generator] seed={args.seed} 段落={input_data['meta']['paragraph_count']} "
          f"引用真值={truth['meta']['reference_count']} 事件真值={truth['meta']['event_count']}")
    print(f"[generator] 写出 {input_path}")
    print(f"[generator] 写出 {truth_path}")


if __name__ == "__main__":
    main()
