#!/usr/bin/env python3
"""Deterministic court-stream corpus and boundary samples.

The generator only creates byte streams.  The independent whole-read reference
is produced separately by tools/court_reference.py, so acceptance compares the
C++ kernel against an oracle rather than against generator expectations.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
from pathlib import Path


def jstr(value: str, ensure_ascii: bool = False) -> str:
    return json.dumps(value, ensure_ascii=ensure_ascii)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_bytes(path: Path, payload: bytes) -> dict[str, object]:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return {"path": str(path), "bytes": path.stat().st_size,
            "sha256": sha256_file(path)}


def build_edge_stream() -> bytes:
    long_text = ("庭审高峰时段速记终端按小块推送带说话轮次标识的增量修订消息。"
                 "多层反斜杠、Unicode 转义、跨块多字节字符与超长文本必须保持归属。"
                 "法庭调查、举证质证、法庭辩论和最后陈述依次记录，书记员依据采信结论入库。") * 120
    edge_objects = [
        r'''{"message_id":"EDGE-0001","turn_id":"r-edge-1",'''
        r'''"speaker_name":"张\\u4e09",'''
        r'''"unicode_name":"\u738b\u4e94",'''
        r'''"layered_name":"\\\\u56db\\u4e94",'''
        r'''"mixed_name":"欧阳\u5cf0-\u6d4b\u8bd5",'''
        r'''"utterance":"开庭，核对当事人身份。",'''
        r'''"emoji":"法官👨‍⚖️✓庭",'''
        r'''"timestamp":1733800000.125,"time_exp":1.7338e9,'''
        r'''"time_neg_exp":-0.5E+2,"integer_big":123456789012345678901234567890,'''
        r'''"active":true,"nothing":null,'''
        r'''"empty_meta":{},'''
        r'''"nested":{"court":"最高人民法院","location":{"city":"北京","code":100000},'''
        r'''"tags":["民事","庭审",3.5,true]},'''
        r'''"long_text":"''' + long_text + r'''"}''',
        r'''{"message_id":"EDGE-0002","turn_id":"r-bad-numbers",'''
        r'''"bad_exp_missing":1e,"bad_exp_sign":2E+,"bad_fraction":1.,'''
        r'''"leading_zero":012,"leading_zero_negative":-007,'''
        r'''"trailing_letters":123abc,"trailing_exp":1e3x,"trailing_dot":1.2.3,'''
        r'''"valid_zero":0,"valid_negative_zero":-0.0,'''
        r'''"valid_exp_lower":12.34e-2,"valid_exponent_sign":6.022E+23}''',
        r'''{"message_id":"EDGE-0003a","turn_id":"r-duplicate-time",'''
        r'''"speaker_name":"证人甲","timestamp":1000.5,"revision":1}''',
        r'''{"message_id":"EDGE-0003b","turn_id":"r-duplicate-time",'''
        r'''"speaker_name":"证人甲","timestamp":2000.25e0,"revision":2}''',
        r'''{"message_id":"EDGE-0004","turn_id":"r-empty-nested",'''
        r'''"empty_a":{},"empty_b":{"child":{}},"normal":"ok"}''',
        r'''{}''',
    ]
    return "".join(edge_objects).encode("utf-8")


def build_truncated_samples(root: Path) -> dict[str, dict[str, object]]:
    samples: dict[str, dict[str, object]] = {}
    base = root / "truncated"
    samples["escape"] = write_bytes(
        base / "trunc-escape.stream",
        b'{"message_id":"TRUNC-ESC","turn_id":"trunc-esc",'
        b'"speaker_name":"\xe5\xbc\xa0\\u4e',
    )
    samples["number"] = write_bytes(
        base / "trunc-number.stream",
        b'{"message_id":"TRUNC-NUM","turn_id":"trunc-num",'
        b'"timestamp":123e',
    )
    samples["utf8"] = write_bytes(
        base / "trunc-utf8.stream",
        b'{"message_id":"TRUNC-UTF8","turn_id":"trunc-utf8",'
        b'"text":"\xe4\xb8',
    )
    return samples


def build_resend_cap_stream(path: Path, message_count: int = 1000) -> dict[str, object]:
    parts: list[str] = []
    for index in range(message_count):
        parts.append(
            '{"message_id":"CAP-%05d","i":%d,"empty":{}}' % (index + 1, index)
        )
    return write_bytes(path, "".join(parts).encode("utf-8"))


def build_large_stream(path: Path, target_bytes: int, seed: int) -> dict[str, object]:
    rng = random.Random(seed)
    phrases = [
        "法庭调查阶段，公诉人宣读起诉书，被告人进行陈述。",
        "质证期间，书记员逐字记录证据名称、来源和质证意见。",
        "辩论阶段，控辩双方围绕事实认定、法律适用和量刑展开。",
        "最后陈述后，审判长宣布休庭，合议庭进行评议。",
        "速记终端在高峰期按小块推送轮次标识、说话人姓名和时刻修订。",
    ]
    speaker_roots = ["审判长", "审判员", "书记员", "公诉人", "辩护人", "被告人", "证人"]
    number_tokens = [
        "1733800000", "1733800000.125", "1.7338e9", "1.7338E+09",
        "-0.5E+2", "12.34e-2", "6.022E+23", "0", "-0.0", "9876543210.56789",
    ]
    bad_tokens = [
        ('"bad_exp":1e', "exponent_missing_digits"),
        ('"bad_sign":2E+', "exponent_missing_digits"),
        ('"bad_leading":012', "leading_zero"),
        ('"bad_negative_leading":-007', "leading_zero"),
        ('"bad_trailing":123abc', "trailing_non_separator"),
        ('"bad_exp_trailing":1e3x', "trailing_non_separator"),
        ('"bad_fraction":1.', "invalid_fraction"),
    ]
    written = 0
    objects = 0
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        while written < target_bytes:
            index = objects
            speaker = speaker_roots[index % len(speaker_roots)]
            if index % 3 == 0:
                speaker += "-" + "".join(rng.choice("甲乙丙丁戊己庚辛壬癸")
                                         for _ in range(8))
            escaped_tail = "\\u%04x" % (0x4e00 + (index % 200))
            if index % 5 == 0:
                speaker_source = jstr(speaker + escaped_tail, ensure_ascii=False)
            elif index % 7 == 0:
                speaker_source = json.dumps(speaker + chr(0x4e00 + index % 100),
                                             ensure_ascii=True)
            else:
                speaker_source = jstr(speaker, ensure_ascii=False)

            phrase = phrases[index % len(phrases)]
            padding = (phrase * (6 + index % 4)).encode("utf-8")
            timestamp = number_tokens[index % len(number_tokens)]
            turn_id = "T-%06d" % (index % 25000)
            record = (
                '{"message_id":"L%08d","turn_id":%s,"seq":%d,'
                '"speaker_name":%s,"text":%s,'
                '"timestamp":%s,"duration":%d.%03d,'
                '"confidence":%.6f,"active":%s,'
                '"meta":{"room":%d,"revision":%d,"reviewed":true,'
                '"tags":["民事","庭审",%d,"%s"]},'
                % (
                    index + 1,
                    jstr(turn_id),
                    index,
                    speaker_source,
                    jstr("".join(rng.choice(phrases) for _ in range(2)) +
                         "超长记录填充：" + phrase * 3, ensure_ascii=False),
                    timestamp,
                    1000 + index % 5000,
                    index % 1000,
                    0.80 + rng.random() * 0.199,
                    "true" if index % 13 else "false",
                    index % 32,
                    index % 9,
                    index % 1000,
                    "证据-%d" % (index % 500),
                )
            )
            if index % 337 == 0:
                bad_fragment, _ = bad_tokens[(index // 337) % len(bad_tokens)]
                record += bad_fragment + ","
            if index % 1000 == 999:
                record += '"empty":{},'
            if index % 5000 == 4999:
                record += '"very_long_text":%s,' % jstr(
                    "超长篇庭审文本：" + "质证与记录细节" * 3000,
                    ensure_ascii=False)
            record = record.rstrip(",") + "}"
            payload = record.encode("utf-8")
            handle.write(payload)
            written += len(payload)
            objects += 1
    return write_bytes(path, b"") if False else {
        "path": str(path), "bytes": path.stat().st_size,
        "objects": objects, "sha256": sha256_file(path),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default="build/corpus")
    parser.add_argument("--seed", type=int, default=20261210)
    parser.add_argument("--large-mib", type=int, default=50)
    parser.add_argument("--large150-mib", type=int, default=150)
    parser.add_argument("--quick", action="store_true",
                        help="generate small performance smoke corpus only")
    args = parser.parse_args()

    root = Path(args.root)
    root.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, object] = {"seed": args.seed, "files": {}}
    files = manifest["files"]  # type: ignore[assignment]
    assert isinstance(files, dict)

    edge_path = root / "court-edge.stream"
    files["edge"] = write_bytes(edge_path, build_edge_stream())
    files["truncated"] = build_truncated_samples(root)
    files["resend_cap_1000"] = build_resend_cap_stream(
        root / "court-resend-cap-1000.stream")

    if args.quick:
        files["large_50mb"] = build_large_stream(
            root / "court-large-smoke.stream", 2 * 1024 * 1024, args.seed)
    else:
        files["large_50mb"] = build_large_stream(
            root / "court-50mb.stream", args.large_mib * 1024 * 1024, args.seed)
        files["large_150mb"] = build_large_stream(
            root / "court-150mb.stream", args.large150_mib * 1024 * 1024,
            args.seed + 1)

    manifest_path = root / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
    print(json.dumps({"manifest": str(manifest_path),
                      "files": {k: (v.get("bytes") if isinstance(v, dict) else v)
                                for k, v in files.items()}},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
