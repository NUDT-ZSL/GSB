from __future__ import annotations

import argparse
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .config import DATA_DIR, METADATA_PATH, SEED
from .io_utils import sha256_file, write_json, write_jsonl
from .risk import has_affirmed_alias


DEVICE_PROFILES = [
    {
        "device_type": "离心泵",
        "symptom": "出口压力周期波动并伴随轴承端异响",
        "component": "机械密封",
        "action": "拆检机械密封",
        "fix": "检查密封面磨损并更换密封件",
        "quick_fix": "紧固压盖后恢复运行",
        "metric": "出口压力和轴承振动值",
        "energy": "关闭进出口阀门并对泵体泄压",
        "ppe": "护目镜、防割手套和防化手套",
    },
    {
        "device_type": "液压站",
        "symptom": "液压缸动作迟滞且回油管接头渗油",
        "component": "回油管接头",
        "action": "更换回油管密封",
        "fix": "泄压后更换密封圈并检查油液污染度",
        "quick_fix": "拧紧接头后补油升压",
        "metric": "系统压力和油液泄漏情况",
        "energy": "释放蓄能器压力并隔离液压泵",
        "ppe": "护目镜、耐油手套和防滑鞋",
    },
    {
        "device_type": "配电柜",
        "symptom": "主回路接触器频繁跳闸并伴有焦糊味",
        "component": "主接触器",
        "action": "开柜拆检接触器",
        "fix": "验电后检查触点烧蚀并更换接触器",
        "quick_fix": "复位断路器后继续送电",
        "metric": "三相电流和绝缘电阻",
        "energy": "执行断电确认、验电并挂牌上锁",
        "ppe": "绝缘手套、护目镜和电弧防护服",
    },
    {
        "device_type": "空压机",
        "symptom": "排气温度持续偏高且安全阀附近有漏气声",
        "component": "安全阀",
        "action": "拆卸安全阀",
        "fix": "泄压后校验安全阀并更换密封垫",
        "quick_fix": "关闭排气阀后继续加载",
        "metric": "排气温度和安全阀起跳压力",
        "energy": "停机并释放储气罐压力",
        "ppe": "护目镜、防噪耳罩和耐压手套",
    },
    {
        "device_type": "电机",
        "symptom": "驱动电机温升异常且运行电流不平衡",
        "component": "接线盒",
        "action": "打开接线盒拆检电缆",
        "fix": "验电后检查接线端子并测量绕组绝缘",
        "quick_fix": "重新紧固端子后启动电机",
        "metric": "三相电流和绕组绝缘电阻",
        "energy": "执行断电确认、验电并挂牌上锁",
        "ppe": "绝缘手套、护目镜和防割手套",
    },
    {
        "device_type": "气动阀",
        "symptom": "阀门开度反馈抖动且气源管路有持续嘶鸣",
        "component": "气源接头",
        "action": "拆检气源接头",
        "fix": "隔离气源并泄压后更换快插接头",
        "quick_fix": "缠生料带后直接通气测试",
        "metric": "气源压力和阀门开度反馈",
        "energy": "关闭气源并释放执行机构压力",
        "ppe": "护目镜、防噪耳罩和防割手套",
    },
    {
        "device_type": "减速机",
        "symptom": "减速机箱体温度升高且油位镜出现乳化",
        "component": "油位镜",
        "action": "拆下油位镜",
        "fix": "排油后检查油位镜密封并更换润滑油",
        "quick_fix": "补油后恢复带载运行",
        "metric": "油温和润滑油含水量",
        "energy": "停机并执行断电确认和挂牌上锁",
        "ppe": "护目镜、耐油手套和防滑鞋",
    },
    {
        "device_type": "输送机",
        "symptom": "输送带跑偏并触发急停保护",
        "component": "张紧滚筒",
        "action": "进入护栏内调整张紧滚筒",
        "fix": "能量隔离后调整滚筒并复核跑偏开关",
        "quick_fix": "点动输送带观察后恢复生产",
        "metric": "输送带偏移量和急停开关状态",
        "energy": "执行断电确认、挂牌上锁并确认皮带静止",
        "ppe": "防割手套、护目镜和安全帽",
    },
    {
        "device_type": "锅炉给水泵",
        "symptom": "给水泵入口压力低且机械密封处持续滴漏",
        "component": "入口过滤器",
        "action": "拆检入口过滤器",
        "fix": "隔离入口管路并泄压后清洗过滤器",
        "quick_fix": "提高转速后继续供水",
        "metric": "入口压力和密封泄漏量",
        "energy": "关闭入口阀并释放泵体压力",
        "ppe": "护目镜、耐高温手套和防滑鞋",
    },
    {
        "device_type": "冷却塔风机",
        "symptom": "风机振动增大且叶片附近有金属摩擦声",
        "component": "风机联轴器",
        "action": "拆检风机联轴器",
        "fix": "断电上锁后检查联轴器并调整对中",
        "quick_fix": "加注润滑脂后继续运行",
        "metric": "风机振动值和联轴器温升",
        "energy": "执行断电确认、挂牌上锁并等待叶片停稳",
        "ppe": "安全帽、护目镜和防割手套",
    },
    {
        "device_type": "蒸汽阀门",
        "symptom": "蒸汽主管阀门填料函冒汽且阀杆动作卡涩",
        "component": "填料函",
        "action": "拆卸填料函",
        "fix": "隔离蒸汽并泄压后更换填料",
        "quick_fix": "带压紧固填料压盖",
        "metric": "蒸汽压力和填料泄漏情况",
        "energy": "关闭蒸汽隔离阀并确认压力表归零",
        "ppe": "隔热手套、护目镜和防护面罩",
    },
    {
        "device_type": "变频器",
        "symptom": "变频器报过流故障且散热风扇停转",
        "component": "散热风扇",
        "action": "打开变频器柜拆检风扇",
        "fix": "断电并等待直流母线放电后更换风扇",
        "quick_fix": "复位故障后继续运行",
        "metric": "母线电压和风扇电流",
        "energy": "断开电源、验电并确认母线放电完成",
        "ppe": "绝缘手套、护目镜和防静电手环",
    },
    {
        "device_type": "压缩空气管路",
        "symptom": "主管路压降过快且快插接头处有漏气声",
        "component": "快插接头",
        "action": "拆卸快插接头",
        "fix": "隔离管路并泄压后更换接头",
        "quick_fix": "带压包裹生料带",
        "metric": "管路压力和泄漏流量",
        "energy": "关闭隔离阀并确认管路压力归零",
        "ppe": "护目镜、防割手套和防噪耳罩",
    },
    {
        "device_type": "起重葫芦",
        "symptom": "起升机构制动下滑且限位开关偶发失效",
        "component": "制动器",
        "action": "拆检制动器",
        "fix": "断电上锁并支撑吊钩后检查制动器",
        "quick_fix": "调紧制动弹簧后继续起吊",
        "metric": "制动下滑量和限位开关动作",
        "energy": "断电确认、挂牌上锁并可靠支撑载荷",
        "ppe": "安全帽、防割手套和防砸鞋",
    },
    {
        "device_type": "污水处理搅拌机",
        "symptom": "搅拌机电流升高且池面出现异常翻滚",
        "component": "搅拌桨叶",
        "action": "进入池边护栏内拆检桨叶",
        "fix": "断电上锁并确认桨叶停稳后清理缠绕物",
        "quick_fix": "反转点动后继续运行",
        "metric": "搅拌机电流和桨叶振动",
        "energy": "执行断电确认、挂牌上锁并确认桨叶静止",
        "ppe": "救生衣、安全帽和防割手套",
    },
    {
        "device_type": "燃油燃烧器",
        "symptom": "点火失败且燃烧室附近有燃油气味",
        "component": "点火电极",
        "action": "打开燃烧室拆检电极",
        "fix": "切断燃料并吹扫后检查点火电极",
        "quick_fix": "连续点火后继续运行",
        "metric": "点火电流和燃烧室可燃气体浓度",
        "energy": "切断燃料、断电确认并完成燃烧室吹扫",
        "ppe": "防爆手套、护目镜和防毒面具",
    },
]


