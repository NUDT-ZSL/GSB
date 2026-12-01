"""通用工具：文件指纹、确定性输出、时间解析。"""

import csv
import hashlib
import json
from datetime import datetime


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def fingerprint(path):
    """文件版本指纹：sha256 前 12 位十六进制。"""
    return sha256_file(path)[:12]


def round6(x):
    return round(float(x), 6)


def fmt(x):
    return f"{float(x):.6f}"


def write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(header)
        for row in rows:
            w.writerow(row)


def dump_json(path, obj):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=2, sort_keys=True, ensure_ascii=False)
        fh.write("\n")


def load_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def parse_ts(s):
    return datetime.fromisoformat(s.strip())


def read_csv_dicts(path):
    with open(path, "r", newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))
