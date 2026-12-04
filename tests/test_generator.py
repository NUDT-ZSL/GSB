"""业务要求 6：固定种子生成器的可复现性与可配置性。"""

from __future__ import annotations

import json

import pytest

from archive_index.generator import GeneratorConfig, generate_catalog, generate_catalog_text


def test_same_seed_and_config_produce_byte_identical_files(tmp_path):
    config = GeneratorConfig(seed=123, record_count=500, year_mode="ordered", id_width=5)
    path_a = tmp_path / "a" / "catalog.txt"
    path_b = tmp_path / "b" / "catalog.txt"
    result_a = generate_catalog(path_a, config)
    result_b = generate_catalog(path_b, config)

    assert path_a.read_bytes() == path_b.read_bytes()
    assert result_a.sha256 == result_b.sha256
    assert result_a.byte_size == len(path_a.read_bytes())
    assert generate_catalog_text(config).encode("utf-8") == path_a.read_bytes()
    assert f"# seed: {config.seed}" in path_a.read_text(encoding="utf-8")


def test_different_seed_produces_different_catalog():
    config_a = GeneratorConfig(seed=1, record_count=1000)
    config_b = GeneratorConfig(seed=2, record_count=1000)
    assert generate_catalog_text(config_a) != generate_catalog_text(config_b)


def test_config_options_are_respected():
    config = GeneratorConfig(
        seed=9,
        record_count=300,
        year_min=2001,
        year_max=2005,
        year_mode="uniform",
        terms=["甲", "乙"],
        term_weights=[3.0, 1.0],
        min_terms=1,
        max_terms=2,
        security_weights={"public": 1.0},
    )
    text = generate_catalog_text(config)
    data_lines = [line for line in text.splitlines() if line and not line.startswith("#")]
    assert len(data_lines) == 300
    for line in data_lines:
        archive_id, terms, year, security = line.split("|")
        assert archive_id.isdigit()
        assert 2001 <= int(year) <= 2005
        assert set(terms.split(",")) <= {"甲", "乙"}
        assert security == "公开"


def test_ordered_year_mode_is_monotonic_and_covers_span():
    config = GeneratorConfig(
        seed=3, record_count=400, year_min=1990, year_max=1999, year_mode="ordered"
    )
    years = [
        int(line.split("|")[2])
        for line in generate_catalog_text(config).splitlines()
        if line and not line.startswith("#")
    ]
    assert years == sorted(years)
    assert set(years) == set(range(1990, 2000))


def test_security_ratio_config_changes_distribution():
    public_heavy = GeneratorConfig(seed=1, record_count=4000, security_weights={"public": 0.99})
    secret_heavy = GeneratorConfig(
        seed=1,
        record_count=4000,
        security_weights={"public": 0.01, "secret": 0.99},
    )

    def public_ratio(config: GeneratorConfig) -> float:
        levels = [
            line.split("|")[3]
            for line in generate_catalog_text(config).splitlines()
            if line and not line.startswith("#")
        ]
        return levels.count("公开") / len(levels)

    assert public_ratio(public_heavy) > 0.9
    assert public_ratio(secret_heavy) < 0.1


@pytest.mark.parametrize(
    "kwargs",
    [
        {"record_count": 0},
        {"year_min": 2020, "year_max": 2000},
        {"terms": []},
        {"year_mode": "bogus"},
        {"security_weights": {"bogus": 1.0}},
        {"min_terms": 0},
    ],
)
def test_invalid_config_rejected(kwargs):
    with pytest.raises(ValueError):
        GeneratorConfig(**kwargs).validate()


def test_config_json_roundtrip(tmp_path):
    config = GeneratorConfig(seed=5, record_count=77, terms=["甲", "乙"], year_min=1990, year_max=2020)
    config_path = tmp_path / "config.json"
    config_path.write_text(config.to_json(), encoding="utf-8")
    loaded = GeneratorConfig.from_dict(json.loads(config_path.read_text(encoding="utf-8")))
    assert loaded.to_json() == config.to_json()