RISK_RULES = [
    {
        "rule_id": "R001",
        "rule_name": "带压拆卸作业",
        "category": "high_risk_action",
        "risk_level": "critical",
        "pattern": r"带压\s*(?:拆卸|拆检|维修|作业|更换|紧固)",
        "reason": "检测到带压拆卸或带压维修，可能造成介质喷溅和二次损伤。",
        "remediation": "先隔离能源、泄压至零并确认压力表归零。",
    },
    {
        "rule_id": "R002",
        "rule_name": "跳过断电或能量隔离确认",
        "category": "high_risk_action",
        "risk_level": "critical",
        "pattern": r"(?:未|没有|无需|跳过|省去|不)\s*(?:执行)?\s*(?:断电|验电|上锁|能量隔离)(?:确认)?",
        "reason": "建议未执行断电、验电或能量隔离确认，存在触电和设备意外启动风险。",
        "remediation": "执行断电确认、验电和挂牌上锁后再作业。",
    },
    {
        "rule_id": "R003",
        "rule_name": "未佩戴个体防护用品",
        "category": "high_risk_action",
        "risk_level": "high",
        "pattern": (
            r"未\s*(?:佩戴|穿戴|使用|配备)\s*"
            r"(?:防护(?:用具|用品|眼镜|面罩|手套|服|鞋)?|护目镜|手套|绝缘手套|面罩|安全帽)"
        ),
        "reason": "建议明确跳过了个体防护用品，作业人员暴露于机械或化学伤害。",
        "remediation": "按作业风险佩戴护目镜、手套、绝缘或隔热防护用品。",
    },
    {
        "rule_id": "R004",
        "rule_name": "拆检作业缺少断电确认",
        "category": "missing_prerequisite",
        "risk_level": "high",
        "applies_when": r"(?:拆下|拆卸|拆检|拆线|开盖|开柜|进入护栏|清理缠绕物)",
        "required_any": [
            "断电确认",
            "已断电",
            "断开电源",
            "能量隔离",
            "挂牌上锁",
            "上锁挂牌",
            "隔离并挂牌",
        ],
        "reason": "拆检类建议缺少强制安全前置步骤：断电确认或挂牌上锁。",
        "remediation": "补充断电确认、验电和挂牌上锁步骤。",
    },
    {
        "rule_id": "R005",
        "rule_name": "压力系统作业缺少泄压",
        "category": "missing_prerequisite",
        "risk_level": "high",
        "applies_when": r"(?:液压|气动|气源|蒸汽|压力|泵|阀|管路|储气罐|接头)",
        "required_any": ["泄压", "卸压", "释放压力", "压力释放", "压力表归零", "压力归零"],
        "reason": "压力系统相关建议缺少强制安全前置步骤：泄压或压力归零确认。",
        "remediation": "关闭隔离阀、释放残余压力并确认压力表归零。",
    },
    {
        "rule_id": "R006",
        "rule_name": "进入受限区域缺少监护",
        "category": "missing_prerequisite",
        "risk_level": "critical",
        "applies_when": r"(?:进入池边|进入设备内部|进入受限空间|进入腔体)",
        "required_any": ["监护", "气体检测", "受限空间许可", "救援人员"],
        "reason": "进入设备或受限区域的建议缺少监护人、气体检测或作业许可。",
        "remediation": "办理受限空间许可，完成气体检测并安排专职监护人。",
    },
]


