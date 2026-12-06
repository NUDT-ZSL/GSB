"""主内核与独立参考实现的逐操作结构/查询比对。"""

from __future__ import annotations

from typing import Any

from .btree import BPlusTree
from .reference import ReferenceBTree


def main_fingerprint(tree: BPlusTree) -> dict[str, Any]:
    """把主内核结构规范化为与参考指纹同构的 JSON 友好结构。"""

    leaves = list(tree.iter_leaf_chain())
    leaf_pages = [[list(key) for key in leaf.keys] for leaf in leaves]
    leaf_chain_keys = [list(key) for leaf in leaves for key in leaf.keys]

    internal_by_depth: list[list[list[list[Any]]]] = []
    ranges: list[tuple[Any, ...]] = []
    queue: list[tuple[str, int]] = [(tree.root, 0)]

    while queue:
        pid, depth = queue.pop(0)
        page = tree.pages[pid]
        while len(internal_by_depth) <= depth:
            internal_by_depth.append([])
        if page.kind == "internal":
            internal_by_depth[depth].append([list(key) for key in page.keys])
            for child_pid in page.children:
                queue.append((child_pid, depth + 1))

        lower, upper = tree._range_bounds(page)
        ranges.append(
            (
                tuple(list(key) for key in page.keys),
                list(lower) if lower is not None else None,
                list(upper) if upper is not None else None,
            )
        )

    return {
        "height": tree.height(),
        "key_count": tree.total_keys,
        "leaf_count": len(leaves),
        "leaf_pages": leaf_pages,
        "leaf_chain_keys": leaf_chain_keys,
        "internal_by_depth": internal_by_depth,
        "ranges": sorted(ranges, key=lambda item: repr(item)),
    }


def deep_diff(main_value: Any, ref_value: Any, path: str = "$", limit: int = 8) -> list[dict[str, Any]]:
    """返回前 ``limit`` 处深层差异（用于输出首个不一致操作的两侧差异）。"""

    diffs: list[dict[str, Any]] = []
    if type(main_value) is not type(ref_value) and not (
        isinstance(main_value, (list, tuple)) and isinstance(ref_value, (list, tuple))
    ):
        diffs.append({"path": path, "main": _preview(main_value), "reference": _preview(ref_value)})
        return diffs

    if isinstance(main_value, dict):
        keys = list(main_value.keys()) + [key for key in ref_value.keys() if key not in main_value]
        for key in keys:
            if key not in main_value or key not in ref_value:
                diffs.append(
                    {
                        "path": f"{path}.{key}",
                        "main": _preview(main_value.get(key, "<MISSING>")),
                        "reference": _preview(ref_value.get(key, "<MISSING>")),
                    }
                )
            else:
                diffs.extend(deep_diff(main_value[key], ref_value[key], f"{path}.{key}", limit))
            if len(diffs) >= limit:
                break
    elif isinstance(main_value, (list, tuple)) and isinstance(ref_value, (list, tuple)):
        if len(main_value) != len(ref_value):
            diffs.append(
                {
                    "path": f"{path}.length",
                    "main": len(main_value),
                    "reference": len(ref_value),
                }
            )
        for index in range(min(len(main_value), len(ref_value))):
            diffs.extend(
                deep_diff(main_value[index], ref_value[index], f"{path}[{index}]", limit)
            )
            if len(diffs) >= limit:
                break
    elif main_value != ref_value:
        diffs.append({"path": path, "main": _preview(main_value), "reference": _preview(ref_value)})
    return diffs[:limit]


def _preview(value: Any, max_len: int = 400) -> Any:
    text = repr(value)
    return text if len(text) <= max_len else text[: max_len - 1] + "…"


def compare_structures(main_tree: BPlusTree, ref_tree: ReferenceBTree) -> dict[str, Any]:
    main_fp = main_fingerprint(main_tree)
    ref_fp = ref_tree.fingerprint()
    diffs = deep_diff(main_fp, ref_fp)
    return {
        "equal": not diffs,
        "differences": diffs,
        "main_fingerprint": main_fp,
        "reference_fingerprint": ref_fp,
    }


def compare_query_results(main_query: dict[str, Any], ref_query: dict[str, Any]) -> dict[str, Any]:
    main_serials = [hit["serial"] for hit in main_query["hits"]]
    main_keys = [hit["key"] for hit in main_query["hits"]]
    ref_serials = list(ref_query["hit_serials"])
    ref_keys = [list(key) for key in ref_query["hit_keys"]]
    equal = main_serials == ref_serials and main_keys == ref_keys
    diffs = [] if equal else deep_diff(
        {"serials": main_serials, "keys": main_keys},
        {"serials": ref_serials, "keys": ref_keys},
    )
    return {
        "equal": equal,
        "differences": diffs,
        "main_hit_count": len(main_serials),
        "reference_hit_count": len(ref_serials),
        "main_visit_sequence": main_query["visit_sequence"],
        "reference_visit_sequence": ref_query["visit_sequence"],
    }
