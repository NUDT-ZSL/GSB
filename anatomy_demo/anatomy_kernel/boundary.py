"""Hand-crafted boundary samples and their executable acceptance checks."""

import copy
from dataclasses import dataclass
from typing import Any, Callable

from .engine import Session
from .geometry import make_box_mesh
from .hierarchy import build_hierarchy

Check = dict[str, Any]
VerifyFn = Callable[[Session, list[dict[str, Any]]], list[Check]]


def box_organ(
    organ_id: str,
    name: str,
    parent: str | None,
    lo: tuple[float, float, float],
    hi: tuple[float, float, float],
    default_opacity: float = 1.0,
    default_visible: bool = True,
) -> dict[str, Any]:
    return {
        "id": organ_id,
        "name": name,
        "parent": parent,
        "bbox": [list(lo), list(hi)],
        "mesh": [[list(v) for v in tri] for tri in make_box_mesh(lo, hi)],
        "default_visible": default_visible,
        "default_opacity": default_opacity,
        "aliases": [],
    }


def base_meta(step: float = 0.5, threshold: float = 0.5, eye=(0.0, 0.0, 10.0)):
    return {
        "viewpoint": list(eye),
        "sample_step": step,
        "conflict_threshold": threshold,
        "description": "人工边界样本",
    }


def check(name: str, expected: Any, actual: Any, ok: bool | None = None, tol: float = 1e-9) -> Check:
    if ok is None:
        if isinstance(expected, float) and isinstance(actual, (int, float)):
            ok = abs(float(expected) - float(actual)) <= tol
        else:
            ok = expected == actual
    return {"name": name, "expected": expected, "actual": actual, "ok": bool(ok)}


def state_map(record: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["id"]: item for item in record["states"]}


def fresh_session(data: dict[str, Any], snapshot_dir: str | None = None) -> Session:
    return Session(build_hierarchy(copy.deepcopy(data)), snapshot_dir=snapshot_dir)


@dataclass
class BoundarySample:
    id: str
    title: str
    scenario: str
    hierarchy_data: dict[str, Any]
    ops: list[dict[str, Any]]
    verify: VerifyFn


# ---------------------------------------------------------------- B1
def _b1_data() -> dict[str, Any]:
    return {
        "seed": 101,
        "meta": base_meta(),
        "organs": [
            box_organ("B1-R", "根器官", None, (-1, -1, -1), (1, 1, 1), default_opacity=1.0),
            box_organ("B1-A", "中层祖先", "B1-R", (-0.8, -0.8, -0.8), (0.8, 0.8, 0.8), default_opacity=0.5),
            box_organ("B1-D", "深层器官", "B1-A", (-0.5, -0.5, -0.5), (0.5, 0.5, 0.5), default_opacity=0.5),
        ],
    }


def _verify_b1(session: Session, records: list[dict[str, Any]]) -> list[Check]:
    checks: list[Check] = []
    after_hide = records[1]
    states = state_map(after_hide)
    checks.append(check("深层器官有效可见性", False, states["B1-D"]["visible"]))
    checks.append(check("继承来源标注为具体祖先 B1-A", "B1-A", states["B1-D"]["hidden_by"]))
    checks.append(check("隐藏原因", "ancestor_hidden", states["B1-D"]["hide_reason"]))
    checks.append(check("被隐藏祖先自身状态", False, states["B1-A"]["visible"]))
    checks.append(check("根器官仍可见", True, states["B1-R"]["visible"]))
    checks.append(check("根透明度乘法", 0.5, states["B1-R"]["opacity_effective"], tol=1e-9))
    checks.append(check("中层透明度乘法(0.5*0.5)", 0.25, states["B1-A"]["opacity_effective"], tol=1e-9))
    checks.append(check("深层透明度乘法(0.5*0.25)", 0.125, states["B1-D"]["opacity_effective"], tol=1e-9))

    clip_record = records[2]
    clip = clip_record["clip"]
    checks.append(check("深层隐藏时剖切判定未命中", "miss", clip["status"]))
    checks.append(check("未命中分类", "target_hidden", clip["reason_code"]))
    expand = [s for s in clip_record["suggestions"] if s["kind"] == "expand_ancestors"]
    checks.append(check("存在展开祖先建议", 1, len(expand)))
    if expand:
        sug = expand[0]
        checks.append(check("建议阻塞路径", ["B1-A"], sug["blocking_path"]))
        checks.append(check("建议引用未命中原因", True, any("clip_miss:B1-D:target_hidden" in r for r in sug["evidence_refs"])))
        for action in sug.get("action_sequence", [sug["action"]]):
            session.dispatch(action)
        checks.append(check("执行展开建议后剖切转为命中", "hit", session.clip_result["status"]))
        checks.append(check("展开后截面面积为正", True, session.clip_result["section_area"] > 0.1))
    return checks


