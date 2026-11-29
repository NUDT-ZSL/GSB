"""确定性样本数据生成：三版异构策略配置 + 事件日志（含乱序/重复/迟到更正与策略切换指令）。

用法: python3 sample_data.py [data_dir]
生成:
  <data_dir>/policies/policy_v1.json  (legacy 键 + minute/hour 时限)
  <data_dir>/policies/policy_v2.json  (camelCase 键 + mg/dL 单位 + 秒级时限)
  <data_dir>/policies/policy_v3.json  (嵌套 thresholds + 仅上限项目 + min 时限)
  <data_dir>/events.json              (到达顺序的消息与策略切换指令流)
"""
import json
import os
import sys

# ---------------------------------------------------------------- 策略原始配置

POLICY_V1 = {
    "policyVer": "V1",
    "title": "区域检验结果交换策略 第一版",
    "items": [
        {"code": "GLU", "name": "葡萄糖", "unit": "mmol/L",
         "critLow": 2.8, "critHigh": 22.2, "limit": 30, "limitUnit": "minute"},
        {"code": "K", "name": "血钾", "unit": "mmol/L",
         "critLow": 2.5, "critHigh": 6.5, "limit": 30, "limitUnit": "minute"},
        {"code": "WBC", "name": "白细胞", "unit": "10^9/L",
         "critLow": 2.0, "critHigh": 30.0, "limit": 1, "limitUnit": "hour"},
    ],
}

POLICY_V2 = {
    "version": "V2",
    "title": "区域检验结果交换策略 第二版",
    "items": [
        {"itemCode": "GLU", "resultUnit": "mg/dL",
         "criticalLow": 50.0, "criticalHigh": 400.0, "exchangeTimeLimitSec": 1800},
        {"itemCode": "K", "resultUnit": "mmol/L",
         "criticalLow": 2.8, "criticalHigh": 6.2, "exchangeTimeLimitSec": 1800},
        {"itemCode": "WBC", "resultUnit": "10^9/L",
         "criticalLow": 1.5, "criticalHigh": 28.0, "exchangeTimeLimitSec": 3600},
    ],
}

POLICY_V3 = {
    "version": "V3",
    "title": "区域检验结果交换策略 第三版",
    "itemPolicies": [
        {"item": "GLU", "unit": "mmol/L",
         "thresholds": {"low": 2.2, "high": 25.0},
         "exchangeLimit": {"value": 45, "unit": "min"}},
        {"item": "K", "unit": "mmol/L",
         "thresholds": {"low": 2.6, "high": 6.8},
         "exchangeLimit": {"value": 45, "unit": "min"}},
        {"item": "WBC", "unit": "10^9/L",
         "thresholds": {"high": 40.0},
         "exchangeLimit": {"value": 1, "unit": "hour"}},
    ],
}

# ---------------------------------------------------------------- 事件构造辅助

def result(event_id, app, lt, org, item, value, unit):
    return {
        "kind": "message",
        "event_id": event_id,
        "application_no": app,
        "msg_type": "RESULT",
        "logical_time": lt,
        "lab_org": org,
        "test_item": item,
        "value": value,
        "unit": unit,
        "correction_action": None,
        "ref_exchange_msg_no": None,
    }


def correction(event_id, app, lt, org, item, ref, action="update", value=None, unit=None):
    return {
        "kind": "message",
        "event_id": event_id,
        "application_no": app,
        "msg_type": "CORRECTION",
        "logical_time": lt,
        "lab_org": org,
        "test_item": item,
        "value": value,
        "unit": unit,
        "correction_action": action,
        "ref_exchange_msg_no": ref,
    }


def switch(instr_id, to_version, effective_lt):
    return {
        "kind": "policy_switch",
        "instruction_id": instr_id,
        "to_version": to_version,
        "effective_logical_time": effective_lt,
    }


