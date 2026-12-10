#pragma once

#include <array>
#include <cstdint>
#include <map>
#include <string>
#include <vector>

namespace msmatch {

constexpr const char* kSchemaMatchResult = "msmatch/match-result/v1";
constexpr const char* kSchemaDriftReport = "msmatch/drift-report/v1";
constexpr const char* kSchemaArchive = "msmatch/archive-certificate/v1";
constexpr const char* kKernelVersion = "msmatch-cpp-kernel/v1";

struct TierConfig {
  int id = 0;            // -1 narrow, 0 base, +1 wide
  std::string name;      // narrow / base / wide
  int halfwidth = 0;     // integer window half-width in quantized position units
};

struct GradeThresholds {
  double a_quality = 0.88;
  double a_margin = 0.15;
  double a_coverage = 0.90;
  double b_quality = 0.72;
  double b_margin = 0.05;
  double b_coverage = 0.75;
  double c_quality = 0.45;
};

struct RenormConfig {
  double flag_delta = 0.05;
  double min_collision_weight = 0.20;
};

struct DriftConfig {
  double min_shift = 1.2;          // quanta, batch drift score threshold
  double consensus_fraction = 0.6; // fraction of rounds agreeing
  double residual_max = 3.5;       // max |residual| used for drift estimation
};

struct Config {
  int seed = 0;
  double sigma = 1.5;
  std::vector<TierConfig> tiers;  // ordered narrow, base, wide
  GradeThresholds grade;
  RenormConfig renorm;
  DriftConfig drift;
  double low_intensity_threshold = 5000.0;
  int rounds = 5;

  int tierSlot(int tier_id) const;
  const TierConfig& tierBySlot(int slot) const;
  static bool load(const std::string& path, Config& out, std::string& error);
};

struct Candidate {
  std::string id;
  std::string standard;
  int pos = 0;
  double rel_intensity = 1.0;
};

struct Panel {
  std::vector<Candidate> candidates;
  std::vector<std::string> standards;
  std::map<std::string, std::vector<int>> by_standard;

  static bool load(const std::string& path, Panel& out, std::string& error);
  const std::vector<int>& indicesFor(const std::string& standard) const;
};

struct PeakEntry {
  int entry_index = 0;
  int pos = 0;
  double intensity = 0.0;
};

struct SampleBlock {
  std::string sample_id;
  size_t row_begin = 0;  // first index into PeakFile::entries
  size_t count = 0;      // number of peak rows
  int entry_start = 0;   // global entry ordinal of the first row
  int entry_end = 0;     // exclusive global entry ordinal after the block
};

struct PeakFile {
  std::string path;
  std::string batch_id;
  int round = 0;
  std::vector<PeakEntry> entries;
  std::vector<SampleBlock> blocks;

  static bool load(const std::string& path, const std::string& batch_id, int round,
                   PeakFile& out, std::string& error);
  const SampleBlock* findBlock(const std::string& sample_id) const;
};

struct CellResult {
  int tier_id = 0;
  std::string tier = "base";
  int halfwidth = 0;

  int peak_count = 0;
  int low_intensity_count = 0;
  bool empty = false;

  double quality = 0.0;                 // corrected intensity-weighted match Q
  double quality_pre_renorm = 0.0;      // Q under local probability renormalization
  double renorm_delta = 0.0;             // quality - quality_pre_renorm
  double collision_weight = 0.0;         // intensity weight on multi-candidate peaks
  bool renorm_flag = false;

  std::string attribution;
  double attribution_margin = 0.0;
  double matched_intensity_weight = 0.0;

  int multi_candidate_full = 0;        // peaks with >=2 panel candidates in window
  int multi_candidate_attributed = 0;   // peaks with >=2 candidates of winner std

  std::string grade = "D";