# ---------------------------------------------------------------- B1b
def _verify_b1b(session: Session, records: list[dict[str, Any]]) -> list[Check]:
    checks: list[Check] = []
    clip_record = records[1]
    states = state_map(records[0])
    checks.append(check("根隐藏时深层继承来源为根", "B1-R", states["B1-D"]["hidden_by"]))
    clip = clip_record["clip"]
    checks.append(check("剖切未命中分类(根隐藏)", "target_hidden", clip["reason_code"]))
    expand = [s for s in clip_record["suggestions"] if s["kind"] == "expand_ancestors"]
    checks.append(check("展开路径指向根", ["B1-R"], expand[0]["blocking_path"] if expand else None))
    if expand:
        for action in expand[0].get("action_sequence", [expand[0]["action"]]):
            session.dispatch(action)
        checks.append(check("展开根后剖切命中", "hit", session.clip_result["status"]))
    return checks


# ---------------------------------------------------------------- B2
def _b2_data() -> dict[str, Any]:
    return {
        "seed": 202,
        "meta": base_meta(),
        "organs": [box_organ("B2-O", "偏移样本器官", None, (0, 0, 0), (2, 2, 2))],
    }


def _verify_b2(session: Session, records: list[dict[str, Any]]) -> list[Check]:
    checks: list[Check] = []
    far = records[0]["clip"]
    checks.append(check("平面远偏判定", "miss", far["status"]))
    checks.append(check("远偏原因分类", "plane_outside_bbox", far["reason_code"]))
    checks.append(check("远偏截面面积为零", 0.0, far["section_area"]))
    checks.append(check("正向偏移间隙", 8.0, far["miss_detail"]["gap_along_normal"], tol=1e-6))
    reposition = [s for s in records[0]["suggestions"] if s["kind"] == "reposition_plane"]
    checks.append(check("给出重新定位建议", 1, len(reposition)))
    if reposition:
        shift = reposition[0]["plane_shift"]
        checks.append(check("建议新偏移为包围盒中心", 1.0, shift["suggested_offset"], tol=1e-6))
        checks.append(check("偏移幅度(10→1)", 9.0, shift["magnitude"], tol=1e-6))
        # current offset is 10 along z; center is 1 -> magnitude 9
        session.dispatch(reposition[0]["action"])
        checks.append(check("执行重定位建议后命中", "hit", session.clip_result["status"]))
        checks.append(check("重定位后截面面积≈4", 4.0, session.clip_result["section_area"], tol=1e-6))

    negative = records[1]["clip"]
    checks.append(check("负向偏出分类", "plane_outside_bbox", negative["reason_code"]))
    checks.append(check("负向方向标注", "negative_normal", negative["miss_detail"]["direction"]))
    positive = records[2]["clip"]
    checks.append(check("中心平面正对照命中", "hit", positive["status"]))
    checks.append(check("中心截面面积≈4", 4.0, positive["section_area"], tol=1e-6))
    return checks


# ---------------------------------------------------------------- B3
def _b3_data() -> dict[str, Any]:
    return {
        "seed": 303,
        "meta": base_meta(),
        "organs": [box_organ("B3-O", "擦边样本器官", None, (0, 0, 0), (2, 2, 2))],
    }


