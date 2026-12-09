#pragma once

#include <cstdint>
#include <map>
#include <string>
#include <vector>

#include "types.h"

namespace rbd {

// A finite, re-readable evidence record. At most max_entries_per_experiment
// entries are retained per experiment; older entries are overwritten first.
struct EvidenceEntry {
  std::uint64_t run_id = 0;
  std::string band_config;
  std::string experiment_id;
  std::string reason;        // single primary reason category
  double ratio_estimate = 0.0;
  double drift = 0.0;
  double drift_lo = 0.0;
  double drift_hi = 0.0;
  bool out_of_bounds = false;
  std::string verdict;       // band-level verdict driving this entry
  std::string basis;         // rationale summary backing the verdict
};

class EvidenceStore {
 public:
  explicit EvidenceStore(int max_per_experiment = 4)
      : max_per_experiment_(max_per_experiment) {}

  // Append the conclusions of one run. Only the latest max_per_experiment
  // entries per (band, experiment) survive; oldest are evicted first.
  void appendRun(std::uint64_t run_id, const DiagnosticReport& report);

  // Persist / reload a deterministic, line-oriented text representation.
  void writeTo(const std::string& path) const;
  static EvidenceStore readFrom(const std::string& path,
                                int max_per_experiment = 4);

  const std::vector<EvidenceEntry>& entriesFor(
      const std::string& band, const std::string& experiment) const;

  std::size_t totalEntries() const;
  std::size_t experimentCount() const { return keys_.size(); }

 private:
  using Key = std::pair<std::string, std::string>;
  int max_per_experiment_;
  std::map<Key, std::vector<EvidenceEntry>> data_;
  std::vector<Key> keys_;
  static const std::vector<EvidenceEntry> kEmpty;
};

}  // namespace rbd
