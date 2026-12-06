# -*- coding: utf-8 -*-
"""命令行入口：读取样本目录与段落版本信息，结果写入本地记录文件。

用法：
    python -m coref.cli --samples samples --records records/coref_records.json
    python -m coref.cli --samples samples --records records/coref_records.json \
        --paragraph CLM-2026-0001
"""

import argparse
import os
import sys

from .pipeline import load_sample, process_paragraph
from .records import RecordStore


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="coref",
        description="车险理赔单证段落指代消解与记录归档（离线，仅标准库）")
    parser.add_argument("--samples", default="samples", help="手工样本目录")
    parser.add_argument("--records", default=os.path.join("records", "coref_records.json"),
                        help="本地记录文件路径")
    parser.add_argument("--paragraph", default=None,
                        help="只处理指定段落编号（默认全部）")
    args = parser.parse_args(argv)

    sample_dirs = _find_samples(args.samples)
    if not sample_dirs:
        print("未在 %s 发现样本目录" % args.samples, file=sys.stderr)
        return 1

    store = RecordStore(args.records)
    exit_code = 0
    for sample_dir in sample_dirs:
        text, meta, fields, events, gold = load_sample(sample_dir)
        pid = meta["paragraph_id"]
        if args.paragraph and pid != args.paragraph:
            continue
        result = process_paragraph(text, meta, fields, events, gold)
        status = store.update(pid, meta["version"],
                              result["content_hash"], result)
        _print_summary(sample_dir, result, status)
        if result["reference_compare"]["divergent"]:
            exit_code = 2
    store.save()
    print("记录已写入 %s" % args.records)
    return exit_code


def _find_samples(root):
    found = []
    if not os.path.isdir(root):
        return found
    for name in sorted(os.listdir(root)):
        path = os.path.join(root, name)
        if os.path.isdir(path) and os.path.exists(os.path.join(path, "text.txt")):
            found.append(path)
    return found


def _print_summary(sample_dir, result, status):
    pid = result["paragraph_id"]
    print("=" * 60)
    print("段落 %s (版本 %s)  样本目录: %s" % (pid, result["version"], sample_dir))
    print("记录一致性: %s" % status)
    print("句子 %d 句, 词语 %d 个, 句法弧 %d 条, 候选指称 %d 个"
          % (len(result["sentences"]), len(result["tokens"]),
             len(result["arcs"]), len(result["mentions"])))
    print("-- 指称簇 --")
    surface_of = {m["id"]: m["surface"] for m in result["mentions"]}
    for c in result["clusters"]:
        surfaces = "/".join(surface_of[mid] for mid in c["members"])
        print("  %s [%s] 类型=%s 内聚度=%.2f 成员=%s"
              % (c["id"], surfaces, c["etype"], c["cohesion"],
                 ",".join(c["members"])))
    print("-- 实体链接 --")
    for l in result["links"]:
        print("  %s -> %s (置信度 %.3f) %s"
              % (l["cluster"], l["entity"] or "未链接", l["confidence"], l["reason"]))
    if result["review_list"]:
        print("  人工复核清单: %s" % ",".join(result["review_list"]))
    print("-- 事件论元 --")
    for ev in result["events"]:
        args = ev["arguments"]
        row = []
        for role in ("agent", "patient", "location"):
            a = args[role]
            row.append("%s=%s" % (role, a["entity"] or "无"))
        print("  %s 触发词'%s' 句%d: %s"
              % (ev["id"], ev["trigger"], ev["sentence"], " ".join(row)))
    cmp = result["reference_compare"]
    if cmp["divergent"]:
        print("-- 参考实现比对: 存在分歧 --")
        print("  仅主流程: %s" % cmp["only_in_main"])
        print("  仅参考实现: %s" % cmp["only_in_reference"])
    else:
        print("-- 参考实现比对: 簇划分一致 (主 %d 簇 / 参考 %d 簇) --"
              % (cmp["main_cluster_count"], cmp["reference_cluster_count"]))
    ev = result.get("eval")
    if ev:
        print("-- 真值核对 --")
        print("  指称簇 P=%.3f R=%.3f F1=%.3f"
              % (ev["cluster"]["precision"], ev["cluster"]["recall"],
                 ev["cluster"]["f1"]))
        print("  实体链接准确率 %d/%d (%.3f)"
              % (ev["linking"]["correct"], ev["linking"]["total"],
                 ev["linking"]["accuracy"]))
        print("  事件论元准确率 %d/%d (%.3f)"
              % (ev["arguments"]["correct"], ev["arguments"]["total"],
                 ev["arguments"]["accuracy"]))
        for err in ev["gold_resolution_errors"]:
            print("  [真值解析告警] %s" % err)


if __name__ == "__main__":
    sys.exit(main())
