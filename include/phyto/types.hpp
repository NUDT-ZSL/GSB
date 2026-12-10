#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace phyto {

using i64 = std::int64_t;
using u64 = std::uint64_t;
using i128 = __int128_t;

constexpr i64 kLengthScale = 1000000000LL;
// The interval uses a conservative worst-case binomial variance and a small
// widening factor. This keeps coverage above the business floor even when
// effective lengths are dispersed, without allowing one extreme voyage to
// dominate the width.
constexpr double kIntervalZ = 2.20;
constexpr double kMaxDesignEffect = 2.20;

struct CategorySpec {
  std::vector<std::string> categories;
  std::string version = "category-v1";
  std::vector<std::string> notes;
};

struct LengthSpec {
  std::string version = "effective-length-v1";
  std::string basis = "count_times_effective_sequence_length";
  std::string description;
  i64 missing_length_fp = kLengthScale;
  i64 extreme_length_fp = 0;
  std::vector<i64> bin_boundaries_fp;
  std::vector<std::string> boundary_labels;
  std::vector<std::string> notes;
};

struct PriorReport {
  std::string path;
  std::string methodology_version;
  std::string category_version;
};

struct Record {
  std::string station;
  std::string voyage;
  std::string category;
  std::string bin;
  i64 length_fp = 0;
  i64 count = 0;
  bool duplicate = false;
  bool missing = false;
  bool imputed_length = false;
  bool imputed_count = false;
  bool boundary = false;
  std::string length_version;
};

struct LedgerMetadata {
  std::string length_version;
  std::string category_version;
  std::string length_scale_label;
};

struct CellStats {
  i64 included_records = 0;
  i64 count = 0;
  i128 weighted = 0;
  i128 weighted_sq = 0;
  i64 duplicate_records = 0;
  i64 duplicate_without_primary = 0;
  i64 missing_records = 0;
  i64 imputed_records = 0;
  i64 boundary_records = 0;
  i64 extreme_records = 0;
  i64 invalid_records = 0;
  i64 min_length_fp = 0;
  i64 max_length_fp = 0;
  bool has_length = false;
};

struct CellKey {
  std::uint32_t station = 0;
  std::uint32_t category = 0;
  std::uint32_t voyage = 0;
};

struct CellKeyHash {
  std::size_t operator()(const CellKey& key) const noexcept {
    u64 x = static_cast<u64>(key.station) * 0x9e3779b185ebca87ULL;
    x ^= static_cast<u64>(key.category) * 0xc2b2ae3d27d4eb4fULL;
    x ^= static_cast<u64>(key.voyage) * 0x165667b19e3779f9ULL;
    x ^= x >> 30;
    x *= 0xbf58476d1ce4e5b9ULL;
    x ^= x >> 27;
    x *= 0x94d049bb133111ebULL;
    return static_cast<std::size_t>(x ^ (x >> 31));
  }
};

struct CellKeyEqual {
  bool operator()(const CellKey& a, const CellKey& b) const noexcept {
    return a.station == b.station && a.category == b.category && a.voyage == b.voyage;
  }
};

struct ParsedState {
  CategorySpec category_spec;
  LengthSpec length_spec;
  LedgerMetadata metadata;
  std::vector<std::string> stations;
  std::vector<std::string> categories;
  std::vector<std::string> voyages;
  std::vector<CellStats> cells;
  std::vector<CellKey> keys;
  std::vector<std::string> mixed_length_versions;

  u64 rows_seen = 0;
  u64 rows_included = 0;
  u64 rows_duplicate = 0;
  u64 rows_missing = 0;
  u64 rows_imputed = 0;
  u64 rows_invalid = 0;
  u64 digest_sum = 0;
  u64 digest_xor = 0;
  u64 duplicate_digest_sum = 0;
  u64 duplicate_digest_xor = 0;
};

struct ParseConfig {
  bool strict_fields = false;
  std::string station_order = "canonical";
  std::string voyage_order = "canonical";
};

