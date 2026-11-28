from __future__ import annotations

import numpy as np

from seismic_exhibit.engine import compute_full


def test_amplification_peak_and_arrival_share_time_axis(project):
    computation = compute_full(project)
    amplification = computation.amplification
    assert amplification.cumulative_amplification > 0.0
    assert amplification.frequency_peak["magnitude"] > 0.0
    assert amplification.amplitude_peak is not None
    assert amplification.amplitude_peak["time"] >= computation.base_arrival
    assert amplification.time[amplification.amplitude_peak["sample_index"]] == (
        amplification.amplitude_peak["time"]
    )
    assert amplification.base_input_before_arrival_max_abs == 0.0


def test_structure_onset_matches_wavefront_arrival(project):
    computation = compute_full(project)
    structure = computation.structure
    assert structure.response_start_time == computation.base_arrival
    assert structure.onset_within_tolerance is True
    assert structure.onset_offset is not None
    assert structure.onset_offset <= project.time.alignment_tolerance
    assert structure.pre_onset_response_max_abs == 0.0
    assert structure.first_nonzero_response_time >= structure.first_excitation_sample_time


def test_newmark_response_is_finite_and_physically_scaled(project):
    computation = compute_full(project)
    structure = computation.structure
    assert np.all(np.isfinite(structure.displacements))
    assert np.all(np.isfinite(structure.story_drifts))
    assert np.all(np.isfinite(structure.drift_angles))
    assert np.max(np.abs(structure.drift_angles)) > 0.0
    assert np.max(np.abs(structure.drift_angles)) < 0.1

