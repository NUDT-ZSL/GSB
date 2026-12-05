from __future__ import annotations

from pathlib import Path

import pytest

from patrol_hint.errors import OUT_OF_BOUNDS, BusinessError
from patrol_hint.incremental import incremental_analyze
from patrol_hint.reference import verify_reference


def test_incremental_matches_full_and_preserves_prefix():
    result = incremental_analyze(Path("levels/seed_42"), 11, {"position": [6, 1]})
    inc = result["incremental"]
    assert inc["prefix_byte_identical"] is True
    assert inc["full_equivalent"] is True
    assert inc["comparison"]["equal"] is True
    assert inc["first_divergence_step"] is None
    assert inc["first_divergence_field"] is None
    assert inc["changed_step"] == 11
    assert inc["recomputed_count"] == len(inc["recomputed_steps"])
    assert inc["recomputed_steps"][0] == 11


def test_incremental_no_effect_converges_early():
    result = incremental_analyze(
        Path("levels/seed_42"),
        11,
        {"event": {"type": "pause"}},
    )
    inc = result["incremental"]
    assert inc["converged"] is True
    assert inc["convergence_step"] == 11
    assert inc["recomputed_count"] == 1
    assert inc["comparison"]["equal"] is True


def test_incremental_rejects_out_of_bounds_patch():
    with pytest.raises(BusinessError) as caught:
        incremental_analyze(Path("levels/seed_42"), 11, {"position": [999, 1]})
    assert caught.value.code == OUT_OF_BOUNDS


def test_generated_reference_passes():
    checked = verify_reference(Path("levels/seed_42"))
    assert checked["ok"] is True
    assert checked["first_failure"] is None
