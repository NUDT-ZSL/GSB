#pragma once

#include <map>
#include <string>
#include <vector>

#include "../src/types.h"

namespace rbd_ref {

// Independent, deliberately simple per-experiment reference computed block by
// block. Kept separate from the production kernel so the test cross-check is
// genuinely independent rather than reusing the same code path.
struct RefExperiment {
  std::string band_config;
  std::string experiment_id;
  std::size_t block_count = 0;
  double total_weight = 0.0;
  double hit_weight = 0.0;
  double ratio = 0.0;
  std::size_t zero_valid_blocks = 0;
  std::size_t full_hit_blocks = 0;
  double min_weight = 0.0;
  double max_weight = 0.0;
};

std::map<std::string, std::vector<RefExperiment>> referenceGroup(
    const std::vector<rbd::Record>& records);

// Reference baseline mirroring the documented clean-block pooling rule.
double referenceBaseline(const std::vector<rbd::Record>& records,
                         const std::string& band);

// Independent classification returning the ordered list of OOB experiments
// and the first divergence, applying the same documented thresholds and the
// sticky-divergence rule through a separate implementation.
struct RefOobResult {
  std::vector<std::string> oob_experiments;
  std::string first_divergence;
  std::map<std::string, rbd::Reason> reasons;
};

RefOobResult referenceClassify(
    const std::vector<rbd::Record>& records,
    const rbd::DiagnosticsConfig& cfg = {});

}  // namespace rbd_ref
