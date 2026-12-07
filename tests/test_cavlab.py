"""cavlab 核心算法单元测试（python3 -m unittest discover -s tests）。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cavlab.config import load_config
from cavlab.dft import direct_dft, radix2_fft
from cavlab.match import match_observation
from cavlab.refine import refine_main_frequency
from cavlab.spectrum import analyze_frame, band_energies_from_power, hann_window


class TestDFT(unittest.TestCase):
    def test_radix2_matches_direct_dft(self):
        rng = np.random.default_rng(0)
        for n in (1, 2, 4, 16, 256, 1024):
            x = rng.standard_normal(n) + 0.5j * rng.standard_normal(n)
            ours = radix2_fft(x)
            ref = direct_dft(x)
            err = np.max(np.abs(ours - ref)) / (np.max(np.abs(ref)) + 1e-300)
            self.assertLess(err, 1e-10, f"N={n} rel err {err}")

    def test_radix2_matches_numpy(self):
        rng = np.random.default_rng(1)
        x = rng.standard_normal(4096)
        self.assertTrue(np.allclose(radix2_fft(x), np.fft.fft(x), rtol=1e-10, atol=1e-8))


class TestSpectrum(unittest.TestCase):
    def test_hann_amplitude_recovery(self):
        fs = 16000.0
        n = 4096
        k_bin = 380
        freq = k_bin * fs / n  # 恰好落在 FFT 频点上
        amplitude = 0.6
        t = np.arange(n) / fs
        x = amplitude * np.cos(2 * np.pi * freq * t + 0.3)
        spec = analyze_frame(x, fs)
        self.assertAlmostEqual(spec.amplitude[k_bin], amplitude, delta=0.01)
        self.assertAlmostEqual(spec.window_correction_coef, n / hann_window(n).sum(), places=6)

    def test_band_energy_parseval_ratio(self):
        fs = 16000.0
        n = 4096
        t = np.arange(n) / fs
        x = 0.5 * np.cos(2 * np.pi * 1500 * t) + 0.3 * np.cos(2 * np.pi * 3200 * t)
        cfg = load_config()
        bands = cfg["template_spec"]["bands"]
        spec = analyze_frame(x, fs)
        energies, total, _ = band_energies_from_power(spec.power_line, spec.freqs, bands)
        self.assertGreater(energies[3] / total, 0.6)
        self.assertGreater(energies[4] / total, 0.2)
        self.assertLess(abs(sum(energies) / total - 1.0), 1e-12)


class TestRefine(unittest.TestCase):
    def test_phase_diff_refines_offbin_frequency(self):
        cfg = load_config()
        fs = 16000.0
        n = 8192
        frame_length = 4096
        hop = 2048
        freq_true = 2437.7
        t = np.arange(n) / fs
        x = 0.9 * np.cos(2 * np.pi * freq_true * t + 0.7)
        from cavlab.spectrum import analyze_recording

        result = analyze_recording(x, fs, cfg, cfg["template_spec"]["bands"])
        refined = refine_main_frequency(result, cfg, cfg["template_spec"]["bands"])
        self.assertLess(abs(refined["f_refined_hz"] - freq_true), 0.05)
        self.assertTrue(refined["phase_diff_applied"])
        self.assertEqual(refined["zero_pad_factor"], 8)


class TestMatchBranches(unittest.TestCase):
    def test_undetermined_when_mass_tiny(self):
        cfg = load_config()
        templates = {"bands": cfg["template_spec"]["bands"],
                     "morphologies": cfg["template_spec"]["morphologies"]}
        result = match_observation([1e-5] * 6, templates, cfg)
        self.assertEqual(result["decision"], "UNDETERMINED")

    def test_incipient_vector_matches_m1(self):
        cfg = load_config()
        templates = {"bands": cfg["template_spec"]["bands"],
                     "morphologies": cfg["template_spec"]["morphologies"]}
        result = match_observation([0.13, 0.10, 0.09, 0.18, 0.13, 0.06], templates, cfg)
        self.assertEqual(result["selected_template_id"], "M1_INCIPIENT")
        self.assertIn("B04", result["selected_reason_band_ids"])

    def test_silent_branch(self):
        cfg = load_config()
        templates = {"bands": cfg["template_spec"]["bands"],
                     "morphologies": cfg["template_spec"]["morphologies"]}
        result = match_observation([], templates, cfg, silent=True)
        self.assertEqual(result["decision"], "UNDETERMINED")
        self.assertEqual(result["reason_code"], "LOW_ENERGY")


class TestPadding(unittest.TestCase):
    def test_non_pow2_length_pads_and_records_valid_count(self):
        from cavlab.spectrum import analyze_recording
        from cavlab.dft import next_pow2

        cfg = load_config()
        fs = 16000.0
        n = 3333
        t = np.arange(n) / fs
        x = 0.5 * np.cos(2 * np.pi * 1200.3 * t)
        result = analyze_recording(x, fs, cfg, cfg["template_spec"]["bands"])
        framing = result["framing"]
        self.assertFalse(framing["length_is_pow2"])
        self.assertEqual(framing["actual_valid_samples"], n)
        self.assertEqual(framing["base_fft_length"], next_pow2(n))
        self.assertEqual(framing["per_frame_zero_pad"], [next_pow2(n) - n])


if __name__ == "__main__":
    unittest.main(verbosity=2)
