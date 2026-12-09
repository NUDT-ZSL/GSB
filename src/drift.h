#pragma once

#include <cstdint>
#include <utility>
#include <vector>

namespace rbd {

// Minimal block view used by the drift model: weight and per-block ratio.
struct DriftBlock {
  double weight;
  double ratio;
};

// One point of the long-term cumulative sequence.
struct DriftPoint {
  double cumulative_ratio = 0.0;  // pooled weighted ratio over prefix 0..t
  double drift = 0.0;  // current experiment ratio minus the first-experiment
                       // baseline, so gradual drift is not diluted by a long
                       // stable prefix
  double half_width = 0.0;        // analytic interval half-width
  double lo = 0.0;
  double hi = 0.0;
};

// Deterministic analytic drift sequence over ordered experiments. Each
// experiment is represented by its pooled blocks.
std::vector<DriftPoint> analyticDriftSequence(
    const std::vector<std::vector<DriftBlock>>& experiments,
    double z_multiplier, double min_halfwidth);

// Independent block-level resampling reference. For every prefix t it draws
// whole experiments (and, inside each experiment, whole blocks) with
// replacement, recomputes the pooled-ratio drift, and returns the empirical
// 2.5%/97.5% quantiles. Fully deterministic for a fixed seed.
struct DriftQuantiles {
  std::vector<double> lo;
  std::vector<double> hi;
  std::vector<double> means;
};

DriftQuantiles bootstrapDriftSequence(
    const std::vector<std::vector<DriftBlock>>& experiments,
    int replications, std::uint64_t seed);

}  // namespace rbd
