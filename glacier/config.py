"""路径、常量与输入校验（种子 / 候选索引声明）。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from .errors import BadIndexDeclError, BadSeedError

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = ROOT / "data"
DEFAULT_REPORT_DIR = ROOT / "reports"
DEFAULT_INDEXES_PATH = ROOT / "config" / "index_declarations.json"

DEFAULT_SEED = 20240715
SEED_MIN = 0
SEED_MAX = 2_147_483_647

DB_FILENAME = "glacier.db"
MANIFEST_FILENAME = "sample_manifest.json"
TEMPLATES_FILENAME = "query_templates.json"
LATE_FILENAME = "late_batches.json"

# 查询结果投影列（record_id 是 INTEGER PRIMARY KEY，在 SQLite rowid 表的索引项中隐式携带）。
PROJECTION_COLUMNS = [
    "record_id",
    "station_code",
    "obs_time",
    "element",
    "reading",
    "batch_no",
]
FILTER_COLUMNS = ["station_code", "obs_time", "element"]
ALLOWED_INDEX_COLUMNS = set(PROJECTION_COLUMNS)

IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
PREFIX_CHAR_RE = re.compile(r"^[A-Za-z0-9_-]*$")


@dataclass(frozen=True)
class IndexDecl:
    name: str
    columns: tuple[str, ...]
    note: str = ""


def validate_seed(value: object) -> int:
    """把命令行种子校验为 [0, SEED_MAX] 的整数，否则抛 BadSeedError（退出码 3）。"""
    if isinstance(value, int) and not isinstance(value, bool):
        seed = value
    else:
        text = str(value).strip()
        if not re.fullmatch(r"[0-9]+", text):
            raise BadSeedError(
                f"非法种子 {value!r}：种子必须是非负整数（允许范围 {SEED_MIN}..{SEED_MAX}），"
                f"不能是负数、小数或非数字文本。"
            )
        seed = int(text)
    if not (SEED_MIN <= seed <= SEED_MAX):
        raise BadSeedError(f"非法种子 {seed}：超出允许范围 {SEED_MIN}..{SEED_MAX}。")
    return seed


def validate_prefix(prefix: str) -> str:
    if not isinstance(prefix, str) or not PREFIX_CHAR_RE.fullmatch(prefix):
        raise BadIndexDeclError(  # 复用“输入声明非法”语义，由调用方转换为模板诊断
            f"站点前缀 {prefix!r} 非法：只允许字母、数字、连字符与下划线。"
        )
    return prefix


def quote_ident(name: str) -> str:
    """把已校验的标识符安全地包成双引号 SQL 标识符。"""
    if not IDENT_RE.fullmatch(name):
        raise BadIndexDeclError(f"非法 SQL 标识符 {name!r}。")
    return '"' + name.replace('"', '""') + '"'


def load_index_declarations(path: str | Path) -> list[IndexDecl]:
    """加载并严格校验候选复合索引声明，任何非法情况都给出可读诊断。"""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise BadIndexDeclError(f"无法读取候选索引声明文件 {path}：{exc}") from exc
    try:
        doc = json.loads(text)
    except json.JSONDecodeError as exc:
        raise BadIndexDeclError(
            f"候选索引声明 {path} 不是合法 JSON：第 {exc.lineno} 行第 {exc.colno} 列：{exc.msg}"
        ) from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("indexes"), list):
        raise BadIndexDeclError("索引声明文件顶层必须是 JSON 对象，且包含数组字段 \"indexes\"。")
    decls: list[IndexDecl] = []
    seen_names: set[str] = set()
    for pos, item in enumerate(doc["indexes"], start=1):
        if not isinstance(item, dict):
            raise BadIndexDeclError(f"第 {pos} 个索引声明必须是 JSON 对象。")
        name = item.get("name")
        if not isinstance(name, str) or not IDENT_RE.fullmatch(name):
            raise BadIndexDeclError(
                f"第 {pos} 个索引声明的 name 非法：{name!r}；需匹配 {IDENT_RE.pattern}。"
            )
        if name in seen_names:
            raise BadIndexDeclError(f"索引名重复：{name!r}；候选索引名必须唯一。")
        columns = item.get("columns")
        if not isinstance(columns, list) or not columns:
            raise BadIndexDeclError(f"索引 {name!r} 的 columns 必须是非空数组。")
        normalized: list[str] = []
        for column in columns:
            if not isinstance(column, str) or column not in ALLOWED_INDEX_COLUMNS:
                raise BadIndexDeclError(
                    f"索引 {name!r} 包含未知列 {column!r}；允许列：{sorted(ALLOWED_INDEX_COLUMNS)}。"
                )
            if column in normalized:
                raise BadIndexDeclError(f"索引 {name!r} 的列 {column!r} 在同一声明中重复。")
            normalized.append(column)
        note = item.get("note", "")
        if not isinstance(note, str):
            raise BadIndexDeclError(f"索引 {name!r} 的 note 必须是字符串。")
        seen_names.add(name)
        decls.append(IndexDecl(name=name, columns=tuple(normalized), note=note))
    if not decls:
        raise BadIndexDeclError("候选索引声明不能为空：至少需要一条复合索引声明。")
    return decls


def write_json(path: str | Path, payload: object) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return path


def read_json(path: str | Path) -> object:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)
