"""独立基准脚本：忽略终端批次结构，仅按去重键逐事件去重直算。

不依赖同步引擎模块，直接读取样本文件：
- 跳过非法批次声明（缺字段 / 重复声明 / 范围倒置）与缺字段事件；
- 仅纳入受理批次声明范围内的事件（与入口隔离规则一致）；
- 按事件流顺序逐事件去重（去重键 = 终端标识 + 事件序号，首见取值），
  直接累计到 (站点, 物资编码) 分组。
"""
import argparse
import json
from pathlib import Path

EVENT_FIELDS = ("terminal_id", "event_seq", "site", "material",
                "quantity", "local_time", "batch_id")
DECL_FIELDS = ("batch_id", "terminal_id", "seq_start", "seq_end")


def accepted_declarations(decls):
    accepted, seen_ids = {}, set()
    for raw in decls:
        if any(f not in raw or raw[f] is None for f in DECL_FIELDS):
            bid = raw.get("batch_id")
            if bid is not None:
                seen_ids.add(bid)
            continue
        bid = raw["batch_id"]
        if bid in seen_ids:
            continue
        seen_ids.add(bid)
        if raw["seq_start"] > raw["seq_end"]:
            continue
        accepted.setdefault(bid, raw)
    return accepted


def compute(events, decls):
    """返回 {(站点, 物资编码): [交接数量和, 事件计数]}。"""
    accepted = accepted_declarations(decls)
    seen, agg = set(), {}
    for e in events:
        if any(f not in e or e[f] is None for f in EVENT_FIELDS):
            continue
        decl = accepted.get(e["batch_id"])
        if decl is None:
            continue
        if not (decl["seq_start"] <= e["event_seq"] <= decl["seq_end"]):
            continue
        key = (e["terminal_id"], e["event_seq"])
        if key in seen:
            continue
        seen.add(key)
        group = (e["site"], e["material"])
        cell = agg.setdefault(group, [0, 0])
        cell[0] += e["quantity"]
        cell[1] += 1
    return agg


def load_samples(sample_dir, with_append=False):
    root = Path(sample_dir)
    events = json.loads((root / "events.json").read_text(encoding="utf-8"))
    decls = json.loads((root / "batches.json").read_text(encoding="utf-8"))
    if with_append:
        events += json.loads(
            (root / "append_events.json").read_text(encoding="utf-8"))
        appended = json.loads(
            (root / "append_batches.json").read_text(encoding="utf-8"))
        replaced = {d["batch_id"] for d in appended if "batch_id" in d}
        decls = [d for d in decls if d.get("batch_id") not in replaced] + appended
    return events, decls


def main():
    parser = argparse.ArgumentParser(description="逐事件去重直算独立基准")
    parser.add_argument("--samples", default="samples")
    parser.add_argument("--with-append", action="store_true",
                        help="并入追加事件流与变更后的批次声明")
    args = parser.parse_args()
    events, decls = load_samples(args.samples, args.with_append)
    agg = compute(events, decls)
    total = 0
    print("独立基准（逐事件去重直算，忽略终端批次结构）")
    for (site, material), (qty, cnt) in sorted(agg.items()):
        total += qty
        print(f"  {site} / {material}: 数量={qty} 事件数={cnt}")
    print(f"  合计: 数量={total} 分组数={len(agg)}")


if __name__ == "__main__":
    main()
