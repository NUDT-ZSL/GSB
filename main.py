"""签署服务灰度发布裁决内核 — 命令行入口。

用法：
    python3 main.py --scenario normal                 生成样例并推进发布状态机
    python3 main.py --scenario normal --stop-after 5  处理 5 个时刻后中断
    python3 main.py --scenario normal                 再次运行从断点继续
    python3 main.py --scenario normal --reset         清空状态重新开始
    python3 main.py --self-check                      运行验收自检
"""

import argparse
import json
import os
import shutil
import sys

from declaration import DeclarationError, validate_declaration
from generator import SCENARIOS, generate_scenario
from kernel import EXPORT_FILE, RolloutKernel

GENERATED_DIR = "generated"


def _load_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _print_export(view, ground_truth):
    print("服务: %s  %s -> %s  保护比例: %s%%" % (
        view["service"], view["from_version"], view["to_version"], view["protection_ratio"]))
    print("当前阶段: %s  已切换: %s%%  生效版本: %s  完成: %s" % (
        view["current_stage"], view["switched_percent"],
        view["effective_version"], view["finished"]))
    print("阶段裁决:")
    for stage in view["stages"]:
        line = (
            "  %s 窗口[%s..%s] 停留%d tick 应放量%s%% 实际%s%% "
            "批次%d 请求%d 裁决%s"
            % (
                stage["stage_id"], stage["start_tick"], stage["end_tick"],
                stage["dwell"], stage["planned_percent"], stage["actual_percent"],
                stage["batches"], stage["requests"], stage["verdict"],
            )
        )
        if stage["attribution"]:
            line += " 归因%s" % stage["attribution"]
        if stage["exceeded_ratio"]:
            line += " 超限%s%%(阶段%s)" % (stage["exceeded_ratio"], stage["affected_stage"])
        line += " 账目%s" % stage["sum_check"]
        print(line)
        for version, count in sorted(stage["by_version"].items()):
            print("    版本 %s: %d 请求" % (version, count))
        for rtype, stats in sorted(stage["by_type"].items()):
            print("    类型 %s: %d 落点%s 响应%s" % (
                rtype, stats["total"], stats["by_version"], stats["responses"]))
    for diff in view["diffs"]:
        print("差异明细: 阶段%s 应放量%s%% 实际%s%% 归因%s" % (
            diff["stage_id"], diff["planned_percent"],
            diff["actual_percent"], diff["attribution"]))
    totals = view["totals"]
    print("总计: %d 请求 版本分布%s 响应%s 总账%s" % (
        totals["requests"], totals["by_version"], totals["responses"], totals["sum_check"]))
    if ground_truth is not None:
        match = _strip(view) == _strip(ground_truth)
        print("对照内嵌真值: %s" % ("一致" if match else "不一致"))
        return match
    return True


def _strip(view):
    return view


def run_scenario(args):
    if args.scenario not in SCENARIOS:
        print("未知场景: %s（可选: %s）" % (args.scenario, ", ".join(sorted(SCENARIOS))))
        return 2
    outdir = os.path.join(args.workdir, GENERATED_DIR, args.scenario)
    if args.reset:
        shutil.rmtree(outdir, ignore_errors=True)
    generated = generate_scenario(args.scenario, outdir)
    paths = generated["paths"]

    try:
        declaration = validate_declaration(_load_json(paths["declaration"]))
    except DeclarationError as exc:
        print("拒绝非法声明: %s stage=%s %s" % (exc.code, exc.stage_id, exc.message))
        return 2

    state_dir = os.path.join(outdir, "state")
    os.makedirs(state_dir, exist_ok=True)
    kernel = RolloutKernel(declaration, state_dir)
    resumed = not kernel.load_or_init()
    if resumed:
        print("从状态文件恢复: 已处理 %d 个时刻, 当前阶段 %s" % (
            kernel.next_tick_index, kernel.state["current_ledger"]["stage_id"]))

    ticks = _load_json(paths["ticks"])
    processed = 0
    for entry in ticks[kernel.next_tick_index:]:
        if args.stop_after is not None and processed >= args.stop_after:
            break
        kernel.process_tick(entry)
        kernel.save_state()
        processed += 1

    if kernel.next_tick_index < len(ticks):
        kernel.save_state()
        print("已处理 %d/%d 个时刻后中断, 再次运行将继续推进" % (
            kernel.next_tick_index, len(ticks)))
        return 0

    kernel.finish()
    kernel.save_state()
    view = kernel.export_view()
    export_path = os.path.join(outdir, EXPORT_FILE)
    with open(export_path, "w", encoding="utf-8") as fh:
        json.dump(view, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    print("导出视图: %s" % export_path)
    ground_truth = generated["ground_truth"]
    ok = _print_export(view, ground_truth)
    return 0 if ok else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description="签署服务灰度发布裁决内核")
    parser.add_argument("--scenario", default="normal", help="场景名（见 generator.SCENARIOS）")
    parser.add_argument("--workdir", default=".", help="工作目录（状态与导出写入此处）")
    parser.add_argument("--stop-after", type=int, default=None, help="处理 N 个时刻后中断")
    parser.add_argument("--reset", action="store_true", help="清空该场景的状态并重新生成")
    parser.add_argument("--self-check", action="store_true", help="运行验收自检")
    args = parser.parse_args(argv)

    if args.self_check:
        import selfcheck
        return selfcheck.run()
    return run_scenario(args)


if __name__ == "__main__":
    sys.exit(main())
