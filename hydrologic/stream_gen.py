"""固定整数种子的观测报文字节流生成器。

生成的字节流是“多个顶层观测 JSON 对象首尾拼接（允许空白分隔）”的网关报文，
刻意覆盖任务要求的全部情形：

- 多顶层对象、嵌套对象/数组、空对象/空数组；
- 同一对象内重复键（含顶层 ``water_level`` 连续三次）；
- 化验项名的原始 UTF-8、``\\uXXXX`` 转义、二者混用三种写法指向同一解码名；
- 键名/值中的转义序列、指数形式数值、大整数；
- 超过声明深度上限的注入对象（生成端记录起始与违规开括号偏移）。

生成器在发射时记录每个顶层对象与顶层键的真实字节区间，作为独立于
两个解析器的第三重真值。所有输出只依赖固定种子，不含时间戳/路径。
"""

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass, field
from typing import Any, Callable

from . import config
from .jsoncodec import quote_string


# ---------------------------------------------------------------------------
# 发射期规格标记
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class KeySpec:
    """键名规格；encoding: utf8=原始多字节，escape=全 \\u 转义，mix=混用。"""

    name: str
    encoding: str = "utf8"


@dataclass(frozen=True)
class RawTokenKey:
    """直接给定完整键 token 字节与其解码名（用于极端混合写法）。"""

    token: bytes
    name: str


@dataclass(frozen=True)
class Num:
    text: str  # 原始数字 token，如 "1.25e3"


@dataclass(frozen=True)
class Str:
    value: str
    ascii_escape: bool = False


