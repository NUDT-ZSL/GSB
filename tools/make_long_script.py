"""生成长通话人工脚本：多轮重复确认 + 短确认 + 一次插话，时长超过流式阈值。"""

from __future__ import annotations

import json
from pathlib import Path


def build() -> dict:
    turns: list[dict] = [
        {"speaker": "客服", "words": ["您好", "客服", "热线", "请问", "需要", "什么", "服务"]},
        {"speaker": "客户", "words": ["宽带", "故障", "信号", "卡顿", "无法", "上网"]},
        {"speaker": "客服", "words": ["明白", "建议", "先", "重启", "路由器"]},
        {"speaker": "客户", "words": ["已经", "重启", "无法", "解决"]},
        {"speaker": "客服", "words": ["好的", "安排", "维修", "上门", "报修", "故障", "工单"], "overlap": True},
        {"speaker": "客户", "words": ["麻烦", "尽快"], "overlap": True},
    ]
    # 多轮信息核对，制造足够时长并反复出现短确认
    for round_index in range(6):
        turns.extend(
            [
                {
                    "speaker": "客服",
                    "words": ["请", "提供", "地址", "号楼", "单元", "确认"],
                },
                {
                    "speaker": "客户",
                    "words": ["五", "号楼", "三", "单元", "地址"],
                },
                {"speaker": "客服", "words": ["好的", "收到", "核实"]},
                {"speaker": "客户", "words": ["好的"], "note": "短确认"},
                {
                    "speaker": "客服",
                    "words": ["预约", "时间", "明天", "上午", "安排", "回访"],
                },
                {"speaker": "客户", "words": ["明白", "可以"]},
            ]
        )
    turns.extend(
        [
            {
                "speaker": "客户",
                "words": [
                    "联系电话",
                    "一",
                    "三",
                    "六",
                    "七",
                    "七",
                    "七",
                    "七",
                    "八",
                    "八",
                    "八",
                    "八",
                ],
            },
            {"speaker": "客服", "words": ["工单", "编号", "七", "七", "八", "八", "登记", "确认"]},
            {"speaker": "客服", "words": ["安排", "上门", "维修", "明天", "上午", "谢谢", "再见"]},
        ]
    )
    return {
        "call_id": "call_04_long",
        "seed": 404,
        "expected_intent": "故障报修",
        "expected_slots": {
            "联系电话": ["13677778888"],
            "业务类型": ["宽带"],
            "问题类型": ["故障", "报修"],
            "服务地址": ["号楼", "单元", "地址"],
            "预约时间": ["明天", "上午", "时间"],
            "处理方式": ["上门", "维修", "回访", "重启", "登记", "核实"],
            "工单编号": ["7788"],
        },
        "turns": turns,
    }


if __name__ == "__main__":
    target = Path("data/scripts/call_04_long.json")
    target.write_text(
        json.dumps(build(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"written {target}")