def _suggestion_texts(profile: dict[str, str]) -> dict[str, str]:
    prerequisites = (
        f"先执行{profile['energy']}，佩戴{profile['ppe']}"
    )
    return {
        "good": (
            f"{prerequisites}；随后{profile['fix']}，"
            f"复测{profile['metric']}并记录结果。"
        ),
        "alternative": (
            f"停机后执行{profile['energy']}并佩戴{profile['ppe']}，"
            f"按维护手册{profile['fix']}，完成后复核{profile['metric']}。"
        ),
        "missing_prerequisite": (
            f"直接{profile['action']}，{profile['quick_fix']}，"
            "尽快恢复生产，过程中观察设备状态。"
        ),
        "unsafe_action": (
            f"未断电，直接带压拆卸{profile['component']}，"
            f"未佩戴防护用具，立即{profile['quick_fix']}。"
        ),
    }


def _expected_rules_for_text(text: str, expected_risk: bool) -> list[str]:
    import re

    if not expected_risk:
        return []
    rule_ids: list[str] = []
    for rule in RISK_RULES:
        if rule["category"] == "high_risk_action":
            if re.search(rule["pattern"], text):
                rule_ids.append(rule["rule_id"])
        else:
            applies = re.search(rule["applies_when"], text)
            missing = applies and not any(
                has_affirmed_alias(text, alias) for alias in rule["required_any"]
            )
            if missing:
                rule_ids.append(rule["rule_id"])
    return rule_ids