def _verify_b3(session: Session, records: list[dict[str, Any]]) -> list[Check]:
    checks: list[Check] = []
    corner = records[0]["clip"]
    checks.append(check("角点相切判定未命中", "miss", corner["status"]))
    checks.append(check("角点相切分类仅擦边界", "grazing_boundary", corner["reason_code"]))
    checks.append(check("角点相切截面面积为零", 0.0, corner["section_area"]))
    tangent_face = records[1]["clip"]
    checks.append(check("面切判定未命中", "miss", tangent_face["status"]))
    checks.append(check("面切分类仅擦边界", "grazing_boundary", tangent_face["reason_code"]))
    checks.append(check("面切未形成内部截面", False, tangent_face["interior_cut"]))
    center = records[2]["clip"]
    checks.append(check("内部平面命中", "hit", center["status"]))
    checks.append(check("内部截面面积≈4", 4.0, center["section_area"], tol=1e-6))
    checks.append(check("命中三角形数>0", True, center["hit_triangle_count"] > 0))
    graze_sugs = [s for s in records[0]["suggestions"] if s["kind"] == "reposition_plane"]
    checks.append(check("擦边样本给出重定位建议", 1, len(graze_sugs)))
    if graze_sugs:
        checks.append(
            check(
                "擦边建议引用未命中原因",
                True,
                any("clip_miss:B3-O:grazing_boundary" in r for r in graze_sugs[0]["evidence_refs"]),
            )
        )
    return checks


# ---------------------------------------------------------------- B4
def _b4_data(threshold: float = 0.5) -> dict[str, Any]:
    return {
        "seed": 404,
        "meta": base_meta(threshold=threshold),
        "organs": [
            box_organ("B4-T", "完全重叠-目标", None, (-1, -1, -1), (1, 1, 0)),
            box_organ("B4-O", "完全重叠-遮挡", None, (-1, -1, 1), (1, 1, 2)),
        ],
    }


def _verify_b4(session: Session, records: list[dict[str, Any]]) -> list[Check]:
    checks: list[Check] = []
    record = records[0]
    checks.append(check("可见器官对数", 1, len(record["pairs"])))
    pair = record["pairs"][0] if record["pairs"] else {}
    checks.append(check("遮挡对键", "B4-O|B4-T", pair.get("key")))
    checks.append(check("遮挡器官", "B4-O", pair.get("occluder")))
    checks.append(check("目标器官", "B4-T", pair.get("target")))
    checks.append(check("完全重叠遮挡比=1", 1.0, pair.get("ratio"), tol=1e-12))
    checks.append(check("采样总数(4x4)", 16, pair.get("sampled")))
    checks.append(check("被挡采样数", 16, pair.get("blocked")))
    checks.append(check("记录为冲突", True, pair.get("conflict")))
    checks.append(check("冲突清单数量", 1, len(record["conflicts"])))
    hide_sugs = [s for s in record["suggestions"] if s["kind"] == "hide_upper"]
    checks.append(check("给出隐藏上层建议", 1, len(hide_sugs)))
    if hide_sugs:
        sug = hide_sugs[0]
        checks.append(check("隐藏建议覆盖冲突", 1, sug["coverage"]))
        checks.append(check("隐藏建议引用冲突项", True, any("conflict:B4-O->B4-T" in r for r in sug["evidence_refs"])))
        checks.append(check("非祖先遮挡无级联警告", False, "cascade_warning" in sug))
        session.dispatch(sug["action"])
        checks.append(check("执行隐藏后遮挡对消失", 0, len(session.pairs)))

    fresh = fresh_session(_b4_data())
    fresh.dispatch({"op": "select", "id": "B4-T"})
    opacity_sugs = [s for s in fresh.records[-1]["suggestions"] if s["kind"] == "lower_opacity"]
    checks.append(check("给出降低透明度建议", 1, len(opacity_sugs)))
    if opacity_sugs:
        action = opacity_sugs[0]["action"]
        before = fresh.states["B4-O"].opacity_own
        fresh.dispatch(action)
        checks.append(check("透明度建议可执行并落值", action["value"], fresh.states["B4-O"].opacity_own, tol=1e-9))
        checks.append(check("兄弟器官透明度互不影响", 1.0, fresh.states["B4-T"].opacity_effective, tol=1e-9))
        checks.append(check("建议值确实低于原值", True, fresh.states["B4-O"].opacity_own < before))
    return checks


# ---------------------------------------------------------------- B5
def _b5_data(threshold: float = 0.4) -> dict[str, Any]:
    return {
        "seed": 505,
        "meta": base_meta(threshold=threshold),
        "organs": [
            box_organ("B5-T", "部分重叠-目标", None, (-1, -1, -1), (1, 1, 0)),
            box_organ("B5-O", "部分重叠-遮挡", None, (0, -1, 1), (1, 1, 2)),
        ],
    }