@dataclass
class Obj:
    members: list[tuple[Any, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class Arr:
    items: list[Any] = field(default_factory=list)


def K(name: str, encoding: str = "utf8") -> KeySpec:
    return KeySpec(name, encoding)


# ---------------------------------------------------------------------------
# 字节发射器
# ---------------------------------------------------------------------------


def _quote_mixed(name: str) -> bytes:
    """把键名编码为“首个非 ASCII 字符原始 UTF-8，其余非 ASCII 用 \\u”的混用 token。"""
    out = bytearray(b'"')
    seen_non_ascii = False
    for ch in name:
        code = ord(ch)
        if ch == '"':
            out.extend(b'\\"')
        elif ch == "\\":
            out.extend(b"\\\\")
        elif ch == "\n":
            out.extend(b"\\n")
        elif ch == "\r":
            out.extend(b"\\r")
        elif ch == "\t":
            out.extend(b"\\t")
        elif code < 0x20:
            out.extend(f"\\u{code:04x}".encode("ascii"))
        elif code >= 0x80:
            if not seen_non_ascii:
                out.extend(ch.encode("utf-8"))
                seen_non_ascii = True
            else:
                if code > 0xFFFF:
                    reduced = code - 0x10000
                    high = 0xD800 + (reduced >> 10)
                    low = 0xDC00 + (reduced & 0x3FF)
                    out.extend(f"\\u{high:04x}\\u{low:04x}".encode("ascii"))
                else:
                    out.extend(f"\\u{code:04x}".encode("ascii"))
        else:
            out.append(code)
    out.append(0x22)
    return bytes(out)


class Emitter:
    def __init__(self, seed: int) -> None:
        self.buf = bytearray()
        self.rng = random.Random(seed)
        self.tops: list[dict[str, Any]] = []
        self._top_keys: list[dict[str, Any]] = []
        self._depth_violation: dict[str, Any] | None = None
        self._top_seq = 0

    def tell(self) -> int:
        return len(self.buf)

    def write(self, data: bytes) -> None:
        self.buf.extend(data)

    # -- 键 token ---------------------------------------------------------

    def emit_key(self, key: Any, owner_depth: int) -> dict[str, Any]:
        token_start = self.tell()
        if isinstance(key, RawTokenKey):
            token = key.token
            name = key.name
            encoding = "raw_token"
        elif isinstance(key, KeySpec):
            name = key.name
            encoding = key.encoding
            if key.encoding == "escape":
                token = quote_string(name, ascii_escape=True)
            elif key.encoding == "mix":
                token = _quote_mixed(name)
            else:
                token = quote_string(name, ascii_escape=False)
        elif isinstance(key, str):
            name = key
            encoding = "utf8"
            token = quote_string(name, ascii_escape=False)
        else:  # pragma: no cover
            raise TypeError(f"unsupported key spec: {type(key)!r}")
        self.write(token)
        token_end = self.tell()
        truth = {
            "name": name,
            "encoding": encoding,
            "token_start": token_start,
            "token_end": token_end,
            "content_start": token_start + 1,
            "content_end": token_end - 1,
            "owner_depth": owner_depth,
        }
        if owner_depth == 1:
            self._top_keys.append(truth)
        return truth

    # -- 值 ---------------------------------------------------------------

    def emit_value(self, value: Any, depth: int) -> int:
        """发射值，返回该子树达到的最大容器深度。"""
        if isinstance(value, Num):
            self.write(value.text.encode("ascii"))
            return depth
        if isinstance(value, Str):
            self.write(quote_string(value.value, ascii_escape=value.ascii_escape))
            return depth
        if isinstance(value, Obj):
            return self.emit_object(value.members, depth)
        if isinstance(value, Arr):
            return self.emit_array(value.items, depth)
        if value is None:
            self.write(b"null")
            return depth
        if value is True:
            self.write(b"true")
            return depth
        if value is False:
            self.write(b"false")
            return depth
        if isinstance(value, int):
            self.write(str(value).encode("ascii"))
            return depth
        if isinstance(value, float):
            self.write(repr(value).encode("ascii"))
            return depth
        if isinstance(value, str):
            self.write(quote_string(value, ascii_escape=False))
            return depth
        raise TypeError(f"unsupported value spec: {type(value)!r}")

    def emit_object(
        self,
        members: list[tuple[Any, Any]],
        depth: int,
        *,
        pretty: bool = False,
    ) -> int:
        open_offset = self.tell()
        if depth > config.MAX_NESTING_DEPTH and self._depth_violation is None:
            self._depth_violation = {
                "violation_at": open_offset,
                "violation_depth": depth,
                "limit": config.MAX_NESTING_DEPTH,
            }
        self.write(b"{")
        max_depth = depth
        if pretty:
            self.write(b"\n")
        for index, (key, value) in enumerate(members):
            if pretty:
                self.write(b"  " * depth)
            self.emit_key(key, depth)
            self.write(b":")
            if pretty:
                self.write(b" ")
            max_depth = max(max_depth, self.emit_value(value, depth + 1))
            if index < len(members) - 1:
                self.write(b",")
            if pretty:
                self.write(b"\n")
        if pretty:
            self.write(b"  " * max(0, depth - 1))
        self.write(b"}")
        return max_depth

    def emit_array(self, items: list[Any], depth: int) -> int:
        open_offset = self.tell()
        if depth > config.MAX_NESTING_DEPTH and self._depth_violation is None:
            self._depth_violation = {
                "violation_at": open_offset,
                "violation_depth": depth,
                "limit": config.MAX_NESTING_DEPTH,
            }
        self.write(b"[")
        max_depth = depth
        for index, item in enumerate(items):
            max_depth = max(max_depth, self.emit_value(item, depth + 1))
            if index < len(items) - 1:
                self.write(b",")
        self.write(b"]")
        return max_depth

    # -- 顶层对象 ----------------------------------------------------------

    def add_top(
        self,
        kind: str,
        members: list[tuple[Any, Any]],
        *,
        prefix: bytes = b"\n",
        pretty: bool = False,
        well_id: str | None = None,
    ) -> dict[str, Any]:
        self.write(prefix)
        start = self.tell()
        self._top_seq += 1
        seq = self._top_seq
        self._top_keys = []
        self._depth_violation = None
        max_depth = self.emit_object(members, 1, pretty=pretty)
        end = self.tell()
        violation = self._depth_violation
        status = "depth_rejected" if violation is not None else "accepted"
        top = {
            "seq": seq,
            "kind": kind,
            "well_id": well_id,
            "start": start,
            "end": end,
            "max_depth": max_depth,
            "status": status,
            "depth_violation": violation,
            "top_keys": self._top_keys,
        }
        self.tops.append(top)
        self._top_keys = []
        self._depth_violation = None
        return top


# ---------------------------------------------------------------------------
# 场景构造
# ---------------------------------------------------------------------------

_LAB_NAMES = ("COD", "NH3N", "TP", "TN", "pH", "浊度", "氨氮", "总磷", "总氮", "水温", "化学需氧量")
_NUM_FORMS = ("12.34", "0.08", "7.2", "1.25e3", "3.4e-2", "1.23E-4", "2.5e+3", "0.0001", "1e10", "-3.14", "42")
_SEPARATORS = (b"\n", b" ", b"\r\n\t", b"", b"\n  ", b"\t")


def _deep_members(target_depth: int, label: str, *, via_array: bool = False) -> list[tuple[Any, Any]]:
    """构造最大容器深度恰为 target_depth 的顶层观测成员（顶层深度=1）。"""
    wrappers = target_depth - 1  # 链上容器位于深度 2..target_depth
    chain: Any = Num("1")
    for level in range(wrappers, 0, -1):
        if via_array and level == wrappers:
            chain = Arr([Obj([(K(f"a{level}"), chain)])])
        else:
            chain = Obj([(K(f"d{level}", "utf8" if level % 2 else "escape"), chain)])
    return [
        (K("well_id"), Str(f"W-DEEP-{label}")),
        (K("sample_time"), Str("2026-12-09T09:00:00+08:00")),
        (K("water_level"), Num("15.60")),
        (K("depth_chain"), chain),
    ]


def build_master(seed: int = config.GENERATOR_SEED) -> tuple[bytes, dict[str, Any]]:
    emitter = Emitter(seed)
    rng = emitter.rng

    # 1) 基础观测：多类型值、嵌套、指数数、空容器
    emitter.add_top(
        "basic",
        [
            (K("well_id"), Str("W-0001")),
            (K("sample_time"), Str("2026-12-09T08:00:00+08:00")),
            (K("water_level"), Num("12.34")),
            (
                K("lab_items"),
                Obj(
                    [
                        (K("COD"), Num("12.5")),
                        (K("NH3N"), Num("0.31")),
                        (K("TP"), Num("0.08")),
                        (K("ph"), Num("7.2")),
                    ]
                ),
            ),
            (K("flow"), Num("1.25e3")),
            (K("turbidity"), Num("3.4e-2")),
            (K("big_count"), Num("9007199254740993")),
            (K("empty_object"), Obj([])),
            (K("empty_array"), Arr([])),
            (K("active"), True),
            (K("missing"), None),
        ],
        prefix=b"\n",
        well_id="W-0001",
    )

    # 2) 顶层 water_level 重复两次：旧处理留下两个水位值，last-wins 保留 12.05
    emitter.add_top(
        "duplicate_water_level_twice",
        [
            (K("well_id"), Str("W-0002")),
            (K("sample_time"), Str("2026-12-09T08:05:00+08:00")),
            (K("water_level"), Num("11.80")),
            (K("water_level"), Num("12.05")),
            (K("operator"), Str("analyst-a")),
            (
                K("remark"),
                Str('固件重复写入：含"引号"与\\反斜杠\n换行，以及\\u4e95\\u4f4d转义'),
            ),
        ],
        prefix=b"\n",
        well_id="W-0002",
    )

    # 3) 原始 UTF-8 多字节化验项名
    emitter.add_top(
        "multibyte_lab_names",
        [
            (K("well_id"), Str("W-0003")),
            (K("lab_items"), Obj([
                (K("化学需氧量", "utf8"), Num("18.2")),
                (K("氨氮", "utf8"), Num("0.42")),
                (K("总磷", "utf8"), Num("0.09")),
                (K("水温", "utf8"), Num("21.6")),
                (K("浊度", "utf8"), Num("4.1e1")),
            ])),
        ],
        prefix=b" ",
        well_id="W-0003",
    )

    # 4) 同一化验项名的“原始 UTF-8”与“\\u 转义”两种写法重复 -> 解码同名
    emitter.add_top(
        "escaped_duplicate_semantic_key",
        [
            (K("well_id"), Str("W-0004")),
            (K("化验项名称", "utf8"), Str("化学需氧量")),
            (K("化验项名称", "escape"), Str("化学需氧量")),
            (
                K("lab_items"),
                Obj([
                    (K("化学需氧量", "utf8"), Num("18.20")),
                    (K("化学需氧量", "escape"), Num("19.00")),
                    (K("氨氮", "escape"), Num("0.42")),
                    (K("氨氮", "utf8"), Num("0.47")),
                    (RawTokenKey(b'"\\u603b\\u78f7"', "总磷"), Num("0.11")),
                    (K("总磷", "utf8"), Num("0.09")),
                ]),
            ),
        ],
        prefix=b"\r\n\t",
        well_id="W-0004",
    )

    # 5) 单键 token 内原始多字节与 \u 转义混用，且与纯 UTF-8 同名键重复
    emitter.add_top(
        "mixed_encoding_cross_boundary",
        [
            (K("well_id"), Str("W-0005")),
            (K("water_level"), Num("13.77")),
            (
                K("lab_items"),
                Obj([
                    (K("水温", "mix"), Num("21.1")),
                    (K("水温", "utf8"), Num("21.8")),
                    (K("浊度", "mix"), Num("3.2e1")),
                    (K("浊度", "escape"), Num("32.0")),
                    (RawTokenKey(b'"\xe6\xb0\xb4\\u6e29"', "水温"), Num("22.0")),
                ]),
            ),
        ],
        prefix=b"",  # 与上一对象直接相邻 }{
        well_id="W-0005",
    )

    # 6) 顶层同名键连续出现三次（任务边界情形也有独立文件，这里同批覆盖）
    emitter.add_top(
        "triple_water_level_consecutive",
        [
            (K("well_id"), Str("W-0006")),
            (K("water_level"), Num("1.00")),
            (K("water_level"), Num("2.00")),
            (K("water_level"), Num("3.00")),
            (K("note"), Str("three consecutive duplicates")),
        ],
        prefix=b"\n",
        well_id="W-0006",
    )

    # 7) 深层嵌套对象与数组，数组对象内重复 val 键
    emitter.add_top(
        "nested_meta_and_readings",
        [
            (K("well_id"), Str("W-0007")),
            (K("water_level"), Num("13.10")),
            (
                K("sensor_meta"),
                Obj([
                    (K("vendor"), Str("HYDRO-TECH")),
                    (K("firmware"), Str("v2.3.1")),
                    (K("geo"), Obj([
                        (K("lat"), Num("30.12")),
                        (K("lon"), Num("114.30")),
                        (K("alt"), Obj([(K("value"), Num("42.0")), (K("unit"), Str("m"))])),
                    ])),
                ]),
            ),
            (
                K("readings"),
                Arr([
                    Obj([(K("t"), Str("08:00")), (K("val"), Num("1.1")), (K("val"), Num("1.2"))]),
                    Obj([
                        (K("t"), Str("09:00")),
                        (K("val"), Num("2.1")),
                        (K("val"), Num("2.2")),
                        (K("unit"), Str("m")),
                    ]),
                ]),
            ),
            (K("flags"), Arr([True, False, None, Num("1e2")])),
        ],
        prefix=b"\n",
        well_id="W-0007",
    )

    # 8) 空白与换行排版的对象
    emitter.add_top(
        "pretty_whitespace",
        [
            (K("well_id"), Str("W-0008")),
            (K("water_level"), Num("14.25")),
            (K("lab_items"), Obj([(K("COD"), Num("9.9")), (K("氨氮", "utf8"), Num("0.2"))])),
        ],
        prefix=b"\n",
        pretty=True,
        well_id="W-0008",
    )

    # 9) 空对象作为顶层观测
    emitter.add_top("empty_top_object", [], prefix=b"\n")

    # 10) 第一批超限深度对象（9/10/12），前后夹正常对象
    emitter.add_top(
        "depth_over_limit_9",
        _deep_members(9, "D9", via_array=False),
        prefix=b"\n",
        well_id="W-DEEP-D9",
    )
    emitter.add_top(
        "normal_between_deep_1",
        [(K("well_id"), Str("W-0009")), (K("water_level"), Num("10.10")), (K("ok"), True)],
        prefix=b" ",
        well_id="W-0009",
    )
    emitter.add_top(
        "depth_over_limit_10",
        _deep_members(10, "D10", via_array=True),
        prefix=b"\r\n",
        well_id="W-DEEP-D10",
    )
    emitter.add_top(
        "normal_between_deep_2",
        [(K("well_id"), Str("W-0010")), (K("water_level"), Num("10.20"))],
        prefix=b"\n",
        well_id="W-0010",
    )
    emitter.add_top(
        "depth_over_limit_12",
        _deep_members(12, "D12", via_array=False),
        prefix=b"\n\t",
        well_id="W-DEEP-D12",
    )

    # 11) 种子随机填充观测：固定种子保证逐字节可复现
    #     规模取 240，使主报文达到数十 KB，五类切分（含突发大块）都能
    #     在同一批报文上形成真实的多块边界。
    fill_count = 240
    for index in range(fill_count):
        well_number = 11 + (index % 18)
        well_id = f"W-{well_number:04d}"
        hour = 8 + (index % 10)
        minute = (index * 7) % 60
        second = (index * 13) % 60
        ts = f"2026-12-09T{hour:02d}:{minute:02d}:{second:02d}+08:00"
        level = round(9.0 + rng.random() * 6.0, 3)
        members: list[tuple[Any, Any]] = [
            (K("well_id"), Str(well_id)),
            (K("sample_time"), Str(ts)),
        ]
        if index % 7 == 0:
            members.append((K("water_level"), Num(f"{level - 0.5:.3f}")))
        members.append((K("water_level"), Num(f"{level:.3f}")))
        if index % 11 == 0:
            members.append((K("water_level"), Num(f"{level + 0.5:.3f}")))
        item_count = 3 + rng.randrange(4)
        chosen = rng.sample(_LAB_NAMES, item_count)
        item_members: list[tuple[Any, Any]] = []
        for name in chosen:
            mode = rng.choice(("utf8", "utf8", "escape", "mix"))
            if rng.random() < 0.25:
                number = rng.choice(_NUM_FORMS)
            else:
                number = f"{rng.uniform(0.01, 40.0):.3f}"
            item_members.append((K(name, mode), Num(number)))
        if index % 5 == 0:
            item_members.append((K("COD", "utf8"), Num(f"{rng.uniform(1, 30):.2f}")))
            item_members.append((K("COD", "escape"), Num(f"{rng.uniform(1, 30):.2f}")))
        members.append((K("lab_items"), Obj(item_members)))
        if index % 3 == 0:
            members.append((K("flow"), Num(rng.choice(_NUM_FORMS))))
        if index % 4 == 0:
            members.append((K("tags"), Arr([Str("高水位"), Str("汛期"), Num(str(index))])))
        prefix = _SEPARATORS[index % len(_SEPARATORS)]
        emitter.add_top(
            f"seeded_fill_{index:03d}",
            members,
            prefix=prefix,
            well_id=well_id,
        )

    # 12) 收尾再放两个超限对象与一个正常对象，验证“拒绝后继续产出”到流末尾
    emitter.add_top(
        "depth_over_limit_9_tail",
        _deep_members(9, "D9T", via_array=False),
        prefix=b"\n",
        well_id="W-DEEP-D9T",
    )
    emitter.add_top(
        "depth_over_limit_11_tail",
        _deep_members(11, "D11T", via_array=True),
        prefix=b" ",
        well_id="W-DEEP-D11T",
    )
    emitter.add_top(
        "normal_tail",
        [
            (K("well_id"), Str("W-9999")),
            (K("sample_time"), Str("2026-12-09T23:59:59+08:00")),
            (K("water_level"), Num("16.88")),
            (K("closing_marker"), Str("end-of-batch")),
        ],
        prefix=b"\n",
        well_id="W-9999",
    )

    data = bytes(emitter.buf)
    manifest = {
        "generator": "hydrologic.stream_gen.build_master",
        "seed": seed,
        "duplicate_key_strategy": config.DUPLICATE_KEY_STRATEGY,
        "max_nesting_depth": config.MAX_NESTING_DEPTH,
        "stream_bytes": len(data),
        "stream_sha256": hashlib.sha256(data).hexdigest(),
        "top_object_count": len(emitter.tops),
        "depth_rejected_count": sum(1 for top in emitter.tops if top["status"] == "depth_rejected"),
        "tops": emitter.tops,
    }
    return data, manifest


def write_master(out_dir: Any = config.DATA_DIR, seed: int = config.GENERATOR_SEED) -> tuple[Any, Any]:
    from pathlib import Path

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    data, manifest = build_master(seed)
    stream_path = out_dir / "observations.bin"
    manifest_path = out_dir / "manifest.json"
    stream_path.write_bytes(data)
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return stream_path, manifest_path
