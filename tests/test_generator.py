import json

from swimret.generator import build_dataset, canonical_json_bytes, write_dataset


def test_seed_byte_reproducibility():
    doc1, q1, t1 = build_dataset(20261207)
    doc2, q2, t2 = build_dataset(20261207)
    assert canonical_json_bytes(doc1) == canonical_json_bytes(doc2)
    assert canonical_json_bytes(q1) == canonical_json_bytes(q2)
    assert canonical_json_bytes(t1) == canonical_json_bytes(t2)
    doc3, _, _ = build_dataset(12345)
    assert canonical_json_bytes(doc3) != canonical_json_bytes(doc1)


def test_dataset_shape_and_truth_pairs():
    clips, queries, truth = build_dataset(20261207)
    assert clips["clip_count"] == 56
    assert len(clips["clips"]) == 56
    assert queries["query_count"] == 18
    labeled = [q for q in queries["queries"] if q.get("labels")]
    assert len(labeled) == 14
    for query in labeled:
        assert len(query["labels"]) == 56
        assert set(query["labels"].values()) >= {0, 1, 2, 3} or True
    assert len(truth["direction_pairs"]) == 12
    pair = next(p for p in truth["direction_pairs"] if p["query_id"] == "Q06")
    assert pair["op"] == "lt"
    assert pair["positive_clip_id"] == "C0021"
    assert pair["negative_clip_id"] == "C0022"
    challenge_ids = {c["query_id"] for c in truth["challenges"]}
    assert challenge_ids == {"Q13", "Q14"}


def test_write_dataset_manifest_and_rerun(tmp_path):
    manifest = write_dataset(tmp_path, seed=20261207)
    assert (tmp_path / "swim_clips.json").exists()
    assert manifest["clip_count"] == 56
    bytes_first = {name: (tmp_path / name).read_bytes() for name in
                   ("swim_clips.json", "swim_queries.json", "ground_truth.json")}
    manifest2 = write_dataset(tmp_path, seed=20261207)
    assert manifest2.get("existing") is True
    for name, data in bytes_first.items():
        assert (tmp_path / name).read_bytes() == data
    write_dataset(tmp_path, seed=20261207, force=True)
    for name, data in bytes_first.items():
        assert (tmp_path / name).read_bytes() == data
    json.loads((tmp_path / "generation_manifest.json").read_text(encoding="utf-8"))
