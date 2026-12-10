#include "celllab/celllab.hpp"

#include <algorithm>
#include <array>
#include <cctype>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <ctime>
#include <fstream>
#include <functional>
#include <iomanip>
#include <iostream>
#include <limits>
#include <map>
#include <numeric>
#include <set>
#include <sstream>
#include <string>
#include <tuple>
#include <unordered_map>
#include <vector>

#include <sys/resource.h>

namespace celllab {

namespace {

using Clock = std::chrono::steady_clock;

std::string trim(const std::string& value) {
  size_t begin = 0;
  while (begin < value.size() &&
         std::isspace(static_cast<unsigned char>(value[begin]))) {
    ++begin;
  }
  size_t end = value.size();
  while (end > begin &&
         std::isspace(static_cast<unsigned char>(value[end - 1]))) {
    --end;
  }
  return value.substr(begin, end - begin);
}

std::string lowerText(std::string value) {
  std::transform(value.begin(), value.end(), value.begin(),
                 [](unsigned char ch) { return static_cast<char>(std::tolower(ch)); });
  return value;
}

double parseDouble(const std::string& text, double fallback = 0.0) {
  const std::string trimmed = trim(text);
  if (trimmed.empty()) return fallback;
  try {
    return std::stod(trimmed);
  } catch (...) {
    return fallback;
  }
}

long long parseLong(const std::string& text, long long fallback = 0) {
  const std::string trimmed = trim(text);
  if (trimmed.empty()) return fallback;
  try {
    return std::stoll(trimmed);
  } catch (...) {
    return fallback;
  }
}

std::vector<std::string> splitList(const std::string& text, char delimiter) {
  std::vector<std::string> parts;
  std::string current;
  std::istringstream stream(text);
  while (std::getline(stream, current, delimiter)) {
    parts.push_back(trim(current));
  }
  if (!text.empty() && parts.empty()) parts.push_back(trim(text));
  return parts;
}

std::string jsonQuote(const std::string& value) {
  return "\"" + jsonEscape(value) + "\"";
}

double peakRssKb() {
  struct rusage usage {};
  if (getrusage(RUSAGE_SELF, &usage) == 0) return static_cast<double>(usage.ru_maxrss);
  return 0.0;
}

double elapsedSeconds(const Clock::time_point& start) {
  return std::chrono::duration<double>(Clock::now() - start).count();
}

double cpuSeconds() {
  timespec value {};
  if (clock_gettime(CLOCK_PROCESS_CPUTIME_ID, &value) != 0) return 0.0;
  return static_cast<double>(value.tv_sec) + static_cast<double>(value.tv_nsec) / 1'000'000'000.0;
}

void ensureParent(const std::filesystem::path& path) {
  if (path.has_parent_path()) {
    std::error_code error;
    std::filesystem::create_directories(path.parent_path(), error);
  }
}

bool writeTextFile(const std::filesystem::path& path, const std::string& content) {
  ensureParent(path);
  std::ofstream output(path, std::ios::binary | std::ios::trunc);
  if (!output) return false;
  output << content;
  output.close();
  return static_cast<bool>(output);
}

using HeaderIndex = std::unordered_map<std::string, int>;

HeaderIndex makeHeaderIndex(const std::vector<std::string>& header) {
  HeaderIndex index;
  for (int i = 0; i < static_cast<int>(header.size()); ++i) {
    std::string name = trim(header[i]);
    if (i == 0 && !name.empty() && static_cast<unsigned char>(name[0]) == 0xEF) {
      name.erase(0, 3);
    }
    index.emplace(lowerText(name), i);
  }
  return index;
}

std::string columnValue(const std::vector<std::string>& row,
                        const HeaderIndex& index,
                        const std::vector<const char*>& aliases) {
  for (const char* alias : aliases) {
    auto found = index.find(lowerText(alias));
    if (found == index.end()) continue;
    int position = found->second;
    if (position >= 0 && position < static_cast<int>(row.size())) {
      return trim(row[position]);
    }
  }
  return {};
}

struct CsvTable {
  std::vector<std::string> header;
  HeaderIndex index;
  std::vector<std::vector<std::string>> rows;
};

CsvTable readCsvTable(const std::filesystem::path& path) {
  CsvTable table;
  std::ifstream input(path);
  if (!input) return table;
  std::string line;
  bool headerRead = false;
  while (std::getline(input, line)) {
    if (!line.empty() && line.back() == '\r') line.pop_back();
    if (trim(line).empty()) continue;
    std::vector<std::string> row = parseCsvLine(line);
    if (!headerRead) {
      table.header = row;
      table.index = makeHeaderIndex(row);
      headerRead = true;
    } else {
      table.rows.push_back(std::move(row));
    }
  }
  return table;
}

void forEachObservationCsv(const std::filesystem::path& path,
                           const std::function<void(const ObservationInput&)>& handler) {
  std::ifstream input(path);
  if (!input) return;
  std::string line;
  bool headerRead = false;
  HeaderIndex index;
  while (std::getline(input, line)) {
    if (!line.empty() && line.back() == '\r') line.pop_back();
    if (trim(line).empty()) continue;
    std::vector<std::string> row = parseCsvLine(line);
    if (!headerRead) {
      index = makeHeaderIndex(row);
      headerRead = true;
      continue;
    }

    ObservationInput observation;
    observation.record_id = columnValue(row, index, {"record_id", "id", "observation_id"});
    observation.scheme_id = columnValue(row, index, {"scheme_id", "scheme", "arrangement_id", "layout_id"});
    observation.plate_id = columnValue(row, index, {"plate_id", "plate", "plate_identifier"});
    observation.well_id = columnValue(row, index, {"well_id", "well", "well_position", "well_identifier"});
    observation.dilution_id = columnValue(row, index, {"dilution_id", "dilution", "dilution_level", "dilution_label"});
    observation.scale_id = columnValue(row, index, {"scale_id", "count_scale", "scale", "scale_label"});
    observation.status = columnValue(row, index, {"status", "quality_status"});
    if (observation.status.empty()) observation.status = "valid";
    observation.duplicate_of = columnValue(row, index, {"duplicate_of", "duplicate_record_id"});
    observation.merge_id = columnValue(row, index, {"merge_id", "transfer_id"});
    observation.source_plate_id = columnValue(row, index, {"source_plate_id", "source_plate"});
    observation.source_well_id = columnValue(row, index, {"source_well_id", "source_well"});
    if (observation.record_id.empty() && !observation.merge_id.empty()) {
      observation.record_id = observation.merge_id;
    }

    const std::string wellIndexText = columnValue(row, index, {"well_index", "well_number"});
    observation.has_well_index = !wellIndexText.empty();
    observation.well_index = parseLong(wellIndexText, 0);
    observation.count = parseLong(columnValue(row, index, {"count", "cell_count", "proliferation_count", "raw_count"}), 0);
    observation.cap = parseLong(columnValue(row, index, {"cap", "cap_count", "truncation_cap", "boundary_cap"}), 0);
    observation.area = parseDouble(columnValue(row, index, {"area", "effective_area", "well_area", "effective_area_mm2"}), 0.0);
    observation.fields = parseDouble(columnValue(row, index, {"fields", "effective_fields", "field_count", "effective_field_count"}), 0.0);
    observation.dilution_factor = parseDouble(columnValue(row, index, {"dilution_factor", "dilution_weight", "dilution_multiplier"}), 1.0);
    observation.scale_factor = parseDouble(columnValue(row, index, {"scale_factor", "scale_multiplier", "scale_weight"}), 1.0);
    observation.field_area = parseDouble(columnValue(row, index, {"field_area", "field_area_mm2"}), 1.0);
    const std::string cappedText = columnValue(row, index, {"capped", "is_capped", "boundary_capped"});
    observation.capped = observation.cap > 0 || lowerText(cappedText) == "true" || cappedText == "1" ||
                         lowerText(observation.status).find("cap") != std::string::npos;
    observation.is_merge = !observation.merge_id.empty();

    const std::string fieldIds = columnValue(row, index, {"field_ids", "field_id_list", "effective_field_ids"});
    const std::string fieldCounts = columnValue(row, index, {"field_counts", "field_count_list", "per_field_counts"});
    if (!fieldIds.empty() || !fieldCounts.empty()) {
      std::vector<std::string> ids = splitList(fieldIds, ';');
      std::vector<std::string> counts = splitList(fieldCounts, ';');
      size_t partCount = std::max(ids.size(), counts.size());
      for (size_t i = 0; i < partCount; ++i) {
        FieldPart part;
        part.field_id = i < ids.size() && !ids[i].empty() ? ids[i] : ("F" + std::to_string(i + 1));
        part.count = i < counts.size() ? parseDouble(counts[i], 0.0) : 0.0;
        observation.field_parts.push_back(part);
      }
    }
    handler(observation);
  }
}

struct Aggregate {
  double adjusted_sum = 0.0;
  double capacity_sum = 0.0;
  long long raw_count_sum = 0;
  long long records = 0;
};

struct SchemeAggregate : Aggregate {
  std::string dilution_id;
  std::string scale_id;
  double dilution_factor = 1.0;
  double scale_factor = 1.0;
};

struct CrossEstimate {
  std::string scheme_id;
  int scheme_index = -1;
  double raw_ratio = 0.0;
  double ratio = 0.0;
  bool censored_corrected = false;
  std::string correction_basis;
};

struct CensorCorrection {
  std::string plate_id;
  std::string well_id;
  std::string scheme_id;
  double raw_ratio = 0.0;
  double corrected_ratio = 0.0;
  double reference_capacity = 0.0;
};

struct WellCross {
  std::string plate_id;
  std::string well_id;
  std::vector<CrossEstimate> estimates;
  double minimum = 0.0;
  double maximum = 0.0;
  double mean = 0.0;
  double range_over_mean = 0.0;
  double range_over_min = 0.0;
  double consensus = 0.0;
  double reference_capacity = 0.0;
  int estimate_count = 0;
  bool six_or_more = false;
  bool pass = true;
};

struct ReviewItem {
  std::string code;
  std::string severity;
  std::string plate_id;
  std::string well_id;
  std::string scheme_id;
  std::string message;
  std::string metric_name;
  double metric_value = 0.0;
};

struct MergeLedger {
  ObservationInput observation;
  double standalone_ratio = 0.0;
};

struct StringIntern {
  std::unordered_map<std::string, int> identifier;
  std::vector<std::string> values;

