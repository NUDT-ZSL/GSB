"""灯具台账与素材索引的按索引解析、引用链逐级解析。

引用链层级：``fixture``（cue.fixture_refs -> 灯具台账）
-> ``gobo``（cue.gobo_ref -> 素材索引中 type=gobo 条目）
-> ``material``（gobo.material_ref -> 素材索引中 type=material 条目）。

解析状态：
* ``resolved``：索引唯一命中，给出命中候选与版本号；
* ``missing``：零命中，记为缺失引用；
* ``ambiguous``：同一索引多候选命中，列出全部候选；
* ``blocked``：上游未唯一解析导致本层无法解析（诊断视图用）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

LEVEL_FIXTURE = "fixture"
LEVEL_GOBO = "gobo"
LEVEL_MATERIAL = "material"

STATUS_RESOLVED = "resolved"
STATUS_MISSING = "missing"
STATUS_AMBIGUOUS = "ambiguous"
STATUS_BLOCKED = "blocked"


class Registry:
    """三份台账文件加载后的索引视图。"""

    def __init__(self, fixtures_doc: Dict[str, Any], assets_doc: Dict[str, Any]):
        self.fixtures_doc = fixtures_doc or {}
        self.assets_doc = assets_doc or {}
        self.fixtures_by_id: Dict[str, List[Dict[str, Any]]] = {}
        for fixture in self.fixtures_doc.get("fixtures", []):
            self.fixtures_by_id.setdefault(str(fixture["fixture_id"]), []).append(
                fixture
            )
        self.assets_by_key: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        for asset in self.assets_doc.get("assets", []):
            key = (str(asset.get("type")), str(asset.get("index")))
            self.assets_by_key.setdefault(key, []).append(asset)

    def resolve_fixture(self, ref: str) -> Dict[str, Any]:
        return resolve_candidates(self.fixtures_by_id.get(str(ref), []), level=LEVEL_FIXTURE)

    def resolve_asset(self, asset_type: str, ref: str) -> Dict[str, Any]:
        return resolve_candidates(
            self.assets_by_key.get((asset_type, str(ref)), []), level=asset_type
        )


def resolve_candidates(candidates: List[Dict[str, Any]], level: str) -> Dict[str, Any]:
    """把命中条目列表归并为层级解析结果。"""
    if not candidates:
        return {
            "level": level,
            "status": STATUS_MISSING,
            "candidates": [],
            "resolved": None,
            "version": None,
        }
    summaries = [candidate_summary(entry, level) for entry in candidates]
    if len(candidates) == 1:
        return {
            "level": level,
            "status": STATUS_RESOLVED,
            "candidates": summaries,
            "resolved": candidates[0],
            "version": summaries[0].get("version"),
        }
    return {
        "level": level,
        "status": STATUS_AMBIGUOUS,
        "candidates": summaries,
        "resolved": None,
        "version": None,
    }


def candidate_summary(entry: Dict[str, Any], level: str) -> Dict[str, Any]:
    if level == LEVEL_FIXTURE:
        position = entry.get("position")
        return {
            "fixture_id": entry.get("fixture_id"),
            "name": entry.get("name"),
            "type": entry.get("type"),
            "active": entry.get("active", True),
            "position": position,
            "min_interval_ms": entry.get("min_interval_ms"),
        }
    return {
        "index": entry.get("index"),
        "type": entry.get("type"),
        "name": entry.get("name"),
        "version": entry.get("version"),
        "status": entry.get("status"),
        "material_ref": entry.get("material_ref"),
    }


def resolve_cue_chain(cue: Dict[str, Any], registry: Registry) -> Dict[str, Any]:
    """逐级解析单条 cue 的完整引用链，返回链树与扁平问题记录。

    不抛出异常：任何层级的缺失/歧义都保留状态并继续。
    """
    cue_id = cue["cue_id"]
    cue_name = cue.get("name", cue_id)
    issues: List[Dict[str, Any]] = []

    # ---- 第一层：灯位（可能多个引用，逐个解析）----
    fixture_nodes: List[Dict[str, Any]] = []
    resolved_fixtures: List[Dict[str, Any]] = []
    for ref in cue.get("fixture_refs", []) or []:
        node = registry.resolve_fixture(str(ref))
        node["ref"] = str(ref)
        fixture_nodes.append(node)
        if node["status"] == STATUS_RESOLVED:
            resolved_fixtures.append(node["resolved"])
        elif node["status"] == STATUS_MISSING:
            issues.append(
                {
                    "kind": "missing_ref",
                    "cue_id": cue_id,
                    "cue_name": cue_name,
                    "level": LEVEL_FIXTURE,
                    "ref": str(ref),
                    "candidates": [],
                    "detail": f"灯具台账中无索引 {ref!r}",
                }
            )
        else:
            issues.append(
                {
                    "kind": "ambiguous_ref",
                    "cue_id": cue_id,
                    "cue_name": cue_name,
                    "level": LEVEL_FIXTURE,
                    "ref": str(ref),
                    "candidates": node["candidates"],
                    "detail": f"灯具索引 {ref!r} 命中 {len(node['candidates'])} 条台账记录",
                }
            )

    # ---- 第二层：图案片 ----
    gobo_ref = cue.get("gobo_ref")
    if gobo_ref is None:
        gobo_node = {
            "level": LEVEL_GOBO,
            "ref": None,
            "status": STATUS_BLOCKED,
            "candidates": [],
            "resolved": None,
            "version": None,
        }
    else:
        gobo_node = registry.resolve_asset(LEVEL_GOBO, str(gobo_ref))
        gobo_node["ref"] = str(gobo_ref)
        if gobo_node["status"] == STATUS_MISSING:
            issues.append(
                {
                    "kind": "missing_ref",
                    "cue_id": cue_id,
                    "cue_name": cue_name,
                    "level": LEVEL_GOBO,
                    "ref": str(gobo_ref),
                    "candidates": [],
                    "detail": f"素材索引中无图案片 {gobo_ref!r}（可能已被替换/删除）",
                }
            )
        elif gobo_node["status"] == STATUS_AMBIGUOUS:
            issues.append(
                {
                    "kind": "ambiguous_ref",
                    "cue_id": cue_id,
                    "cue_name": cue_name,
                    "level": LEVEL_GOBO,
                    "ref": str(gobo_ref),
                    "candidates": gobo_node["candidates"],
                    "detail": f"图案片索引 {gobo_ref!r} 命中 {len(gobo_node['candidates'])} 个候选版本",
                }
            )

    # ---- 第三层：材质（经由唯一解析的图案片）----
    material_node: Dict[str, Any]
    if gobo_node["status"] == STATUS_RESOLVED:
        material_ref = gobo_node["resolved"].get("material_ref")
        if material_ref is None:
            material_node = {
                "level": LEVEL_MATERIAL,
                "ref": None,
                "status": STATUS_BLOCKED,
                "candidates": [],
                "resolved": None,
                "version": None,
            }
        else:
            material_node = registry.resolve_asset(LEVEL_MATERIAL, str(material_ref))
            material_node["ref"] = str(material_ref)
            if material_node["status"] == STATUS_MISSING:
                issues.append(
                    {
                        "kind": "missing_ref",
                        "cue_id": cue_id,
                        "cue_name": cue_name,
                        "level": LEVEL_MATERIAL,
                        "ref": str(material_ref),
                        "candidates": [],
                        "detail": (
                            f"图案片 {gobo_node['resolved'].get('index')} "
                            f"声明的材质 {material_ref!r} 在素材索引中不存在"
                        ),
                    }
                )
            elif material_node["status"] == STATUS_AMBIGUOUS:
                issues.append(
                    {
                        "kind": "ambiguous_ref",
                        "cue_id": cue_id,
                        "cue_name": cue_name,
                        "level": LEVEL_MATERIAL,
                        "ref": str(material_ref),
                        "candidates": material_node["candidates"],
                        "detail": f"材质索引 {material_ref!r} 命中多个候选",
                    }
                )
    else:
        material_node = {
            "level": LEVEL_MATERIAL,
            "ref": None,
            "status": STATUS_BLOCKED,
            "candidates": [],
            "resolved": None,
            "version": None,
            "reason": "上游图案片未唯一解析，材质层不参与判定",
        }

    has_missing = any(issue["kind"] == "missing_ref" for issue in issues)
    has_ambiguous = any(issue["kind"] == "ambiguous_ref" for issue in issues)
    if has_ambiguous:
        cue_state = "ambiguous"
    elif has_missing:
        cue_state = "broken"
    else:
        cue_state = "executable"

    return {
        "cue_id": cue_id,
        "cue_state": cue_state,
        "has_missing": has_missing,
        "has_ambiguous": has_ambiguous,
        "fixtures": fixture_nodes,
        "gobo": gobo_node,
        "material": material_node,
        "resolved_fixtures": resolved_fixtures,
        "issues": issues,
    }
