from __future__ import annotations

import numpy as np

from patrol_hint.alert import apply_alert_step, audit_alert_reference
from patrol_hint.models import AlertConfig, KernelState


def test_alert_is_bounded_and_decays_to_exact_zero():
    config = AlertConfig(
        gain_per_visible_step=40,
        stationary_decay_per_step=7,
        unseen_decay_per_step=7,
        disengaged_after_steps=2,
        disengaged_decay_per_step=13,
        maximum=100,
    )
    state = KernelState()
    for _ in range(20):
        apply_alert_step(state, 0, (1, 1), True, False, config)
    assert state.alert == 100.0
    for _ in range(50):
        apply_alert_step(state, 0, (1, 1), False, False, config)
    assert state.alert == 0.0
    assert not np.signbit(np.asarray(state.alert))


def test_stationary_and_disengaged_decay_are_reported():
    config = AlertConfig(
        gain_per_visible_step=50,
        stationary_decay_per_step=1,
        unseen_decay_per_step=2,
        disengaged_after_steps=2,
        disengaged_decay_per_step=5,
        maximum=100,
    )
    state = KernelState(alert=40.0, previous_player=(2, 2), unseen_streak=0)
    detail_1 = apply_alert_step(state, 0, (2, 2), False, False, config)
    assert detail_1["stationary"] is True
    assert detail_1["decay_applied"] == 1.0
    detail_2 = apply_alert_step(state, 1, (2, 2), False, False, config)
    assert detail_2["disengaged"] is True
    assert detail_2["decay_applied"] == 6.0
    assert state.alert == 33.0


def test_numpy_reference_audit():
    assert audit_alert_reference([0, 1, 2], [0, 1, 2], maximum=10)["ok"] is True
    mismatch = audit_alert_reference([0, 1, 3], [0, 1, 2], maximum=10)
    assert mismatch["ok"] is False
    assert mismatch["first_mismatch_step"] == 2
