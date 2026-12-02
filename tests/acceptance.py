#!/usr/bin/env python3
"""验收测试：小型景观网格核对布局、阻断边、光照判定与快照续算一致性。"""

import copy
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kernel import diagnostics, engine, generator, snapshot
from kernel.errors import KernelError
from kernel.loader import parse_scene
from kernel.season import advance_month, initial_canopy

FAILED = []


def check(name, cond, info=""):
    if cond:
        print("PASS %s" % name)
    else:
        FAILED.append(name)
        print("FAIL %s  %s" % (name, info))


def expect_error(name, code, fn):
    try:
        fn()
    except KernelError as err:
        check(name, err.code == code, "得到 %s 期望 %s" % (err.code, code))
        return err
    check(name, False, "未抛出 %s" % code)
    return None


def small_scene_dict():
    """5x3 手工场景：y=1 为主游步道，x=2 上下为 ROCK，形成唯一走廊。"""
    blocks = []
    for y in range(3):
        for x in range(5):
            bid = "B%04d" % (y * 5 + x)
            if (x, y) in ((2, 0), (2, 2)):
                ground, density = "ROCK", 0.0
            elif y == 1:
                ground = "PATH"
                density = 0.35 if x == 2 else 0.1
            else:
                ground, density = "MEADOW", 0.1
            if (x, y) == (4, 0):
                ground, density = "ROCK", 0.9  # SP1 旁的高密度遮挡源（禁建，不参与通行）
            blocks.append({"id": bid, "x": x, "y": y, "aspect": "S",
                           "vegetation_density": density, "ground_type": ground})
    return {
        "scene_id": "accept_small", "seed": 1,
        "grid": {"width": 5, "height": 3},
        "blocks": blocks,
        "entrances": [{"id": "EN1", "block": "B0005"}],
        "spots": [{"id": "SP1", "block": "B0009"}],
        "rules": {},
        "months": [
            {"month": m, "growth_rate": 0.5,
             "sun_altitudes": [0, 10, 20, 30, 40, 50]}
            for m in (1, 2, 3)
        ],
    }


def test_layout_and_reachability():
    scene = parse_scene(small_scene_dict())
    result = engine.run(scene)
    layout = result["layout"]
    check("布局: 单一分区", len(layout["zones"]) == 1, str(layout["zones"]))
    check("布局: 景点与入口同区",
          layout["spot_zone"]["SP1"] == layout["entrance_zone"]["EN1"])
    m1, m2 = result["months"][0], result["months"][1]
    sp1_m1 = m1["reachability"]["spots"][0]
    sp1_m2 = m2["reachability"]["spots"][0]
    check("月1: SP1 可达", sp1_m1["reachable"] and sp1_m1["entrances"] == ["EN1"])
    check("月2: SP1 失联", not sp1_m2["reachable"])
    edge = sp1_m2["blocking_edge"]
    check("月2: 最近阻断边端点", edge is not None
          and {edge["from"], edge["to"]} == {"B0007", "B0008"}, str(edge))
    check("月2: 阻断边代价=5.0", edge and abs(edge["cost"] - 5.0) < 1e-9)
    check("月2: 阻断边分量归属", edge and edge["component"] == sp1_m2["component"]
          and edge["far_component"] != edge["component"])
    check("月2: 遮蔽带清单含 B0007", "B0007" in m2["occluded_blocks"])
    delta = [c for c in m2["cost_changes"] if c["block"] == "B0007"]
    check("月2: 通行代价变化量 1.0->5.0",
          len(delta) == 1 and delta[0]["from"] == 1.0 and delta[0]["to"] == 5.0)
    return scene, result


def test_light(result):
    light_m1 = result["months"][0]["light"]["SP1"]
    check("光照: 遮挡角=90", abs(light_m1["shade_angle"] - 90.0) < 1e-9)
    check("光照: 受光比例=0", light_m1["lit_ratio"] == 0.0)
    check("光照: 遮挡源 B0004@N",
          light_m1["occluders"] == [{"block": "B0004", "direction": "N"}])
    shade = result["long_shade"]
    check("长期阴影: SP1 被标记", len(shade) == 1 and shade[0]["spot"] == "SP1")
    check("长期阴影: 连续月份 1,2,3", shade and shade[0]["months"] == [1, 2, 3])


def test_input_errors():
    base = small_scene_dict()

    bad = copy.deepcopy(base)
    bad["blocks"][0]["x"] = 99
    err = expect_error("E_INPUT: 坐标越界", "E_INPUT", lambda: parse_scene(bad))
    check("E_INPUT 越界携带区块与字段",
          err.details.get("block") == "B0000" and err.details.get("field") == "x")

    bad = copy.deepcopy(base)
    bad["blocks"][1]["id"] = "B0000"
    expect_error("E_INPUT: 重复区块编号", "E_INPUT", lambda: parse_scene(bad))

    bad = copy.deepcopy(base)
    bad["blocks"][0]["aspect"] = "NNE"
    expect_error("E_INPUT: 坡向非法", "E_INPUT", lambda: parse_scene(bad))

    bad = copy.deepcopy(base)
    bad["months"][0]["growth_rate"] = 0
    expect_error("E_INPUT: 生长率非正", "E_INPUT", lambda: parse_scene(bad))


