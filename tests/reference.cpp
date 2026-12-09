#include "reference.h"

#include <algorithm>
#include <cmath>
#include <limits>

namespace rbd_ref {

std::map<std::string, std::vector<RefExperiment>> referenceGroup(
    const std::vector<rbd::Record>& records) {
  std::map<std::string, std::map<std::string, RefExperiment>> tmp;
  for (const auto& rec : records) {
    auto& exp = tmp[rec.band_config][rec.experiment_id];
    if (exp.block_count == 0) {
      exp.band_config = rec.band_config;
      exp.experiment_id = rec.experiment_id;
      exp.min_weight = std::numeric_limits<double>::infinity();
      exp.max_weight = -std::numeric_limits<double>::infinity();
    }
    ++exp.block_count;
    double block_ratio =
        rec.valid_channels == 0
            ? 0.0
            : static_cast<double>(rec.rare_channels) /
                  static_cast<double>(rec.valid_channels);
    exp.total_weight += rec.weight;
    exp.hit_weight += rec.weight * block_ratio;
    if (rec.valid_channels == 0) {
      ++exp.zero_valid_blocks;
    }
    if (rec.valid_channels > 0 && rec.rare_channels == rec.valid_channels) {
      ++exp.full_hit_blocks;
    }
    exp.min_weight = std::min(exp.min_weight, rec.weight);
    exp.max_weight = std::max(exp.max_weight, rec.weight);
  }

  std::map<std::string, std::vector<RefExperiment>> out;
  for (auto& band_kv : tmp) {
    auto& vec = out[band_kv.first];
    for (auto& exp_kv : band_kv.second) {
      auto& exp = exp_kv.second;
      exp.ratio = exp.hit_weight / exp.total_weight;
      vec.push_back(exp);
    }
    std::sort(vec.begin(), vec.end(),
              [](const RefExperiment& a, const RefExperiment& b) {
                return a.experiment_id < b.experiment_id;
              });
  }
  return out;
}

double referenceBaseline(const std::vector<rbd::Record>& records,
                         const std::string& band) {
  double wsum = 0.0;
  double whits = 0.0;
  for (const auto& rec : records) {
    if (rec.band_config != band) {
      continue;
    }
    if (rec.valid_channels == 0 ||
        rec.rare_channels == rec.valid_channels) {
      continue;
    }
    double r = static_cast<double>(rec.rare_channels) /
               static_cast<double>(rec.valid_channels);
    wsum += rec.weight;
    whits += rec.weight * r;
  }
  return wsum == 0.0 ? 0.0 : whits / wsum;
}

RefOobResult referenceClassify(const std::vector<rbd::Record>& records,
                               const rbd::DiagnosticsConfig& cfg) {
  auto grouped = referenceGroup(records);
  RefOobResult result;
  for (const auto& band_kv : grouped) {
    const std::string& band = band_kv.first;
    double baseline = referenceBaseline(records, band);
    bool sticky = false;
    for (const auto& exp : band_kv.second) {
      bool flagged = false;
      rbd::Reason reason = rbd::Reason::NONE;
      if (exp.zero_valid_blocks > 0) {
        flagged = true;
        reason = rbd::Reason::ZERO_VALID_BLOCK;
      } else if (exp.full_hit_blocks > 0) {
        flagged = true;
        reason = rbd::Reason::FULL_HIT_BLOCK;
      } else if (exp.max_weight / exp.min_weight >=
                 cfg.wide_weight_threshold *
                     (1.0 - cfg.threshold_guard)) {
        flagged = true;
        reason = rbd::Reason::WIDE_WEIGHT_SPREAD;
      } else if (std::fabs(exp.ratio - baseline) >
                 cfg.ratio_deviation_limit *
                     (1.0 + cfg.threshold_guard)) {
        flagged = true;
        reason = rbd::Reason::RATIO_DEVIATION;
      }

      if (flagged && !sticky) {
        sticky = true;
        result.first_divergence = exp.experiment_id;
      }
      if (sticky) {
        result.oob_experiments.push_back(exp.experiment_id);
        result.reasons[exp.experiment_id] =
            flagged ? reason : rbd::Reason::STICKY_DIVERGENCE;
      }
    }
  }
  return result;
}

}  // namespace rbd_ref
