#include "celllab/celllab.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <map>
#include <random>
#include <set>
#include <sstream>
#include <string>
#include <vector>

namespace celllab {

namespace {

struct SchemeSpec {
  std::string id;
  std::string role;
  std::string dilution_id;
  std::string scale_id;
  double dilution_factor;
  double scale_factor;
  int field_shift;
  double area_jitter;
};

struct WellTruth {
  int index = 0;
  std::string plate_id;
  std::string well_id;
  double theta = 0.0;
  double area_base = 0.0;
  int fields_base = 0;
  std::vector<double> capacities;
};

struct GeneratedRow {
  std::string record_id;
  int well_index = 0;
  std::string scheme_id;
  std::string plate_id;
  std::string well_id;
  std::string dilution_id;
  std::string scale_id;
  std::string status = "valid";
  long long count = 0;
  long long cap = 0;
  double area = 0.0;
  double fields = 0.0;
  double dilution_factor = 1.0;
  double scale_factor = 1.0;
  bool capped = false;
};

std::map<std::string, std::string> parseGeneratorArgs(int argc, char** argv) {
  std::map<std::string, std::string> args;
  for (int i = 1; i < argc; ++i) {
    std::string token = argv[i];
    if (token.rfind("--", 0) != 0) continue;
    std::string key = token.substr(2);
    std::string value = "true";
    auto equals = key.find('=');
    if (equals != std::string::npos) {
      value = key.substr(equals + 1);
      key = key.substr(0, equals);
    } else if (i + 1 < argc && argv[i + 1][0] != '-') {
      value = argv[++i];
    }
    args[key] = value;
  }
  return args;
}

double randomUniform(std::mt19937_64& rng, double low, double high) {
  std::uniform_real_distribution<double> distribution(low, high);
  return distribution(rng);
}

std::pair<std::string, std::string> coordinate(int index) {
  const int plate = index / 96;
  const int within = index % 96;
  const int row = within / 12;
  const int column = within % 12 + 1;
  std::ostringstream plateId;
  plateId << "P" << std::setw(2) << std::setfill('0') << plate + 1;
  std::ostringstream wellId;
  wellId << static_cast<char>('A' + row) << std::setw(2) << std::setfill('0') << column;
  return {plateId.str(), wellId.str()};
}

void writeCsvRow(std::ofstream& output, const std::vector<std::string>& values) {
  for (size_t i = 0; i < values.size(); ++i) {
    if (i) output << ',';
    const std::string& value = values[i];
    bool needsQuote = value.find_first_of(",\"\n\r;") != std::string::npos &&
                      value.find(';') != std::string::npos && value.find(',') != std::string::npos;
    if (needsQuote) {
      output << '"';
      for (char ch : value) {
        if (ch == '"') output << '"';
        output << ch;
      }
      output << '"';
    } else {
      output << value;
    }
  }
  output << '\n';
}

std::vector<std::pair<std::string, long long>> fieldAllocation(long long count, int fields) {
  std::vector<std::pair<std::string, long long>> parts;
  fields = std::max(1, fields);
  long long base = count / fields;
  long long remainder = count % fields;
  for (int i = 0; i < fields; ++i) {
    std::ostringstream id;
    id << "F" << (i + 1 < 10 ? "0" : "") << (i + 1);
    parts.push_back({id.str(), base + (i < remainder ? 1 : 0)});
  }
  return parts;
}

std::string quoteJson(const std::string& value) {
  return "\"" + jsonEscape(value) + "\"";
}

int generateFixture(const std::filesystem::path& outputDirectory,
                    const std::string& caseName,
                    int requestedWells,
                    std::uint64_t seed,
                    int scaleFactor) {
  std::error_code error;
  std::filesystem::create_directories(outputDirectory, error);
  const int wellCount = std::max(1, requestedWells * std::max(1, scaleFactor));
  std::mt19937_64 rng(seed);

  const std::vector<SchemeSpec> schemes = {
      {"S01_FULL_D1_C1", "full", "D1", "C1", 1.0, 1.0, 0, 0.010},
      {"S02_FULL_D2_C1", "full", "D2", "C1", 2.0, 1.0, 1, 0.020},
      {"S03_FULL_D2_C2", "full", "D2", "C2", 2.0, 2.0, -1, 0.025},
      {"S04_FULL_D5_C2", "full", "D5", "C2", 5.0, 2.0, 2, 0.030},
      {"S05_FULL_D10_C2", "full", "D10", "C2", 10.0, 2.0, -1, 0.035},
      {"S06_FULL_D10_C4", "full", "D10", "C4", 10.0, 4.0, 1, 0.040},
      {"S07_SINGLE_MIN", "single", "D1", "C1", 1.0, 1.0, 0, 0.000},
      {"S08_EMPTY", "empty", "", "", 1.0, 1.0, 0, 0.000},
  };

  std::vector<WellTruth> wells;
  wells.reserve(wellCount);
  for (int i = 0; i < wellCount; ++i) {
    auto [plateId, wellId] = coordinate(i);
    WellTruth truth;
    truth.index = i;
    truth.plate_id = plateId;
    truth.well_id = wellId;
    truth.area_base = 280.0 + 40.0 * randomUniform(rng, 0.0, 1.0);
    truth.fields_base = 6 + static_cast<int>(rng() % 4);
    if (caseName == "extreme") {
      truth.theta = (rng() % 100 < 35) ? 0.0 : 22.0 + 12.0 * randomUniform(rng, 0.0, 1.0);
    } else if (caseName == "edge") {
      truth.theta = 0.0;
    } else {
      const double plateEffect = 1.0 + 0.025 * std::sin(static_cast<double>(i / 96 + 1) * 1.7);
      truth.theta = (20.0 + 12.0 * randomUniform(rng, 0.0, 1.0)) * plateEffect;
    }
    wells.push_back(truth);
  }

  const std::set<int> injectedOutlierIndices = {17, 250, 999};
  const long long cappedLimit = 75000;
  std::vector<GeneratedRow> rows;
  long long kernelRawTotal = 0;
  long long cappedRecords = 0;
  std::set<std::pair<std::string, std::string>> cappedWells;
  std::set<std::pair<std::string, std::string>> zeroWells;

  for (int wellIndex = 0; wellIndex < wellCount; ++wellIndex) {
    WellTruth& truth = wells[wellIndex];
    if (truth.theta == 0.0) zeroWells.insert({truth.plate_id, truth.well_id});
    for (size_t schemeIndex = 0; schemeIndex < schemes.size(); ++schemeIndex) {
      const SchemeSpec& scheme = schemes[schemeIndex];
      if (scheme.role == "empty") continue;
      if (scheme.role == "single" && wellIndex != 0) continue;

      double area;
      int fields;
      if (scheme.role == "single") {
        area = 120.0;
        fields = 1;
      } else {
        area = truth.area_base * (1.0 + randomUniform(rng, -scheme.area_jitter, scheme.area_jitter));
        fields = std::clamp(truth.fields_base + scheme.field_shift, 4, 12);
      }
      const double capacity = area * static_cast<double>(fields);
      truth.capacities.push_back(capacity);

      const double trueConversion = scheme.dilution_factor * scheme.scale_factor;
      double exactCount = truth.theta * capacity / trueConversion;
      exactCount *= 1.0 + randomUniform(rng, -0.0015, 0.0015);
      long long count = std::llround(exactCount);
      if (count < 0) count = 0;

      double writtenScaleFactor = scheme.scale_factor;
      if (caseName == "incident" && scheme.id == "S04_FULL_D5_C2") {
        writtenScaleFactor *= 1.30;
      }
      if (caseName == "incident" && scheme.id == "S03_FULL_D2_C2" &&
          injectedOutlierIndices.find(wellIndex) != injectedOutlierIndices.end()) {
        count = std::llround(static_cast<double>(count) * 1.8);
      }

      bool capped = false;
      long long cap = 0;
      std::string status = "valid";
      if (caseName == "extreme" && scheme.role == "full" && count > cappedLimit) {
        capped = true;
        cap = cappedLimit;
        count = cappedLimit;
        status = "capped_boundary";
        ++cappedRecords;
        cappedWells.insert({truth.plate_id, truth.well_id});
      }

      GeneratedRow row;
      row.record_id = "R-" + std::to_string(wellIndex + 1) + "-" + std::to_string(schemeIndex + 1);
      row.well_index = wellIndex;
      row.scheme_id = scheme.id;
      row.plate_id = truth.plate_id;
      row.well_id = truth.well_id;
      row.dilution_id = scheme.dilution_id;
      row.scale_id = scheme.scale_id;
      row.status = status;
      row.count = count;
      row.cap = cap;
      row.area = area;
      row.fields = static_cast<double>(fields);
      row.dilution_factor = scheme.dilution_factor;
      row.scale_factor = writtenScaleFactor;
      row.capped = capped;
      rows.push_back(row);
      kernelRawTotal += count;
    }
  }

  std::vector<int> mergeIndices;
  if (wellCount >= 72) mergeIndices = {5, 30, 70};
  else if (wellCount >= 12) mergeIndices = {5, 8};
  else if (wellCount >= 6) mergeIndices = {5};
  std::vector<GeneratedRow> mergeRows;
  for (size_t mergeIndex = 0; mergeIndex < mergeIndices.size(); ++mergeIndex) {
    const int targetIndex = mergeIndices[mergeIndex];
    const int sourceIndex = (targetIndex + 1) % wellCount;
    const WellTruth& target = wells[targetIndex];
    auto [sourcePlate, sourceWell] = coordinate(sourceIndex);
    const double fragmentArea = 90.0 + 20.0 * randomUniform(rng, 0.0, 1.0);
    const int fragmentFields = 1 + static_cast<int>(rng() % 2);
    const double fragmentCapacity = fragmentArea * fragmentFields;
    const double conversion = 2.0;
    long long count = std::llround(target.theta * fragmentCapacity / conversion);
    GeneratedRow merge;
    merge.record_id = "M-" + std::to_string(mergeIndex + 1);
    merge.well_index = targetIndex;
    merge.scheme_id = "S02_FULL_D2_C1";
    merge.plate_id = target.plate_id;
    merge.well_id = target.well_id;
    merge.dilution_id = "D2";
    merge.scale_id = "C1";
    merge.status = "boundary_merge";
    merge.count = count;
    merge.area = fragmentArea;
    merge.fields = static_cast<double>(fragmentFields);
    merge.dilution_factor = 2.0;
    merge.scale_factor = 1.0;
    merge.capped = false;
    mergeRows.push_back(merge);
    kernelRawTotal += count;
    (void)sourcePlate;
    (void)sourceWell;
  }

  double completeCumulative = 0.0;
  for (const WellTruth& truth : wells) {
    std::vector<double> capacities = truth.capacities;
    double referenceCapacity = 1.0;
    if (!capacities.empty()) referenceCapacity = medianSorted(capacities);
    completeCumulative += truth.theta * referenceCapacity;
  }

  double currentIncrementForHistory = completeCumulative;
  std::vector<double> historyIncrements(6);
  double firstIncrement = currentIncrementForHistory * 0.55;
  for (int generation = 1; generation <= 6; ++generation) {
    historyIncrements[generation - 1] = firstIncrement * std::pow(1.12, generation - 1);
  }
  double previousCumulative = 0.0;
  std::vector<double> historyCumulative(6);
  for (int i = 0; i < 6; ++i) {
    previousCumulative += historyIncrements[i];
    historyCumulative[i] = previousCumulative;
  }
  double injectedHistoryDrift = 0.0;
  if (caseName == "incident") {
    injectedHistoryDrift = 0.02 * static_cast<double>(kernelRawTotal);
    historyCumulative[5] += injectedHistoryDrift;
    previousCumulative = historyCumulative[5];
  }
  const double reportedCurrentCumulative = previousCumulative + currentIncrementForHistory;

  std::ofstream observations(outputDirectory / "observations.csv", std::ios::binary | std::ios::trunc);
  observations << "record_id,scheme_id,plate_id,well_id,well_index,count,area,fields,"
                  "dilution_id,scale_id,dilution_factor,scale_factor,status,cap,capped,"
                  "field_ids,field_counts\n";
  for (const GeneratedRow& row : rows) {
    auto parts = fieldAllocation(row.count, static_cast<int>(std::llround(row.fields)));
    std::ostringstream ids;
    std::ostringstream counts;
    for (size_t i = 0; i < parts.size(); ++i) {
      if (i) {
        ids << ';';
        counts << ';';
      }
      ids << parts[i].first;
      counts << parts[i].second;
    }
    std::vector<std::string> values = {
        row.record_id, row.scheme_id, row.plate_id, row.well_id, std::to_string(row.well_index),
        std::to_string(row.count), formatNumber(row.area), formatNumber(row.fields),
        row.dilution_id, row.scale_id, formatNumber(row.dilution_factor),
        formatNumber(row.scale_factor), row.status, std::to_string(row.cap),
        row.capped ? "true" : "false", ids.str(), counts.str()};
    writeCsvRow(observations, values);
  }
  observations.close();

  std::ofstream schemesCsv(outputDirectory / "schemes.csv", std::ios::binary | std::ios::trunc);
  schemesCsv << "scheme_id,role,status,covered_wells,capacity,note\n";
  for (const SchemeSpec& scheme : schemes) {
    int covered = scheme.role == "full" ? wellCount : (scheme.role == "single" ? 1 : 0);
    std::string status = scheme.role == "empty" ? "empty_capacity_zero" : "active";
    schemesCsv << scheme.id << ',' << scheme.role << ',' << status << ',' << covered << ",0,"
               << "deterministic local observation arrangement\n";
  }
  schemesCsv.close();

  std::ofstream historyCsv(outputDirectory / "history.csv", std::ios::binary | std::ios::trunc);
  historyCsv << "generation,batch_increment,cumulative,note\n";
  for (int i = 0; i < 6; ++i) {
    historyCsv << i + 1 << ',' << formatNumber(historyIncrements[i]) << ','
               << formatNumber(historyCumulative[i]) << ',';
    if (caseName == "incident" && i == 5) historyCsv << "injected_unidirectional_drift";
    historyCsv << '\n';
  }
  historyCsv.close();

  std::ofstream configCsv(outputDirectory / "config.csv", std::ios::binary | std::ios::trunc);
  configCsv << "key,value\n";
  configCsv << "batch_id," << "CELL-" << caseName << "-" << seed << '\n';
  configCsv << "case," << caseName << '\n';
  configCsv << "seed," << seed << '\n';
  configCsv << "current_generation,7\n";
  configCsv << "previous_generation,6\n";
  configCsv << "previous_cumulative," << formatNumber(previousCumulative) << '\n';
  configCsv << "reported_current_cumulative," << formatNumber(reportedCurrentCumulative) << '\n';
  configCsv << "raw_count_denominator," << kernelRawTotal << '\n';
  configCsv.close();

  std::ofstream mergesCsv(outputDirectory / "merges.csv", std::ios::binary | std::ios::trunc);
  mergesCsv << "merge_id,scheme_id,target_plate_id,target_well_id,source_plate_id,source_well_id,"
               "well_index,count,area,fields,dilution_id,scale_id,dilution_factor,scale_factor,reason\n";
  for (const GeneratedRow& merge : mergeRows) {
    const int targetIndex = merge.well_index;
    const int sourceIndex = (targetIndex + 1) % wellCount;
    auto [sourcePlate, sourceWell] = coordinate(sourceIndex);
    mergesCsv << merge.record_id << ',' << merge.scheme_id << ',' << merge.plate_id << ',' << merge.well_id
              << ',' << sourcePlate << ',' << sourceWell << ',' << merge.well_index << ',' << merge.count << ','
              << formatNumber(merge.area) << ',' << formatNumber(merge.fields) << ',' << merge.dilution_id
              << ',' << merge.scale_id << ',' << formatNumber(merge.dilution_factor) << ','
              << formatNumber(merge.scale_factor) << ",boundary_fragment_merged_into_target\n";
  }
  mergesCsv.close();

  const GeneratedRow* duplicateSource = nullptr;
  for (const GeneratedRow& row : rows) {
    if (row.scheme_id == "S01_FULL_D1_C1") {
      duplicateSource = &row;
      break;
    }
  }
  std::ofstream exclusionsCsv(outputDirectory / "exclusions.csv", std::ios::binary | std::ios::trunc);
  exclusionsCsv << "item_id,scheme_id,plate_id,well_id,reason,status,count,cap,area,fields,"
                   "dilution_factor,scale_factor,duplicate_of\n";
  exclusionsCsv << "EX-001,S08_EMPTY,P00,Z00,zero_effective_capacity,excluded_zero_capacity,0,0,0,0,1,1,\n";
  if (duplicateSource != nullptr) {
    exclusionsCsv << "EX-002," << duplicateSource->scheme_id << ',' << duplicateSource->plate_id << ','
                  << duplicateSource->well_id << ",duplicate_count_record,excluded_duplicate,"
                  << duplicateSource->count << ',' << duplicateSource->cap << ','
                  << formatNumber(duplicateSource->area) << ',' << formatNumber(duplicateSource->fields) << ','
                  << formatNumber(duplicateSource->dilution_factor) << ','
                  << formatNumber(duplicateSource->scale_factor) << ',' << duplicateSource->record_id << '\n';
  }
  exclusionsCsv.close();

  std::ostringstream truth;
  truth << "{\n";
  truth << "  \"schema\":\"celllab-truth/1\",\n";
  truth << "  \"case\":" << quoteJson(caseName) << ",\n";
  truth << "  \"seed\":" << seed << ",\n";
  truth << "  \"requested_wells\":" << requestedWells << ",\n";
  truth << "  \"scale_factor\":" << scaleFactor << ",\n";
  truth << "  \"actual_well_count\":" << wellCount << ",\n";
  truth << "  \"total_raw_count\":" << kernelRawTotal << ",\n";
  truth << "  \"complete_cumulative\":" << formatNumber(completeCumulative) << ",\n";
  truth << "  \"previous_cumulative\":" << formatNumber(previousCumulative) << ",\n";
  truth << "  \"reported_current_cumulative\":" << formatNumber(reportedCurrentCumulative) << ",\n";
  truth << "  \"zero_well_count\":" << zeroWells.size() << ",\n";
  truth << "  \"capped_record_count\":" << cappedRecords << ",\n";
  truth << "  \"capped_well_count\":" << cappedWells.size() << ",\n";
  truth << "  \"merge_count\":" << mergeRows.size() << ",\n";
  truth << "  \"injected\":{\"calibration_scheme\":"
        << quoteJson(caseName == "incident" ? "S04_FULL_D5_C2" : "")
        << ",\"outlier_well_indices\":[";
  bool firstInjection = true;
  for (int index : injectedOutlierIndices) {
    if (index < wellCount) {
      if (!firstInjection) truth << ',';
      truth << index;
      firstInjection = false;
    }
  }
  truth << "],\"history_drift\":" << formatNumber(injectedHistoryDrift) << "},\n";
  truth << "  \"quality_reference\":{\"exclusions\":[";
  truth << "{\"item_id\":\"EX-001\",\"reference_ratio\":0.0}";
  if (duplicateSource != nullptr) {
    const double ratio = static_cast<double>(duplicateSource->count) *
                         duplicateSource->dilution_factor * duplicateSource->scale_factor /
                         (duplicateSource->area * duplicateSource->fields);
    truth << ",{\"item_id\":\"EX-002\",\"reference_ratio\":" << formatNumber(ratio) << "}";
  }
  truth << "],\"merges\":[";
  for (size_t i = 0; i < mergeRows.size(); ++i) {
    const GeneratedRow& merge = mergeRows[i];
    const WellTruth& target = wells[merge.well_index];
    if (i) truth << ',';
    truth << "{\"merge_id\":" << quoteJson(merge.record_id)
          << ",\"reference_ratio\":" << formatNumber(target.theta) << "}";
  }
  truth << "]}\n}\n";
  std::ofstream truthFile(outputDirectory / "truth.json", std::ios::binary | std::ios::trunc);
  truthFile << truth.str();
  truthFile.close();

  std::cout << outputDirectory.string() << " wells=" << wellCount
            << " rows=" << rows.size() << " merges=" << mergeRows.size() << '\n';
  return 0;
}

}  // namespace

CliResult generateCli(int argc, char** argv) {
  const auto args = parseGeneratorArgs(argc, argv);
  auto outFound = args.find("out");
  auto caseFound = args.find("case");
  if (outFound == args.end() || caseFound == args.end()) {
    std::cerr << "Usage: celllab_generate --out DIR --case standard|small|scale|extreme|incident|edge "
                 "[--wells N] [--seed S] [--scale-factor K]\n";
    return {2, "missing --out or --case"};
  }
  const int wells = static_cast<int>(std::stoll(args.count("wells") ? args.at("wells") : "1200"));
  const std::uint64_t seed = static_cast<std::uint64_t>(
      std::stoull(args.count("seed") ? args.at("seed") : "20261210"));
  const int scaleFactor = static_cast<int>(std::stoll(args.count("scale-factor") ? args.at("scale-factor") : "1"));
  const int exitCode = generateFixture(std::filesystem::path(outFound->second), caseFound->second,
                                      wells, seed, scaleFactor);
  return {exitCode, exitCode == 0 ? "generated" : "generation failed"};
}

}  // namespace celllab