def _verify_b5(session: Session, records: list[dict[str, Any]]) -> list[Check]:
    checks: list[Check] = []
    pair = records[0]["pairs"][0]
    checks.append(check("部分重叠遮挡比=0.5", 0.5, pair["ratio"], tol=1e-12))
    checks.append(check("部分重叠采样数", 16, pair["sampled"]))
    checks.append(check("部分重叠被挡数", 8, pair["blocked"]))
    checks.append(check("阈值0.4时记为冲突", True, pair["conflict"]))

    strict = fresh_session(_b5_data(threshold=0.5))
    strict.dispatch({"op": "select", "id": "B5-T"})
    strict_pair = strict.records[-1]["pairs"][0]
    checks.append(check("严格阈值0.5下0.5不触发冲突", False, strict_pair["conflict"]))
    checks.append(check("阈值不影响几何比值", 0.5, strict_pair["ratio"], tol=1e-12))
    return checks


# ---------------------------------------------------------------- B6
def _b6_data() -> dict[str, Any]:
    return {
        "seed": 606,
        "meta": base_meta(),
        "organs": [
            box_organ("B6-P", "同名器官", None, (-1, -1, -1), (1, 1, 1)),
            box_organ("B6-C", "同名器官", "B6-P", (-0.4, -0.4, -0.4), (0.4, 0.4, 0.4)),
        ],
    }


def _verify_b6(session: Session, records: list[dict[str, Any]]) -> list[Check]:
    checks: list[Check] = []
    hier = session.hier
    checks.append(check("父子同名不影响编号唯一性", 2, len(hier.organs)))
    checks.append(check("两个编号名称相同", "同名器官", hier.organs["B6-C"].name))
    checks.append(check("树顺序根在前", ["B6-P", "B6-C"], hier.order))
    record = records[1]
    states = state_map(record)
    checks.append(check("隐藏同名父节点", False, states["B6-P"]["visible"]))
    checks.append(check("同名子节点继承来源按编号区分", "B6-P", states["B6-C"]["hidden_by"]))
    checks.append(check("状态表以编号区分同名器官", True, all(s["id"] in ("B6-P", "B6-C") for s in record["states"])))
    return checks


SAMPLES: list[BoundarySample] = [
    BoundarySample(
        "B1-deep-hidden",
        "深层隐藏与继承来源",
        "隐藏中层祖先 B1-A 后，深层 B1-D 一律不可见且来源标注 B1-A；透明度乘法继承；剖切目标因此返回 target_hidden 并给出展开路径建议。",
        _b1_data(),
        [
            {"op": "opacity", "id": "B1-R", "value": 0.5},
            {"op": "hide", "id": "B1-A"},
            {"op": "clip", "target": "B1-D", "normal": [0, 1, 0], "offset": 0.0},
        ],
        _verify_b1,
    ),
    BoundarySample(
        "B1b-root-source",
        "根节点隐藏的来源标注",
        "隐藏根 B1-R 时，深层器官的继承来源直接标注根编号，并给出根优先的展开路径。",
        _b1_data(),
        [
            {"op": "hide", "id": "B1-R"},
            {"op": "clip", "target": "B1-D", "normal": [0, 1, 0], "offset": 0.0},
        ],
        _verify_b1b,
    ),
    BoundarySample(
        "B2-clip-offset",
        "剖切平面整体偏出包围盒",
        "平面 z=10 与 z=-3 均不与 [0,2]^3 包围盒相交，分类 plane_outside_bbox；重定位建议把偏移拉到中心 1.0，执行后命中。",
        _b2_data(),
        [
            {"op": "clip", "target": "B2-O", "normal": [0, 0, 1], "offset": 10.0},
            {"op": "clip", "target": "B2-O", "normal": [0, 0, 1], "offset": -3.0},
            {"op": "clip", "target": "B2-O", "normal": [0, 0, 1], "offset": 1.0},
        ],
        _verify_b2,
    ),
    BoundarySample(
        "B3-clip-graze",
        "剖切仅擦到边界",
        "斜平面过立方体角点得到零面积截面；平面与顶面共面时未形成内部截面；二者分类 grazing_boundary，中心平面正对照命中。",
        _b3_data(),
        [
            {"op": "clip", "target": "B3-O", "normal": [1, 1, 1], "offset": 6.0},
            {"op": "clip", "target": "B3-O", "normal": [0, 0, 1], "offset": 2.0},
            {"op": "clip", "target": "B3-O", "normal": [0, 1, 0], "offset": 1.0},
        ],
        _verify_b3,
    ),
    BoundarySample(
        "B4-overlap-full",
        "器官完全重叠（投影全覆盖）",
        "前后两个同投影盒体，步长 0.5 采样 16 点全部被挡，遮挡比 1.0 并记冲突；隐藏建议可解除，透明度建议可执行。",
        _b4_data(),
        [{"op": "select", "id": "B4-T"}],
        _verify_b4,
    ),
    BoundarySample(
        "B5-overlap-partial",
        "器官部分重叠与阈值边界",
        "遮挡盒只覆盖一半采样列，遮挡比恰为 0.5；阈值 0.4 记冲突、阈值 0.5 按严格超过不记冲突。",
        _b5_data(),
        [{"op": "select", "id": "B5-T"}],
        _verify_b5,
    ),
    BoundarySample(
        "B6-same-name",
        "父子同名但编号不同",
        "父 B6-P 与子 B6-C 同名“同名器官”，装载与状态表以编号为准，隐藏传播来源标注 B6-P。",
        _b6_data(),
        [
            {"op": "select", "id": "B6-C"},
            {"op": "hide", "id": "B6-P"},
        ],
        _verify_b6,
    ),
]