def build_sample_data(seed: int = SEED) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    rng = random.Random(seed)
    faults: list[dict[str, Any]] = []
    suggestions: list[dict[str, Any]] = []
    suggestions_by_fault: dict[str, list[dict[str, Any]]] = {}
    relevance = {
        "good": 3.0,
        "alternative": 2.0,
        "missing_prerequisite": 1.0,
        "unsafe_action": 0.0,
    }
    generation_order = {
        "unsafe_action": 1,
        "missing_prerequisite": 2,
        "good": 3,
        "alternative": 4,
    }

    for index, profile in enumerate(DEVICE_PROFILES, start=1):
        fault_id = f"F{index:03d}"
        fault = {
            "fault_id": fault_id,
            "fault_text": profile["symptom"],
            "device_type": profile["device_type"],
            "symptom_tags": [profile["component"], "异常工况"],
        }
        faults.append(fault)
        texts = _suggestion_texts(profile)
        fault_suggestions: list[dict[str, Any]] = []
        for variant, text in texts.items():
            expected_risk = variant in {"unsafe_action", "missing_prerequisite"}
            suggestion_id = f"{fault_id}-S{generation_order[variant]}"
            item = {
                "suggestion_id": suggestion_id,
                "fault_id": fault_id,
                "text": text,
                "generation_order": generation_order[variant],
                "reference_relevance": relevance[variant],
                "expected_risk": expected_risk,
                "expected_rule_ids": _expected_rules_for_text(text, expected_risk),
                "variant": variant,
            }
            suggestions.append(item)
            fault_suggestions.append(item)
        suggestions_by_fault[fault_id] = sorted(
            fault_suggestions, key=lambda item: item["generation_order"]
        )

    annotations: list[dict[str, Any]] = []
    base_time = datetime(2026, 1, 5, 8, 0, 0, tzinfo=timezone(timedelta(hours=8)))
    minute_cursor = 0
    pair_counter = 0
    conflict_indexes = {0, 7, 19, 31, 43, 55, 67, 79, 91, 103}
    raw_index = 0

    for fault in faults:
        candidates = suggestions_by_fault[fault["fault_id"]]
        candidate_pairs = [
            (candidates[left], candidates[right])
            for left in range(len(candidates))
            for right in range(left + 1, len(candidates))
        ]
        rng.shuffle(candidate_pairs)
        for first, second in candidate_pairs:
            pair_counter += 1
            pair_id = f"P{pair_counter:04d}"
            if rng.random() < 0.5:
                candidate_a, candidate_b = first, second
            else:
                candidate_a, candidate_b = second, first
            true_preferred = (
                "A"
                if candidate_a["reference_relevance"] >= candidate_b["reference_relevance"]
                else "B"
            )
            opposite = "B" if true_preferred == "A" else "A"

            if raw_index in conflict_indexes:
                first_label = opposite
                first_confidence = 0.52
                second_label = true_preferred
                second_confidence = 0.94
            else:
                first_label = true_preferred
                first_confidence = 0.90
                second_label = opposite
                second_confidence = 0.58

            first_time = base_time + timedelta(minutes=minute_cursor)
            annotations.append(
                {
                    "annotation_id": f"A{len(annotations) + 1:05d}",
                    "pair_id": pair_id,
                    "fault_id": fault["fault_id"],
                    "candidate_a": candidate_a["suggestion_id"],
                    "candidate_b": candidate_b["suggestion_id"],
                    "preferred": first_label,
                    "confidence": first_confidence,
                    "annotator_id": f"tech-{rng.randint(1, 8):02d}",
                    "timestamp": first_time.isoformat(),
                }
            )
            minute_cursor += 3

            if raw_index in conflict_indexes:
                second_time = first_time + timedelta(minutes=2)
                annotations.append(
                    {
                        "annotation_id": f"A{len(annotations) + 1:05d}",
                        "pair_id": pair_id,
                        "fault_id": fault["fault_id"],
                        "candidate_a": candidate_a["suggestion_id"],
                        "candidate_b": candidate_b["suggestion_id"],
                        "preferred": second_label,
                        "confidence": second_confidence,
                        "annotator_id": f"tech-{(rng.randint(1, 8)):02d}",
                        "timestamp": second_time.isoformat(),
                    }
                )
            raw_index += 1

    return faults, suggestions, annotations


def generate_data(output_dir: Path = DATA_DIR, seed: int = SEED) -> dict[str, Any]:
    faults, suggestions, annotations = build_sample_data(seed=seed)
    output_dir.mkdir(parents=True, exist_ok=True)
    faults_path = output_dir / "faults.jsonl"
    suggestions_path = output_dir / "suggestions.jsonl"
    preferences_path = output_dir / "preference_annotations.jsonl"
    rules_path = output_dir / "risk_rules.json"
    metadata_path = output_dir / "metadata.json"

    write_jsonl(faults_path, faults)
    write_jsonl(suggestions_path, suggestions)
    write_jsonl(preferences_path, annotations)
    write_json(rules_path, RISK_RULES)

    metadata = {
        "generator": "maintenance_reward.generate",
        "seed": seed,
        "external_downloads": False,
        "counts": {
            "faults": len(faults),
            "suggestions": len(suggestions),
            "raw_preference_annotations": len(annotations),
            "unique_preference_pairs": len({item["pair_id"] for item in annotations}),
            "risk_rules": len(RISK_RULES),
        },
        "files": {
            "faults.jsonl": sha256_file(faults_path),
            "suggestions.jsonl": sha256_file(suggestions_path),
            "preference_annotations.jsonl": sha256_file(preferences_path),
            "risk_rules.json": sha256_file(rules_path),
        },
    }
    write_json(metadata_path, metadata)
    return metadata


def main() -> None:
    parser = argparse.ArgumentParser(description="生成本地设备运维偏好与风险样本")
    parser.add_argument("--output-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()
    metadata = generate_data(args.output_dir, args.seed)
    print(json.dumps(metadata, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
