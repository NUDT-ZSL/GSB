#include "kernel.h"

#include <algorithm>
#include <cmath>
#include <limits>
#include <map>
#include <stdexcept>

namespace rbd {
namespace {

BlockStat toBlockStat(const Record& rec) {
  BlockStat blk;
  blk.block_id = rec.block_id;
  blk.valid_channels = rec.valid_channels;
  blk.rare_channels = rec.rare_channels;
  blk.weight = rec.weight;
  blk.block_ratio = rec.valid_channels > 0
                        ? static_cast<double>(rec.rare_channels) /
                              static_cast<double>(rec.valid_channels)
                        : 0.0;
  return blk;
}

}  // namespace

std::map<std::string, BandReport> groupExperiments(
    const std::vector<Record>& records) {
  std::map<std::string, BandReport> bands;

  for (const auto& rec : records) {
    validateRecord(rec);
    BandReport& band = bands[rec.band_config];
    band.band_config = rec.band_config;

    auto it = std::find_if(
        band.experiments.begin(), band.experiments.end(),
        [&](const ExperimentResult& e) {
          return e.experiment_id == rec.experiment_id;
        });
    if (it == band.experiments.end()) {
      ExperimentResult exp;
      exp.band_config = rec.band_config;
      exp.experiment_id = rec.experiment_id;
      exp.min_weight = std::numeric_limits<double>::infinity();
      exp.max_weight = -std::numeric_limits<double>::infinity();
      band.experiments.push_back(std::move(exp));
      it = std::prev(band.experiments.end());
    }

    ExperimentResult& exp = *it;
    BlockStat blk = toBlockStat(rec);
    ++exp.block_count;
    exp.total_weight += blk.weight;
    // Zero-valid-channel blocks contribute weight to the denominator but have
    // block_ratio == 0, so they add no hit contribution. Full-hit blocks have
    // ratio == 1 and contribute fully on both sides.
    exp.weighted_hits += blk.weight * blk.block_ratio;
    if (blk.valid_channels == 0) {
      ++exp.zero_valid_blocks;
    }
    if (blk.valid_channels > 0 && blk.rare_channels == blk.valid_channels) {
      ++exp.full_hit_blocks;
    }
    exp.min_weight = std::min(exp.min_weight, blk.weight);
    exp.max_weight = std::max(exp.max_weight, blk.weight);
  }

  for (auto& kv : bands) {
    BandReport& band = kv.second;
    std::sort(band.experiments.begin(), band.experiments.end(),
              [](const ExperimentResult& a, const ExperimentResult& b) {
                return a.experiment_id < b.experiment_id;
              });
    for (auto& exp : band.experiments) {
      if (exp.total_weight <= 0.0) {
        throw std::runtime_error(
            "experiment with non-positive total weight: " +
            exp.experiment_id);
      }
      exp.ratio_estimate = exp.weighted_hits / exp.total_weight;
      exp.weight_spread =
          exp.min_weight > 0.0 ? exp.max_weight / exp.min_weight : 0.0;
    }
  }
  return bands;
}

}  // namespace rbd
