# Auditory Masking Comparison

Recommended configuration: `fft_n256_64k`

Ranking: minimum perceptual distortion, then minimum bitrate occupancy.

| Rank | Config | Transform | Frame | Target bps | Effective bps | Distortion score | Audible ratio | Over bands | Reference |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | `fft_n256_64k` | `int_fft_lifting` | 256 | 64000 | 23463.9 | 0.000000 | 0.000000 | 0 | True |
| 2 | `wht_n128_48k` | `int_wht_sequency` | 128 | 48000 | 23621.1 | 0.000000 | 0.000000 | 0 | True |
| 3 | `fft_n512_96k` | `int_fft_lifting` | 512 | 96000 | 24513.7 | 0.000000 | 0.000000 | 0 | True |
| 4 | `wht_n256_64k` | `int_wht_sequency` | 256 | 64000 | 25125.5 | 0.000000 | 0.000000 | 0 | True |
| 5 | `wht_n512_96k` | `int_wht_sequency` | 512 | 96000 | 25806.6 | 0.000000 | 0.000000 | 0 | True |
| 6 | `fft_n128_48k` | `int_fft_lifting` | 128 | 48000 | 21903.3 | 0.020029 | 0.000743 | 1 | True |

## Recommended Configuration Over-Threshold Locations

| Frame | Band | Frequency range (Hz) | Threshold dB SPL | Noise dB SPL | Excess dB |
|---:|---:|---|---:|---:|---:|
