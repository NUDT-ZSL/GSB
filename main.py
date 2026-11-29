"""诊断入口：策略归一 -> 增量重算 -> 全量重放比对 -> 汇总 -> 落库/报告。

用法:
  python3 main.py generate [--data-dir data]      生成确定性样本数据
  python3 main.py run [--data-dir data] [--report report.json] [--db report.sqlite]
  python3 main.py all                             generate + run
"""
import argparse
import json
import os
import sqlite3

import sample_data
from kernel import Engine, aggregate, compare_engines
from policy_norm import load_policies


def run_kernel(data_dir):
    with open(os.path.join(data_dir, "events.json"), encoding="utf-8") as fh:
        instructions = json.load(fh)
    policies = load_policies(os.path.join(data_dir, "policies"))

    incremental = Engine(policies, defer_switch_recompute=False)
    for instr in instructions:
        incremental.process(instr)

    replay = Engine(policies, defer_switch_recompute=True)
    for instr in instructions:
        replay.process(instr)
    replay.finalize()

    mismatch = compare_engines(incremental, replay)
    summary = aggregate(incremental)
    return policies, incremental, replay, mismatch, summary


def build_report(policies, incremental, mismatch, summary):
    applications = {}
    for app_no in sorted(incremental.apps):
        app = incremental.apps[app_no]
        lts = [m["logical_time"] for m in app.migrations]
        applications[app_no] = {
            "final_vector": app.vector,
            "terminated": app.terminated,
            "correction_decisions": app.correction_decisions,
            "ignored_events": app.ignored,
            "migration_sequence": app.migrations,
            "migration_logical_time_monotonic": all(
                x < y for x, y in zip(lts, lts[1:])),
            "frozen_snapshots": app.frozen_snapshots,
        }
    return {
        "normalized_policies": list(policies.values()),
        "policy_switch_reports": incremental.switch_reports,
        "applications": applications,
        "replay_comparison": {
            "consistent": mismatch is None,
            "first_mismatch": mismatch,
        },
        "aggregation": summary,
    }


def store_db(db_path, report):
    if os.path.exists(db_path):
        os.remove(db_path)
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute("""CREATE TABLE migrations(
        application_no TEXT, seq INTEGER, event_id TEXT, logical_time INTEGER,
        msg_type TEXT, lab_org TEXT, test_item TEXT, value REAL, unit TEXT,
        policy_version TEXT, adjudication TEXT, critical_alert INTEGER)""")
    cur.execute("""CREATE TABLE correction_decisions(
        application_no TEXT, event_id TEXT, decision TEXT, reason TEXT,
        logical_time INTEGER, ref_exchange_msg_no TEXT)""")
    cur.execute("""CREATE TABLE aggregation(
        lab_org TEXT, test_item TEXT, released INTEGER, pending INTEGER,
        withdrawn INTEGER, alert_count INTEGER)""")
    for app_no, app in report["applications"].items():
        for seq, mig in enumerate(app["migration_sequence"]):
            cur.execute("INSERT INTO migrations VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                        (app_no, seq, mig["event_id"], mig["logical_time"],
                         mig["msg_type"], mig["lab_org"], mig["test_item"],
                         mig["value"], mig["unit"], mig["policy_version"],
                         mig["adjudication"], int(mig["critical_alert"])))
        for dec in app["correction_decisions"]:
            cur.execute("INSERT INTO correction_decisions VALUES(?,?,?,?,?,?)",
                        (app_no, dec["event_id"], dec["decision"], dec["reason"],
                         dec["logical_time"], dec["ref_exchange_msg_no"]))
    for grp in report["aggregation"]["groups"]:
        cur.execute("INSERT INTO aggregation VALUES(?,?,?,?,?,?)",
                    (grp["lab_org"], grp["test_item"], grp["已放行"],
                     grp["待更正"], grp["已撤回"], len(grp["critical_alerts"])))
    conn.commit()
    conn.close()


def print_summary(report):
    print("== 策略归一模型 ==")
    for pol in report["normalized_policies"]:
        print(f"  [{pol['version']}] 来源={pol['source']['file']} "
              f"格式={pol['source']['raw_format']}")
        print(f"    危急值阈值口径: {pol['threshold_caliber']}")
        for code, item in pol["items"].items():
            print(f"    {code}: 单位={item['canonical_unit']} "
                  f"低阈={item['critical_low']} 高阈={item['critical_high']} "
                  f"规则={item['threshold_rule']} "
                  f"时限={item['exchange_limit_minutes']}min")
    print("\n== 策略切换报告 ==")
    for rep in report["policy_switch_reports"]:
        print(f"  切换 {rep['instruction_id']} -> {rep['to_version']} "
              f"@lt={rep['effective_logical_time']}, "
              f"受影响未终结消息 {len(rep['affected_messages'])} 条")
        for aff in rep["affected_messages"]:
            print(f"    {aff['application_no']}/{aff['trigger_event_id']}: "
                  f"{aff['before']['policy_version']}/{aff['before']['adjudication']}"
                  f" -> {aff['after']['policy_version']}/{aff['after']['adjudication']}")
    print("\n== 申请号终态与更正裁决 ==")
    for app_no, app in report["applications"].items():
        vec = app["final_vector"]
        print(f"  {app_no}: 值={vec['value']}{vec['unit']} "
              f"版本={vec['policy_version']} 裁决={vec['adjudication']} "
              f"lt={vec['logical_time']} "
              f"迁移{len(app['migration_sequence'])}步 "
              f"单调={app['migration_logical_time_monotonic']}")
        for dec in app["correction_decisions"]:
            print(f"    更正 {dec['event_id']}: {dec['decision']}"
                  + (f" ({dec['reason']})" if dec["reason"] else ""))
    print("\n== 全量重放比对 ==")
    cmp_result = report["replay_comparison"]
    if cmp_result["consistent"]:
        print("  增量重算与全量重放完全一致")
    else:
        mm = cmp_result["first_mismatch"]
        print(f"  首个不一致: 申请号={mm['application_no']} "
              f"事件={mm['event_id']} 类型={mm['type']}")
    print("\n== 机构/项目汇总 ==")
    agg = report["aggregation"]
    for grp in agg["groups"]:
        alerts = ", ".join(f"{a['event_id']}({a['application_no']})"
                           for a in grp["critical_alerts"]) or "无"
        print(f"  {grp['lab_org']}/{grp['test_item']}: "
              f"已放行={grp['已放行']} 待更正={grp['待更正']} "
              f"已撤回={grp['已撤回']} 危急告警={len(grp['critical_alerts'])} "
              f"[{alerts}]")
    print(f"  账目守恒: {agg['counted_messages']}/{agg['total_messages']} "
          f"-> {'OK' if agg['conserved'] else 'MISMATCH'}")


def main():
    parser = argparse.ArgumentParser(description="检验结果交换核对内核")
    parser.add_argument("command", choices=["generate", "run", "all"])
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--report", default="report.json")
    parser.add_argument("--db", default="report.sqlite")
    args = parser.parse_args()

    if args.command in ("generate", "all"):
        sample_data.generate(args.data_dir)
        print(f"样本数据已生成于 {args.data_dir}/")
    if args.command in ("run", "all"):
        policies, incremental, _replay, mismatch, summary = run_kernel(args.data_dir)
        report = build_report(policies, incremental, mismatch, summary)
        with open(args.report, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
        store_db(args.db, report)
        print_summary(report)
        print(f"\n报告已写入 {args.report} 与 {args.db}")


if __name__ == "__main__":
    main()
