"""检验结果交换核对内核。

核心语义：
- 按申请号维护状态位点(结果值/单位/生效策略版本/逻辑时刻)；
- 事件按事件标识幂等去重，仅当逻辑时刻严格晚于位点逻辑时刻才推进状态；
- 更正消息须引用本申请号已应用事件集中的原交换消息号；
- 依据当前策略版本危急值阈值裁定 已放行/待更正/已撤回，并输出完整依据链；
- 策略切换时冻结已终结消息位点，仅重算未终结消息并输出前后差异；
- 全量重放作为基准，与增量重算逐申请号逐消息比对。
"""
from policy_norm import CANONICAL_UNITS, convert_value

RELEASED = "已放行"
PENDING = "待更正"
WITHDRAWN = "已撤回"
TERMINAL_ADJUDICATIONS = {RELEASED, WITHDRAWN}

# 忽略原因
IGNORE_DUPLICATE = "duplicate_event"        # 重复事件标识
IGNORE_STALE = "stale_logical_time"         # 旧逻辑时刻
IGNORE_BAD_REF = "invalid_reference"        # 引用的原交换消息号不在已应用事件集


class AppState:
    """单个申请号的核对状态。"""

    def __init__(self, application_no):
        self.application_no = application_no
        self.vector = None            # 状态位点 dict 或 None
        self.seen_event_ids = set()   # 幂等去重集合
        self.applied_event_ids = set()  # 已应用事件集(更正引用校验用)
        self.migrations = []          # 事件驱动的状态迁移序列
        self.correction_decisions = []  # 每个更正消息的应用/忽略裁决
        self.ignored = []             # 全部被忽略事件及原因
        self.frozen_snapshots = []    # 策略切换时冻结的位点快照

    @property
    def terminated(self):
        return (self.vector is not None
                and self.vector["adjudication"] in TERMINAL_ADJUDICATIONS)


def adjudicate(value, unit, item_policy, policy_version, trigger_event_id, withdrawn):
    """按策略版本阈值裁定交换裁决，返回 (裁决, 依据链)。"""
    if withdrawn:
        evidence = {
            "trigger_event_id": trigger_event_id,
            "policy_version": policy_version,
            "value": value,
            "unit": unit,
            "critical_low": item_policy["critical_low"],
            "critical_high": item_policy["critical_high"],
            "threshold_rule": item_policy["threshold_rule"],
            "comparison": "撤销更正生效，不再参与阈值比较",
        }
        return WITHDRAWN, evidence
    low, high = item_policy["critical_low"], item_policy["critical_high"]
    comparisons = []
    critical = False
    if low is not None:
        hit = value < low
        critical = critical or hit
        comparisons.append(f"{value}{unit} {'<' if hit else '>='} critical_low {low}")
    if high is not None:
        hit = value > high
        critical = critical or hit
        comparisons.append(f"{value}{unit} {'>' if hit else '<='} critical_high {high}")
    adjudication = PENDING if critical else RELEASED
    evidence = {
        "trigger_event_id": trigger_event_id,
        "policy_version": policy_version,
        "value": value,
        "unit": unit,
        "critical_low": low,
        "critical_high": high,
        "threshold_rule": item_policy["threshold_rule"],
        "comparison": "; ".join(comparisons),
    }
    return adjudication, evidence