  int get(const std::string& value) {
    auto found = identifier.find(value);
    if (found != identifier.end()) return found->second;
    const int id = static_cast<int>(values.size());
    identifier.emplace(value, id);
    values.push_back(value);
    return id;
  }
};

struct CompactAggregate {
  double adjusted_sum = 0.0;
  double capacity_sum = 0.0;
  long long raw_count_sum = 0;
  long long records = 0;
  bool capped = false;
};

struct WellState {
  std::string plate_id;
  std::string well_id;
  int plate_id_index = 0;
  long long row_count = 0;
  long long zero_row_count = 0;
  long long capped_record_count = 0;
  bool capped = false;
};

struct DiagnosisData {
  std::filesystem::path input_path;
  std::string batch_id;
  long long main_records = 0;
  long long merge_records = 0;
  long long total_raw_count = 0;
  double elapsed_seconds = 0.0;
  double cpu_seconds = 0.0;
  double peak_rss_kb = 0.0;

  std::map<std::pair<std::string, std::string>, Aggregate> plate_scheme;
  std::map<std::array<std::string, 3>, Aggregate> well_scheme;
  std::map<std::pair<std::string, std::string>, std::vector<double>> well_capacities;
  std::map<std::string, SchemeAggregate> scheme_aggregates;
  std::map<std::string, SchemeInfo> scheme_info;
  std::map<std::pair<std::string, std::string>, long long> well_row_count;
  std::map<std::pair<std::string, std::string>, long long> well_zero_rows;
  std::set<std::pair<std::string, std::string>> well_has_capped;
  std::set<std::array<std::string, 3>> capped_scheme_keys;
  std::set<std::pair<std::string, std::string>> all_wells;
  int unique_well_count = 0;

  std::vector<HistoryRow> history;
  std::map<std::string, std::string> config;
  std::vector<ExcludedItem> excluded;
  std::vector<MergeLedger> merges;
  std::vector<WellCross> failed_crosses;
  long long cross_count = 0;
  int cross_fail_count = 0;
  double max_cross_range = 0.0;
  std::string cross_ranges_path;
  std::vector<ReviewItem> reviews;
  std::vector<CensorCorrection> censor_corrections;
  std::vector<std::string> release_list;

  double current_increment = 0.0;
  double scheme_median_increment = 0.0;
  double previous_cumulative = 0.0;
  double reported_current_cumulative = 0.0;
  double projected_cumulative = 0.0;
  double history_chain_error = 0.0;
  double passage_link_error = 0.0;
  double dilution_max_absolute_deviation = 0.0;
  double history_relative_to_raw = 0.0;
  double link_relative_to_raw = 0.0;
  double dilution_relative_to_raw = 0.0;
  std::map<std::string, double> scheme_cumulative;

