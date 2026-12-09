#include "types.h"

#include <stdexcept>

namespace rbd {

const char* reasonName(Reason r) {
  switch (r) {
    case Reason::NONE:
      return "NONE";
    case Reason::ZERO_VALID_BLOCK:
      return "ZERO_VALID_BLOCK";
    case Reason::FULL_HIT_BLOCK:
      return "FULL_HIT_BLOCK";
    case Reason::WIDE_WEIGHT_SPREAD:
      return "WIDE_WEIGHT_SPREAD";
    case Reason::RATIO_DEVIATION:
      return "RATIO_DEVIATION";
    case Reason::DRIFT_EXCURSION:
      return "DRIFT_EXCURSION";
    case Reason::STICKY_DIVERGENCE:
      return "STICKY_DIVERGENCE";
  }
  return "UNKNOWN";
}

const char* verdictName(Verdict v) {
  return v == Verdict::ACCEPTABLE ? "ACCEPTABLE" : "RESAMPLE";
}

void validateRecord(const Record& rec) {
  if (rec.block_id.empty()) {
    throw std::invalid_argument("record with empty block_id");
  }
  if (rec.band_config.empty()) {
    throw std::invalid_argument("record with empty band_config: " +
                                rec.block_id);
  }
  if (rec.experiment_id.empty()) {
    throw std::invalid_argument("record with empty experiment_id: " +
                                rec.block_id);
  }
  if (rec.valid_channels < 0) {
    throw std::invalid_argument("negative valid_channels: " + rec.block_id);
  }
  if (rec.rare_channels < 0) {
    throw std::invalid_argument("negative rare_channels: " + rec.block_id);
  }
  if (rec.rare_channels > rec.valid_channels) {
    throw std::invalid_argument(
        "rare_channels exceeds valid_channels: " + rec.block_id);
  }
  if (!(rec.weight > kWeightEps)) {
    throw std::invalid_argument(
        "non-positive weight not allowed: " + rec.block_id);
  }
}

const ExperimentResult* DiagnosticReport::findExperiment(
    const std::string& band, const std::string& exp) const {
  auto it = bands.find(band);
  if (it == bands.end()) {
    return nullptr;
  }
  for (const auto& e : it->second.experiments) {
    if (e.experiment_id == exp) {
      return &e;
    }
  }
  return nullptr;
}

}  // namespace rbd
