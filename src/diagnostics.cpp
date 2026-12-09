#include "diagnostics.h"

#include <algorithm>
#include <cmath>
#include <set>
#include <sstream>

#include "drift.h"
#include "ingest.h"
#include "kernel.h"

namespace rbd {
namespace {

// Pooled weighted ratio over "clean" blocks: zero-valid and full-hit blocks
// are excluded from the reference baseline so contamination cannot anchor it.
double computeBaseline(const std::vector<Record>& records,
                       const std::string& band) {
  double weight_sum = 0.0;
  double weighted_sum = 0.0;
  for (const auto& rec : records) {
    if (rec.band_config != band) {
      continue;
    }
    const bool zero_valid = rec.valid_channels == 0;
    const bool full_hit = rec.valid_channels > 0 &&
                          rec.rare_channels == rec.valid_channels;
    if (zero_valid || full_hit) {
      continue;
    }
    double ratio = static_cast<double>(rec.rare_channels) /
                   static_cast<double>(rec.valid_channels);
    weight_sum += rec.weight;
    weighted_sum += rec.weight * ratio;
  }
  return weight_sum > 0.0 ? weighted_sum / weight_sum : 0.0;
}

// First-fit primary reason. Priority reflects how directly the category
// explains the instability; exactly one reason is assigned per experiment.
Reason primaryReason(const ExperimentResult& exp, double baseline,
                     const DiagnosticsConfig& cfg) {
  if (exp.zero_valid_blocks > 0) {
    return Reason::ZERO_VALID_BLOCK;
  }
  if (exp.full_hit_blocks > 0) {
    return Reason::FULL_HIT_BLOCK;
  }
  if (exp.weight_spread >=
      cfg.wide_weight_threshold * (1.0 - cfg.threshold_guard)) {
    return Reason::WIDE_WEIGHT_SPREAD;
  }
  double deviation = std::fabs(exp.ratio_estimate - baseline);
  if (deviation > cfg.ratio_deviation_limit * (1.0 + cfg.threshold_guard)) {
    return Reason::RATIO_DEVIATION;
  }
  if (exp.drift_flag) {
    return Reason::DRIFT_EXCURSION;
  }
  return Reason::NONE;
}

std::vector<std::vector<DriftBlock>> buildDriftInput(
    const std::vector<Record>& records,
    const std::vector<ExperimentResult>& ordered) {
  std::vector<std::vector<DriftBlock>> out(ordered.size());
  std::map<std::string, std::size_t> index;
  for (std::size_t i = 0; i < ordered.size(); ++i) {
    index[ordered[i].experiment_id] = i;
  }
  for (const auto& rec : records) {
    auto found = index.find(rec.experiment_id);
    if (found == index.end()) {
      continue;
    }
    DriftBlock blk;
    blk.weight = rec.weight;
    blk.ratio = rec.valid_channels > 0
                    ? static_cast<double>(rec.rare_channels) /
                          static_cast<double>(rec.valid_channels)
                    : 0.0;
    out[found->second].push_back(blk);
  }
  return out;
}

}  // namespace

void classifyAndAdjudicate(std::map<std::string, BandReport>& bands,
                           const DiagnosticsConfig& cfg) {
  (void)cfg;
  for (auto& kv : bands) {
    BandReport& band = kv.second;

    // Sticky divergence: once an experiment diverges, every later experiment
    // in this band stays out-of-bounds and never reverts to acceptable.
    bool divergence_seen = false;
    std::size_t oob = 0;
    std::size_t drift_flags = 0;
    for (auto& exp : band.experiments) {
      if (!divergence_seen && exp.out_of_bounds) {
        divergence_seen = true;
        band.first_divergence = exp.experiment_id;
      }
      if (divergence_seen && !exp.out_of_bounds) {
        exp.out_of_bounds = true;
        exp.reason = Reason::STICKY_DIVERGENCE;
      }
      if (exp.out_of_bounds) {
        ++oob;
      }
      if (exp.drift_flag) {
        ++drift_flags;
      }
    }
    band.oob_count = oob;
    band.drift_flag_count = drift_flags;

    band.verdict = oob == 0 ? Verdict::ACCEPTABLE : Verdict::RESAMPLE;
    band.rationale = buildBandRationale(band);
  }
}

std::string buildBandRationale(const BandReport& band) {
  std::ostringstream oss;
  if (band.oob_count == 0) {
    oss << "ACCEPTABLE: all " << band.experiments.size()
        << " experiment(s) within structural, ratio and drift limits; "
           "no out-of-bounds evidence";
    return oss.str();
  }

  std::set<Reason> reasons;
  for (const auto& exp : band.experiments) {
    if (exp.out_of_bounds) {
      reasons.insert(exp.reason);
    }
  }
  oss << "RESAMPLE: " << band.oob_count << " of "
      << band.experiments.size()
      << " experiment(s) out-of-bounds, first divergence at "
      << (band.first_divergence.empty() ? "n/a" : band.first_divergence)
      << ", reason categories {";
  bool first = true;
  for (Reason r : reasons) {
    if (!first) {
      oss << ", ";
    }
    oss << reasonName(r);
    first = false;
  }
  oss << "}, drift-flagged experiments=" << band.drift_flag_count;
  return oss.str();
}

DiagnosticReport runDiagnostics(const std::vector<Record>& records_in,
                                const DiagnosticsConfig& cfg) {
  std::vector<Record> records = rbd::canonicalizeRecords(records_in);
  auto bands = groupExperiments(records);

  DiagnosticReport report;
  for (auto& kv : bands) {
    BandReport& band = kv.second;
    band.baseline_ratio = computeBaseline(records, band.band_config);

    auto drift_input = buildDriftInput(records, band.experiments);
    auto points = analyticDriftSequence(drift_input, cfg.interval_z,
                                        cfg.min_interval_halfwidth);

    for (std::size_t i = 0; i < band.experiments.size(); ++i) {
      ExperimentResult& exp = band.experiments[i];
      const DriftPoint& point = points[i];
      exp.cumulative_ratio = point.cumulative_ratio;
      exp.drift = point.drift;
      exp.drift_lo = point.lo;
      exp.drift_hi = point.hi;
      // Fixed logical flag: a drift must clear both an absolute magnitude and
      // a statistical-significance gate expressed in standard errors. Using
      // the standard error (half-width / interval_z) keeps the flag
      // deliberately independent of the relaxed coverage multiplier.
      double standard_error =
          point.half_width > cfg.min_interval_halfwidth
              ? point.half_width / cfg.interval_z
              : point.half_width;
      exp.drift_flag =
          std::fabs(point.drift) > cfg.drift_excursion_limit &&
          std::fabs(point.drift) >
              cfg.drift_significance_z * standard_error;

      Reason reason = primaryReason(exp, band.baseline_ratio, cfg);
      if (reason != Reason::NONE) {
        exp.out_of_bounds = true;
        exp.reason = reason;
      }
    }
  }

  classifyAndAdjudicate(bands, cfg);

  bool any_resample = false;
  for (auto& kv : bands) {
    if (kv.second.verdict == Verdict::RESAMPLE) {
      any_resample = true;
    }
    report.bands.emplace(kv.first, std::move(kv.second));
  }
  report.global_verdict = any_resample ? Verdict::RESAMPLE
                                       : Verdict::ACCEPTABLE;
  std::ostringstream oss;
  oss << verdictName(report.global_verdict) << " across "
      << report.bands.size() << " band configuration(s): ";
  bool first = true;
  for (const auto& kv : report.bands) {
    if (!first) {
      oss << "; ";
    }
    oss << kv.first << "=" << verdictName(kv.second.verdict)
        << "(oob=" << kv.second.oob_count << ")";
    first = false;
  }
  report.global_rationale = oss.str();
  return report;
}

}  // namespace rbd
