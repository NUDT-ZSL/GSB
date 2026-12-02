"""验收自检：手算索引偏移、字节核算、混合块边界、损坏块回退、确定性复跑。

运行：python3 selfcheck.py
全部通过时退出码 0。
"""

import hashlib
import json
import os
import shutil
import tempfile

import blockstore
import samplegen
from main import load_cfg, SAMPLES_FILE

CHECKS = []


def check(name):
    def deco(fn):
        CHECKS.append((name, fn))
        return fn
    return deco


def _dir_digest(path):
    h = hashlib.sha256()
    for root, dirs, files in sorted(os.walk(path)):
        dirs.sort()
        for f in sorted(files):
            if f == blockstore.LEDGER_FILE:
                continue
            fp = os.path.join(root, f)
            h.update(os.path.relpath(fp, path).encode())
            with open(fp, "rb") as fh:
                h.update(fh.read())
    return h.hexdigest()


@check("固定种子重复运行产出完全相同的块布局与索引")
def _(cfg, tmp):
    records = samplegen.generate_samples(cfg)
    d1 = os.path.join(tmp, "run1")
    d2 = os.path.join(tmp, "run2")
    for d in (d1, d2):
        os.makedirs(d)
        samplegen.write_samples(records, os.path.join(d, SAMPLES_FILE))
        blockstore.build_store(records, cfg, d)
    assert _dir_digest(d1) == _dir_digest(d2), "两次建库摘要不一致"


@check("手算索引偏移与块内实际记录位置一致")
def _(cfg, tmp):
    store = os.path.join(tmp, "store")
    _build(cfg, store)
    meta = blockstore.load_meta(store)
    for blk in meta["blocks"]:
        with open(os.path.join(store, blk["file"]), "rb") as fh:
            payload = blockstore.CODECS[blk["codec"]][1](fh.read())
        # 手算：逐行累计 行长+1(换行) 得到期望偏移
        expected = {}
        off = 0
        for line in payload.split(b"\n"):
            if not line:
                continue
            rec = json.loads(line.decode("utf-8"))
            expected[samplegen.record_key(rec)] = [off, len(line)]
            off += len(line) + 1
        assert expected == blk["index"], "%s 索引与手算不符" % blk["block_id"]


@check("块压缩/解压长度与元数据及实际读入一致")
def _(cfg, tmp):
    store = os.path.join(tmp, "store")
    _build(cfg, store)
    meta = blockstore.load_meta(store)
    for blk in meta["blocks"]:
        path = os.path.join(store, blk["file"])
        size = os.path.getsize(path)
        assert size == blk["compressed_size"], "%s 压缩长度不符" % blk["block_id"]
        with open(path, "rb") as fh:
            payload = blockstore.CODECS[blk["codec"]][1](fh.read())
        assert len(payload) == blk["uncompressed_size"], "%s 解压长度不符" % blk["block_id"]
        # 随机回读账目核算
        key = next(iter(blk["index"]))
        point, ts = key.rsplit("@", 1)
        entry = blockstore.random_read(store, point, int(ts))
        assert entry["compressed_bytes_read"] == blk["compressed_size"]
        assert entry["decompressed_bytes"] == blk["uncompressed_size"]
        assert not entry["fallback"] and entry["match_full_scan"] is True


@check("报警与遥测混合块内按键检索不串取相邻记录")
def _(cfg, tmp):
    store = os.path.join(tmp, "store")
    _build(cfg, store)
    meta = blockstore.load_meta(store)
    ref, _ = blockstore.full_scan(store)
    mixed = 0
    for blk in meta["blocks"]:
        types = {ref[k]["type"] for k in blk["index"]}
        if len(types) < 2:
            continue
        mixed += 1
        for key in blk["index"]:
            point, ts = key.rsplit("@", 1)
            entry = blockstore.random_read(store, point, int(ts))
            rec = entry["record"]
            assert samplegen.record_key(rec) == key, "串取到相邻记录: %s" % key
            assert rec == ref[key], "与全量扫描基准不一致: %s" % key
    assert mixed > 0, "样本中不存在报警/遥测混合块"


@check("嵌入分隔字段样本的偏移切分不吞并相邻记录尾部")
def _(cfg, tmp):
    store = os.path.join(tmp, "store")
    _build(cfg, store)
    meta = blockstore.load_meta(store)
    found = 0
    for blk in meta["blocks"]:
        with open(os.path.join(store, blk["file"]), "rb") as fh:
            payload = blockstore.CODECS[blk["codec"]][1](fh.read())
        for key, (off, length) in blk["index"].items():
            raw = payload[off:off + length]
            rec = json.loads(raw.decode("utf-8"))
            if "\n" not in rec.get("msg", "") and "|" not in rec.get("msg", ""):
                continue
            found += 1
            # 切出的原始字节必须与该记录独立序列化结果逐字节相等
            assert raw == samplegen.serialize_record(rec), "切分边界错误: %s" % key
            # 下一条记录首字节必须仍是记录起点（紧随一个换行符）
            nxt = off + length
            assert payload[nxt:nxt + 1] in (b"\n", b""), "吞并相邻记录: %s" % key
    assert found > 0, "样本中缺少嵌入分隔字段的报警记录"


