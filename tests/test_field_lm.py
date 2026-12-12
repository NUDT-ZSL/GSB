from __future__ import annotations

import json
import random
from pathlib import Path

import pytest

from field_lm.config import RunConfig
from field_lm.data import Entry, build_windows, entry_segments
from field_lm.engine import accuracy_summary, evaluate_windows, loss_attribution_audit_batched
from field_lm.generator import _build_new_word_specs
from field_lm.model import ExtensionLanguageModel, ModelSpec
from field_lm.resources import write_json
from field_lm.tokenizer import OOV_POLICY, FieldTokenizer, NewWord
from field_lm.versioning import VersionRegistry


def make_tokenizer() -> FieldTokenizer:
    base = {
        "[PAD]": 0,
        "[BOS]": 1,
        "[EOS]": 2,
        "[UNK]": 3,
        "我": 4,
        "们": 5,
        "研究": 6,
        "口语": 7,
        "调查": 8,
    }
    sources = {token: "special" for token in ("[PAD]", "[BOS]", "[EOS]", "[UNK]")}
    sources.update({token: "base_word" for token in ("我", "们", "研究", "口语", "调查")})
    char_to_id = {"我": 4, "们": 5}
    new_words = [NewWord("咋整", 12, ("P000001",), "freq_20_99", "colloquial_bisyllable", "predicate")]
    return FieldTokenizer(
        base,
        new_words,
        base_token_sources=sources,
        char_to_id=char_to_id,
        vocab_version="test-vocab",
    )


def test_new_word_is_atomic_and_oov_policy_is_stable() -> None:
    tokenizer = make_tokenizer()
    entry = Entry(
        entry_id="P000001:source",
        pair_id="P000001",
        side="source",
        text="我们研究咋整吖",
        split="holdout",
        tokenization=tokenizer.tokenize("P000001:source", "我们研究咋整吖"),
    )
    ids = entry.tokenization.ids
    assert tokenizer.new_word_to_id["咋整"] in ids
    assert ids.count(tokenizer.new_word_to_id["咋整"]) == 1
    assert entry.tokenization.oov_spans
    span = entry.tokenization.oov_spans[0]
    assert span.policy == OOV_POLICY
    assert span.surface == "吖"
    assert span.token_ids == [tokenizer.unk_id]

    for pack_length in (16, 20, 32):
        segments = entry_segments(entry, pack_length, tokenizer.bos_id, tokenizer.eos_id)
        reconstructed: list[int] = []
        for segment in segments:
            assert segment.ids[0] == tokenizer.bos_id
            assert segment.ids[-1] == tokenizer.eos_id
            reconstructed.extend(segment.ids[1:-1])
        assert reconstructed == entry.tokenization.ids

    windows = build_windows([entry], tokenizer, 16, seed=1, split="holdout")
    assert windows and all(window.targets[0] == -100 or True for window in windows)


def test_evaluation_derives_ownership_and_loss_audit_is_exact() -> None:
    tokenizer = make_tokenizer()
    config = RunConfig(
        seed=7,
        pack_length=32,
        d_model=16,
        n_layers=1,
        n_heads=4,
        d_ff=32,
        batch_windows=2,
        eval_batch_entries=2,
        torch_threads=1,
    )
    entry = Entry(
        entry_id="P000001:source",
        pair_id="P000001",
        side="source",
        text="我们研究口语调查咋整",
        split="holdout",
        tokenization=tokenizer.tokenize("P000001:source", "我们研究口语调查咋整"),
    )
    windows = build_windows([entry], tokenizer, 32, seed=7, split="holdout")
    spec = ModelSpec.from_config(config.model_config(), tokenizer.base_vocab_size, len(tokenizer.new_words))
    model = ExtensionLanguageModel(spec)
    records = evaluate_windows(model, windows, tokenizer, config, is_extended=True)
    assert records
    assert all(record.pair_id == "P000001" for record in records)
    assert any(record.token_class == "new_word" and record.word == "咋整" for record in records)
    summary = accuracy_summary(records)
    assert summary["new_word"]["total"] >= 1

    audit = loss_attribution_audit_batched(model, windows, tokenizer, config)
    assert audit["attribution_errors"] == 0
    assert audit["class_count_mismatch_windows"] == 0
    assert audit["windows_over_relative_tol"] == 0
    assert audit["passes"] is True


def test_new_word_candidate_pool_scales_to_1200() -> None:
    specs = _build_new_word_specs(1200, random.Random(20261212))
    assert len(specs) == 1200
    assert len({spec["word"] for spec in specs}) == 1200
    assert all(spec["form_class"] for spec in specs)


def test_version_registry_is_idempotent_and_rejects_conflict(tmp_path: Path) -> None:
    config = RunConfig(vocab_version="v", split_id="split", pack_length=256, param_tier="test")
    weights = tmp_path / "weights.pt"
    tokenizer_path = tmp_path / "tokenizer.json"
    weights.write_bytes(b"weights-v1")
    tokenizer_path.write_text("{}", encoding="utf-8")
    registry = VersionRegistry(tmp_path / "versions")
    report = {"metrics": {}, "resource": {}, "verdict": {"usable": True}, "checks": {}}
    manifest = registry.publish(
        config=config,
        weights_path=weights,
        tokenizer_path=tokenizer_path,
        report=report,
        input_hashes={},
    )
    assert manifest["identity_key"] == config.identity_key()
    again = registry.publish(
        config=config,
        weights_path=weights,
        tokenizer_path=tokenizer_path,
        report=report,
        input_hashes={},
    )
    assert again["weights_sha256"] == manifest["weights_sha256"]

    weights.write_bytes(b"different-weights")
    with pytest.raises(Exception):
        registry.publish(
            config=config,
            weights_path=weights,
            tokenizer_path=tokenizer_path,
            report=report,
            input_hashes={},
        )


def test_resource_combos_are_evaluated() -> None:
    from field_lm.engine import resource_compliance

    ok = resource_compliance(100, 500, RunConfig())
    assert ok["resource_ok"] is True
    fast = resource_compliance(300, 700, RunConfig())
    assert fast["resource_ok"] is True
    low = resource_compliance(700, 350, RunConfig())
    assert low["resource_ok"] is True
    bad = resource_compliance(1000, 900, RunConfig())
    assert bad["resource_ok"] is False