  // Drift residual accumulators against the winning standard's best pair.
  double drift_weight = 0.0;
  double drift_sum_we = 0.0;
  double drift_sum_we2 = 0.0;
};

struct SampleGrid {
  std::string batch_id;
  std::string sample_id;
  int round = 0;
  int entry_start = 0;
  int entry_end = 0;
  std::vector<CellResult> cells;  // one per config tier, config order
};

struct DominantSample {
  std::string sample_id;
  double contribution = 0.0;
  double weight = 0.0;
};

struct DriftBatchStat {
  std::string batch_id;
  int order = 0;
  double score_base = 0.0;
  bool drifted = false;
  int direction = 0;
  std::map<int, double> round_scores;
  std::map<std::string, double> tier_scores;
};

struct DriftEpisode {
  std::string episode_id;
  std::string batch_start;
  std::string batch_end;
  std::vector<std::string> batch_ids;
  std::vector<int> batch_orders;
  int direction = 0;
  std::vector<int> rounds_covered;
  std::vector<std::string> tiers_covered;
  std::vector<DominantSample> dominant_samples;
  std::map<std::string, std::vector<DominantSample>> dominant_by_batch;
};

struct DriftReport {
  double global_shift_slope = 0.0;
  double global_quality_slope = 0.0;
  double quality_first = 0.0;
  double quality_last = 0.0;
  std::vector<DriftBatchStat> batches;
  std::vector<DriftEpisode> episodes;
};

struct EntryRange {
  std::string file;
  int round = 0;
  int entry_start = 0;
  int entry_end = 0;
  int entry_count = 0;
};

struct Certificate {
  std::string certificate_id;
  std::string batch_id;
  std::string sample_id;
  double quality = 0.0;
  double margin = 0.0;
  double coverage = 0.0;
  std::string grade;
  std::string attribution;
  std::string decision;        // ISSUE | RETEST_GRADE | RETEST_DRIFT
  std::string decision_reason;
  bool renorm_corrected = false;
  int renorm_rounds = 0;
  std::string episode_id;
  EntryRange primary_range;
  std::vector<EntryRange> ranges_by_round;
  std::string config_fingerprint;
};

struct DatasetManifest {
  std::string name;
  int seed = 0;
  std::string config_path = "config.json";
  std::string candidates_path = "candidates.tsv";
  std::vector<std::string> batches;
  std::vector<int> rounds;
  int samples_per_batch = 0;

  struct FileRef {
    std::string batch_id;
    int round = 0;
    std::string path;
    int records = 0;
    int entries = 0;
  };
  std::vector<FileRef> files;

  static bool load(const std::string& dataset_dir, DatasetManifest& out, std::string& error);
};

struct RunOptions {
  std::string dataset_dir;
  std::string out_dir;
  int jobs = 0;       // 0 -> hardware concurrency
  int only_round = -1; // -1 = all rounds (full season signing run)
};

// ---- pure engine helpers (also covered by the CTest binary) ----
std::vector<double> buildKernelTable(int max_distance, double sigma);
std::string gradeFor(double quality, double margin, double coverage, int peak_count,
                     const GradeThresholds& thresholds);
CellResult matchCell(const PeakFile& file, const SampleBlock& block, const Panel& panel,
                     const TierConfig& tier, const Config& config,
                     const std::vector<double>& kernel_table);
int classifyDirection(double delta, double deadband = 1e-9);
uint64_t fnv1a64(const std::string& text);
std::string fmtFixed(double value, int digits = 10);

// ---- pipeline entry points ----
int runAnalyze(const RunOptions& options);
int runMatchFile(const std::string& peaks_path, const std::string& candidates_path,
                 const std::string& config_path, const std::string& out_path,
                 const std::string& batch_id, int round);
int runQuery(const std::string& archive_path, const std::string& sample_id,
             const std::string& batch_id);
int peakRssKib();

bool writeTextFile(const std::string& path, const std::string& content, std::string& error);
std::string joinPath(const std::string& left, const std::string& right);
std::string readFileToString(const std::string& path, std::string& error);
void ensureDirectory(const std::string& path);

}  // namespace msmatch
