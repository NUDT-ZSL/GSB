from swimret.vocab import (
    canonical_segment,
    normalize_stroke,
    parse_cycle,
    parse_rate,
    parse_seconds,
    parse_turn_marker,
)


def test_stroke_aliases_and_case():
    cases = {
        "自由泳": "freestyle", " 自由泳 ": "freestyle", "FREESTYLE": "freestyle",
        "FrEeStYlE": "freestyle", "爬泳": "freestyle", "FR": "freestyle",
        "蛙泳": "breaststroke", "蛙式": "breaststroke", "Breast": "breaststroke", "BR": "breaststroke",
        "仰泳": "backstroke", "Back": "backstroke", "BK": "backstroke",
        "蝶泳": "butterfly", "Butterfly": "butterfly", "FL": "butterfly", "海豚泳": "butterfly",
        "混合泳": "medley", "混合": "medley", "IM": "medley", "individual medley": "medley",
    }
    for raw, expected in cases.items():
        assert normalize_stroke(raw) == expected, raw
    assert normalize_stroke("狗刨") is None
    assert normalize_stroke(None) is None


def test_cycle_phrases():
    assert parse_cycle(3) == 3
    assert parse_cycle("第3周期") == 3
    assert parse_cycle("第三周期") == 3
    assert parse_cycle("第 12 个动作周期") == 12
    assert parse_cycle("Cycle 7") == 7
    assert parse_cycle("周期9") == 9
    assert parse_cycle("C08") == 8
    assert parse_cycle(-1) is None
    assert parse_cycle("") is None


def test_segment_keys():
    assert canonical_segment("50米") == "50m"
    assert canonical_segment("100m") == "100m"
    assert canonical_segment("25M") == "25m"
    assert canonical_segment("第一段") == "S1"
    assert canonical_segment("第3段") == "S3"
    assert canonical_segment("S2") == "S2"
    assert canonical_segment("seg10") == "S10"


def test_seconds_and_rate():
    assert parse_seconds(28.4) == 28.4
    assert parse_seconds("28.4s") == 28.4
    assert parse_seconds("1分02.3秒") == 62.3
    assert parse_seconds("1:02.3") == 62.3
    assert parse_seconds("缺失") is None
    assert parse_rate("52.3 次/分") == 52.3
    assert parse_rate(60) == 60.0


def test_turn_marker_vocabulary():
    assert parse_turn_marker("有")[0] is True
    assert parse_turn_marker("带转身")[0] is True
    assert parse_turn_marker(True)[0] is True
    assert parse_turn_marker(1)[0] is True
    assert parse_turn_marker("无转身")[0] is False
    assert parse_turn_marker("no")[0] is False
    assert parse_turn_marker(False)[0] is False
    assert parse_turn_marker(None)[0] is None
    assert parse_turn_marker("缺失")[0] is None
    state, _ = parse_turn_marker("奇怪标记")
    assert state is None
