"""Deterministic synthetic multi-sensor degradation data generator.

Produces:
  * sensors.csv  long-format table: unit_id, time_h, channel, value
  * events.csv   per-unit event table: commission, failure (or censoring)

Channels are sampled at different native periods to exercise the
resampling logic. Roughly 10% of units lack the current channel to
exercise missing-channel handling. Units whose latent life exceeds the
observation horizon are right-censored.
"""
import numpy as np
import pandas as pd

from .config import Config

REGIME_MEAN_LIFE_H = {"low": 22000.0, "medium": 15000.0, "high": 9000.0}
REGIME_SPEED_RPM = {"low": 1480.0, "medium": 1780.0, "high": 2950.0}
CHANNEL_PERIOD_H = {"vibration_rms": 4.0, "temperature": 6.0, "speed": 2.0, "current": 8.0}


def generate(cfg: Config):
    rng = np.random.default_rng(cfg.seed)
    regimes = list(REGIME_MEAN_LIFE_H)
    event_rows = []
    sensor_frames = []
    for unit_idx in range(cfg.n_units):
        unit_id = f"U{unit_idx:04d}"
        regime = regimes[unit_idx % len(regimes)]
        commission = rng.uniform(0.0, cfg.max_commission_h)
        life = rng.lognormal(mean=np.log(REGIME_MEAN_LIFE_H[regime]), sigma=0.25)
        failure = commission + life
        censored = bool(failure > cfg.t_obs_h)
        t_end = min(failure, cfg.t_obs_h)

        vib_base = rng.uniform(1.6, 2.4)
        temp_base = rng.uniform(55.0, 65.0)
        cur_base = rng.uniform(35.0, 45.0)
        k_deg = rng.uniform(1.5, 2.2)  # degradation curvature
        missing = {"current"} if rng.random() < 0.10 else set()

        event_rows.append({
            "unit_id": unit_id,
            "regime": regime,
            "commission_h": commission,
            "failure_h": np.nan if censored else failure,
            "censored": int(censored),
            "true_life_h": life,
        })

        for channel, period in CHANNEL_PERIOD_H.items():
            if channel in missing:
                continue
            n = int((t_end - commission) / period)
            if n < 2:
                continue
            times = commission + period * (1 + np.arange(n))
            times = times + rng.uniform(-0.2, 0.2, n) * period
            age = times - commission
            d = np.clip(age / life, 0.0, None) ** k_deg
            if channel == "vibration_rms":
                values = vib_base * (1.0 + 2.5 * d) + rng.normal(0.0, 0.08 * (1.0 + d), n)
            elif channel == "temperature":
                values = temp_base + 22.0 * d + rng.normal(0.0, 0.8 * (1.0 + d), n)
            elif channel == "current":
                values = cur_base * (1.0 + 0.55 * d) + rng.normal(0.0, 1.0 * (1.0 + d), n)
            else:  # speed: roughly constant, regime dependent
                values = REGIME_SPEED_RPM[regime] + rng.normal(0.0, 4.0, n)
            sensor_frames.append(pd.DataFrame({
                "unit_id": unit_id, "time_h": times,
                "channel": channel, "value": values,
            }))

    events = pd.DataFrame(event_rows)
    sensors = pd.concat(sensor_frames, ignore_index=True)
    return sensors, events
