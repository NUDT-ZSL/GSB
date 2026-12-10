#pragma once

#include "energyledger/decimal.hpp"

#include <map>
#include <string>
#include <vector>

namespace energyledger {

constexpr const char* kSchema = "energy-ledger-text/v1";
constexpr const char* kReportSchema = "energy-ledger-report/v1";
constexpr double kSourceConflictRelativeTolerance = 0.002;
constexpr double kShareLimitPp = 1.5;
constexpr double kJumpThresholdPp = 3.0;

struct CategoryInfo {
  std::string code;
  std::string name;
};

struct BuildingInfo {
  std::string id;
  std::string name;
};

struct MeterRegistration {
  std::string registration_id;
  std::string meter_id;
  std::string building_id;
  std::string category;
  std::string floor;
  std::string name;
  Decimal multiplier;
  Decimal nameplate_multiplier;
  std::string source;
  std::string shift;
  double error_bias = 0.0;
  bool calibrated = false;
  int order = 0;
};

struct ReadingRecord {
  size_t line_number = 0;
  std::string building_id;
  std::string meter_id;
  std::string registration_id;
  std::string category;
  std::string floor;
  std::string period_id;
  std::string slot_id;
  std::string start_time;
  std::string end_time;
  int period_index = -1;
  Decimal prev_reading;
  Decimal reading;
  Decimal multiplier;
  Decimal recorded_kwh;
  bool has_recorded = false;
  std::string shift;
  std::string crew;
  std::string source;
  std::string quality;
};

struct CalibrationShare {
  std::string category;
  double share = 0.0;
  std::string direction;
};

struct ManualMerge {
  std::string meter_id;
  std::string adopted_registration;
  double energy_kwh = 0.0;
  std::string source;
  std::string reason;
};

struct ErrorEvent {
  std::string id;
  std::string category;
  std::string meter_id;
  std::string period_start;
  std::string period_end;
  double trigger_level = 0.0;
  double magnitude_kwh = 0.0;
  std::string direction = "up";
  std::string correction_id;
  std::string explanation;
};

struct FieldCorrection {
  std::string id;
  std::string meter_id;
  std::string period_start;
  std::string period_end;
  double measured_kwh = 0.0;
  double adjustment_kwh = 0.0;
  std::string source;
};

struct Ledger {
  std::string path;
  std::string schema = kSchema;
  std::string seed;
  std::string quarter = "2026Q3";
  std::string quarter_start = "2026-07-01";
  int period_days = 92;
  int slots_per_day = 4;
  std::vector<double> levels;
  std::string error_model = "interval_signed_coefficient";
  std::vector<BuildingInfo> buildings;
  std::vector<CategoryInfo> categories;
  std::vector<MeterRegistration> registrations;
  std::vector<ReadingRecord> readings;
  std::vector<CalibrationShare> calibration_shares;
  double calibration_total_kwh = 0.0;
  std::string calibration_source;
  std::vector<ManualMerge> manual_merges;
  std::vector<ErrorEvent> error_events;
  std::vector<FieldCorrection> field_corrections;
  std::vector<std::string> warnings;
};

struct AnalysisOptions {
  std::vector<double> levels;
  double source_conflict_tolerance = kSourceConflictRelativeTolerance;
  bool include_raw_sweep = true;
};

struct SourceConflict {
  std::string id;
  std::string building_id;
  std::string category;
  std::string meter_id;
  std::string period_id;
  std::string start_time;
  std::string end_time;
  std::vector<std::string> sources;
  std::vector<std::string> registration_ids;
  std::vector<double> energies_kwh;
  double discrepancy_ratio = 0.0;
  std::string canonical_source;
  std::string canonical_registration;
  double canonical_energy_kwh = 0.0;
};

struct MergeResult {
  std::string meter_id;
  std::string building_id;
  std::string category;
  std::string adopted_registration;
  std::string adopted_source;
  double energy_kwh = 0.0;
  double raw_energy_kwh = 0.0;
  double score = 0.0;
  std::string reason;
  std::vector<std::string> alternative_registrations;
  std::vector<double> alternative_energies_kwh;
  bool has_manual_reference = false;
  std::string manual_adopted_registration;
  double manual_energy_kwh = 0.0;
  bool matches_manual = false;
  double energy_difference_kwh = 0.0;
};

struct BoundaryEvent {
  std::string id;
  std::string meter_id;
  std::string category;
  std::string type;
  std::string period_start;
  std::string period_end;
  int period_count = 0;
  double contribution_kwh = 0.0;
  std::string treatment;
  std::string conclusion;
  bool finite = true;
};

struct JumpLocation {
  std::string meter_id;
  std::string registration_id;
  std::string period_start;
  std::string period_end;
  std::string detail;
};

struct JumpRecord {
  std::string id;
  std::string stage;
  std::string category;
  double from_level = 0.0;
  double to_level = 0.0;
  double delta_pp = 0.0;
  bool explained = false;
  std::string explanation;
  std::vector<JumpLocation> locations;
  std::vector<std::string> followup_ids;
};

struct FollowupItem {
  std::string id;
  std::string kind;
  std::string priority;
  std::string category;
  std::string meter_id;
  std::string period_start;
  std::string period_end;
  std::string reason;
  std::vector<std::string> jump_ids;
};

struct TrendInfo {
  std::string category;
  std::string expected_direction;
  std::string observed_direction;
  bool direction_matches = false;
  int monotonic_intervals = 0;
  int total_intervals = 0;
  double endpoint_change_pp = 0.0;
};

struct SweepResult {
  double level = 0.0;
  double level_percent = 0.0;
  std::map<std::string, double> energies_kwh;
  std::map<std::string, double> shares;
  std::map<std::string, double> raw_shares;
  double total_kwh = 0.0;
  double max_deviation_pp = 0.0;
  double ac_light_gap_pp = 0.0;
  std::string top_category;
  bool calibration_guard_applied = false;
};

struct AnalysisReport {
  std::string schema = kReportSchema;
  std::string input_path;
  std::string seed;
  std::vector<std::string> category_order;
  std::map<std::string, std::string> category_names;
  int building_count = 0;
  int canonical_meter_count = 0;
  int registration_count = 0;
  int reading_count = 0;
  int checked_recompute_rows = 0;
  int exact_recompute_matches = 0;
  int recompute_mismatches = 0;
  int source_pair_groups = 0;
  std::vector<SourceConflict> source_conflicts;
  std::vector<MergeResult> merges;
  std::vector<BoundaryEvent> boundary_events;
  std::vector<FollowupItem> followups;
  std::vector<JumpRecord> jumps;
  std::vector<SweepResult> sweeps;
  std::vector<TrendInfo> trends;
  double monotonic_transition_ratio = 0.0;
  int monotonic_transitions = 0;
  int total_transitions = 0;
  int unexplained_jump_count = 0;
  int nonfinite_output_count = 0;
  int undeclared_deleted_meter_count = 0;
  std::vector<std::string> meter_ids;
  std::map<std::string, double> metrics;
  double elapsed_ms = 0.0;
  uint64_t peak_rss_kib = 0;
  bool passed_internal_checks = true;
  std::vector<std::string> diagnostics;
};

Ledger ParseLedgerFile(const std::string& path);
Ledger ParseLedgerText(const std::string& text, const std::string& source_path);
AnalysisReport AnalyzeLedger(const Ledger& ledger, const AnalysisOptions& options);

struct GenerateOptions {
  std::string out_dir;
  uint64_t seed = 20261211;
  int buildings = 1;
  int regular_meters = 48;
  int days = 92;
  int slots_per_day = 4;
};

void GenerateCorpus(const GenerateOptions& options);

uint64_t ReadPeakRssKib();
std::string FormatDouble(double value, int digits = 6);
std::string JsonEscape(const std::string& value);

}  // namespace energyledger
