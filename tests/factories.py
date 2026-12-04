"""测试共用工厂：构造目录文本、落盘、解析并构建索引。"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable, Sequence

from archive_index.catalog import parse_catalog
from archive_index.index import IndexStore, build_index, load_index
from archive_index.query import SearchQuery

DEFAULT_HEADER = [
    "# archive-catalog/1",
    "# seed: test",
    "# fields: archive_id|terms|open_year|security",
]


def catalog_line(
    archive_id: int | str,
    terms: str | Sequence[str],
    open_year: int,
    security: str = "公开",
    *,
    id_width: int = 0,
) -> str:
    if isinstance(archive_id, int) and id_width:
        id_token = f"{archive_id:0{id_width}d}"
    else:
        id_token = str(archive_id)
    terms_text = ",".join(terms) if isinstance(terms, (list, tuple)) else str(terms)
    return f"{id_token}|{terms_text}|{open_year}|{security}"


def write_catalog(
    path: str | Path,
    lines: Iterable[str],
    *,
    header: Sequence[str] | None = None,
) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    head = list(DEFAULT_HEADER if header is None else header)
    path.write_text("\n".join(head + list(lines)) + "\n", encoding="utf-8")
    return path


def build_fixture_index(
    tmp_path: Path,
    lines: Sequence[str],
    *,
    block_size: int = 4,
    catalog_name: str = "catalog.txt",
    index_name: str = "index",
) -> tuple[object, IndexStore, Path, Path, object]:
    catalog_path = write_catalog(tmp_path / catalog_name, lines)
    catalog = parse_catalog(catalog_path)
    index_dir = tmp_path / index_name
    report = build_index(catalog, index_dir, block_size=block_size)
    store = load_index(index_dir)
    return catalog, store, index_dir, catalog_path, report


def make_query(terms: str | Sequence[str], query_id: str = "T", **kwargs: object) -> SearchQuery:
    term_list = [terms] if isinstance(terms, str) else list(terms)
    return SearchQuery.create(term_list, query_id=query_id, **kwargs)  # type: ignore[arg-type]
