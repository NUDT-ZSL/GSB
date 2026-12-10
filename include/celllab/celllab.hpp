#pragma once

#include <cstdint>
#include <filesystem>
#include <string>
#include <vector>

namespace celllab {

struct FieldPart {
  std::string field_id;
  double count = 0.0;
};

struct ObservationInput {
  std::string record_id;
  std::string scheme_id;
  std::string plate_id;
  std::string well_id;
  std::string dilution_id;
  std::string scale_id;
  std::string status = "valid";
  std::string duplicate_of;
  std::string merge_id;
  std::string source_plate_id;
  std::string source_well_id;

  long long well_index = 0;
  bool has_well_index = false;
  long long count = 0;
  long long cap = 0;
  double area = 0.0;
  double fields = 0.0;
  double dilution_factor = 1.0;
  double scale_factor = 1.0;
  double field_area = 1.0;
  bool capped = false;
  bool is_merge = false;
  std::vector<FieldPart> field_parts;
};

struct SchemeInfo {
  std::string scheme_id;
  std::string role = "full";
  std::string status = "active";
  int covered_wells = 0;
  double capacity = 0.0;
  std::string note;
};

struct HistoryRow {
  int generation = 0;
  double batch_increment = 0.0;
  double cumulative = 0.0;
  std::string note;
};

struct ExcludedItem {
  std::string item_id;
  std::string scheme_id;
  std::string plate_id;
  std::string well_id;
  std::string reason;
  std::string status;
  long long count = 0;
  long long cap = 0;
  double area = 0.0;
  double fields = 0.0;
  double dilution_factor = 1.0;
  double scale_factor = 1.0;
  bool capped = false;
};

struct CliResult {
  int exit_code = 0;
  std::string message;
};

std::vector<std::string> parseCsvLine(const std::string& line);
std::string jsonEscape(const std::string& value);
std::string formatNumber(double value);
double medianSorted(std::vector<double> values);
double weightedPlateRatio(double adjusted_sum, double capacity_sum);
std::string attributionJsonLine(const ObservationInput& observation);

CliResult diagnoseCli(int argc, char** argv);
CliResult queryCli(int argc, char** argv);
CliResult generateCli(int argc, char** argv);
CliResult baselineCli(int argc, char** argv);

}  // namespace celllab