def build_events():
    """按到达顺序排列的事件流（确定性，覆盖全部异常场景）。"""
    return [
        # --- A001: GLU 正常 -> 更正为危急 -> 更正恢复; 附带重复与迟到旧事件 ---
        result("E001", "A001", 10, "检验机构甲", "GLU", 5.6, "mmol/L"),
        result("E010", "A002", 50, "检验机构甲", "K", 7.0, "mmol/L"),
        result("E050", "A006", 80, "检验机构乙", "WBC", 35.0, "10^9/L"),
        correction("E002", "A001", 20, "检验机构甲", "GLU", "E001",
                   action="update", value=25.0, unit="mmol/L"),
        correction("E011", "A002", 60, "检验机构甲", "K", "E010", action="withdraw"),
        correction("E004", "A001", 30, "检验机构甲", "GLU", "E001",
                   action="update", value=6.0, unit="mmol/L"),
        result("E001", "A001", 10, "检验机构甲", "GLU", 5.6, "mmol/L"),  # 重复事件
        # --- 策略切换 V1 -> V2 @100 ---
        switch("S1", "V2", 100),
        result("E020", "A003", 150, "检验机构乙", "WBC", 29.0, "10^9/L"),
        result("E030", "A004", 120, "检验机构乙", "GLU", 450.0, "mg/dL"),
        correction("E031", "A004", 130, "检验机构乙", "GLU", "E030",
                   action="update", value=90.0, unit="mg/dL"),
        correction("E003", "A001", 15, "检验机构甲", "GLU", "E001",
                   action="update", value=9.9, unit="mmol/L"),          # 旧逻辑时刻(迟到)
        correction("E002", "A001", 20, "检验机构甲", "GLU", "E001",
                   action="update", value=25.0, unit="mmol/L"),          # 重复事件
        # --- 策略切换 V2 -> V3 @200 ---
        switch("S2", "V3", 200),
        result("E040", "A005", 210, "检验机构甲", "K", 6.9, "mmol/L"),
        correction("E041", "A005", 220, "检验机构甲", "K", "E999",
                   action="update", value=4.1, unit="mmol/L"),           # 引用不存在 -> 无效更正
        correction("E042", "A005", 230, "检验机构甲", "K", "E040",
                   action="update", value=4.0, unit="mmol/L"),
        correction("E042", "A005", 230, "检验机构甲", "K", "E040",
                   action="update", value=4.0, unit="mmol/L"),           # 重复事件
        correction("E051", "A006", 70, "检验机构乙", "WBC", "E050",
                   action="update", value=12.0, unit="10^9/L"),          # 旧逻辑时刻(迟到)
        correction("E052", "A006", 260, "检验机构乙", "WBC", "E050",
                   action="update", value=10.0, unit="10^9/L"),
        # --- A007: 乱序更正, 晚逻辑时刻先到, 早逻辑时刻后到(不得回退) ---
        result("E060", "A007", 300, "检验机构乙", "GLU", 3.0, "mmol/L"),
        correction("E062", "A007", 330, "检验机构乙", "GLU", "E060",
                   action="update", value=28.0, unit="mmol/L"),
        correction("E061", "A007", 320, "检验机构乙", "GLU", "E060",
                   action="update", value=4.0, unit="mmol/L"),           # 乱序迟到 -> 旧事件
    ]


def generate(data_dir="data"):
    policy_dir = os.path.join(data_dir, "policies")
    os.makedirs(policy_dir, exist_ok=True)
    for name, payload in (("policy_v1.json", POLICY_V1),
                          ("policy_v2.json", POLICY_V2),
                          ("policy_v3.json", POLICY_V3)):
        with open(os.path.join(policy_dir, name), "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
    events = build_events()
    with open(os.path.join(data_dir, "events.json"), "w", encoding="utf-8") as fh:
        json.dump(events, fh, ensure_ascii=False, indent=2)
    return data_dir


if __name__ == "__main__":
    out = generate(sys.argv[1] if len(sys.argv) > 1 else "data")
    print(f"样本数据已生成: {out}/policies/policy_v1..v3.json, {out}/events.json")