class Engine:
    """核对引擎。defer_switch_recompute=True 时为全量重放模式：
    切换指令仅登记生效时刻，未终结消息的重算延迟到 finalize() 统一执行，
    以此作为增量重算(切换时立即重算)的独立基准。"""

    def __init__(self, policies, base_version=None, defer_switch_recompute=False):
        self.policies = policies
        self.base_version = base_version or next(iter(policies))
        self.defer = defer_switch_recompute
        self.switches = []            # [(effective_logical_time, to_version, instruction_id)]
        self.apps = {}
        self.switch_reports = []      # 每次切换的受影响消息清单与前后差异

    # ------------------------------------------------------------ 基础工具

    def version_for(self, logical_time):
        version = self.base_version
        for effective, to_version, _ in self.switches:
            if logical_time >= effective:
                version = to_version
        return version

    @property
    def current_version(self):
        return self.switches[-1][1] if self.switches else self.base_version

    def _app(self, application_no):
        if application_no not in self.apps:
            self.apps[application_no] = AppState(application_no)
        return self.apps[application_no]

    # ------------------------------------------------------------ 指令处理

    def process(self, instruction):
        if instruction["kind"] == "policy_switch":
            self._process_switch(instruction)
        else:
            self._process_message(instruction)

    def _process_message(self, ev):
        app = self._app(ev["application_no"])
        event_id = ev["event_id"]
        is_correction = ev["msg_type"] == "CORRECTION"

        def ignore(reason):
            record = {"event_id": event_id, "logical_time": ev["logical_time"],
                      "reason": reason}
            app.ignored.append(record)
            if is_correction:
                app.correction_decisions.append({
                    "event_id": event_id, "decision": "ignored", "reason": reason,
                    "logical_time": ev["logical_time"],
                    "ref_exchange_msg_no": ev["ref_exchange_msg_no"],
                })

        # 1) 幂等去重：重复事件标识只允许一次进入状态推进链
        if event_id in app.seen_event_ids:
            ignore(IGNORE_DUPLICATE)
            return
        app.seen_event_ids.add(event_id)

        # 2) 更正引用校验：原交换消息号须存在于本申请号已应用事件集
        if is_correction and ev["ref_exchange_msg_no"] not in app.applied_event_ids:
            ignore(IGNORE_BAD_REF)
            return

        # 3) 逻辑时刻检查：仅严格晚于位点才推进，否则记为旧事件(不回退)
        if app.vector is not None and ev["logical_time"] <= app.vector["logical_time"]:
            ignore(IGNORE_STALE)
            return

        # 4) 状态推进
        policy_version = self.version_for(ev["logical_time"])
        item_policy = self.policies[policy_version]["items"][ev["test_item"]]
        withdrawn = is_correction and ev["correction_action"] == "withdraw"
        if withdrawn:
            value, unit = app.vector["value"], app.vector["unit"]
        else:
            value, conv = convert_value(ev["value"], ev["unit"],
                                        CANONICAL_UNITS[ev["test_item"]])
            unit = CANONICAL_UNITS[ev["test_item"]]
        adjudication, evidence = adjudicate(value, unit, item_policy,
                                            policy_version, event_id, withdrawn)
        app.vector = {
            "value": value,
            "unit": unit,
            "policy_version": policy_version,
            "logical_time": ev["logical_time"],
            "trigger_event_id": event_id,
            "adjudication": adjudication,
            "evidence": evidence,
            "withdrawn": withdrawn,
        }
        app.applied_event_ids.add(event_id)
        app.migrations.append({
            "event_id": event_id,
            "logical_time": ev["logical_time"],
            "msg_type": ev["msg_type"],
            "lab_org": ev["lab_org"],
            "test_item": ev["test_item"],
            "value": value,
            "unit": unit,
            "policy_version": policy_version,
            "adjudication": adjudication,
            "critical_alert": adjudication == PENDING,
        })
        if is_correction:
            app.correction_decisions.append({
                "event_id": event_id, "decision": "applied", "reason": None,
                "logical_time": ev["logical_time"],
                "ref_exchange_msg_no": ev["ref_exchange_msg_no"],
            })

    def _process_switch(self, sw):
        effective = sw["effective_logical_time"]
        to_version = sw["to_version"]
        self.switches.append((effective, to_version, sw["instruction_id"]))
        if self.defer:
            return  # 全量重放模式：延迟到 finalize 统一重算
        affected = []
        for app in self.apps.values():
            if app.vector is None:
                continue
            if app.terminated:
                # 已终结消息：冻结位点，裁决与依据链不被改写
                app.frozen_snapshots.append({
                    "switch_instruction": sw["instruction_id"],
                    "frozen_vector": dict(app.vector),
                })
                continue
            before = {
                "policy_version": app.vector["policy_version"],
                "adjudication": app.vector["adjudication"],
                "evidence": dict(app.vector["evidence"]),
            }
            self._readjudicate(app, to_version)
            after = {
                "policy_version": app.vector["policy_version"],
                "adjudication": app.vector["adjudication"],
                "evidence": dict(app.vector["evidence"]),
            }
            affected.append({
                "application_no": app.application_no,
                "trigger_event_id": app.vector["trigger_event_id"],
                "before": before,
                "after": after,
            })
        self.switch_reports.append({
            "instruction_id": sw["instruction_id"],
            "to_version": to_version,
            "effective_logical_time": effective,
            "affected_messages": affected,
        })

    def _readjudicate(self, app, policy_version):
        """用指定策略版本对当前位点重新裁定（值与逻辑时刻不变）。"""
        vector = app.vector
        item_policy = self.policies[policy_version]["items"][
            self._item_of(app)]
        adjudication, evidence = adjudicate(
            vector["value"], vector["unit"], item_policy, policy_version,
            vector["trigger_event_id"], vector["withdrawn"])
        vector["policy_version"] = policy_version
        vector["adjudication"] = adjudication
        vector["evidence"] = evidence

    def _item_of(self, app):
        return app.migrations[-1]["test_item"]

    # ------------------------------------------------------------ 全量重放收尾

    def finalize(self):
        """重放模式：按最终生效策略版本重算全部未终结消息。"""
        for app in self.apps.values():
            if app.vector is not None and not app.terminated:
                self._readjudicate(app, self.current_version)


