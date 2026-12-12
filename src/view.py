"""分析员复核视图（离线 CLI）。

用法：
  python3 -m src.view --subitem 空调通风
  python3 -m src.view --subitem 空调通风 --lexicon v1 --extension v1
  python3 -m src.view --subitem 空调通风 --compare v1:v1 v2:v2
  python3 -m src.view --list
"""
import argparse
import json
import os

from src.pipeline import OUT_DIR, run_pipeline


def result_path(lex_ver, ext_ver, out_dir=OUT_DIR):
    return os.path.join(out_dir, f"result_{lex_ver}_{ext_ver}.jsonl")


def ensure_result(lex_ver, ext_ver):
    """取得指定版本组合的整批结果；不存在则离线现算并缓存。"""
    path = result_path(lex_ver, ext_ver)
    if not os.path.exists(path):
        run_pipeline(lex_ver=lex_ver, ext_ver=ext_ver)
    return path


def load_records(lex_ver, ext_ver):
    records = []
    with open(ensure_result(lex_ver, ext_ver), encoding="utf-8") as f:
        for line in f:
            records.append(json.loads(line))
    return records


def group_view(records):
    """{subitem: {"conditions": {cond: n}, "oov": n, "ambiguity": n, "total": n}}"""
    view = {}
    for rec in records:
        sub = rec["subitem"]
        grp = view.setdefault(sub, {"conditions": {}, "oov": 0, "ambiguity": 0, "total": 0})
        grp["conditions"][rec["cond"]] = grp["conditions"].get(rec["cond"], 0) + 1
        grp["oov"] += len(rec["oov"])
        grp["ambiguity"] += len(rec["ambiguity"])
        grp["total"] += 1
    return view


def render(subitem, lex_ver, ext_ver, records=None):
    if records is None:
        records = load_records(lex_ver, ext_ver)
    view = group_view(records)
    grp = view.get(subitem)
    lines = [f"分项口径：{subitem}  词表 {lex_ver} / 扩展声明 {ext_ver}"]
    if not grp:
        lines.append("  （无记录）")
        return "\n".join(lines), None
    lines.append(f"  记录总数：{grp['total']}  未登录用语：{grp['oov']}  歧义片段：{grp['ambiguity']}")
    for cond, n in sorted(grp["conditions"].items(), key=lambda kv: (-kv[1], kv[0])):
        lines.append(f"    {cond:<12} {n}")
    check = sum(grp["conditions"].values()) == grp["total"]
    lines.append(f"  合计校验：{'一致' if check else '不一致'}（{sum(grp['conditions'].values())}）")
    return "\n".join(lines), grp


def main():
    ap = argparse.ArgumentParser(description="楼宇能耗运行记录复核视图")
    ap.add_argument("--subitem", help="分项口径名，如 空调通风")
    ap.add_argument("--lexicon", default="v2", choices=["v1", "v2"])
    ap.add_argument("--extension", default="v2", choices=["v1", "v2"])
    ap.add_argument("--compare", nargs=2, metavar=("A", "B"),
                    help="对比两个版本组合，格式 lex:ext，如 v1:v1 v2:v2")
    ap.add_argument("--list", action="store_true", help="列出全部分项口径")
    args = ap.parse_args()

    if args.list:
        view = group_view(load_records(args.lexicon, args.extension))
        for sub, grp in sorted(view.items()):
            print(f"{sub:<10} 记录 {grp['total']:>6}  未登录 {grp['oov']:>5}  歧义 {grp['ambiguity']:>4}")
        return

    if not args.subitem:
        ap.error("需要 --subitem 或 --list")

    if args.compare:
        (lex_a, ext_a), (lex_b, ext_b) = (c.split(":") for c in args.compare)
        text_a, grp_a = render(args.subitem, lex_a, ext_a)
        text_b, grp_b = render(args.subitem, lex_b, ext_b)
        print(text_a)
        print(text_b)
        if grp_a and grp_b:
            print("  分组条数变化：")
            conds = set(grp_a["conditions"]) | set(grp_b["conditions"])
            for cond in sorted(conds):
                na = grp_a["conditions"].get(cond, 0)
                nb = grp_b["conditions"].get(cond, 0)
                mark = "" if na == nb else f"  （{na} -> {nb}）"
                print(f"    {cond:<12} {na:>6} -> {nb:>6}{mark}")
        return

    text, _ = render(args.subitem, args.lexicon, args.extension)
    print(text)


if __name__ == "__main__":
    main()
