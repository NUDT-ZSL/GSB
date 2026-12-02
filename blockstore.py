"""分块压缩存储内核。

布局（store_dir 下）：
  blocks/blk_0000.bin ...   每块独立压缩后的字节
  meta.json                 块元数据 + 块内键偏移索引（不读块内容即可列出）
  ledger.jsonl              每次随机回读的访问账目（追加）
"""

import json
import os
import zlib


def _zlib_compress(data):
    return zlib.compress(data, 9)


def _identity(data):
    return bytes(data)


CODECS = {
    "zlib": (_zlib_compress, zlib.decompress),
    "raw": (_identity, _identity),
}

META_FILE = "meta.json"
LEDGER_FILE = "ledger.jsonl"


def build_store(records, cfg, store_dir):
    """按 (温区, 时间窗口) 分组、按固定字节上限打包成块并独立压缩。

    同一块内报警与遥测按样本原顺序共存。返回写出的元数据 dict。
    """
    from samplegen import record_key, serialize_record

    window = cfg["window_seconds"]
    max_bytes = cfg["block_max_bytes"]
    codec = cfg["codec"]
    if codec not in CODECS:
        raise ValueError("unknown codec: %s" % codec)
    compress = CODECS[codec][0]

    groups = {}
    for rec in records:
        gkey = (rec["zone"], rec["ts"] // window)
        groups.setdefault(gkey, []).append(rec)

    blocks_dir = os.path.join(store_dir, "blocks")
    os.makedirs(blocks_dir, exist_ok=True)
    for stale in os.listdir(blocks_dir):
        os.remove(os.path.join(blocks_dir, stale))

    blocks = []
    seq = 0
    for (zone, win), group in groups.items():
        lines = [serialize_record(rec) for rec in group]
        pos = 0
        while pos < len(lines):
            payload = b""
            index = {}
            count = 0
            while pos < len(lines):
                line = lines[pos]
                if count > 0 and len(payload) + len(line) + 1 > max_bytes:
                    break
                index[record_key(group[pos])] = [len(payload), len(line)]
                payload += line + b"\n"
                count += 1
                pos += 1
            block_id = "blk_%04d" % seq
            blob = compress(payload)
            fname = "blocks/%s.bin" % block_id
            with open(os.path.join(store_dir, fname), "wb") as fh:
                fh.write(blob)
            blocks.append({
                "block_id": block_id,
                "zone": zone,
                "window_index": win,
                "codec": codec,
                "compressed_size": len(blob),
                "uncompressed_size": len(payload),
                "record_count": count,
                "file": fname,
                "index": index,
            })
            seq += 1

    meta = {"version": 1, "block_max_bytes": max_bytes, "blocks": blocks}
    with open(os.path.join(store_dir, META_FILE), "w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=1, sort_keys=True)
    ledger = os.path.join(store_dir, LEDGER_FILE)
    if os.path.exists(ledger):
        os.remove(ledger)
    return meta


def load_meta(store_dir):
    with open(os.path.join(store_dir, META_FILE), encoding="utf-8") as fh:
        return json.load(fh)


def list_blocks(store_dir):
    """只读 meta.json 列出块元数据，不触碰任何块内容文件。"""
    meta = load_meta(store_dir)
    return [
        {k: b[k] for k in (
            "block_id", "zone", "window_index", "codec",
            "compressed_size", "uncompressed_size", "record_count")}
        for b in meta["blocks"]
    ]


def _find_key(meta, key):
    for blk in meta["blocks"]:
        if key in blk["index"]:
            return blk, blk["index"][key]
    return None, None


def full_scan(store_dir):
    """独立的全量解压顺序扫描：按块序解压，按换行切分遍历记录。

    不使用块内索引偏移，作为随机回读的逐条比对基准。
    单块解码失败时跳过该块并在扫描账目中记录错误，不中断整体扫描。
    返回 ({key: record}, 每块扫描账目)。
    """
    meta = load_meta(store_dir)
    out = {}
    scan_stats = []
    for blk in meta["blocks"]:
        path = os.path.join(store_dir, blk["file"])
        with open(path, "rb") as fh:
            blob = fh.read()
        try:
            decompress = CODECS[blk["codec"]][1]
            payload = decompress(blob)
        except Exception as exc:
            scan_stats.append({
                "block_id": blk["block_id"],
                "compressed_bytes": len(blob),
                "decompressed_bytes": 0,
                "error": "%s: %s" % (type(exc).__name__, exc),
            })
            continue
        for line in payload.split(b"\n"):
            if not line:
                continue
            rec = json.loads(line.decode("utf-8"))
            key = "%s@%d" % (rec["point"], rec["ts"])
            out.setdefault(key, rec)
        scan_stats.append({
            "block_id": blk["block_id"],
            "compressed_bytes": len(blob),
            "decompressed_bytes": len(payload),
        })
    return out, scan_stats


def _append_ledger(store_dir, entry):
    with open(os.path.join(store_dir, LEDGER_FILE), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")


def random_read(store_dir, point, ts, compare=True):
    """按测点号与整数时间戳随机回读单条记录，只解压目标块。

    返回访问账目 dict；解码失败或索引越界时回退到全量扫描并标记。
    """
    from samplegen import record_key

    key = "%s@%d" % (point, ts)
    meta = load_meta(store_dir)
    blk, loc = _find_key(meta, key)
    entry = {
        "request_key": key,
        "block_id": None,
        "offset": None,
        "length": None,
        "compressed_bytes_read": 0,
        "decompressed_bytes": 0,
        "fallback": False,
        "error": None,
        "record": None,
        "match_full_scan": None,
    }
    if blk is None:
        entry["error"] = "key_not_in_index"
    else:
        entry["block_id"] = blk["block_id"]
        entry["offset"], entry["length"] = loc
        try:
            path = os.path.join(store_dir, blk["file"])
            with open(path, "rb") as fh:
                blob = fh.read()
            entry["compressed_bytes_read"] = len(blob)
            if blk["codec"] not in CODECS:
                raise ValueError("unknown codec: %s" % blk["codec"])
            payload = CODECS[blk["codec"]][1](blob)
            entry["decompressed_bytes"] = len(payload)
            offset, length = loc
            if offset < 0 or length <= 0 or offset + length > len(payload):
                raise IndexError(
                    "index range [%d, %d) exceeds decompressed block length %d"
                    % (offset, offset + length, len(payload)))
            raw = payload[offset:offset + length]
            entry["record"] = json.loads(raw.decode("utf-8"))
            got = record_key(entry["record"])
            if got != key:
                raise ValueError("key mismatch: index cut yielded %s" % got)
        except Exception as exc:  # 解码失败 / 偏移越界 / 键不符 -> 回退
            entry["error"] = "%s: %s" % (type(exc).__name__, exc)

    if entry["error"] is not None:
        entry["fallback"] = True
        ref, stats = full_scan(store_dir)
        entry["record"] = ref.get(key)
        entry["fallback_source"] = "full_scan"
        if entry["record"] is None:
            entry["error"] += "; key absent in full scan too"
            bad = [s["block_id"] for s in stats if s.get("error")]
            if bad:
                entry["fallback_note"] = (
                    "随机路径失败，且全量扫描同样无法解码受损块 %s，该键无法恢复"
                    % bad)
            else:
                entry["fallback_note"] = (
                    "键不在任何块索引中，全量扫描亦未找到，样本中本就不存在该键")
        else:
            entry["fallback_note"] = (
                "随机路径失败(%s)，回退结果取自全量解压顺序扫描；"
                "差异在于随机路径无结果而扫描路径给出了记录" % entry["error"])

    if compare and entry["record"] is not None:
        ref, _ = full_scan(store_dir)
        entry["match_full_scan"] = (ref.get(key) == entry["record"])

    _append_ledger(store_dir, entry)
    return entry


def verify_all(store_dir):
    """随机路径 vs 全量扫描逐条对照，返回 (mismatches, checked)。"""
    meta = load_meta(store_dir)
    ref, _ = full_scan(store_dir)
    keys = []
    for blk in meta["blocks"]:
        keys.extend(blk["index"].keys())
    mismatches = []
    for key in keys:
        point, ts = key.rsplit("@", 1)
        entry = random_read(store_dir, point, int(ts), compare=False)
        if entry["record"] != ref.get(key):
            mismatches.append(key)
    return mismatches, len(keys)