def test_layout_error():
    raw = small_scene_dict()
    for b in raw["blocks"]:
        if (b["x"], b["y"]) in ((3, 0), (3, 1), (3, 2)):
            b["ground_type"] = "ROCK"
            b["vegetation_density"] = 0.0
    err = expect_error("E_LAYOUT: 景点被禁建带隔离", "E_LAYOUT",
                       lambda: engine.run(parse_scene(raw)))
    detail = err.details.get("spot SP1 的隔离禁建区块", "") if err else ""
    check("E_LAYOUT: 列出全部阻塞禁建区块",
          "B0008" in detail and "B0013" in detail and "B0004" in detail, detail)


def test_season_and_light_errors():
    scene = parse_scene(small_scene_dict())
    canopy = initial_canopy(scene)
    expect_error("E_SEASON: 缺月相参数", "E_SEASON",
                 lambda: advance_month(scene, canopy, None))

    raw = small_scene_dict()
    raw["months"][1]["sun_altitudes"] = None
    expect_error("E_LIGHT: 缺太阳高度角序列", "E_LIGHT",
                 lambda: engine.run(parse_scene(raw)))


def test_snapshot_resume():
    scene = parse_scene(generator.generate(42, 12, 5, scene_id="autumn_block",
                                           autumn_block=True))
    result = engine.run(scene, version="v1")
    with tempfile.TemporaryDirectory() as tmp:
        path = snapshot.save_snapshot(tmp, result)
        payload = snapshot.load_snapshot(path, expect_version="v1",
                                         expect_scene_id="autumn_block")
        merged = engine.verify_resume(scene, payload, "v1")
        check("快照续算: 与连续推演一致",
              merged["months"] == result["months"]
              and merged["long_shade"] == result["long_shade"])

        expect_error("E_VERSION: 版本不符拒绝加载", "E_VERSION",
                     lambda: snapshot.load_snapshot(path, expect_version="v0"))

        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        doc["payload"]["months"][0]["occluded_blocks"].append("B9999")
        tampered = os.path.join(tmp, "tampered.json")
        with open(tampered, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        expect_error("E_VERSION: 内容被改动拒绝加载", "E_VERSION",
                     lambda: snapshot.load_snapshot(tampered))

        bad_payload = copy.deepcopy(payload)
        bid = sorted(bad_payload["canopy"])[0]
        bad_payload["canopy"][bid] += 0.01
        err = expect_error("E_DIFF: 续算与连续推演不一致", "E_DIFF",
                           lambda: engine.verify_resume(scene, bad_payload, "v1"))
        check("E_DIFF: 携带字段名", bool(err and err.details.get("field")))


def test_generator_reproducible():
    a = generator.generate(42, 12, 5, scene_id="autumn_block", autumn_block=True)
    b = generator.generate(42, 12, 5, scene_id="autumn_block", autumn_block=True)
    check("生成器: 同种子结果一致", a == b)
    c = generator.generate(43, 12, 5, scene_id="autumn_block", autumn_block=True)
    check("生成器: 异种子结果不同", a != c)

    scene = parse_scene(a)
    result = engine.run(scene)
    lost_by_month = {
        m["month"]: [s["spot"] for s in m["reachability"]["spots"]
                     if not s["reachable"]]
        for m in result["months"]
    }
    check("样本: 秋季前 SP1 可达",
          all("SP1" not in lost_by_month[m] for m in range(1, 8)),
          str(lost_by_month))
    check("样本: 秋季主游步道遮断 SP1 失联",
          any("SP1" in lost for m, lost in lost_by_month.items() if m >= 8),
          str(lost_by_month))
    check("样本: SP2 全程可达",
          all("SP2" not in lost for lost in lost_by_month.values()))


def test_diagnostics_view(scene, result):
    text = diagnostics.render(scene, result, 1)
    check("诊断视图: 含阻断边清单", "B0007 -- B0008" in text)
    check("诊断视图: 阻断边代价标注", "代价=5.00" in text)
    check("诊断视图: 长期阴影遮挡源标注", "B0004@N" in text)
    check("诊断视图: 失联景点标记", "XX" in text and "EN" in text)
    m2 = result["months"][1]
    sp1 = m2["reachability"]["spots"][0]
    edge = sp1["blocking_edge"]
    check("诊断视图: 阻断边与结论逐条对应",
          ("%s -- %s" % (edge["from"], edge["to"]) in text)
          or ("%s -- %s" % (edge["to"], edge["from"]) in text))


def main():
    scene, result = test_layout_and_reachability()
    test_light(result)
    test_input_errors()
    test_layout_error()
    test_season_and_light_errors()
    test_snapshot_resume()
    test_generator_reproducible()
    test_diagnostics_view(scene, result)
    print()
    if FAILED:
        print("未通过 %d 项: %s" % (len(FAILED), ", ".join(FAILED)))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