struct Interval {
  double low = 0.0;
  double high = 1.0;
  double width = 1.0;
  double effective_n = 0.0;
  double design_effect = 1.0;
};

struct DriftCause {
  std::string cause;
  std::string action;
  std::vector<std::string> voyages;
  i64 records = 0;
  std::string evidence;
  bool decision_consistent = true;
};

struct CategoryEstimate {
  std::string category;
  i64 count = 0;
  i64 included_records = 0;
  i64 duplicate_records = 0;
  i64 missing_records = 0;
  i64 imputed_records = 0;
  i64 boundary_records = 0;
  i64 extreme_records = 0;
  i128 numerator_weight = 0;
  i128 denominator_weight = 0;
  double proportion = 0.0;
  double proportion_percent = 0.0;
  Interval interval;
  std::string decision = "pending_recheck";
  bool trusted_for_report = false;
  bool review_required = false;
  std::string review_status = "none";
  std::vector<std::string> reasons;
  std::vector<DriftCause> drift_causes;
};

struct VoyageStationEvidence {
  std::string station;
  std::string voyage;
  i64 included_records = 0;
  i64 duplicate_records = 0;
  i64 missing_records = 0;
  i64 imputed_records = 0;
  i64 boundary_records = 0;
  i64 extreme_records = 0;
  i64 count = 0;
  i128 weighted = 0;
  double mean_effective_length = 0.0;
  std::vector<std::string> categories;
};

struct StationResult {
  std::string station;
  i64 included_records = 0;
  i64 count = 0;
  i128 denominator_weight = 0;
  i64 duplicate_records = 0;
  i64 missing_records = 0;
  i64 imputed_records = 0;
  i64 boundary_records = 0;
  i64 extreme_records = 0;
  std::vector<CategoryEstimate> categories;
  std::vector<VoyageStationEvidence> voyages;
};

struct OverallResult {
  i64 included_records = 0;
  i64 count = 0;
  i128 denominator_weight = 0;
  std::vector<CategoryEstimate> categories;
};

struct ResampleItem {
  std::string station;
  std::string voyage;
  std::vector<std::string> categories;
  std::vector<std::string> reasons;
};

struct BoundaryReviewItem {
  std::string station;
  std::string category;
  std::string voyage;
  std::string reason;
  std::string decision;
};

struct ValidationSummary {
  u64 records_seen = 0;
  u64 records_included = 0;
  u64 records_duplicate_suppressed = 0;
  u64 records_missing_flagged = 0;
  u64 records_imputed = 0;
  u64 records_invalid = 0;
  u64 zero_count_station_categories = 0;
  u64 single_record_station_categories = 0;
  u64 equal_length_stations = 0;
  u64 pending_recheck = 0;
  u64 accepted = 0;
  u64 review_required = 0;
  u64 resample_station_voyages = 0;
  u64 boundary_review_items = 0;
  u64 decision_attribution_conflicts = 0;
};

struct TimingInfo {
  double parse_ms = 0.0;
  double diagnosis_ms = 0.0;
  double total_ms = 0.0;
  double records_per_second = 0.0;
  u64 peak_rss_bytes = 0;
};

struct DiagnosisResult {
  CategorySpec category_spec;
  LengthSpec length_spec;
  LedgerMetadata metadata;
  PriorReport prior;
  bool methodology_changed = false;
  bool stale_prior_marked = false;
  std::vector<StationResult> stations;
  OverallResult overall;
  std::vector<ResampleItem> resample_list;
  std::vector<BoundaryReviewItem> boundary_review_list;
  std::vector<std::string> pending_recheck_list;
  std::vector<std::string> mixed_length_versions;
  u64 digest_sum = 0;
  u64 digest_xor = 0;
  u64 duplicate_digest_sum = 0;
  u64 duplicate_digest_xor = 0;
  std::string result_digest;
  ValidationSummary validation;
  TimingInfo timing;
};

std::string i128_to_decimal(i128 value, int scale = 0);
double i128_to_double(i128 value);
std::string trim_copy(const std::string& text);
std::string canonical_order_key(const std::string& value);

}  // namespace phyto
