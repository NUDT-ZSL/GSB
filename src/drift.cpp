#include "drift.h"

#include <algorithm>
#include <cmath>
#include <cstring>

namespace rbd {
namespace {

// Deterministic xoshiro256** so results are bit-stable across builds/runs.
class Xoshiro256 {
 public:
  explicit Xoshiro256(std::uint64_t seed) {
    // SplitMix64 seeding.
    std::uint64_t z = seed + 0x9e3779b97f4a7c15ULL;
    for (auto& s : state_) {
      z += 0x9e3779b97f4a7c15ULL;
      std::uint64_t x = z;
      x = (x ^ (x >> 30)) * 0xbf58476d1ce4e5b9ULL;
      x = (x ^ (x >> 27)) * 0x94d049bb133111ebULL;
      s = x ^ (x >> 31);
    }
  }

  std::uint64_t next() {
    const std::uint64_t result = rotl(state_[1] * 5ULL, 7) * 9ULL;
    const std::uint64_t t = state_[1] << 17;
    state_[2] ^= state_[0];
    state_[3] ^= state_[1];
    state_[1] ^= state_[2];
    state_[0] ^= state_[3];
    state_[2] ^= t;
    state_[3] = rotl(state_[3], 45);
    return result;
  }

  // Uniform in [0, 1).
  double uniform01() {
    return static_cast<double>(next() >> 11) * 0x1.0p-53;
  }

  // Uniform integer in [0, n); n must be positive.
  std::size_t index(std::size_t n) {
    return static_cast<std::size_t>(uniform01() *
                                    static_cast<double>(n));
  }

 private:
  static std::uint64_t rotl(std::uint64_t x, int k) {
    return (x << k) | (x >> (64 - k));
  }
  std::uint64_t state_[4] = {0, 0, 0, 0};
};

struct Pooled {
  double weight_sum = 0.0;
  double weighted_sum = 0.0;
};

double pooledRatio(const Pooled& p) {
  return p.weight_sum > 0.0 ? p.weighted_sum / p.weight_sum : 0.0;
}

double quantile(std::vector<double> values, double q) {
  if (values.empty()) {
    return 0.0;
  }
  std::sort(values.begin(), values.end());
  double pos = q * static_cast<double>(values.size() - 1);
  std::size_t lo = static_cast<std::size_t>(pos);
  std::size_t hi = std::min(lo + 1, values.size() - 1);
  double frac = pos - static_cast<double>(lo);
  return values[lo] * (1.0 - frac) + values[hi] * frac;
}

}  // namespace

std::vector<DriftPoint> analyticDriftSequence(
    const std::vector<std::vector<DriftBlock>>& experiments,
    double z_multiplier, double min_halfwidth) {
  const std::size_t n = experiments.size();
  std::vector<DriftPoint> points(n);

  Pooled prefix;
  double baseline_ratio = 0.0;

  for (std::size_t t = 0; t < n; ++t) {
    Pooled current;
    double exp_w = 0.0;
    double exp_w_r2 = 0.0;
    for (const auto& blk : experiments[t]) {
      prefix.weight_sum += blk.weight;
      prefix.weighted_sum += blk.weight * blk.ratio;
      current.weight_sum += blk.weight;
      current.weighted_sum += blk.weight * blk.ratio;
      exp_w += blk.weight;
      exp_w_r2 += blk.weight * blk.ratio * blk.ratio;
    }
    double cum = pooledRatio(prefix);
    double current_ratio = pooledRatio(current);
    if (t == 0) {
      baseline_ratio = current_ratio;
    }
    // Weighted empirical variance of the current experiment's block ratios
    // around that experiment's own ratio: the same quantity the block-level
    // resampling reference estimates independently.
    double variance = 0.0;
    if (exp_w > 0.0) {
      double mean_r2 = exp_w_r2 / exp_w;
      variance = std::max(0.0, mean_r2 - current_ratio * current_ratio);
    }
    double effective_n = std::max(1.0,
                                  static_cast<double>(experiments[t].size()));
    double half = z_multiplier * std::sqrt(variance / effective_n);
    if (!(half > min_halfwidth)) {
      half = min_halfwidth;
    }
    points[t].cumulative_ratio = cum;
    points[t].half_width = half;
  }

  if (n > 0) {
    for (std::size_t t = 0; t < n; ++t) {
      double wsum = 0.0;
      double whits = 0.0;
      for (const auto& blk : experiments[t]) {
        wsum += blk.weight;
        whits += blk.weight * blk.ratio;
      }
      double current_ratio = wsum > 0.0 ? whits / wsum : 0.0;
      DriftPoint& p = points[t];
      p.drift = current_ratio - baseline_ratio;
      p.lo = p.drift - p.half_width;
      p.hi = p.drift + p.half_width;
    }
  }
  return points;
}

DriftQuantiles bootstrapDriftSequence(
    const std::vector<std::vector<DriftBlock>>& experiments,
    int replications, std::uint64_t seed) {
  const std::size_t n = experiments.size();
  DriftQuantiles out;
  out.lo.assign(n, 0.0);
  out.hi.assign(n, 0.0);
  out.means.assign(n, 0.0);
  if (n == 0 || replications <= 0) {
    return out;
  }

  std::vector<std::vector<double>> drift_draws(n);
  for (auto& v : drift_draws) {
    v.reserve(replications);
  }

  Xoshiro256 rng(seed);

  // Flatten blocks while recording each experiment's start/end offsets. For
  // every replication we redraw whole blocks (never splitting a block) inside
  // the current experiment, recompute that experiment's ratio and its drift
  // versus the replicated first-experiment ratio. This independently
  // estimates the same per-experiment sampling uncertainty the analytic
  // interval models, but through Monte Carlo resampling rather than a formula.
  std::vector<DriftBlock> prefix_blocks;
  std::vector<std::size_t> prefix_sizes(n, 0);
  for (std::size_t t = 0; t < n; ++t) {
    prefix_blocks.insert(prefix_blocks.end(), experiments[t].begin(),
                         experiments[t].end());
    prefix_sizes[t] = prefix_blocks.size();
  }

  for (int rep = 0; rep < replications; ++rep) {
    double base_ratio = 0.0;
    for (std::size_t t = 0; t < n; ++t) {
      // Resample whole blocks inside the current experiment only: this
      // estimates the sampling uncertainty of that experiment's ratio, which
      // is the quantity the analytic drift interval is built around.
      const std::size_t start = t == 0 ? 0 : prefix_sizes[t - 1];
      const std::size_t m = prefix_sizes[t] - start;
      double weight_sum = 0.0;
      double weighted_sum = 0.0;
      for (std::size_t k = 0; k < m; ++k) {
        const DriftBlock& blk = prefix_blocks[start + rng.index(m)];
        weight_sum += blk.weight;
        weighted_sum += blk.weight * blk.ratio;
      }
      double cum = weight_sum > 0.0 ? weighted_sum / weight_sum : 0.0;
      if (t == 0) {
        base_ratio = cum;
      }
      drift_draws[t].push_back(cum - base_ratio);
    }
  }

  for (std::size_t t = 0; t < n; ++t) {
    auto& v = drift_draws[t];
    out.lo[t] = quantile(v, 0.025);
    out.hi[t] = quantile(v, 0.975);
    double sum = 0.0;
    for (double x : v) {
      sum += x;
    }
    out.means[t] = sum / static_cast<double>(v.size());
  }
  return out;
}

}  // namespace rbd
