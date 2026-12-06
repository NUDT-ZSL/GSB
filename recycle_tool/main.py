"""命令行入口：run（抽取+汇总+入库+评估）、history（按类别回看）、evaluate（基准核对）。"""

import argparse
import json
import os
import sys

from .lexicon import Lexicon
from .extract import extract_feedback
from .aggregate import aggregate
from .store import Store
from .evaluate import load_gold, evaluate


def _load_feedbacks(data_dir):
    with open(os.path.join(data_dir, "feedbacks.json"), encoding="utf-8") as f:
        return json.load(f)["feedbacks"]


def _write_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def cmd_run(args):
    lex = Lexicon(args.data)
    feedbacks = _load_feedbacks(args.data)
    results = [extract_feedback(fb, lex) for fb in feedbacks]

    all_targets = [t for r in results for t in r["targets"]]
    all_dangling = [d for r in results for d in r["dangling"]]
    summary, review = aggregate(all_targets, all_dangling, lex)

    store = Store(args.db)
    run_id = store.save_run(results, summary)
    store.close()

    gold = load_gold(args.data)
    metrics = evaluate(results, gold)

    out_dir = args.out
    _write_json(os.path.join(out_dir, "tokens.json"), [t for r in results for t in r["tokens"]])
    _write_json(os.path.join(out_dir, "dependencies.json"), [a for r in results for a in r["arcs"]])
    _write_json(os.path.join(out_dir, "opinions.json"), all_targets)
    _write_json(os.path.join(out_dir, "dangling.json"), all_dangling)
    _write_json(os.path.join(out_dir, "holders.json"), [h for r in results for h in r["holders"]])
    _write_json(os.path.join(out_dir, "unmapped_candidates.json"),
                [{"feedback_id": r["feedback_id"], **c} for r in results for c in r["unmapped_candidates"]])
    _write_json(os.path.join(out_dir, "summary.json"), summary)
    _write_json(os.path.join(out_dir, "review_list.json"), review)
    _write_json(os.path.join(out_dir, "evaluation.json"), metrics)

    print(f"运行批次: {run_id}")
    print(f"反馈 {len(feedbacks)} 条，评价目标 {len(all_targets)} 条，悬空评价 {len(all_dangling)} 条")
    print("\n== 逐构件类别状态意见表与再利用判定 ==")
    for s in summary:
        print(f"  {s['category']}({s['material']}): 正{s['pos_count']} 负{s['neg_count']} "
              f"均强{s['mean_intensity']:.2f} -> {s['decision']} [{s['rule']}]")
    print("\n== 需人工复核 ==")
    for r in review:
        print(f"  [{r['type']}] {r['reason']}")
    print("\n== 人工标注基准核对 ==")
    p = metrics["pairing"]
    print(f"  目标配对: 准确率(P)={p['precision']:.2%} 召回(R)={p['recall']:.2%} F1={p['f1']:.2%} "
          f"({p['hit']}/{p['gold']})")
    print(f"  极性判定准确率: {metrics['polarity_accuracy']:.2%}")
    for m in metrics["mismatches"]:
        print(f"  不一致: {m['feedback_id']} {m['kind']} {m['detail']}")
    print(f"\n结果已写入 {out_dir}/ 与 {args.db}")


def cmd_history(args):
    store = Store(args.db)
    decisions, opinions = store.history_by_category(args.category)
    store.close()
    print(f"== 构件类别「{args.category}」历史判定 ==")
    for d in decisions:
        print(f"  {d['run_id']}: 正{d['pos_count']} 负{d['neg_count']} -> {d['decision']} [{d['rule']}]")
    print("== 判定依据（逐条意见） ==")
    for o in opinions:
        print(f"  {o['run_id']} {o['feedback_id']}: 「{o['opinion']}」 极性{o['polarity']} "
              f"强度{o['intensity']} 持有者={o['holder']} 来源={o['source']}")


def cmd_evaluate(args):
    lex = Lexicon(args.data)
    results = [extract_feedback(fb, lex) for fb in _load_feedbacks(args.data)]
    metrics = evaluate(results, load_gold(args.data))
    _write_json(os.path.join(args.out, "evaluation.json"), metrics)
    p = metrics["pairing"]
    print(f"目标配对: P={p['precision']:.2%} R={p['recall']:.2%} F1={p['f1']:.2%}")
    print(f"极性判定准确率: {metrics['polarity_accuracy']:.2%}")
    for m in metrics["mismatches"]:
        print(f"不一致: {m['feedback_id']} {m['kind']} {m['detail']}")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="recycle_tool", description="建材再利用反馈观点抽取工具（离线）")
    ap.add_argument("--data", default="data", help="数据目录")
    ap.add_argument("--db", default="store/opinions.db", help="SQLite 存储路径")
    ap.add_argument("--out", default="output", help="结果输出目录")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", help="抽取+汇总+入库+评估")
    hp = sub.add_parser("history", help="按构件类别回看历史判定依据")
    hp.add_argument("--category", required=True)
    sub.add_parser("evaluate", help="仅以人工标注基准核对准确率")
    args = ap.parse_args(argv)
    {"run": cmd_run, "history": cmd_history, "evaluate": cmd_evaluate}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
