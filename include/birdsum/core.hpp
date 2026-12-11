#pragma once

#include <cmath>
#include <cstdint>
#include <limits>
#include <string>
#include <vector>

namespace birdsum {

constexpr double kNaN = std::numeric_limits<double>::quiet_NaN();

enum class DispersionMode { Auto, Poisson };

struct Config {
  double effort_scale = 1000.0;
  bool effort_scale_explicit = false;
  double min_duration_min = 5.0;
  int rebin_minutes = 0;
  DispersionMode dispersion = DispersionMode::Auto;
  double max_phi = 2.0;
  double max_width_ratio = 1.5;
  int change_min_seg = 10;
  double change_min_log2_diff = 0.35;
  double change_min_t = 6.0;
  bool strict_declaration = false;
  int threads = 0;
  bool include_duplicate_windows_in_listing = true;
};

struct RawRow {
  std::string site;
  int round = 0;
  int window = 0;
  double start = kNaN;
  double end = kNaN;
  double count = 0.0;
  double net_hours = 0.0;
  bool valid = true;
  double weight = 1.0;
  bool duplicate = false;
  double declared_start = kNaN;
  double declared_end = kNaN;
  double declared_net_hours = kNaN;
  bool has_declaration = false;
  bool definition_only = false;
  std::string definition;
  long source_line = 0;
};

struct Corpus {
  std::vector<RawRow> rows;
  std::vector<std::string> roster;
  Config cfg;
  std::string source_path;
};

enum class WindowDisposition {
  Included,
  ExcludedInvalid,
  ExcludedDuplicate,
  ExcludedMissing,
  ExcludedZeroEffort,
  ExcludedConflict
};

enum class Reason {
  None,
  DeclaredInvalid,
  WholeRoundInvalid,
  TooShort,
  DuplicateReturn,
  SegmentationPending,
  EmptySite,
  MissingDeclaredWindow,
  ZeroEffort,
  Conflict,
  SingleWindow,
  ZeroCountIncluded
};

std::string reason_code(Reason r);
std::string reason_label(Reason r);
std::string disposition_code(WindowDisposition d);

struct WindowRec {
  std::string site;
  int round = 0;
  int window = 0;
  double observed_start = kNaN;
  double observed_end = kNaN;
  double declared_start = kNaN;
  double declared_end = kNaN;
  double duration_min = 0.0;
  double net_hours = 0.0;
  double weight = 1.0;
  double count = 0.0;
  bool declared_valid = true;
  bool duplicate = false;
  bool present = true;
  bool has_declaration = false;
  std::string definition;
  WindowDisposition disposition = WindowDisposition::Included;
  Reason reason = Reason::None;
  int segment = 0;
  long source_line = 0;
  bool short_window = false;

  bool zero_count() const { return count == 0.0; }
  bool included() const { return disposition == WindowDisposition::Included; }
};

struct Stats {
  bool ok = false;
  long double count = 0.0L;
  long double count_raw = 0.0L;
  long double effort = 0.0L;
  long double effort_raw = 0.0L;
  long double cpue = 0.0L;
  long double count_lo = 0.0L;
  long double count_hi = 0.0L;
  long double cpue_lo = 0.0L;
  long double cpue_hi = 0.0L;
  long double width = 0.0L;
  long double poisson_width = 0.0L;
  long double width_ratio = 1.0L;
  long double phi = 1.0L;
  int n_windows = 0;
  int n_zero = 0;
  long double declared_effort = 0.0L;
  long double effort_rel_error = 0.0L;
};

struct ChangePoint {
  std::string site;
  int round = 0;
  int prev_window = 0;
  int change_window = 0;
  std::string basis;
  double score = 0.0;
  bool inconsistent = true;
};

struct SegmentResult {
  int segment = 0;
  int first_window = 0;
  int last_window = 0;
  Stats stats;
};

struct RoundResult {
  std::string site;
  int round = 0;
  std::vector<WindowRec> windows;
  std::vector<WindowRec> extra_rows;
  int n_declared = 0;
  int n_duplicate = 0;
  int n_invalid = 0;
  int n_zero_included = 0;
  int n_zero_excluded = 0;
  int n_derived_invalid = 0;
  int n_short_included = 0;
  int n_missing = 0;
  bool all_invalid = false;
  bool empty = false;
  bool segmented = false;
  bool has_includeable = false;
  Stats overall;
  std::vector<SegmentResult> segments;
  std::vector<ChangePoint> changes;
  std::string status;
};

struct SiteResult {
  std::string site;
  std::string status;
  bool included = false;
  bool segmented = false;
  int n_rounds = 0;
  int n_windows_declared = 0;
  int n_windows_included = 0;
  int n_invalid = 0;
  int n_duplicate = 0;
  int n_zero_included = 0;
  int n_zero_excluded = 0;
  int n_derived_invalid = 0;
  int n_short_included = 0;
  long double effort_rel_error = 0.0L;
  Stats stats;
  std::vector<RoundResult> rounds;
  std::vector<ChangePoint> changes;
  std::string conclusion;
};

struct AnalysisResult {
  std::vector<SiteResult> sites;
  std::vector<ChangePoint> all_changes;
  long long n_rows = 0;
  long long n_unique_windows = 0;
  Config cfg;
};

// parse.cpp
bool parse_corpus(const std::string& path, const Config& cfg, Corpus& out,
                  std::string& error);
bool parse_definitions(const std::string& path, const Config& cfg,
                       std::vector<RawRow>& out, std::string& error);
bool parse_roster(const std::string& path, std::vector<std::string>& out,
                  std::string& error);
bool write_corpus(const Corpus& corpus, const std::string& path,
                  std::string& error);

// analyze.cpp
AnalysisResult analyze(const Corpus& corpus);

// stats.cpp
long double gamma_quantile(long double p, long double shape);
Stats compute_stats(const std::vector<WindowRec>& windows,
                    const std::vector<int>& positions, const Config& cfg);
Stats interval_from_totals(long double count, long double effort,
                           long double declared_effort, long double phi,
                           int n_windows, int n_zero, const Config& cfg);

// generate.cpp
struct GenOptions {
  int dense_sites = 180;
  int windows_per_site = 120;
  int rounds = 3;
  bool specials = true;
  std::uint64_t seed = 20261211;
  bool coarse = false;
  int replicates = 0;
};

struct TruthRound {
  std::string site;
  int round = 0;
  std::string scenario;
  double true_rate = 0.0;
  double true_effort = 0.0;
  double true_count = 0.0;
  int change_window = 0;
  bool all_invalid = false;
  bool included = true;
};

struct Generated {
  Corpus corpus;
  std::vector<TruthRound> truth;
  std::vector<std::string> special_sites;
};

Generated generate_corpus(const GenOptions& options);
bool write_truth(const std::vector<TruthRound>& truth, const std::string& path,
                 std::string& error);

// output.cpp
bool write_outputs(const AnalysisResult& result, const std::string& outdir,
                   std::string& error);
bool query_site(const std::string& outdir, const std::string& site,
                const std::string& round_text, bool json, std::string& out,
                std::string& error);

}  // namespace birdsum
