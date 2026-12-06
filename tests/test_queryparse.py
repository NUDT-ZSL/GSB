from swimret.generator import build_dataset
from swimret.queryparse import parse_query_text, slot_channels


def test_empty_and_garbage_return_E_QUERY():
    empty = parse_query_text("   ")
    assert empty["status"] == "E_QUERY"
    assert empty["raw_text"] == "   "
    garbage = parse_query_text("帮我把今天的训练视频按日期归档")
    assert garbage["status"] == "E_QUERY"
    assert "按日期归档" in garbage["residual"]


def test_generated_queries_match_intended_slots():
    _, queries_doc, truth_doc = build_dataset(20261207)
    truth_by_q = {q["query_id"]: q for q in truth_doc["queries"]}
    for entry in queries_doc["queries"]:
        qid = entry["query_id"]
        parsed = parse_query_text(entry["raw_text"], query_id=qid)
        if qid not in truth_by_q:
            if entry.get("kind") == "edge_invalid":
                assert parsed["status"] == "E_QUERY", qid
            else:
                # Q15/Q16 是无标注但可执行的查询，保留并参与检索
                assert parsed["status"] == "ok", qid
            continue
        assert parsed["status"] == "ok", (qid, parsed.get("error"))
        intended = truth_by_q[qid]["intended_slots"]
        slots = parsed["slots"]
        if intended.get("stroke"):
            assert slots["stroke"]["canonical"] == intended["stroke"], qid
        if intended.get("cycle") is not None:
            assert slots["cycle"]["value"] == intended["cycle"], qid
        for idx, timing in enumerate(intended.get("timing", [])):
            got = slots["timing"][idx]
            assert got["target"] == timing["target"], (qid, idx)
            assert got["op"] == timing["op"], (qid, idx, got)
            assert got["threshold"] == timing["threshold"], (qid, idx)
            assert got["threshold2"] == timing.get("threshold2"), (qid, idx)
            assert got["segment"] == timing.get("segment"), (qid, idx)
        if intended.get("turn"):
            assert slots["turn"]["wanted"] is True
        # 生成的有效描述不应留下未吸收残余
        assert parsed["residual"] == [], (qid, parsed["residual"])


def test_range_and_unit_expressions():
    parsed = parse_query_text("仰泳 第7周期 100米分段计时在 60.2 到 64.2 秒之间")
    timing = parsed["slots"]["timing"][0]
    assert timing["op"] == "between"
    assert timing["threshold"] == 60.2
    assert timing["threshold2"] == 64.2
    assert timing["segment"] == "100m"
    assert timing["unit"] == "s"

    cad = parse_query_text("蝶泳 划频高于 62 次/分")
    ct = cad["slots"]["timing"][0]
    assert ct["target"] == "cadence" and ct["op"] == "gt" and ct["threshold"] == 62.0
    assert slot_channels(cad)["cadence_turn"] is True

    low = parse_query_text("划频偏低 42 次/分")
    assert low["slots"]["timing"][0]["op"] == "lt"

    turn_no = parse_query_text("自由泳 不要带转身标记的片段")
    assert turn_no["slots"]["turn"]["wanted"] is False
    turn_yes = parse_query_text("自由泳 需要有转身标记")
    assert turn_yes["slots"]["turn"]["wanted"] is True


def test_stroke_only_query_is_executable():
    parsed = parse_query_text("自由泳")
    assert parsed["status"] == "ok"
    assert slot_channels(parsed) == {
        "stroke": True, "cycle": False, "split": False, "cadence_turn": False}