  int zero_well_count = 0;
  int capped_well_count = 0;
  long long capped_record_count = 0;
  bool cross_gate_pass = true;
  bool history_gate_pass = true;
  bool link_gate_pass = true;
  bool dilution_gate_pass = true;
  std::string decision = "RELEASE";
};

std::string configGet(const DiagnosisData& data, const std::string& key, const std::string& fallback = "") {
  auto found = data.config.find(key);
  return found == data.config.end() ? fallback : found->second;
}

std::string crossRangeJsonLine(const WellCross& cross) {
  std::ostringstream out;
  out << "{\"plate_id\":" << jsonQuote(cross.plate_id)
      << ",\"well_id\":" << jsonQuote(cross.well_id)
      << ",\"estimate_count\":" << cross.estimate_count
      << ",\"six_or_more_schemes\":" << (cross.six_or_more ? "true" : "false")
      << ",\"minimum_ratio\":" << formatNumber(cross.minimum)
      << ",\"maximum_ratio\":" << formatNumber(cross.maximum)
      << ",\"mean_ratio\":" << formatNumber(cross.mean)
      << ",\"range_over_mean\":" << formatNumber(cross.range_over_mean)
      << ",\"range_over_min\":" << formatNumber(cross.range_over_min)
      << ",\"consensus_ratio\":" << formatNumber(cross.consensus)
      << ",\"reference_capacity\":" << formatNumber(cross.reference_capacity)
      << ",\"pass\":" << (cross.pass ? "true" : "false")
      << ",\"scheme_estimates\":[";
  for (size_t i = 0; i < cross.estimates.size(); ++i) {
    if (i) out << ",";
    const CrossEstimate& estimate = cross.estimates[i];
    out << "{\"scheme_id\":" << jsonQuote(estimate.scheme_id)
        << ",\"raw_ratio\":" << formatNumber(estimate.raw_ratio)
        << ",\"ratio\":" << formatNumber(estimate.ratio)
        << ",\"censored_corrected\":" << (estimate.censored_corrected ? "true" : "false")
        << ",\"correction_basis\":" << jsonQuote(estimate.correction_basis) << "}";
  }
  out << "]}\n";
  return out.str();
}

DiagnosisData analyzeBundle(const std::filesystem::path& input,
                            const std::filesystem::path& ledger_path,
                            const std::filesystem::path& estimates_path) {
  DiagnosisData data;
  data.input_path = input;
  std::filesystem::path base = input;
  std::filesystem::path observationsPath;
  if (std::filesystem::is_directory(input)) {
    observationsPath = input / "observations.csv";
    base = input;
  } else {
    observationsPath = input;
    base = input.parent_path();
    if (base.empty()) base = ".";
  }

  data.batch_id = input.filename().string();
  if (data.batch_id.empty() || data.batch_id == ".") data.batch_id = "cell-culture-batch";

  CsvTable configTable = readCsvTable(base / "config.csv");
  for (const auto& row : configTable.rows) {
    if (row.size() >= 2) data.config[trim(row[0])] = trim(row[1]);
  }
  data.batch_id = configGet(data, "batch_id", data.batch_id);

  CsvTable schemeTable = readCsvTable(base / "schemes.csv");
  for (const auto& row : schemeTable.rows) {
    HeaderIndex index = makeHeaderIndex(schemeTable.header);
    SchemeInfo info;
    info.scheme_id = columnValue(row, index, {"scheme_id", "scheme", "id"});
    if (info.scheme_id.empty()) continue;
    info.role = columnValue(row, index, {"role", "scheme_role", "type"});
    if (info.role.empty()) info.role = "full";
    info.status = columnValue(row, index, {"status", "scheme_status"});
    if (info.status.empty()) info.status = "active";
    info.covered_wells = static_cast<int>(parseLong(columnValue(row, index, {"covered_wells", "well_count", "capacity_wells"}), 0));
    info.capacity = parseDouble(columnValue(row, index, {"capacity", "effective_capacity"}), 0.0);
    info.note = columnValue(row, index, {"note", "notes", "description"});
    data.scheme_info[info.scheme_id] = info;
  }

  CsvTable historyTable = readCsvTable(base / "history.csv");
  for (const auto& row : historyTable.rows) {
    HeaderIndex index = makeHeaderIndex(historyTable.header);
    HistoryRow rowValue;
    rowValue.generation = static_cast<int>(parseLong(columnValue(row, index, {"generation", "pass", "passage"}), 0));
    rowValue.batch_increment = parseDouble(columnValue(row, index, {"batch_increment", "increment", "delta", "batch_growth"}), 0.0);
    rowValue.cumulative = parseDouble(columnValue(row, index, {"cumulative", "cumulative_proliferation", "total", "cumulative_total"}), 0.0);
    rowValue.note = columnValue(row, index, {"note", "notes", "status"});
    data.history.push_back(rowValue);
  }
  std::sort(data.history.begin(), data.history.end(),
            [](const HistoryRow& left, const HistoryRow& right) { return left.generation < right.generation; });

  CsvTable exclusionTable = readCsvTable(base / "exclusions.csv");
  for (const auto& row : exclusionTable.rows) {
    HeaderIndex index = makeHeaderIndex(exclusionTable.header);
    ExcludedItem item;
    item.item_id = columnValue(row, index, {"item_id", "exclusion_id", "record_id", "id"});
    item.scheme_id = columnValue(row, index, {"scheme_id", "scheme"});
    item.plate_id = columnValue(row, index, {"plate_id", "plate"});
    item.well_id = columnValue(row, index, {"well_id", "well"});
    item.reason = columnValue(row, index, {"reason", "exclusion_reason", "note"});
    item.status = columnValue(row, index, {"status"});
    item.count = parseLong(columnValue(row, index, {"count", "cell_count"}), 0);
    item.cap = parseLong(columnValue(row, index, {"cap", "cap_count"}), 0);
    item.area = parseDouble(columnValue(row, index, {"area", "effective_area"}), 0.0);
    item.fields = parseDouble(columnValue(row, index, {"fields", "effective_fields"}), 0.0);
    item.dilution_factor = parseDouble(columnValue(row, index, {"dilution_factor", "dilution_weight"}), 1.0);
    item.scale_factor = parseDouble(columnValue(row, index, {"scale_factor", "scale_multiplier"}), 1.0);
    item.capped = item.cap > 0;
    data.excluded.push_back(item);
  }

  std::ofstream ledger;
  if (!ledger_path.empty()) {
    ensureParent(ledger_path);
    ledger.open(ledger_path, std::ios::binary | std::ios::trunc);
  }
  std::ofstream crossLedger;
  std::filesystem::path crossPath;
  if (!ledger_path.empty()) {
    crossPath = ledger_path.parent_path() / "cross_ranges.jsonl";
    ensureParent(crossPath);
    crossLedger.open(crossPath, std::ios::binary | std::ios::trunc);
    data.cross_ranges_path = crossPath.string();
  }

  StringIntern plateIntern;
  StringIntern schemeIntern;
  StringIntern wellKeyIntern;
  std::vector<WellState> wellStates;
  std::unordered_map<std::uint64_t, CompactAggregate> wellSchemeCompact;
  wellSchemeCompact.reserve(65536);

  auto processObservation = [&](const ObservationInput& observation) {
    const double conversion = observation.dilution_factor * observation.scale_factor;
    const double adjusted = static_cast<double>(observation.count) * conversion;
    const double capacity = observation.area * observation.fields;
    const int plateId = plateIntern.get(observation.plate_id);
    const int schemeId = schemeIntern.get(observation.scheme_id);
    int wellId = -1;
    if (observation.has_well_index && observation.well_index >= 0) {
      wellId = static_cast<int>(observation.well_index);
      if (wellId >= static_cast<int>(wellStates.size())) {
        wellStates.resize(wellId + 1);
      }
      if (wellStates[wellId].plate_id.empty()) {
        wellStates[wellId].plate_id = observation.plate_id;
        wellStates[wellId].well_id = observation.well_id;
        wellStates[wellId].plate_id_index = plateId;
      }
    } else {
      const std::string wellKey = observation.plate_id + "\x1f" + observation.well_id;
      auto wellFound = wellKeyIntern.identifier.find(wellKey);
      if (wellFound == wellKeyIntern.identifier.end()) {
        wellId = static_cast<int>(wellStates.size());
        wellKeyIntern.identifier.emplace(wellKey, wellId);
        WellState state;
        state.plate_id = observation.plate_id;
        state.well_id = observation.well_id;
        state.plate_id_index = plateId;
        wellStates.push_back(std::move(state));
      } else {
        wellId = wellFound->second;
      }
    }
    WellState& wellState = wellStates[wellId];

    ++data.main_records;
    data.total_raw_count += observation.count;
    ++wellState.row_count;
    if (observation.count == 0) {
      ++wellState.zero_row_count;
    }
    if (observation.capped) {
      wellState.capped = true;
      ++wellState.capped_record_count;
      ++data.capped_record_count;
    }

    Aggregate& plateAgg = data.plate_scheme[{observation.plate_id, observation.scheme_id}];
    plateAgg.adjusted_sum += adjusted;
    plateAgg.capacity_sum += capacity;
    plateAgg.raw_count_sum += observation.count;
    ++plateAgg.records;

    const std::uint64_t compactKey =
        (static_cast<std::uint64_t>(static_cast<std::uint32_t>(wellId)) << 32) |
        static_cast<std::uint32_t>(schemeId);
    CompactAggregate& compactAgg = wellSchemeCompact[compactKey];
    compactAgg.adjusted_sum += adjusted;
    compactAgg.capacity_sum += capacity;
    compactAgg.raw_count_sum += observation.count;
    ++compactAgg.records;
    if (observation.capped) compactAgg.capped = true;

    SchemeAggregate& schemeAgg = data.scheme_aggregates[observation.scheme_id];
    schemeAgg.dilution_id = observation.dilution_id;
    schemeAgg.scale_id = observation.scale_id;
    schemeAgg.dilution_factor = observation.dilution_factor;
    schemeAgg.scale_factor = observation.scale_factor;
    schemeAgg.adjusted_sum += adjusted;
    schemeAgg.capacity_sum += capacity;
    schemeAgg.raw_count_sum += observation.count;
    ++schemeAgg.records;

    if (ledger) {
      ledger << attributionJsonLine(observation) << '\n';
    }
  };

  forEachObservationCsv(observationsPath, processObservation);

  CsvTable mergeTable = readCsvTable(base / "merges.csv");
  for (const auto& row : mergeTable.rows) {
    HeaderIndex index = makeHeaderIndex(mergeTable.header);
    ObservationInput merge;
    merge.merge_id = columnValue(row, index, {"merge_id", "transfer_id", "record_id", "id"});
    merge.record_id = merge.merge_id;
    merge.scheme_id = columnValue(row, index, {"scheme_id", "scheme"});
    if (merge.scheme_id.empty()) merge.scheme_id = "S02_BOUNDARY_MERGE";
    merge.plate_id = columnValue(row, index, {"target_plate_id", "target_plate", "plate_id", "plate"});
    merge.well_id = columnValue(row, index, {"target_well_id", "target_well", "well_id", "well"});
    merge.source_plate_id = columnValue(row, index, {"source_plate_id", "source_plate"});
    merge.source_well_id = columnValue(row, index, {"source_well_id", "source_well"});
    merge.dilution_id = columnValue(row, index, {"dilution_id", "dilution"});
    merge.scale_id = columnValue(row, index, {"scale_id", "scale"});
    merge.count = parseLong(columnValue(row, index, {"count", "cell_count"}), 0);
    merge.area = parseDouble(columnValue(row, index, {"area", "effective_area"}), 0.0);
    merge.fields = parseDouble(columnValue(row, index, {"fields", "effective_fields"}), 0.0);
    merge.dilution_factor = parseDouble(columnValue(row, index, {"dilution_factor", "dilution_weight"}), 1.0);
    merge.scale_factor = parseDouble(columnValue(row, index, {"scale_factor", "scale_multiplier"}), 1.0);
    const std::string mergeWellIndex = columnValue(row, index, {"well_index", "well_number"});
    merge.has_well_index = !mergeWellIndex.empty();
    merge.well_index = parseLong(mergeWellIndex, 0);
    merge.is_merge = true;
    processObservation(merge);
    ++data.merge_records;
    MergeLedger ledgerItem;
    ledgerItem.observation = merge;
    const double conversion = merge.dilution_factor * merge.scale_factor;
    const double capacity = merge.area * merge.fields;
    ledgerItem.standalone_ratio = capacity > 0 ? static_cast<double>(merge.count) * conversion / capacity : 0.0;
    data.merges.push_back(ledgerItem);
  }

  if (ledger) {
    ledger.flush();
    ledger.close();
  }

  std::vector<std::vector<int>> schemesByWell(wellStates.size());
  for (const auto& [compactKey, aggregate] : wellSchemeCompact) {
    const int wellId = static_cast<int>(compactKey >> 32);
    const int schemeId = static_cast<int>(compactKey & 0xffffffffu);
    if (wellId >= 0 && wellId < static_cast<int>(schemesByWell.size())) {
      schemesByWell[wellId].push_back(schemeId);
    }
  }
  for (auto& schemeIds : schemesByWell) {
    std::sort(schemeIds.begin(), schemeIds.end(), [&](int left, int right) {
      return schemeIntern.values[left] < schemeIntern.values[right];
    });
  }

  std::map<std::string, double> schemeCumulative;
  data.unique_well_count = static_cast<int>(wellStates.size());
  for (int wellId = 0; wellId < static_cast<int>(wellStates.size()); ++wellId) {
    WellState& wellState = wellStates[wellId];
    const std::pair<std::string, std::string> wellKey = {wellState.plate_id, wellState.well_id};
    std::vector<CrossEstimate> estimates;
    for (int schemeId : schemesByWell[wellId]) {
      const std::uint64_t compactKey =
          (static_cast<std::uint64_t>(static_cast<std::uint32_t>(wellId)) << 32) |
          static_cast<std::uint32_t>(schemeId);
      const CompactAggregate& aggregate = wellSchemeCompact.at(compactKey);
      CrossEstimate estimate;
      estimate.scheme_id = schemeIntern.values[schemeId];
      estimate.scheme_index = schemeId;
      estimate.raw_ratio = aggregate.capacity_sum > 0.0
                               ? aggregate.adjusted_sum / aggregate.capacity_sum
                               : 0.0;
      estimate.ratio = estimate.raw_ratio;
      estimates.push_back(estimate);
    }
    std::vector<double> referenceCapacities;
    referenceCapacities.reserve(schemesByWell[wellId].size());
    for (int schemeId : schemesByWell[wellId]) {
      const std::uint64_t capacityKey =
          (static_cast<std::uint64_t>(static_cast<std::uint32_t>(wellId)) << 32) |
          static_cast<std::uint32_t>(schemeId);
      referenceCapacities.push_back(wellSchemeCompact.at(capacityKey).capacity_sum);
    }
    const double referenceCapacity = medianSorted(referenceCapacities);
    std::vector<double> ratios;
    ratios.reserve(estimates.size());
    for (CrossEstimate& estimate : estimates) {
      const std::uint64_t estimateKey =
          (static_cast<std::uint64_t>(static_cast<std::uint32_t>(wellId)) << 32) |
          static_cast<std::uint32_t>(estimate.scheme_index);
      auto compactFound = wellSchemeCompact.find(estimateKey);
      const bool compactCapped =
          compactFound != wellSchemeCompact.end() && compactFound->second.capped;
      if (compactCapped) {
        std::vector<double> peerRatios;
        for (const CrossEstimate& peer : estimates) {
          if (peer.scheme_id != estimate.scheme_id) peerRatios.push_back(peer.raw_ratio);
        }
        if (!peerRatios.empty()) {
          estimate.ratio = medianSorted(peerRatios);
          estimate.censored_corrected = true;
          estimate.correction_basis = "median_of_other_full_arrangements";
          CensorCorrection correction;
          correction.plate_id = wellKey.first;
          correction.well_id = wellKey.second;
          correction.scheme_id = estimate.scheme_id;
          correction.raw_ratio = estimate.raw_ratio;
          correction.corrected_ratio = estimate.ratio;
          correction.reference_capacity = referenceCapacity;
          data.censor_corrections.push_back(correction);
        }
      }
      ratios.push_back(estimate.ratio);
      schemeCumulative[estimate.scheme_id] += estimate.ratio * referenceCapacity;
    }

    std::sort(estimates.begin(), estimates.end(),
              [](const CrossEstimate& left, const CrossEstimate& right) {
                return left.scheme_id < right.scheme_id;
              });
    WellCross cross;
    cross.plate_id = wellKey.first;
    cross.well_id = wellKey.second;
    cross.estimates = estimates;
    cross.estimate_count = static_cast<int>(estimates.size());
    cross.six_or_more = cross.estimate_count >= 6;
    cross.minimum = std::numeric_limits<double>::infinity();
    cross.maximum = -std::numeric_limits<double>::infinity();
    for (const CrossEstimate& estimate : estimates) {
      cross.minimum = std::min(cross.minimum, estimate.ratio);
      cross.maximum = std::max(cross.maximum, estimate.ratio);
      cross.mean += estimate.ratio;
    }
    cross.mean /= std::max(1, cross.estimate_count);
    cross.consensus = medianSorted(ratios);
    cross.reference_capacity = referenceCapacity;
    cross.range_over_mean = cross.mean > 0.0 ? (cross.maximum - cross.minimum) / cross.mean : 0.0;
    cross.range_over_min = cross.minimum > 0.0 ? (cross.maximum - cross.minimum) / cross.minimum : 0.0;
    cross.pass = !cross.six_or_more || cross.range_over_min <= 0.015;
    data.current_increment += cross.consensus * referenceCapacity;
    ++data.cross_count;
    data.max_cross_range = std::max(data.max_cross_range, cross.range_over_min);
    if (!cross.pass) {
      ++data.cross_fail_count;
      data.failed_crosses.push_back(cross);
    }
    if (crossLedger) crossLedger << crossRangeJsonLine(cross);
  }
  if (crossLedger) {
    crossLedger.flush();
    crossLedger.close();
  }

  std::vector<double> fullSchemeIncrements;
  std::vector<std::string> fullSchemeIds;
  for (const auto& [schemeId, cumulative] : schemeCumulative) {
    auto infoFound = data.scheme_info.find(schemeId);
    std::string role = infoFound == data.scheme_info.end() ? "full" : infoFound->second.role;
    if (role == "full") {
      fullSchemeIncrements.push_back(cumulative);
      fullSchemeIds.push_back(schemeId);
    }
  }
  data.scheme_median_increment = medianSorted(fullSchemeIncrements);
  data.scheme_cumulative = schemeCumulative;

  const double rawDenominator = std::max(1.0, static_cast<double>(data.total_raw_count));
  if (!data.history.empty()) {
    double expected = data.history.front().batch_increment;
    for (size_t i = 1; i < data.history.size(); ++i) expected += data.history[i].batch_increment;
    data.history_chain_error = data.history.back().cumulative - expected;
    data.previous_cumulative = data.history.back().cumulative;
  }
  data.previous_cumulative = parseDouble(configGet(data, "previous_cumulative"), data.previous_cumulative);
  data.reported_current_cumulative = parseDouble(configGet(data, "reported_current_cumulative"),
                                                    data.previous_cumulative + data.current_increment);
  data.projected_cumulative = data.previous_cumulative + data.current_increment;
  data.passage_link_error = data.reported_current_cumulative - data.projected_cumulative;

  for (const std::string& schemeId : fullSchemeIds) {
    const double cumulative = schemeCumulative.at(schemeId);
    data.dilution_max_absolute_deviation =
        std::max(data.dilution_max_absolute_deviation, std::abs(cumulative - data.scheme_median_increment));
  }
  data.history_relative_to_raw = std::abs(data.history_chain_error) / rawDenominator;
  data.link_relative_to_raw = std::abs(data.passage_link_error) / rawDenominator;
  data.dilution_relative_to_raw = data.dilution_max_absolute_deviation / rawDenominator;
  data.history_gate_pass = data.history_relative_to_raw <= 0.002;
  data.link_gate_pass = data.link_relative_to_raw <= 0.002;
  data.dilution_gate_pass = data.dilution_relative_to_raw <= 0.002;
  data.cross_gate_pass = data.cross_fail_count == 0;

  data.zero_well_count = 0;
  data.capped_well_count = 0;
  for (const WellState& state : wellStates) {
    if (state.row_count > 0 && state.zero_row_count == state.row_count) ++data.zero_well_count;
    if (state.capped) ++data.capped_well_count;
  }

  auto addReview = [&](const std::string& code, const std::string& severity,
                       const std::string& plate, const std::string& well, const std::string& scheme,
                       const std::string& message, const std::string& metricName, double metricValue) {
    ReviewItem item;
    item.code = code;
    item.severity = severity;
    item.plate_id = plate;
    item.well_id = well;
    item.scheme_id = scheme;
    item.message = message;
    item.metric_name = metricName;
    item.metric_value = metricValue;
    data.reviews.push_back(item);
  };

  for (const WellCross& cross : data.failed_crosses) {
    if (!cross.pass) {
      addReview("CROSS_SCHEME_RANGE", "critical", cross.plate_id, cross.well_id, "ALL",
                "Same-well normalized ratio spread exceeds 1.5% across six or more arrangements",
                "range_over_min", cross.range_over_min);
    }
  }
  if (!data.history_gate_pass) {
    addReview("HISTORY_CHAIN_DRIFT", "critical", "BATCH", "ALL", "HISTORY",
              "Historical cumulative total does not reconcile with summed passage increments",
              "relative_to_raw_count", data.history_relative_to_raw);
  }
  if (!data.link_gate_pass) {
    addReview("PASSAGE_LINK_MISMATCH", "critical", "BATCH", "ALL", "HISTORY",
              "Current batch cumulative does not connect to previous generation summary",
              "relative_to_raw_count", data.link_relative_to_raw);
  }
  if (!data.dilution_gate_pass) {
    addReview("DILUTION_CONVERSION_JUMP", "critical", "BATCH", "ALL", "DILUTION_SCALE",
              "Dilution/scale converted cumulative totals disagree beyond 0.2% of counted records",
              "relative_to_raw_count", data.dilution_relative_to_raw);
  }
  for (const WellState& state : wellStates) {
    if (!state.capped) continue;
    addReview("CAPPED_COUNT_REVIEW", "warning", state.plate_id, state.well_id, "BOUNDARY",
              "Record reaches instrument or well-boundary cap; retain censored contribution and verify complete count",
              "capped_records", static_cast<double>(state.capped_record_count));
  }
  for (const WellState& state : wellStates) {
    if (state.row_count > 0 && state.zero_row_count == state.row_count) {
      addReview("ZERO_COUNT_VERIFY", "info", state.plate_id, state.well_id, "ALL",
                "All observations for this well are zero; zero contributes exactly no proliferation",
                "zero_rows", static_cast<double>(state.zero_row_count));
    }
  }

  const auto severityRank = [](const std::string& severity) {
    if (severity == "critical") return 0;
    if (severity == "warning") return 1;
    return 2;
  };
  std::sort(data.reviews.begin(), data.reviews.end(), [&](const ReviewItem& left, const ReviewItem& right) {
    int leftRank = severityRank(left.severity);
    int rightRank = severityRank(right.severity);
    if (leftRank != rightRank) return leftRank < rightRank;
    if (left.plate_id != right.plate_id) return left.plate_id < right.plate_id;
    if (left.well_id != right.well_id) return left.well_id < right.well_id;
    if (left.scheme_id != right.scheme_id) return left.scheme_id < right.scheme_id;
    return left.code < right.code;
  });

  const bool hardFailure = !data.cross_gate_pass || !data.history_gate_pass ||
                           !data.link_gate_pass || !data.dilution_gate_pass;
  std::set<std::pair<std::string, std::string>> reviewedWells;
  for (const ReviewItem& review : data.reviews) {
    if (review.plate_id != "BATCH" && review.well_id != "ALL") {
      reviewedWells.insert({review.plate_id, review.well_id});
    }
  }
  if (hardFailure) {
    data.decision = "HOLD";
    data.release_list.clear();
  } else if (reviewedWells.empty()) {
    data.decision = "RELEASE";
    for (const WellState& state : wellStates) {
      data.release_list.push_back(state.plate_id + "|" + state.well_id);
    }
  } else {
    data.decision = "REVIEW_REQUIRED";
    for (const WellState& state : wellStates) {
      const std::pair<std::string, std::string> wellKey = {state.plate_id, state.well_id};
      if (reviewedWells.find(wellKey) == reviewedWells.end()) {
        data.release_list.push_back(state.plate_id + "|" + state.well_id);
      }
    }
  }
  std::sort(data.release_list.begin(), data.release_list.end());
  return data;
}

std::string reviewJson(const ReviewItem& item) {
  std::ostringstream out;
  out << "{"
      << "\"code\":" << jsonQuote(item.code)
      << ",\"severity\":" << jsonQuote(item.severity)
      << ",\"plate_id\":" << jsonQuote(item.plate_id)
      << ",\"well_id\":" << jsonQuote(item.well_id)
      << ",\"scheme_id\":" << jsonQuote(item.scheme_id)
      << ",\"message\":" << jsonQuote(item.message)
      << ",\"metric_name\":" << jsonQuote(item.metric_name)
      << ",\"metric_value\":" << formatNumber(item.metric_value)
      << "}";
  return out.str();
}

std::string excludedJson(const ExcludedItem& item) {
  const double conversion = item.dilution_factor * item.scale_factor;
  const double capacity = item.area * item.fields;
  const double ratio = capacity > 0.0 ? static_cast<double>(item.count) * conversion / capacity : 0.0;
  std::ostringstream out;
  out << "{"
      << "\"item_id\":" << jsonQuote(item.item_id)
      << ",\"scheme_id\":" << jsonQuote(item.scheme_id)
      << ",\"plate_id\":" << jsonQuote(item.plate_id)
      << ",\"well_id\":" << jsonQuote(item.well_id)
      << ",\"reason\":" << jsonQuote(item.reason)
      << ",\"status\":" << jsonQuote(item.status)
      << ",\"count\":" << item.count
      << ",\"cap\":" << item.cap
      << ",\"area\":" << formatNumber(item.area)
      << ",\"fields\":" << formatNumber(item.fields)
      << ",\"dilution_factor\":" << formatNumber(item.dilution_factor)
      << ",\"scale_factor\":" << formatNumber(item.scale_factor)
      << ",\"capacity\":" << formatNumber(capacity)
      << ",\"standalone_ratio\":" << formatNumber(ratio)
      << ",\"visible\":true"
      << "}";
  return out.str();
}

std::string mergeJson(const MergeLedger& ledgerItem) {
  const ObservationInput& observation = ledgerItem.observation;
  std::ostringstream out;
  out << "{"
      << "\"merge_id\":" << jsonQuote(observation.merge_id)
      << ",\"record_id\":" << jsonQuote(observation.record_id)
      << ",\"scheme_id\":" << jsonQuote(observation.scheme_id)
      << ",\"source_plate_id\":" << jsonQuote(observation.source_plate_id)
      << ",\"source_well_id\":" << jsonQuote(observation.source_well_id)
      << ",\"target_plate_id\":" << jsonQuote(observation.plate_id)
      << ",\"target_well_id\":" << jsonQuote(observation.well_id)
      << ",\"count\":" << observation.count
      << ",\"area\":" << formatNumber(observation.area)
      << ",\"fields\":" << formatNumber(observation.fields)
      << ",\"dilution_factor\":" << formatNumber(observation.dilution_factor)
      << ",\"scale_factor\":" << formatNumber(observation.scale_factor)
      << ",\"capacity\":" << formatNumber(observation.area * observation.fields)
      << ",\"standalone_ratio\":" << formatNumber(ledgerItem.standalone_ratio)
      << ",\"included_in_target\":true"
      << "}";
  return out.str();
}

std::string buildReportJson(const DiagnosisData& data) {
  std::ostringstream out;
  out << std::setprecision(15);
  out << "{\n";
  out << "  \"schema\":\"celllab-diagnostic-report/1\",\n";
  out << "  \"batch_id\":" << jsonQuote(data.batch_id) << ",\n";
  out << "  \"input_path\":" << jsonQuote(data.input_path.string()) << ",\n";
  out << "  \"weighting_protocol\":{\"per_record_ratio\":\"count*dilution_factor*scale_factor/(area*fields)\","
         "\"plate_weighted_ratio\":\"sum(adjusted_count)/sum(area*fields)\","
         "\"cross_well_range\":\"(max_ratio-min_ratio)/min_ratio\","
         "\"cumulative_consensus\":\"median of per-well cross-scheme median ratio times median well capacity\"},\n";
  out << "  \"runtime\":{\"elapsed_seconds\":" << formatNumber(data.elapsed_seconds)
      << ",\"cpu_seconds\":" << formatNumber(data.cpu_seconds)
      << ",\"peak_rss_kb\":" << formatNumber(data.peak_rss_kb) << "},\n";
  out << "  \"input_counts\":{\"observation_records\":" << data.main_records
      << ",\"merge_records\":" << data.merge_records
      << ",\"unique_wells\":" << data.unique_well_count
      << ",\"total_raw_count\":" << data.total_raw_count << "},\n";

  out << "  \"plate_scheme_ratios\":[\n";
  bool first = true;
  for (const auto& [key, aggregate] : data.plate_scheme) {
    if (!first) out << ",\n";
    first = false;
    const double ratio = weightedPlateRatio(aggregate.adjusted_sum, aggregate.capacity_sum);
    out << "    {\"plate_id\":" << jsonQuote(key.first) << ",\"scheme_id\":" << jsonQuote(key.second)
        << ",\"records\":" << aggregate.records << ",\"well_aggregates\":" << aggregate.records
        << ",\"adjusted_sum\":" << formatNumber(aggregate.adjusted_sum)
        << ",\"capacity_sum\":" << formatNumber(aggregate.capacity_sum)
        << ",\"ratio\":" << formatNumber(ratio) << "}";
  }
  out << "\n  ],\n";

  out << "  \"well_cross_summary\":{\"well_count\":" << data.cross_count
      << ",\"failed_count\":" << data.cross_fail_count
      << ",\"max_range_over_min\":" << formatNumber(data.max_cross_range)
      << ",\"threshold\":" << formatNumber(0.015)
      << ",\"full_records_jsonl\":" << jsonQuote(data.cross_ranges_path) << "},\n";

  out << "  \"scheme_summary\":[\n";
  first = true;
  for (const auto& [schemeId, aggregate] : data.scheme_aggregates) {
    if (!first) out << ",\n";
    first = false;
    SchemeInfo info;
    auto found = data.scheme_info.find(schemeId);
    if (found != data.scheme_info.end()) info = found->second;
    out << "    {\"scheme_id\":" << jsonQuote(schemeId)
        << ",\"role\":" << jsonQuote(info.role.empty() ? "full" : info.role)
        << ",\"status\":" << jsonQuote(info.status.empty() ? "active" : info.status)
        << ",\"record_count\":" << aggregate.records
        << ",\"dilution_id\":" << jsonQuote(aggregate.dilution_id)
        << ",\"scale_id\":" << jsonQuote(aggregate.scale_id)
        << ",\"dilution_factor\":" << formatNumber(aggregate.dilution_factor)
        << ",\"scale_factor\":" << formatNumber(aggregate.scale_factor)
        << ",\"cumulative_standardized\":"
        << formatNumber(data.scheme_cumulative.count(schemeId) ? data.scheme_cumulative.at(schemeId) : 0.0)
        << ",\"adjusted_total\":" << formatNumber(aggregate.adjusted_sum)
        << ",\"capacity_total\":" << formatNumber(aggregate.capacity_sum)
        << ",\"weighted_ratio\":" << formatNumber(weightedPlateRatio(aggregate.adjusted_sum, aggregate.capacity_sum))
        << "}";
  }
  for (const auto& [schemeId, info] : data.scheme_info) {
    if (data.scheme_aggregates.find(schemeId) != data.scheme_aggregates.end()) continue;
    if (!first) out << ",\n";
    first = false;
    out << "    {\"scheme_id\":" << jsonQuote(schemeId)
        << ",\"role\":" << jsonQuote(info.role)
        << ",\"status\":" << jsonQuote(info.status)
        << ",\"record_count\":0"
        << ",\"covered_wells\":" << info.covered_wells
        << ",\"effective_capacity\":" << formatNumber(info.capacity)
        << ",\"adjusted_total\":0"
        << ",\"capacity_total\":0"
        << ",\"weighted_ratio\":0"
        << ",\"participation\":\"zero_capacity\"}";
  }
  out << "\n  ],\n";

  out << "  \"passage_reconciliation\":{\n";
  out << "    \"total_raw_count\":" << data.total_raw_count << ",\n";
  out << "    \"history_rows\":[";
  for (size_t i = 0; i < data.history.size(); ++i) {
    if (i) out << ",";
    out << "{\"generation\":" << data.history[i].generation
        << ",\"batch_increment\":" << formatNumber(data.history[i].batch_increment)
        << ",\"cumulative\":" << formatNumber(data.history[i].cumulative)
        << ",\"note\":" << jsonQuote(data.history[i].note) << "}";
  }
  out << "],\n";
  out << "    \"previous_cumulative\":" << formatNumber(data.previous_cumulative) << ",\n";
  out << "    \"current_increment_adjudicated\":" << formatNumber(data.current_increment) << ",\n";
  out << "    \"scheme_median_increment\":" << formatNumber(data.scheme_median_increment) << ",\n";
  out << "    \"projected_current_cumulative\":" << formatNumber(data.projected_cumulative) << ",\n";
  out << "    \"reported_current_cumulative\":" << formatNumber(data.reported_current_cumulative) << ",\n";
  out << "    \"history_chain_error\":" << formatNumber(data.history_chain_error) << ",\n";
  out << "    \"passage_link_error\":" << formatNumber(data.passage_link_error) << ",\n";
  out << "    \"history_relative_to_raw_count\":" << formatNumber(data.history_relative_to_raw) << ",\n";
  out << "    \"link_relative_to_raw_count\":" << formatNumber(data.link_relative_to_raw) << ",\n";
  out << "    \"dilution_max_absolute_deviation\":" << formatNumber(data.dilution_max_absolute_deviation) << ",\n";
  out << "    \"dilution_relative_to_raw_count\":" << formatNumber(data.dilution_relative_to_raw) << ",\n";
  out << "    \"history_gate_pass\":" << (data.history_gate_pass ? "true" : "false") << ",\n";
  out << "    \"link_gate_pass\":" << (data.link_gate_pass ? "true" : "false") << ",\n";
  out << "    \"dilution_gate_pass\":" << (data.dilution_gate_pass ? "true" : "false") << "\n";
  out << "  },\n";

  out << "  \"extreme_batch\":{\"zero_well_count\":" << data.zero_well_count
      << ",\"zero_contribution\":0.0"
      << ",\"capped_well_count\":" << data.capped_well_count
      << ",\"capped_record_count\":" << data.capped_record_count
      << ",\"adjudicated_release_cumulative\":" << formatNumber(data.current_increment) << "},\n";

  out << "  \"censor_corrections\":[";
  for (size_t i = 0; i < data.censor_corrections.size(); ++i) {
    if (i) out << ",";
    const CensorCorrection& correction = data.censor_corrections[i];
    out << "{\"plate_id\":" << jsonQuote(correction.plate_id)
        << ",\"well_id\":" << jsonQuote(correction.well_id)
        << ",\"scheme_id\":" << jsonQuote(correction.scheme_id)
        << ",\"raw_ratio\":" << formatNumber(correction.raw_ratio)
        << ",\"corrected_ratio\":" << formatNumber(correction.corrected_ratio)
        << ",\"reference_capacity\":" << formatNumber(correction.reference_capacity) << "}";
  }
  out << "],\n";

  out << "  \"quality_ledger\":{\n    \"excluded\":[";
  for (size_t i = 0; i < data.excluded.size(); ++i) {
    if (i) out << ",";
    out << excludedJson(data.excluded[i]);
  }
  out << "],\n    \"merged_counts\":[";
  for (size_t i = 0; i < data.merges.size(); ++i) {
    if (i) out << ",";
    out << mergeJson(data.merges[i]);
  }
  out << "]\n  },\n";

  out << "  \"review_items\":[";
  for (size_t i = 0; i < data.reviews.size(); ++i) {
    if (i) out << ",";
    out << reviewJson(data.reviews[i]);
  }
  out << "],\n";

  out << "  \"cross_scheme_disagreements\":[";
  first = true;
  for (const WellCross& cross : data.failed_crosses) {
    if (!first) out << ",";
    first = false;
    out << "{\"plate_id\":" << jsonQuote(cross.plate_id) << ",\"well_id\":" << jsonQuote(cross.well_id)
        << ",\"range_over_min\":" << formatNumber(cross.range_over_min)
        << ",\"schemes\":[";
    for (size_t i = 0; i < cross.estimates.size(); ++i) {
      if (i) out << ",";
      out << jsonQuote(cross.estimates[i].scheme_id);
    }
    out << "]}";
  }
  out << "],\n";

  out << "  \"release\":{\"decision\":" << jsonQuote(data.decision)
      << ",\"batch_gate_pass\":" << (data.cross_gate_pass && data.history_gate_pass && data.link_gate_pass && data.dilution_gate_pass ? "true" : "false")
      << ",\"release_count\":" << data.release_list.size()
      << ",\"release_list\":[";
  for (size_t i = 0; i < data.release_list.size(); ++i) {
    if (i) out << ",";
    out << jsonQuote(data.release_list[i]);
  }
  out << "],\"review_count\":" << data.reviews.size() << "}\n";
  out << "}\n";
  return out.str();
}

std::string buildEstimatesJson(const DiagnosisData& data) {
  std::ostringstream out;
  out << "{\"schema\":\"celllab-plate-estimates/1\",\"plate_scheme\":[";
  bool first = true;
  for (const auto& [key, aggregate] : data.plate_scheme) {
    if (!first) out << ",";
    first = false;
    out << "{\"plate_id\":" << jsonQuote(key.first) << ",\"scheme_id\":" << jsonQuote(key.second)
        << ",\"ratio\":" << formatNumber(weightedPlateRatio(aggregate.adjusted_sum, aggregate.capacity_sum))
        << ",\"adjusted_sum\":" << formatNumber(aggregate.adjusted_sum)
        << ",\"capacity_sum\":" << formatNumber(aggregate.capacity_sum) << "}";
  }
  out << "],\"note\":\"Per-well corrected and raw scheme estimates are written to cross_ranges.jsonl when --ledger is supplied.\"}\n";
  return out.str();
}

std::string usageText() {
  return "Usage:\n"
         "  celllab_diagnose --input DIR|observations.csv --out report.json [--ledger attribution.jsonl] [--estimates estimates.json]\n"
         "  celllab_query --input DIR|observations.csv --plate P1 --well A01 [--scheme S01] [--out query.json]\n"
         "  celllab_generate --out DIR --case standard|small|scale|extreme|incident|edge --wells N [--seed S] [--scale-factor K]\n"
         "  celllab_baseline --input DIR|observations.csv --out baseline.json\n";
}

std::map<std::string, std::string> parseArgs(int argc, char** argv) {
  std::map<std::string, std::string> args;
  for (int i = 1; i < argc; ++i) {
    std::string token = argv[i];
    if (token.rfind("--", 0) != 0) continue;
    std::string key = token.substr(2);
    std::string value;
    auto equals = key.find('=');
    if (equals != std::string::npos) {
      value = key.substr(equals + 1);
      key = key.substr(0, equals);
    } else if (i + 1 < argc && argv[i + 1][0] != '-') {
      value = argv[++i];
    } else {
      value = "true";
    }
    args[key] = value;
  }
  return args;
}

CliResult runQuery(const std::map<std::string, std::string>& args) {
  auto inputFound = args.find("input");
  auto plateFound = args.find("plate");
  auto wellFound = args.find("well");
  if (inputFound == args.end() || plateFound == args.end() || wellFound == args.end()) {
    std::cerr << usageText();
    return {2, "missing --input/--plate/--well"};
  }
  std::filesystem::path input = inputFound->second;
  std::filesystem::path observationsPath = std::filesystem::is_directory(input) ? input / "observations.csv" : input;
  std::filesystem::path base = std::filesystem::is_directory(input) ? input : input.parent_path();
  if (base.empty()) base = ".";
  const std::string plate = plateFound->second;
  const std::string well = wellFound->second;
  std::string schemeFilter;
  auto schemeFound = args.find("scheme");
  if (schemeFound != args.end()) schemeFilter = schemeFound->second;

  std::vector<std::string> entries;
  auto collect = [&](const ObservationInput& observation) {
    if (observation.plate_id != plate || observation.well_id != well) return;
    if (!schemeFilter.empty() && observation.scheme_id != schemeFilter) return;
    entries.push_back(attributionJsonLine(observation));
  };
  forEachObservationCsv(observationsPath, collect);
  forEachObservationCsv(base / "merges.csv", collect);

  std::ostringstream output;
  output << "{\"query\":{\"plate_id\":" << jsonQuote(plate)
         << ",\"well_id\":" << jsonQuote(well)
         << ",\"scheme_id\":" << jsonQuote(schemeFilter.empty() ? "ALL" : schemeFilter)
         << ",\"entry_count\":" << entries.size() << "},\"entries\":[";
  for (size_t i = 0; i < entries.size(); ++i) {
    if (i) output << ",";
    output << entries[i];
  }
  output << "]}\n";
  const std::string content = output.str();
  auto outFound = args.find("out");
  if (outFound != args.end()) {
    if (!writeTextFile(outFound->second, content)) return {1, "cannot write query output"};
  } else {
    std::cout << content;
  }
  return {0, "ok"};
}

CliResult runBaseline(const std::map<std::string, std::string>& args) {
  auto inputFound = args.find("input");
  if (inputFound == args.end()) {
    std::cerr << usageText();
    return {2, "missing --input"};
  }
  const auto start = Clock::now();
  std::filesystem::path input = inputFound->second;
  std::filesystem::path observationsPath = std::filesystem::is_directory(input) ? input / "observations.csv" : input;
  std::filesystem::path base = std::filesystem::is_directory(input) ? input : input.parent_path();
  if (base.empty()) base = ".";
  std::map<std::pair<std::string, std::string>, Aggregate> groups;
  long long totalRaw = 0;
  auto process = [&](const ObservationInput& observation) {
    const double conversion = observation.dilution_factor * observation.scale_factor;
    const double adjusted = static_cast<double>(observation.count) * conversion;
    const double capacity = observation.area * observation.fields;
    totalRaw += observation.count;
    Aggregate& group = groups[{observation.plate_id, observation.scheme_id}];
    group.adjusted_sum += adjusted;
    group.capacity_sum += capacity;
    group.raw_count_sum += observation.count;
    ++group.records;
  };
  forEachObservationCsv(observationsPath, process);
  forEachObservationCsv(base / "merges.csv", process);
  const double elapsed = elapsedSeconds(start);
  std::ostringstream out;
  out << "{\n  \"schema\":\"celllab-baseline/1\",\n"
      << "  \"elapsed_seconds\":" << formatNumber(elapsed) << ",\n"
      << "  \"peak_rss_kb\":" << formatNumber(peakRssKb()) << ",\n"
      << "  \"total_raw_count\":" << totalRaw << ",\n"
      << "  \"plate_scheme\":[";
  bool first = true;
  for (const auto& [key, aggregate] : groups) {
    if (!first) out << ",";
    first = false;
    out << "{\"plate_id\":" << jsonQuote(key.first) << ",\"scheme_id\":" << jsonQuote(key.second)
        << ",\"ratio\":" << formatNumber(weightedPlateRatio(aggregate.adjusted_sum, aggregate.capacity_sum)) << "}";
  }
  out << "]\n}\n";
  const std::string content = out.str();
  auto outFound = args.find("out");
  if (outFound != args.end()) {
    if (!writeTextFile(outFound->second, content)) return {1, "cannot write baseline"};
  } else {
    std::cout << content;
  }
  return {0, "ok"};
}

}  // namespace

std::vector<std::string> parseCsvLine(const std::string& line) {
  std::vector<std::string> fields;
  std::string current;
  bool quoted = false;
  for (size_t i = 0; i < line.size(); ++i) {
    char ch = line[i];
    if (quoted) {
      if (ch == '"') {
        if (i + 1 < line.size() && line[i + 1] == '"') {
          current.push_back('"');
          ++i;
        } else {
          quoted = false;
        }
      } else {
        current.push_back(ch);
      }
    } else if (ch == '"') {
      quoted = true;
    } else if (ch == ',') {
      fields.push_back(current);
      current.clear();
    } else {
      current.push_back(ch);
    }
  }
  fields.push_back(current);
  return fields;
}

std::string jsonEscape(const std::string& value) {
  std::string result;
  result.reserve(value.size() + 8);
  for (char ch : value) {
    switch (ch) {
      case '"': result += "\\\""; break;
      case '\\': result += "\\\\"; break;
      case '\b': result += "\\b"; break;
      case '\f': result += "\\f"; break;
      case '\n': result += "\\n"; break;
      case '\r': result += "\\r"; break;
      case '\t': result += "\\t"; break;
      default:
        if (static_cast<unsigned char>(ch) < 0x20) {
          char buffer[8];
          std::snprintf(buffer, sizeof(buffer), "\\u%04x", static_cast<unsigned char>(ch));
          result += buffer;
        } else {
          result.push_back(ch);
        }
    }
  }
  return result;
}

std::string formatNumber(double value) {
  if (!std::isfinite(value)) return "0";
  std::ostringstream output;
  output << std::setprecision(15) << value;
  return output.str();
}

double medianSorted(std::vector<double> values) {
  if (values.empty()) return 0.0;
  std::sort(values.begin(), values.end());
  const size_t middle = values.size() / 2;
  if (values.size() % 2 == 1) return values[middle];
  return 0.5 * (values[middle - 1] + values[middle]);
}

double weightedPlateRatio(double adjusted_sum, double capacity_sum) {
  return capacity_sum > 0.0 ? adjusted_sum / capacity_sum : 0.0;
}

std::string attributionJsonLine(const ObservationInput& observation) {
  const double conversion = observation.dilution_factor * observation.scale_factor;
  const double adjusted = static_cast<double>(observation.count) * conversion;
  const double capacity = observation.area * observation.fields;
  std::ostringstream out;
  out << "{"
      << "\"record_id\":" << jsonQuote(observation.record_id)
      << ",\"merge_id\":" << jsonQuote(observation.merge_id)
      << ",\"scheme_id\":" << jsonQuote(observation.scheme_id)
      << ",\"plate_id\":" << jsonQuote(observation.plate_id)
      << ",\"well_id\":" << jsonQuote(observation.well_id)
      << ",\"dilution_id\":" << jsonQuote(observation.dilution_id)
      << ",\"scale_id\":" << jsonQuote(observation.scale_id)
      << ",\"dilution_factor\":" << formatNumber(observation.dilution_factor)
      << ",\"scale_factor\":" << formatNumber(observation.scale_factor)
      << ",\"raw_count\":" << observation.count
      << ",\"adjusted_count\":" << formatNumber(adjusted)
      << ",\"effective_area\":" << formatNumber(observation.area)
      << ",\"effective_fields\":" << formatNumber(observation.fields)
      << ",\"capacity_weight\":" << formatNumber(capacity)
      << ",\"weighted_ratio\":" << formatNumber(capacity > 0.0 ? adjusted / capacity : 0.0)
      << ",\"status\":" << jsonQuote(observation.status)
      << ",\"capped\":" << (observation.capped ? "true" : "false")
      << ",\"included_in_weighting\":" << (capacity > 0.0 ? "true" : "false")
      << ",\"source_plate_id\":" << jsonQuote(observation.source_plate_id)
      << ",\"source_well_id\":" << jsonQuote(observation.source_well_id)
      << ",\"field_attribution\":[";
  if (!observation.field_parts.empty()) {
    for (size_t i = 0; i < observation.field_parts.size(); ++i) {
      if (i) out << ",";
      out << "{\"field_id\":" << jsonQuote(observation.field_parts[i].field_id)
          << ",\"count\":" << formatNumber(observation.field_parts[i].count) << "}";
    }
  } else {
    const int fieldCount = std::max(1, static_cast<int>(std::llround(observation.fields)));
    for (int i = 0; i < fieldCount; ++i) {
      if (i) out << ",";
      std::string fieldId = "F";
      fieldId += (i < 9 ? "0" : "");
      fieldId += std::to_string(i + 1);
      const double share = observation.fields > 0.0 ? static_cast<double>(observation.count) / observation.fields : 0.0;
      out << "{\"field_id\":" << jsonQuote(fieldId) << ",\"count\":" << formatNumber(share)
          << ",\"allocation\":\"equal_effective_field_share\"}";
    }
  }
  out << "]}";
  return out.str();
}

CliResult diagnoseCli(int argc, char** argv) {
  const auto args = parseArgs(argc, argv);
  auto inputFound = args.find("input");
  auto outFound = args.find("out");
  if (inputFound == args.end() || outFound == args.end()) {
    std::cerr << usageText();
    return {2, "missing --input or --out"};
  }
  std::filesystem::path outputPath = outFound->second;
  std::filesystem::path ledgerPath;
  auto ledgerFound = args.find("ledger");
  if (ledgerFound != args.end()) {
    ledgerPath = ledgerFound->second;
  }
  std::filesystem::path estimatesPath;
  auto estimatesFound = args.find("estimates");
  if (estimatesFound != args.end()) {
    estimatesPath = estimatesFound->second;
  } else {
    estimatesPath = outputPath.parent_path() / "estimates.json";
    if (outputPath.parent_path().empty()) estimatesPath = "estimates.json";
  }

  const auto start = Clock::now();
  const double cpuStart = cpuSeconds();
  DiagnosisData data = analyzeBundle(inputFound->second, ledgerPath, estimatesPath);
  data.elapsed_seconds = elapsedSeconds(start);
  data.cpu_seconds = cpuSeconds() - cpuStart;
  data.peak_rss_kb = peakRssKb();
  if (!writeTextFile(outputPath, buildReportJson(data))) return {1, "cannot write report"};
  if (!writeTextFile(estimatesPath, buildEstimatesJson(data))) return {1, "cannot write estimates"};
  std::cout << outputPath.string() << '\n';
  return {0, "ok"};
}

CliResult queryCli(int argc, char** argv) {
  return runQuery(parseArgs(argc, argv));
}

CliResult baselineCli(int argc, char** argv) {
  return runBaseline(parseArgs(argc, argv));
}

}  // namespace celllab
