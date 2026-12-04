"""业务要求 4 与验收项：跳块范围手算、年份边界、混块密级隔离、集合运算。"""

from __future__ import annotations

from archive_index.model import SECURITY_ORDER
from archive_index.query import resolve_jump_window
from archive_index.reference import full_scan
from archive_index.search import JumpSearchEngine, run_jump_search

from tests.factories import build_fixture_index, make_query


ALL_LEVELS = list(SECURITY_ORDER)


def test_jump_range_matches_hand_calculation(tmp_path):
    """20 个连续文档号、块长 4：块边界 max 依次为 4/8/12/16/20。"""
    lines = [f"{doc_id}|跳词|2010|公开" for doc_id in range(1, 21)]
    catalog, store, _index_dir, _path, _report = build_fixture_index(
        tmp_path, lines, block_size=4
    )
    engine = JumpSearchEngine(catalog, store)

    query = make_query(
        ["跳词"],
        query_id="J1",
        doc_from=5,
        doc_to=12,
        year_from=1900,
        year_to=2100,
        levels=ALL_LEVELS,
    )
    result = engine.jump_search(query)
    outcome = result.per_term["跳词"]

    assert [block.block_index for block in outcome.candidate_blocks] == [1, 2]
    skipped_reasons = {block.block_index: block.reason for block in outcome.skipped_blocks}
    assert skipped_reasons == {0: "before_window", 3: "after_window", 4: "after_window"}
    skipped_ranges = {
        block.block_index: (block.doc_min, block.doc_max) for block in outcome.skipped_blocks
    }
    assert skipped_ranges == {0: (1, 4), 3: (13, 16), 4: (17, 20)}
    assert result.hits == list(range(5, 13))

    # 与独立全量扫描一致。
    assert result.hits == full_scan(catalog, query).hits
    engine.close()


def test_jump_window_at_block_boundary_includes_edge_blocks(tmp_path):
    lines = [f"{doc_id}|边界词|2010|公开" for doc_id in range(1, 21)]
    catalog, store, *_ = build_fixture_index(tmp_path, lines, block_size=4)

    first_block = make_query(
        ["边界词"], query_id="B1", doc_from=1, doc_to=4,
        year_from=1900, year_to=2100, levels=ALL_LEVELS,
    )
    result = run_jump_search(catalog, store, first_block)
    assert [b.block_index for b in result.per_term["边界词"].candidate_blocks] == [0]
    assert result.hits == [1, 2, 3, 4]

    edge_window = make_query(
        ["边界词"], query_id="B2", doc_from=7, doc_to=9,
        year_from=1900, year_to=2100, levels=ALL_LEVELS,
    )
    result = run_jump_search(catalog, store, edge_window)
    # [7,9] 与块1(5-8)、块2(9-12) 相交，两个边界块都必须解压。
    assert [b.block_index for b in result.per_term["边界词"].candidate_blocks] == [1, 2]
    assert result.hits == [7, 8, 9]

    lower_only = make_query(
        ["边界词"], query_id="B3", doc_from=13,
        year_from=1900, year_to=2100, levels=ALL_LEVELS,
    )
    result = run_jump_search(catalog, store, lower_only)
    assert [b.block_index for b in result.per_term["边界词"].candidate_blocks] == [3, 4]
    assert result.hits == list(range(13, 21))
    store.close()


def test_mixed_security_blocks_do_not_leak(tmp_path):
    """同一块内混有公开/秘密/机密记录，密级过滤必须逐条生效。"""
    special = {4: "秘密", 7: "机密", 8: "绝密"}
    lines = [
        f"{doc_id}|混密|2010|{special.get(doc_id, '公开')}" for doc_id in range(1, 9)
    ]
    catalog, store, *_ = build_fixture_index(tmp_path, lines, block_size=4)

    public_query = make_query(
        ["混密"], query_id="PUB", doc_from=1, doc_to=8, levels=["public"]
    )
    result = run_jump_search(catalog, store, public_query)
    assert result.hits == [1, 2, 3, 5, 6]
    assert all(catalog.records[doc_id].security == "public" for doc_id in result.hits)
    assert {4, 7, 8}.isdisjoint(set(result.hits))

    secret_query = make_query(["混密"], query_id="SEC", levels=["secret"])
    assert run_jump_search(catalog, store, secret_query).hits == [4]

    confidential_query = make_query(["混密"], query_id="CONF", levels=["confidential"])
    assert run_jump_search(catalog, store, confidential_query).hits == [7]

    top_query = make_query(["混密"], query_id="TOP", levels=["top_secret"])
    assert run_jump_search(catalog, store, top_query).hits == [8]

    multi_level = make_query(["混密"], query_id="ML", levels=["secret", "confidential", "top_secret"])
    assert run_jump_search(catalog, store, multi_level).hits == [4, 7, 8]
    store.close()


