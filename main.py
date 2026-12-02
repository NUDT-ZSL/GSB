"""程序入口：样本生成 / 建库 / 块元数据列表 / 随机回读 / 全量扫描 / 逐条比对。

用法示例：
  python3 main.py generate            # 生成样本并建块存储（data/）
  python3 main.py meta                # 不读块内容，列出块元数据
  python3 main.py read Z1-熔化部-P00 1764500123
  python3 main.py scan                # 全量解压顺序扫描（独立基准路径）
  python3 main.py verify              # 随机回读 vs 全量扫描逐条对照
"""

import argparse
import json
import os
import sys

import blockstore
import samplegen

CONFIG_FILE = "config.json"
SAMPLES_FILE = "samples.jsonl"


def load_cfg(path=CONFIG_FILE):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def cmd_generate(cfg):
    store_dir = cfg["data_dir"]
    os.makedirs(store_dir, exist_ok=True)
    records = samplegen.generate_samples(cfg)
    samplegen.write_samples(records, os.path.join(store_dir, SAMPLES_FILE))
    meta = blockstore.build_store(records, cfg, store_dir)
    n_alarm = sum(1 for r in records if r["type"] == "alarm")
    print("样本记录: %d (报警 %d / 遥测 %d)" % (len(records), n_alarm, len(records) - n_alarm))
    print("数据块: %d -> %s/" % (len(meta["blocks"]), store_dir))
    for blk in meta["blocks"]:
        print("  %s zone=%s win=%d codec=%s 压缩=%dB 解压=%dB 记录=%d" % (
            blk["block_id"], blk["zone"], blk["window_index"], blk["codec"],
            blk["compressed_size"], blk["uncompressed_size"], blk["record_count"]))


def cmd_meta(cfg):
    for blk in blockstore.list_blocks(cfg["data_dir"]):
        print(json.dumps(blk, ensure_ascii=False, sort_keys=True))


def cmd_read(cfg, point, ts):
    entry = blockstore.random_read(cfg["data_dir"], point, ts)
    print("请求键: %s" % entry["request_key"])
    print("命中块: %s 偏移=%s 长度=%s" % (entry["block_id"], entry["offset"], entry["length"]))
    print("读入压缩字节: %d  解压字节: %d" % (
        entry["compressed_bytes_read"], entry["decompressed_bytes"]))
    if entry["fallback"]:
        print("回退: 是 (%s)，结果取自全量解压顺序扫描" % entry["error"])
    else:
        print("回退: 否")
    print("与全量扫描一致: %s" % entry["match_full_scan"])
    print("记录: %s" % json.dumps(entry["record"], ensure_ascii=False, sort_keys=True))


def cmd_scan(cfg):
    ref, stats = blockstore.full_scan(cfg["data_dir"])
    total_c = sum(s["compressed_bytes"] for s in stats)
    total_d = sum(s["decompressed_bytes"] for s in stats)
    print("全量扫描: %d 块, %d 条记录, 压缩读入=%dB, 解压=%dB" % (
        len(stats), len(ref), total_c, total_d))


def cmd_verify(cfg):
    mismatches, checked = blockstore.verify_all(cfg["data_dir"])
    print("逐条比对: %d 键, 不一致 %d" % (checked, len(mismatches)))
    for key in mismatches:
        print("  不一致键: %s" % key)
    sys.exit(1 if mismatches else 0)


def main(argv=None):
    parser = argparse.ArgumentParser(description="玻璃熔窑遥测/报警分块压缩存储内核")
    parser.add_argument("--config", default=CONFIG_FILE)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("generate")
    sub.add_parser("meta")
    p_read = sub.add_parser("read")
    p_read.add_argument("point")
    p_read.add_argument("ts", type=int)
    sub.add_parser("scan")
    sub.add_parser("verify")
    args = parser.parse_args(argv)

    cfg = load_cfg(args.config)
    if args.cmd == "generate":
        cmd_generate(cfg)
    elif args.cmd == "meta":
        cmd_meta(cfg)
    elif args.cmd == "read":
        cmd_read(cfg, args.point, args.ts)
    elif args.cmd == "scan":
        cmd_scan(cfg)
    elif args.cmd == "verify":
        cmd_verify(cfg)


if __name__ == "__main__":
    main()
