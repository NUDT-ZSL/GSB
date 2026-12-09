#pragma once

#include <cstdint>
#include <limits>
#include <map>
#include <string>
#include <vector>

namespace rbd {

// One raw observation row: a single sampled block inside one experiment of
// one band configuration.
struct Record {
  std::string block_id;
  std::string band_config;
  std::string experiment_id;
  int valid_channels = 0;   // denominator channel count for the block
  int rare_channels = 0;    // numerator channel count for the block
  double weight = 0.0;      // per-block positive weight
};

// Reason category assigned to an out-of-bounds experiment. Exactly one
// primary reason is ever assigned; STICKY_DIVERGENCE marks every experiment
// after the first divergence inside one band configuration.
enum class Reason : int {
  NONE = 0,
  ZERO_VALID_BLOCK = 1,      // experiment contains a zero-valid-channel block
  FULL_HIT_BLOCK = 2,        // experiment contains an all-channel hit block
  WIDE_WEIGHT_SPREAD = 3,    // max/min block weight ratio >= 1e3
  RATIO_DEVIATION = 4,       // estimate deviates from the band baseline
  DRIFT_EXCURSION = 5,       // cumulative drift leaves the modelled interval
  STICKY_DIVERGENCE = 6,     // downstream of an earlier divergence
};

const char* reasonName(Reason r);

// Two-tier acceptability verdict for a band configuration (and the whole run).
enum class Verdict : int {
  ACCEPTABLE = 0,   // 可采信
  RESAMPLE = 1,     // 需重采
};

const char* verdictName(Verdict v);

struct BlockStat {
  std::string block_id;
  int valid_channels = 0;
  int rare_channels = 0;
  double weight = 0.0;
  double block_ratio = 0.0;  // rare_channels / valid_channels, 0 when no channels
};

struct ExperimentResult {
  std::string band_config;
  std::string experiment_id;
  std::size_t block_count = 0;
  double total_weight = 0.0;
  double weighted_hits = 0.0;     // sum weight * block_ratio
  double ratio_estimate = 0.0;    // weighted_hits / total_weight
  std::size_t zero_valid_blocks = 0;
  std::size_t full_hit_blocks = 0;
  double min_weight = 0.0;
  double max_weight = 0.0;
  double weight_spread = 0.0;     // max_weight / min_weight
  bool out_of_bounds = false;
  Reason reason = Reason::NONE;

  // Long-term cumulative drift diagnostics (filled for ordered sequences).
  double cumulative_ratio = 0.0;  // pooled ratio over experiments 0..t
  double drift = 0.0;             // cumulative_ratio(t) - cumulative_ratio(0)
  double drift_lo = 0.0;
  double drift_hi = 0.0;
  bool drift_flag = false;        // fixed-width logical flag, independent of
                                  // the relaxed coverage multiplier
};

struct BandReport {
  std::string band_config;
  std::vector<ExperimentResult> experiments;  // sorted by experiment_id
  double baseline_ratio = 0.0;               // pooled ratio of clean blocks
  std::size_t oob_count = 0;
  std::size_t drift_flag_count = 0;
  std::string first_divergence;              // experiment_id, empty if none
  Verdict verdict = Verdict::ACCEPTABLE;
  std::string rationale;                     // human-readable basis summary
};

struct DiagnosticReport {
  std::map<std::string, BandReport> bands;  // sorted by band_config
  Verdict global_verdict = Verdict::ACCEPTABLE;
  std::string global_rationale;

  const ExperimentResult* findExperiment(const std::string& band,
                                         const std::string& exp) const;
};

struct DiagnosticsConfig {
  double wide_weight_threshold = 1.0e3;  // three orders of magnitude
  double ratio_deviation_limit = 0.15;   // |estimate - baseline| threshold
  double drift_excursion_limit = 0.04;   // fixed logical drift flag threshold
  double drift_significance_z = 2.0;     // and must clear this many SEs
  double interval_z = 4.5;               // standard drift interval multiplier
  double relaxed_z = 6.5;                // relaxed (coverage-boosting) multiplier
  // Relative guard so mathematically identical scaled/raw inputs cannot flip
  // a threshold verdict through last-bit floating point differences.
  double threshold_guard = 1.0e-9;
  double min_interval_halfwidth = 1.0e-9;
  std::uint64_t rng_seed = 20261210;
  // Retention: at most this many evidence entries per experiment.
  int max_entries_per_experiment = 4;
};

constexpr double kWeightEps = 1.0e-12;
constexpr double kRatioTolerance = 1.0e-3;

// Throws std::invalid_argument when a record violates structural constraints.
void validateRecord(const Record& rec);

}  // namespace rbd