def test_year_window_boundaries_are_inclusive(tmp_path):
    years = {1: 2000, 2: 2001, 3: 2009, 4: 2010, 5: 2011, 6: 2020}
    lines = [f"{doc_id}|年份词|{years[doc_id]}|公开" for doc_id in range(1, 7)]
    catalog, store, *_ = build_fixture_index(tmp_path, lines, block_size=3)

    query = make_query(
        ["年份词"], query_id="YB", year_from=2000, year_to=2010, levels=["public"]
    )
    window = resolve_jump_window(query, catalog)
    # 年份窗口的档案号包络为 [1,4]，块1(4-6) 为边界相交块仍会解压。
    assert window.lo == 1 and window.hi == 4
    result = run_jump_search(catalog, store, query)
    assert result.hits == [1, 2, 3, 4]
    assert result.hits == full_scan(catalog, query).hits
    store.close()


def test_multi_term_intersect_and_union(tmp_path):
    term_membership: dict[int, set[str]] = {}
    for doc_id in [1, 2, 3, 4, 10]:
        term_membership.setdefault(doc_id, set()).add("X")
    for doc_id in [3, 4, 5, 6, 10]:
        term_membership.setdefault(doc_id, set()).add("Y")
    lines = [
        f"{doc_id}|{','.join(sorted(terms))}|2010|公开"
        for doc_id, terms in sorted(term_membership.items())
    ]
    catalog, store, *_ = build_fixture_index(tmp_path, lines, block_size=4)

    intersect = make_query(["X", "Y"], query_id="IX", combine="intersect", levels=ALL_LEVELS)
    assert run_jump_search(catalog, store, intersect).hits == [3, 4, 10]
    assert run_jump_search(catalog, store, intersect).hits == full_scan(catalog, intersect).hits

    union = make_query(["X", "Y"], query_id="UN", combine="union", levels=ALL_LEVELS)
    assert run_jump_search(catalog, store, union).hits == [1, 2, 3, 4, 5, 6, 10]
    assert run_jump_search(catalog, store, union).hits == full_scan(catalog, union).hits
    store.close()


def test_year_derived_window_prunes_blocks_on_ordered_catalog(tmp_path):
    from archive_index.generator import GeneratorConfig, generate_catalog
    from archive_index.catalog import parse_catalog
    from archive_index.index import build_index, load_index

    config = GeneratorConfig(
        seed=11,
        record_count=600,
        year_min=1990,
        year_max=1999,
        year_mode="ordered",
        terms=["甲", "乙"],
        min_terms=1,
        max_terms=1,
        security_weights={"public": 1.0},
    )
    catalog_path = tmp_path / "ordered.txt"
    generate_catalog(catalog_path, config)
    catalog = parse_catalog(catalog_path)
    index_dir = tmp_path / "ordered_index"
    build_index(catalog, index_dir, block_size=20)
    store = load_index(index_dir)

    query = make_query(["甲"], query_id="YD", year_from=1995, year_to=1995, levels=["public"])
    window = resolve_jump_window(query, catalog)
    # ordered 模式下 1995 年段对应序号 300..359 -> 档案号 301..360。
    assert window.source == "year_derived_envelope"
    assert (window.lo, window.hi) == (301, 360)

    result = run_jump_search(catalog, store, query)
    assert len(result.all_skipped()) > 0
    counts = result.block_counts()
    assert counts["decompressed_blocks"] < counts["total_blocks"]
    assert result.hits == full_scan(catalog, query).hits

    # 被跳过块的 max/min 必须满足手算规则。
    for skipped in result.all_skipped():
        if skipped.reason == "before_window":
            assert skipped.doc_max < window.lo
        else:
            assert skipped.doc_min > window.hi
    store.close()


def test_unknown_term_returns_empty_and_matches_reference(tmp_path):
    lines = [f"{doc_id}|甲|2010|公开" for doc_id in range(1, 9)]
    catalog, store, *_ = build_fixture_index(tmp_path, lines, block_size=4)
    query = make_query(["不存在的词"], query_id="NOPE")
    result = run_jump_search(catalog, store, query)
    assert result.hits == []
    assert result.hits == full_scan(catalog, query).hits
    store.close()