@check("损坏块/未知编码/索引越界均报告块与请求并回退全量扫描")
def _(cfg, tmp):
    store = os.path.join(tmp, "store")
    _build(cfg, store)
    meta = blockstore.load_meta(store)
    ref, _ = blockstore.full_scan(store)
    blk = meta["blocks"][0]
    key = next(iter(blk["index"]))
    point, ts = key.rsplit("@", 1)
    ts = int(ts)

    # a) 块内容损坏 -> 解压失败
    bad = os.path.join(tmp, "corrupt_a")
    shutil.copytree(store, bad)
    with open(os.path.join(bad, blk["file"]), "wb") as fh:
        fh.write(b"\xff\xfe garbage not zlib")
    e = blockstore.random_read(bad, point, ts)
    assert e["fallback"] and e["block_id"] == blk["block_id"]
    assert e["request_key"] == key, "未报告具体请求键"
    # 同一物理块受损，全量扫描亦无法恢复 -> 账目须说明差异
    assert e["record"] is None and "fallback_note" in e
    assert blk["block_id"] in e["fallback_note"]

    # b) 未知压缩编码
    bad = os.path.join(tmp, "corrupt_b")
    shutil.copytree(store, bad)
    m = blockstore.load_meta(bad)
    m["blocks"][0]["codec"] = "lz77-alien"
    with open(os.path.join(bad, blockstore.META_FILE), "w", encoding="utf-8") as fh:
        json.dump(m, fh, ensure_ascii=False)
    e = blockstore.random_read(bad, point, ts)
    assert e["fallback"] and "unknown codec" in e["error"]
    assert e["record"] is None and "fallback_note" in e

    # c) 索引偏移+长度超出解压后块长 -> 扫描不依赖索引，可恢复
    bad = os.path.join(tmp, "corrupt_c")
    shutil.copytree(store, bad)
    m = blockstore.load_meta(bad)
    m["blocks"][0]["index"][key] = [blk["uncompressed_size"], 16]
    with open(os.path.join(bad, blockstore.META_FILE), "w", encoding="utf-8") as fh:
        json.dump(m, fh, ensure_ascii=False)
    e = blockstore.random_read(bad, point, ts)
    assert e["fallback"] and "IndexError" in e["error"]
    assert e["record"] == ref[key], "回退结果与全量扫描基准不一致"
    assert e["match_full_scan"] is True


@check("全量扫描逐条核对全部随机回读，无不一致键")
def _(cfg, tmp):
    store = os.path.join(tmp, "store")
    _build(cfg, store)
    mismatches, checked = blockstore.verify_all(store)
    assert checked > 0 and not mismatches, "不一致键: %s" % mismatches


@check("访问账目持久化为可回看记录且字段齐全")
def _(cfg, tmp):
    store = os.path.join(tmp, "store")
    _build(cfg, store)
    meta = blockstore.load_meta(store)
    key = next(iter(meta["blocks"][0]["index"]))
    point, ts = key.rsplit("@", 1)
    blockstore.random_read(store, point, int(ts))
    ledger = os.path.join(store, blockstore.LEDGER_FILE)
    assert os.path.exists(ledger)
    with open(ledger, encoding="utf-8") as fh:
        lines = [json.loads(x) for x in fh if x.strip()]
    assert lines, "账目为空"
    need = {"request_key", "block_id", "offset", "length",
            "compressed_bytes_read", "decompressed_bytes",
            "fallback", "match_full_scan"}
    for entry in lines:
        assert need <= set(entry), "账目缺字段: %s" % (need - set(entry))


def _build(cfg, store):
    os.makedirs(store, exist_ok=True)
    records = samplegen.generate_samples(cfg)
    samplegen.write_samples(records, os.path.join(store, SAMPLES_FILE))
    blockstore.build_store(records, cfg, store)


def main():
    cfg = load_cfg()
    tmp = tempfile.mkdtemp(prefix="kilnstore_selfcheck_")
    failed = 0
    try:
        for name, fn in CHECKS:
            try:
                fn(cfg, tmp)
                print("PASS  %s" % name)
            except Exception as exc:
                failed += 1
                print("FAIL  %s -> %s: %s" % (name, type(exc).__name__, exc))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("自检: %d 项, 失败 %d" % (len(CHECKS), failed))
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