# ---------------------------------------------------------------- 比对与汇总

def compare_engines(incremental, replay):
    """逐申请号比对增量重算与全量重放：最终结果值、交换裁决、状态迁移序列。
    返回首个不一致记录或 None。"""
    for app_no in sorted(set(incremental.apps) | set(replay.apps)):
        a = incremental.apps.get(app_no)
        b = replay.apps.get(app_no)
        if (a is None) != (b is None):
            return {"application_no": app_no, "event_id": None,
                    "type": "application_missing"}
        va, vb = a.vector, b.vector
        for field, mtype in (("value", "final_value"),
                             ("unit", "final_unit"),
                             ("adjudication", "final_adjudication"),
                             ("policy_version", "final_policy_version")):
            xa = va[field] if va else None
            xb = vb[field] if vb else None
            if xa != xb:
                return {"application_no": app_no,
                        "event_id": (va or vb or {}).get("trigger_event_id"),
                        "type": mtype,
                        "incremental": xa, "replay": xb}
        seq_a = [(m["event_id"], m["logical_time"], m["value"], m["adjudication"])
                 for m in a.migrations]
        seq_b = [(m["event_id"], m["logical_time"], m["value"], m["adjudication"])
                 for m in b.migrations]
        if seq_a != seq_b:
            idx = next((i for i, (x, y) in enumerate(zip(seq_a, seq_b)) if x != y),
                       min(len(seq_a), len(seq_b)))
            event_id = (seq_a[idx] if idx < len(seq_a) else seq_b[idx])[0] \
                if idx < max(len(seq_a), len(seq_b)) else None
            return {"application_no": app_no, "event_id": event_id,
                    "type": "migration_sequence",
                    "incremental": seq_a, "replay": seq_b}
    return None


def aggregate(engine):
    """按检验机构与检验项目汇总裁决条数与危急值告警，并校验账目守恒。"""
    groups = {}
    total = 0
    for app in engine.apps.values():
        for mig in app.migrations:
            key = (mig["lab_org"], mig["test_item"])
            grp = groups.setdefault(key, {
                "lab_org": mig["lab_org"], "test_item": mig["test_item"],
                RELEASED: 0, PENDING: 0, WITHDRAWN: 0,
                "critical_alerts": [],
            })
            grp[mig["adjudication"]] += 1
            total += 1
            if mig["critical_alert"]:
                grp["critical_alerts"].append({
                    "event_id": mig["event_id"],
                    "application_no": app.application_no,
                })
    counted = sum(g[RELEASED] + g[PENDING] + g[WITHDRAWN] for g in groups.values())
    return {
        "groups": [groups[k] for k in sorted(groups)],
        "total_messages": total,
        "counted_messages": counted,
        "conserved": total == counted,
    }