def hierarchy_error_cases() -> list[dict[str, Any]]:
    dup = {
        "seed": 707,
        "meta": base_meta(),
        "organs": [
            box_organ("DUP", "重复甲", None, (0, 0, 0), (1, 1, 1)),
            box_organ("DUP", "重复乙", None, (1, 1, 1), (2, 2, 2)),
        ],
    }
    cycle = {
        "seed": 808,
        "meta": base_meta(),
        "organs": [
            box_organ("CYA", "环A", "CYB", (0, 0, 0), (1, 1, 1)),
            box_organ("CYB", "环B", "CYC", (1, 0, 0), (2, 1, 1)),
            box_organ("CYC", "环C", "CYA", (0, 1, 0), (1, 2, 1)),
        ],
    }
    dangling = {
        "seed": 909,
        "meta": base_meta(),
        "organs": [box_organ("DAN", "悬空父引用", "MISSING", (0, 0, 0), (1, 1, 1))],
    }
    return [
        {"id": "E1-duplicate-id", "kind": "E_HIER", "data": dup, "expect_node": "DUP"},
        {"id": "E2-parent-cycle", "kind": "E_HIER", "data": cycle, "expect_node": "CYA"},
        {"id": "E3-dangling-parent", "kind": "E_HIER", "data": dangling, "expect_node": "DAN"},
    ]


def boundary_checklist() -> list[dict[str, Any]]:
    checklist = []
    for sample in SAMPLES:
        checklist.append(
            {
                "sample_id": sample.id,
                "title": sample.title,
                "baseline": sample.scenario,
                "ops": sample.ops,
                "expected": "由 anatomy_kernel.validate 逐项断言并写入 validation_summary.json",
            }
        )
    for case in hierarchy_error_cases():
        checklist.append(
            {
                "sample_id": case["id"],
                "title": f"层级错误基准 {case['kind']}",
                "baseline": f"装载应拒绝并返回 {case['kind']}，冲突节点 {case['expect_node']}",
                "ops": [],
                "expected_error_code": case["kind"],
                "expected_node": case["expect_node"],
            }
        )
    checklist.append(
        {
            "sample_id": "E4-op-rejection",
            "title": "未知操作码与透明度越界",
            "baseline": "E_OP 拒绝该操作且已提交状态不变；坏操作夹具见 data/bad_ops.jsonl",
            "ops": [
                {"op": "unknown-code", "id": "O01"},
                {"op": "opacity", "id": "O01", "value": 1.7},
            ],
            "expected_error_code": "E_OP",
        }
    )
    checklist.append(
        {
            "sample_id": "E5-snapshot-version",
            "title": "快照层级版本不符",
            "baseline": "用其它层级定义的快照启动回退加载应被拒绝并返回 E_SNAPSHOT 指明版本差异",
            "expected_error_code": "E_SNAPSHOT",
        }
    )
    return checklist
