#include "acoustic/diagnostic.hpp"

#include "acoustic/csv.hpp"
#include "acoustic/stats.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <fstream>
#include <map>
#include <set>
#include <sstream>

namespace acoustic {

namespace {

std::string sliceId(const std::string& site_type, const std::string& time_band) {
  return site_type + "|" + time_band;
}

struct FnvAccumulator {
  uint64_t hash = 1469598103934665603ULL;
  void update(const std::string& value) {
    for (unsigned char ch : value) {
      hash ^= static_cast<uint64_t>(ch);
      hash *= 1099511628211ULL;
    }
  }
  std::string hex() const {
    static const char digits[] = "0123456789abcdef";
    std::string result(16, '0');
    uint64_t value = hash;
    for (int i = 15; i >= 0; --i) {
      result[static_cast<size_t>(i)] = digits[value & 15ULL];
      value >>= 4;
    }
    return result;
  }
};

std::string canonicalHeader(const std::string& raw) {
  std::string compact;
  for (char ch : toLowerAscii(trimString(raw))) {
    if (!std::isspace(static_cast<unsigned char>(ch)) && ch != '_' && ch != '-') {
      compact.push_back(ch);
    }
  }
  static const std::map<std::string, std::string> aliases = {
      {"recordid", "record_id"}, {"id", "record_id"}, {"记录标识", "record_id"},
      {"流水号", "record_id"}, {"记录编号", "record_id"},
      {"stationid", "station_id"}, {"station", "station_id"}, {"站点标识", "station_id"},
      {"站点id", "station_id"}, {"站点编号", "station_id"},
      {"sitetype", "site_type"}, {"sitelayer", "site_type"},
      {"sitetypelayer", "site_type"}, {"站点类型分层", "site_type"},
      {"站点类型", "site_type"}, {"站点分层", "site_type"},
      {"timeband", "time_band"}, {"timelayer", "time_band"},
      {"时段分层", "time_band"}, {"时段", "time_band"}, {"时间段", "time_band"},
      {"round", "round"}, {"reportround", "round"}, {"上报轮次", "round"},
      {"轮次", "round"}, {"观测轮次", "round"},
      {"delayms", "delay_ms"}, {"observationdelayms", "delay_ms"},
      {"观测延迟毫秒", "delay_ms"}, {"延迟毫秒", "delay_ms"}, {"观测延迟", "delay_ms"},
      {"effectivedurations", "effective_duration_s"}, {"duration s", "effective_duration_s"},
      {"effectiveduration", "effective_duration_s"}, {"单轮录音有效时长", "effective_duration_s"},
      {"有效时长秒", "effective_duration_s"}, {"有效时长", "effective_duration_s"},
      {"rarecalls", "rare_calls"}, {"rare count", "rare_calls"},
      {"rarecount", "rare_calls"}, {"稀有物种鸣声计数", "rare_calls"},
      {"稀有计数", "rare_calls"}, {"稀有鸣声计数", "rare_calls"},
      {"totalcalls", "total_calls"}, {"totalcallscount", "total_calls"},
      {"总有效鸣声计数", "total_calls"}, {"总计数", "total_calls"}, {"总鸣声计数", "total_calls"},
      {"backfill", "backfill"}, {"isbackfill", "backfill"}, {"补采记录", "backfill"},
      {"是否补采", "backfill"}, {"补采标记", "backfill"}};
  static const std::map<std::string, std::string> configuration_aliases = {
      {"schemeid", "scheme_id"}, {"scheme", "scheme_id"},
      {"stratification", "stratification"}, {"分层方案", "stratification"},
      {"roundorder", "round_order"}, {"order", "round_order"},
      {"轮次抽样次序", "round_order"}, {"抽样次序", "round_order"},
      {"weightmode", "weight_mode"}, {"权重模式", "weight_mode"},
      {"description", "description"}, {"说明", "description"},
      {"targetweight", "target_weight"}, {"weight", "target_weight"},
      {"目标权重", "target_weight"}, {"设计权重", "target_weight"},
      {"priorrate", "prior_rate"}, {"prior", "prior_rate"}, {"先验率", "prior_rate"}};
  auto it = aliases.find(compact);
  if (it != aliases.end()) return it->second;
  auto config_it = configuration_aliases.find(compact);
  return config_it == configuration_aliases.end() ? std::string() : config_it->second;
}

std::string field(const std::vector<std::string>& row,
                  const std::map<std::string, size_t>& columns,
                  const std::string& name) {
  auto it = columns.find(name);
  if (it == columns.end() || it->second >= row.size()) return {};
  return trimString(row[it->second]);
}

LoadedInput loadReportsStreaming(const std::string& path, size_t& row_count) {
  std::ifstream input(path, std::ios::binary);
  if (!input) throw std::runtime_error("cannot open report stream: " + path);
  LoadedInput loaded;
  FnvAccumulator digest;
  std::string line;
  if (!std::getline(input, line)) throw std::runtime_error("empty report stream: " + path);
  if (!line.empty() && line.back() == '\r') line.pop_back();
  if (line.size() >= 3 && static_cast<unsigned char>(line[0]) == 0xEF &&
      static_cast<unsigned char>(line[1]) == 0xBB &&
      static_cast<unsigned char>(line[2]) == 0xBF) {
    line.erase(0, 3);
  }
  std::map<std::string, size_t> columns;
  std::vector<std::string> headers = splitCsvLine(line);
  for (size_t i = 0; i < headers.size(); ++i) {
    std::string canonical = canonicalHeader(headers[i]);
    if (!canonical.empty() && columns.find(canonical) == columns.end()) {
      columns[canonical] = i;
    }
  }
  for (const char* required : {"site_type", "time_band", "round", "rare_calls", "total_calls"}) {
    if (columns.find(required) == columns.end()) {
      throw std::runtime_error("report CSV missing required column: " + std::string(required));
    }
  }

  std::set<int> round_set;
  std::set<std::string> site_set;
  std::set<std::string> band_set;
  std::set<std::string> slice_set;
  std::map<CellKey, std::set<std::string>> station_sets;
  size_t line_number = 1;
  while (std::getline(input, line)) {
    ++line_number;
    digest.update(line);
    digest.update("\n");
    if (!line.empty() && line.back() == '\r') line.pop_back();
    if (trimString(line).empty()) continue;
    std::vector<std::string> fields = splitCsvLine(line);
    ReportRow row;
    row.source_line = line_number;
    row.record_id = field(fields, columns, "record_id");
    row.station_id = field(fields, columns, "station_id");
    row.site_type = field(fields, columns, "site_type");
    row.time_band = field(fields, columns, "time_band");
    row.round = parseLongLong(field(fields, columns, "round"), 0);
    row.delay_ms = parseLongLong(field(fields, columns, "delay_ms"), 0);
    row.effective_duration_s = parseDouble(field(fields, columns, "effective_duration_s"), 0.0);
    row.rare_calls = parseLongLong(field(fields, columns, "rare_calls"), 0);
    row.total_calls = parseLongLong(field(fields, columns, "total_calls"), 0);
    row.backfill = parseBooleanFlag(field(fields, columns, "backfill"));

    if (row.site_type.empty() || row.time_band.empty() || row.round <= 0 ||
        row.rare_calls < 0 || row.total_calls < 0 || row.rare_calls > row.total_calls + 1) {
      ++loaded.parse_errors;
      continue;
    }
    ++row_count;
    CellKey key{row.round, row.site_type, row.time_band};
    CellAggregate& cell = loaded.cells[key];
    if (cell.key.round == 0 && cell.key.site_type.empty()) cell.key = key;
    cell.row_count++;
    cell.rare_calls += row.rare_calls;
    cell.total_calls += row.total_calls;
    cell.effective_duration_s += row.effective_duration_s;
    cell.delay_ms_values.push_back(row.delay_ms);
    if (row.backfill) {
      cell.backfill_rows++;
      cell.backfill_rare += row.rare_calls;
      cell.backfill_total += row.total_calls;
    } else {
      cell.ordinary_rows++;
      cell.ordinary_rare += row.rare_calls;
      cell.ordinary_total += row.total_calls;
    }
    if (!row.station_id.empty()) station_sets[key].insert(row.station_id);
    round_set.insert(row.round);
    site_set.insert(row.site_type);
    band_set.insert(row.time_band);
    slice_set.insert(sliceId(row.site_type, row.time_band));
  }

  for (auto& [key, cell] : loaded.cells) {
    auto it = station_sets.find(key);
    if (it != station_sets.end()) {
      cell.station_count = static_cast<long long>(it->second.size());
    }
  }
  loaded.rounds.assign(round_set.begin(), round_set.end());
  loaded.site_types.assign(site_set.begin(), site_set.end());
  loaded.time_bands.assign(band_set.begin(), band_set.end());
  loaded.slice_ids.assign(slice_set.begin(), slice_set.end());
  loaded.digest = digest.hex();
  return loaded;
}

std::vector<Scheme> defaultSchemes() {
  return {
      {"SCH01", "cross_design", "ascending", "design_calibrated", "canonical cross design"},
      {"SCH02", "cross_design", "descending", "design_calibrated", "canonical cross design reversed"},
      {"SCH03", "cross_design", "wave_parity", "design_calibrated", "canonical cross design wave order"},
      {"SCH04", "time_group_calibrated", "ascending", "design_calibrated", "time groups calibrated"},
      {"SCH05", "time_group_calibrated", "descending", "design_calibrated", "time groups reversed"},
      {"SCH06", "time_group_calibrated", "wave_parity", "design_calibrated", "time groups wave"},
      {"SCH07", "station_cluster_calibrated", "ascending", "count_calibrated", "station cluster pooled"},
      {"SCH08", "station_cluster_calibrated", "descending", "count_calibrated", "station cluster reversed"},
      {"SCH09", "station_cluster_calibrated", "wave_parity", "count_calibrated", "station cluster wave"},
  };
}

std::vector<Scheme> loadSchemes(const std::string& path) {
  if (path.empty()) return defaultSchemes();
  CsvTable table = readCsvFile(path);
  std::map<std::string, size_t> columns;
  for (size_t i = 0; i < table.headers.size(); ++i) {
    std::string canonical = canonicalHeader(table.headers[i]);
    if (!canonical.empty()) columns[canonical] = i;
  }
  std::vector<Scheme> schemes;
  for (const auto& row : table.rows) {
    Scheme scheme;
    scheme.id = field(row, columns, "scheme_id");
    scheme.stratification = field(row, columns, "stratification");
    scheme.round_order = field(row, columns, "round_order");
    scheme.weight_mode = field(row, columns, "weight_mode");
    scheme.description = field(row, columns, "description");
    if (scheme.id.empty()) scheme.id = "SCH" + std::to_string(schemes.size() + 1);
    if (scheme.stratification.empty()) scheme.stratification = "cross_design";
    if (scheme.round_order.empty()) scheme.round_order = "ascending";
    if (scheme.weight_mode.empty()) scheme.weight_mode = "design_calibrated";
    schemes.push_back(scheme);
  }
  if (schemes.empty()) return defaultSchemes();
  return schemes;
}

struct AuxiliaryConfig {
  std::map<std::string, double> weights;
  std::map<std::string, double> priors;
  std::vector<CatalogSlice> catalog;
  std::set<std::string> catalog_ids;
  std::set<std::string> catalog_sites;
  std::set<std::string> catalog_bands;
};

AuxiliaryConfig loadAuxiliary(const DiagnosticConfig& config) {
  AuxiliaryConfig aux;
  auto loadPairTable = [&](const std::string& path, bool is_weights) {
    if (path.empty()) return;
    CsvTable table = readCsvFile(path);
    std::map<std::string, size_t> columns;
    for (size_t i = 0; i < table.headers.size(); ++i) {
      std::string canonical = canonicalHeader(table.headers[i]);
      if (!canonical.empty()) columns[canonical] = i;
    }
    for (const auto& row : table.rows) {
      std::string site = field(row, columns, "site_type");
      std::string band = field(row, columns, "time_band");
      if (site.empty() || band.empty()) continue;
      std::string id = sliceId(site, band);
      double prior = parseDouble(field(row, columns, "prior_rate"), 0.0);
      if (prior > 0.0) aux.priors[id] = prior;
      if (aux.catalog_ids.insert(id).second) {
        aux.catalog.push_back({site, band, prior > 0.0 ? std::optional<double>(prior) : std::nullopt});
        aux.catalog_sites.insert(site);
        aux.catalog_bands.insert(band);
      }
      if (is_weights) {
        double weight = parseDouble(field(row, columns, "target_weight"), 0.0);
        if (weight > 0.0) aux.weights[id] = weight;
      }
    }
  };
  loadPairTable(config.catalog_path, false);
  loadPairTable(config.weights_path, true);
  if (aux.weights.empty()) {
    for (const auto& slice : aux.catalog) {
      aux.weights[sliceId(slice.site_type, slice.time_band)] = 1.0;
    }
  }
  return aux;
}

struct CellCorrection {
  double scale = 1.0;
  double corrected_rate = 0.0;
  double adjusted_rare = 0.0;
  double effective_total = 0.0;
  double confidence = 1.0;
  std::string method = "pooled_observed";
};

struct CalibrationPoint {
  int round;
  double recovery;
  double weight;
};

struct DelayProfile {
  std::vector<CalibrationPoint> points;
  double intercept = 1.0;
  double slope = 0.0;
  bool fit = false;
  double confidence = 0.5;
};

double weightFor(const AuxiliaryConfig& aux, const std::string& site, const std::string& band) {
  auto it = aux.weights.find(sliceId(site, band));
  return it == aux.weights.end() || it->second <= 0.0 ? 1.0 : it->second;
}

double priorForSite(const AuxiliaryConfig& aux, const std::string& site) {
  double sum = 0.0;
  int count = 0;
  for (const auto& [id, prior] : aux.priors) {
    auto pos = id.find('|');
    if (pos != std::string::npos && id.substr(0, pos) == site) {
      sum += prior;
      ++count;
    }
  }
  return count ? sum / count : 0.01;
}

void stabilizeRoundEstimates(std::vector<RoundEstimate>& rounds) {
  const size_t count = rounds.size();
  if (count == 0) return;
  int window = 1;
  if (count >= 20) window = 5;
  else if (count >= 7) window = 3;
  const int half = window / 2;
  for (size_t i = 0; i < count; ++i) {
    size_t begin = static_cast<size_t>(std::max(0, static_cast<int>(i) - half));
    size_t end = std::min(count, i + static_cast<size_t>(half) + 1);
    std::vector<double> local;
    local.reserve(end - begin);
    for (size_t j = begin; j < end; ++j) local.push_back(rounds[j].estimate);
    rounds[i].stabilized_ratio = medianDouble(local);
  }
}

}  // namespace

double CellAggregate::median_delay_ms() const {
  return static_cast<double>(monotonicMedian(delay_ms_values));
}

DiagnosticResult analyzeDiagnostic(const DiagnosticConfig& config) {
  auto start_time = std::chrono::steady_clock::now();
  size_t report_row_count = 0;
  LoadedInput input = loadReportsStreaming(config.reports_path, report_row_count);
  std::vector<Scheme> schemes = loadSchemes(config.schemes_path);
  AuxiliaryConfig aux = loadAuxiliary(config);

  DiagnosticResult result;
  result.input_digest = input.digest;
  result.schemes = schemes;
  std::string scheme_blob;
  for (const Scheme& scheme : schemes) {
    scheme_blob += scheme.id + "|" + scheme.stratification + "|" +
                  scheme.round_order + "|" + scheme.weight_mode + ";";
  }
  result.scheme_digest = fnv1aHex(scheme_blob);
  result.runtime.scheme_count = static_cast<int>(schemes.size());
  result.runtime.input_rows = report_row_count;
  result.runtime.cell_count = input.cells.size();
  result.warnings = input.parse_errors ?
      std::vector<std::string>{"skipped " + std::to_string(input.parse_errors) + " malformed rows"} :
      std::vector<std::string>{};

  std::set<int> round_set(input.rounds.begin(), input.rounds.end());
  std::set<std::string> site_set(input.site_types.begin(), input.site_types.end());
  std::set<std::string> band_set(input.time_bands.begin(), input.time_bands.end());
  std::set<std::string> slice_set(input.slice_ids.begin(), input.slice_ids.end());
  site_set.insert(aux.catalog_sites.begin(), aux.catalog_sites.end());
  band_set.insert(aux.catalog_bands.begin(), aux.catalog_bands.end());
  for (const auto& slice : aux.catalog) slice_set.insert(sliceId(slice.site_type, slice.time_band));
  result.rounds.assign(round_set.begin(), round_set.end());
  result.site_types.assign(site_set.begin(), site_set.end());
  result.time_bands.assign(band_set.begin(), band_set.end());
  result.slice_ids.assign(slice_set.begin(), slice_set.end());
  std::sort(result.rounds.begin(), result.rounds.end());
  std::sort(result.site_types.begin(), result.site_types.end());
  std::sort(result.time_bands.begin(), result.time_bands.end());
  std::sort(result.slice_ids.begin(), result.slice_ids.end());

  std::map<long long, DelayProfile> delay_profiles;
  std::map<CellKey, CellCorrection> corrections;
  for (const auto& [key, cell] : input.cells) {
    bool high_delay = static_cast<double>(cell.median_delay_ms()) >= config.delay_threshold_ms;
    if (!high_delay) continue;
    if (cell.ordinary_total > 0 && cell.backfill_total > 0) {
      double qo = (static_cast<double>(cell.ordinary_rare) + 0.5) /
                  (static_cast<double>(cell.ordinary_total) + 1.0);
      double qb = (static_cast<double>(cell.backfill_rare) + 0.5) /
                  (static_cast<double>(cell.backfill_total) + 1.0);
      double recovery = std::clamp(qo / qb, 0.15, 1.0);
      double weight = static_cast<double>(cell.ordinary_total) *
                      static_cast<double>(cell.backfill_total) /
                      (static_cast<double>(cell.ordinary_total) +
                       static_cast<double>(cell.backfill_total));
      long long delay_key = static_cast<long long>(cell.median_delay_ms());
      delay_profiles[delay_key].points.push_back({key.round, recovery, weight});
    }
  }

  for (auto& [delay_key, profile] : delay_profiles) {
    if (profile.points.empty()) continue;
    double sum_w = 0, sum_wr = 0, sum_wa = 0, sum_wrr = 0, sum_wra = 0;
    for (const auto& point : profile.points) {
      double w = point.weight;
      double r = static_cast<double>(point.round);
      sum_w += w;
      sum_wr += w * r;
      sum_wa += w * point.recovery;
      sum_wrr += w * r * r;
      sum_wra += w * r * point.recovery;
    }
    double denominator = sum_w * sum_wrr - sum_wr * sum_wr;
    if (profile.points.size() >= 2 && std::abs(denominator) > 1e-9) {
      profile.slope = (sum_w * sum_wra - sum_wr * sum_wa) / denominator;
      profile.intercept = (sum_wa - profile.slope * sum_wr) / sum_w;
      if (profile.slope < 0.0) profile.slope = 0.0;
    } else {
      profile.intercept = sum_wa / sum_w;
      profile.slope = 0.0;
    }
    profile.fit = true;
    double calibration_n = 0.0;
    for (const auto& point : profile.points) calibration_n += point.weight;
    profile.confidence = std::clamp(calibration_n / 900.0, 0.25, 1.0);
  }

  for (const auto& [key, cell] : input.cells) {
    CellCorrection correction;
    correction.effective_total = static_cast<double>(cell.total_calls);
    correction.adjusted_rare = static_cast<double>(cell.rare_calls);
    correction.corrected_rate = cell.raw_ratio();
    std::string id = sliceId(key.site_type, key.time_band);
    bool high_delay = static_cast<double>(cell.median_delay_ms()) >= config.delay_threshold_ms;
    if (high_delay) {
      double scale = 1.0;
      auto profile_it = delay_profiles.find(static_cast<long long>(cell.median_delay_ms()));
      if (profile_it != delay_profiles.end() && profile_it->second.fit) {
        double recovery = std::clamp(
            profile_it->second.intercept + profile_it->second.slope * key.round,
            0.15, 1.0);
        if (recovery < 0.995) scale = 1.0 / recovery;
        correction.confidence = profile_it->second.confidence;
        correction.method = "weighted_delay_recovery_profile_plus_backfill";
      } else if (cell.ordinary_total > 0 && cell.backfill_total > 0) {
        double qo = cell.ordinary_ratio();
        double qb = cell.backfill_ratio();
        if (qb > kRatioEpsilon) scale = std::clamp(qb / std::max(qo, 1e-9), 1.0, 3.0);
        correction.method = "local_backfill_ratio_calibration";
      } else {
        result.warnings.push_back("high-delay slice without backfill calibration: " + id);
        correction.method = "delay_metadata_only_uncorrected";
      }
      double ordinary_adjusted = std::min(static_cast<double>(cell.ordinary_total),
                                          static_cast<double>(cell.ordinary_rare) * scale);
      correction.scale = scale;
      correction.adjusted_rare = ordinary_adjusted + static_cast<double>(cell.backfill_rare);
      correction.effective_total =
          static_cast<double>(cell.ordinary_total) + static_cast<double>(cell.backfill_total);
      correction.corrected_rate = correction.effective_total > 0.0
          ? std::clamp(correction.adjusted_rare / correction.effective_total, 0.0, 1.0)
          : 0.0;
    }
    corrections[key] = correction;
  }

  std::map<std::string, SliceContribution> event_slice_info;
  std::map<std::pair<int, std::string>, std::vector<SliceContribution>> round_slice_info;

  for (const std::string& site : result.site_types) {
    SiteSeries series;
    series.site_type = site;
    for (const std::string& id : result.slice_ids) {
      if (id.rfind(site + "|", 0) == 0) series.slices.push_back(id);
    }

    for (int round : result.rounds) {
      RoundEstimate estimate;
      estimate.round = round;
      estimate.site_type = site;
      auto begin = input.cells.lower_bound(CellKey{round, site, std::string()});
      for (auto it = begin; it != input.cells.end(); ++it) {
        if (it->first.round != round || it->first.site_type != site) break;
        const CellAggregate& cell = it->second;
        const CellCorrection& correction = corrections[it->first];
        estimate.rare_calls += cell.rare_calls;
        estimate.total_calls += cell.total_calls;
        estimate.row_count += cell.row_count;
        estimate.station_count += cell.station_count;
        estimate.cell_count++;
        estimate.adjusted_rare += correction.adjusted_rare;
        estimate.effective_total += correction.effective_total;

        double weight = weightFor(aux, site, cell.key.time_band);

        SliceContribution contribution;
        contribution.site_type = site;
        contribution.time_band = cell.key.time_band;
        contribution.slice_id = sliceId(site, cell.key.time_band);
        contribution.round = round;
        contribution.target_weight = weight;
        contribution.raw_ratio = cell.raw_ratio();
        contribution.corrected_ratio = correction.corrected_rate;
        contribution.correction_scale = correction.scale;
        contribution.rare_calls = cell.rare_calls;
        contribution.total_calls = cell.total_calls;
        contribution.adjusted_rare = correction.adjusted_rare;
        contribution.contribution_weight = weight;
        contribution.weighted_contribution = weight * correction.corrected_rate;
        contribution.evidence =
            "rows=" + std::to_string(cell.row_count) +
            "; n=" + std::to_string(cell.total_calls) +
            "; y=" + std::to_string(cell.rare_calls) +
            "; median_delay_ms=" + std::to_string(cell.median_delay_ms()) +
            "; correction=" + correction.method;
        round_slice_info[{round, site}].push_back(contribution);
      }

      estimate.raw_ratio = estimate.total_calls > 0
          ? static_cast<double>(estimate.rare_calls) / estimate.total_calls : 0.0;
      double weighted_sum = 0.0;
      double weight_total = 0.0;
      double pooled_y = 0.0;
      double pooled_n = 0.0;
      for (const auto& contribution : round_slice_info[{round, site}]) {
        auto key = CellKey{round, site, contribution.time_band};
        const CellCorrection& correction = corrections[key];
        if (correction.effective_total > kRatioEpsilon) {
          weighted_sum += contribution.target_weight * correction.corrected_rate;
          weight_total += contribution.target_weight;
          pooled_y += correction.adjusted_rare;
          pooled_n += correction.effective_total;
        }
      }
      estimate.corrected_ratio = weight_total > kRatioEpsilon
          ? weighted_sum / weight_total
          : (pooled_n > kRatioEpsilon ? pooled_y / pooled_n : 0.0);
      estimate.measurable = estimate.total_calls > 0;

      for (const Scheme& scheme : schemes) {
        SchemeRoundEstimate scheme_estimate;
        scheme_estimate.scheme_id = scheme.id;
        scheme_estimate.raw_ratio = estimate.raw_ratio;
        double value = estimate.corrected_ratio;
        if (scheme.stratification.rfind("time_group", 0) == 0) {
          std::map<std::string, std::pair<double, double>> groups;
          double group_weight_total = 0.0;
          for (const auto& contribution : round_slice_info[{round, site}]) {
            auto key = CellKey{round, site, contribution.time_band};
            const CellCorrection& correction = corrections[key];
            if (correction.effective_total <= kRatioEpsilon) continue;
            std::string group = (contribution.time_band == "dawn" ||
                                 contribution.time_band == "dusk")
                                    ? "crepuscular"
                                    : "nocturnal";
            double w = contribution.target_weight;
            groups[group].first += w * correction.corrected_rate;
            groups[group].second += w;
            group_weight_total += w;
          }
          double group_value = 0.0;
          for (const auto& [group, sums] : groups) {
            if (sums.second > kRatioEpsilon) group_value += sums.first / sums.second * sums.second;
          }
          if (group_weight_total > kRatioEpsilon) value = group_value / group_weight_total;
        } else if (scheme.stratification.rfind("station_cluster", 0) == 0) {
          // Station clusters are first aggregated to canonical slices and then
          // calibrated with the same design marginals as the cross plan.  The
          // count-pooled value remains available through adjusted totals.
          value = estimate.corrected_ratio;
        }
        scheme_estimate.corrected_ratio = value;
        scheme_estimate.correction_scale = estimate.raw_ratio > kRatioEpsilon
            ? std::clamp(value / estimate.raw_ratio, 0.1, 10.0) : 1.0;
        scheme_estimate.adjusted_rare = estimate.adjusted_rare;
        scheme_estimate.effective_total = estimate.effective_total;
        scheme_estimate.measurable = estimate.measurable;
        estimate.scheme_values.push_back(scheme_estimate);
      }
      series.rounds.push_back(estimate);
    }

    std::vector<double> observed_values;
    for (RoundEstimate& estimate : series.rounds) {
      std::vector<double> values;
      for (const auto& scheme_value : estimate.scheme_values) values.push_back(scheme_value.corrected_ratio);
      estimate.scheme_quantiles = makeQuantileReport(values, "across observation schemes");
      if (estimate.measurable && !values.empty()) {
        estimate.estimate = medianDouble(values);
        observed_values.push_back(estimate.estimate);
      }
    }

    double site_fallback_prior = priorForSite(aux, site);
    bool site_has_observed = !observed_values.empty();
    double site_median = site_has_observed ? medianDouble(observed_values) : site_fallback_prior;
    for (RoundEstimate& estimate : series.rounds) {
      if (estimate.measurable) continue;
      double imputed = site_has_observed ? site_median : site_fallback_prior;
      estimate.estimate = imputed;
      estimate.corrected_ratio = imputed;
      estimate.imputed = true;
      estimate.determinability = site_has_observed
          ? "zero_total_round_imputed_from_site_median_hf7"
          : "entire_site_without_reports_prior_fallback";
      estimate.acceptance_status = site_has_observed ? "accepted_imputed_zero_count"
                                                     : "not_observable_prior_only";
      for (auto& scheme_value : estimate.scheme_values) {
        scheme_value.corrected_ratio = imputed;
        scheme_value.measurable = false;
      }
      result.warnings.push_back("imputed missing round for " + site + " round " +
                                std::to_string(estimate.round) + " using " +
                                estimate.determinability);
    }

    stabilizeRoundEstimates(series.rounds);

    std::vector<double> all_values;
    for (const auto& estimate : series.rounds) all_values.push_back(estimate.estimate);
    series.estimate_quantiles = makeQuantileReport(all_values, "site-round corrected estimates");
    double median = medianDouble(all_values);
    std::vector<double> absolute_deviations;
    for (double value : all_values) absolute_deviations.push_back(std::abs(value - median));
    double mad = medianDouble(absolute_deviations);
    double robust_scale = std::max(1.4826 * mad, 0.002);
    for (RoundEstimate& estimate : series.rounds) {
      std::vector<double> values;
      for (const auto& scheme_value : estimate.scheme_values) values.push_back(scheme_value.corrected_ratio);
      double scheme_median = medianDouble(values);
      double scheme_min = *std::min_element(values.begin(), values.end());
      double scheme_max = *std::max_element(values.begin(), values.end());
      estimate.scheme_range = scheme_max - scheme_min;
      estimate.scheme_cv = standardDeviation(values, scheme_median) /
                           std::max(std::abs(scheme_median), kRatioEpsilon);
      double relative_spread = estimate.scheme_range / std::max(std::abs(scheme_median), 1e-6);
      estimate.robust_z = std::abs(estimate.estimate - median) / robust_scale;
      double agreement_score = std::clamp(1.0 - relative_spread / 0.08, 0.0, 1.0);
      double temporal_score = std::clamp(estimate.robust_z / 6.0, 0.0, 1.0);
      estimate.stability_coefficient = std::clamp(0.65 * agreement_score + 0.35 * (1.0 - temporal_score), 0.0, 1.0);
      bool scheme_ok = relative_spread <= 0.10;
      estimate.acceptable = scheme_ok && (estimate.measurable || estimate.imputed);
      if (estimate.acceptance_status.empty()) {
        estimate.acceptance_status = scheme_ok ? "accepted" : "review_scheme_disagreement";
      }
      if (!scheme_ok) estimate.acceptable = false;
    }
    result.site_series.push_back(std::move(series));
  }

  for (const SiteSeries& series : result.site_series) {
    std::vector<int> drift_rounds;
    std::vector<double> drift_y;
    std::vector<double> drift_n;
    for (const RoundEstimate& estimate : series.rounds) {
      if (!estimate.measurable || estimate.effective_total <= kRatioEpsilon) continue;
      drift_rounds.push_back(estimate.round);
      drift_y.push_back(estimate.adjusted_rare);
      drift_n.push_back(estimate.effective_total);
    }
    BinomialStepResult step = findPersistentStep(
        drift_rounds, drift_y, drift_n, 2, 2, config.drift_min_effect, config.drift_min_gain);
    if (!step.valid) continue;

    DriftEvent event;
    event.drift_id = "DRIFT-" + series.site_type + "-R" + std::to_string(step.first_round);
    event.site_type = series.site_type;
    event.first_round = step.first_round;
    event.last_round = result.rounds.empty() ? step.first_round : result.rounds.back();
    event.direction = "up";
    event.pre_rate = step.pre_rate;
    event.post_rate = step.post_rate;
    event.effect_pp = 100.0 * step.effect;
    event.likelihood_gain = step.likelihood_gain;
    event.confidence = std::clamp(1.0 - std::exp(-step.likelihood_gain / 60.0), 0.0, 1.0);

    double total_weighted_shift = 0.0;
    for (const std::string& slice_id : series.slices) {
      auto pos = slice_id.find('|');
      std::string band = slice_id.substr(pos + 1);
      double weight = weightFor(aux, series.site_type, band);
      double pre_y = 0, pre_n = 0, post_y = 0, post_n = 0;
      std::vector<int> slice_rounds;
      std::vector<double> slice_y, slice_n;
      for (const auto& [key, cell] : input.cells) {
        if (key.site_type != series.site_type || key.time_band != band) continue;
        const CellCorrection& correction = corrections[key];
        slice_rounds.push_back(key.round);
        slice_y.push_back(correction.adjusted_rare);
        slice_n.push_back(correction.effective_total);
        if (key.round < step.first_round) {
          pre_y += correction.adjusted_rare;
          pre_n += correction.effective_total;
        } else {
          post_y += correction.adjusted_rare;
          post_n += correction.effective_total;
        }
      }
      double pre_rate = pre_n > 0 ? pre_y / pre_n : 0.0;
      double post_rate = post_n > 0 ? post_y / post_n : 0.0;
      double shift = post_rate - pre_rate;
      total_weighted_shift += weight * std::max(0.0, shift);
      BinomialStepResult slice_step = findPersistentStep(
          slice_rounds, slice_y, slice_n, 2, 1,
          config.slice_drift_min_effect, config.slice_drift_min_gain);

      SliceContribution contribution;
      contribution.site_type = series.site_type;
      contribution.time_band = band;
      contribution.slice_id = slice_id;
      contribution.round = step.first_round;
      contribution.target_weight = weight;
      contribution.corrected_ratio = post_rate;
      contribution.baseline_rate = pre_rate;
      contribution.post_rate = post_rate;
      contribution.shift_pp = 100.0 * shift;
      contribution.likelihood_gain = slice_step.valid ? slice_step.likelihood_gain : 0.0;
      contribution.slice_drift_detected =
          slice_step.valid && std::abs(slice_step.first_round - step.first_round) <= 1;
      contribution.round_scope = "pre_rounds<" + std::to_string(step.first_round) +
                                  ";post_rounds>=" + std::to_string(step.first_round);
      contribution.evidence = "site-level split used calibrated binomial likelihood";
      event_slice_info[slice_id] = contribution;
    }

    for (auto& [slice_id, contribution] : event_slice_info) {
      if (slice_id.rfind(series.site_type + "|", 0) != 0) continue;
      double gain_score = std::clamp(contribution.likelihood_gain / 120.0, 0.0, 1.0);
      double effect_score = std::clamp(std::abs(contribution.shift_pp) / 5.0, 0.0, 1.0);
      double shift_share = total_weighted_shift > kRatioEpsilon
          ? contribution.target_weight * std::max(0.0, contribution.shift_pp / 100.0) /
                total_weighted_shift : 0.0;
      contribution.responsibility_score =
          0.50 * gain_score + 0.30 * effect_score + 0.20 * std::clamp(shift_share, 0.0, 1.0);
      event.contributions.push_back(contribution);
    }
    std::sort(event.contributions.begin(), event.contributions.end(),
              [](const SliceContribution& a, const SliceContribution& b) {
                return a.responsibility_score > b.responsibility_score;
              });
    for (const SliceContribution& contribution : event.contributions) {
      bool selected = contribution.slice_drift_detected ||
                      (contribution.shift_pp >= 0.6 && contribution.likelihood_gain >= 6.0 &&
                       contribution.responsibility_score >= 0.12);
      if (selected) event.responsible_slices.push_back(contribution.slice_id);
    }
    if (event.responsible_slices.empty() && !event.contributions.empty()) {
      event.responsible_slices.push_back(event.contributions.front().slice_id);
    }
    event.basis = "persistent upward binomial step at round " +
                  std::to_string(step.first_round) + "; gain=" +
                  std::to_string(step.likelihood_gain) + "; effect=" +
                  std::to_string(event.effect_pp) + " pp; confidence=" +
                  std::to_string(event.confidence) +
                  "; slice responsibility uses calibrated counts and scheme consensus";
    result.drift_events.push_back(event);
  }

  for (const SiteSeries& series : result.site_series) {
    const DriftEvent* event = nullptr;
    for (const DriftEvent& candidate : result.drift_events) {
      if (candidate.site_type == series.site_type) event = &candidate;
    }
    for (const RoundEstimate& estimate : series.rounds) {
      RoundAccount account;
      account.round = estimate.round;
      account.site_type = series.site_type;
      account.site_raw_ratio = estimate.raw_ratio;
      account.site_corrected_ratio = estimate.estimate;
      account.stability_coefficient = estimate.stability_coefficient;
      auto info_it = round_slice_info.find({estimate.round, series.site_type});
      if (info_it != round_slice_info.end()) {
        account.slices = info_it->second;
        for (SliceContribution& slice : account.slices) {
          auto event_it = event_slice_info.find(slice.slice_id);
          if (event_it != event_slice_info.end()) {
            slice.baseline_rate = event_it->second.baseline_rate;
            slice.post_rate = event_it->second.post_rate;
            slice.shift_pp = event_it->second.shift_pp;
            slice.likelihood_gain = event_it->second.likelihood_gain;
            slice.responsibility_score = event_it->second.responsibility_score;
            slice.slice_drift_detected = event_it->second.slice_drift_detected;
            slice.round_scope = event_it->second.round_scope;
          }
        }
      }
      if (event) {
        account.drift_id = event->drift_id;
        if (estimate.round == event->first_round) {
          account.round_status = "drift_onset";
          account.basis = event->basis;
        } else if (estimate.round > event->first_round) {
          account.round_status = "drift_persistent";
          account.basis = "calibrated estimate remains on post-change level; source slices retained";
        } else {
          account.round_status = "stable_pre_change";
          account.basis = "round precedes detected persistent split";
        }
      } else {
        account.round_status = "stable";
        account.basis = "no step met effect/gain thresholds; scheme relative spread=" +
                        std::to_string(estimate.scheme_range);
      }
      result.round_accounts.push_back(std::move(account));
    }
  }

  std::set<std::string> high_delay_slice_ids;
  for (const auto& [key, cell] : input.cells) {
    if (static_cast<double>(cell.median_delay_ms()) >= config.delay_threshold_ms) {
      high_delay_slice_ids.insert(sliceId(key.site_type, key.time_band));
    }
  }

  for (const std::string& id : high_delay_slice_ids) {
    auto pos = id.find('|');
    DelayAttribution attribution;
    attribution.slice_id = id;
    attribution.site_type = id.substr(0, pos);
    attribution.time_band = id.substr(pos + 1);
    long long ordinary_y = 0, ordinary_n = 0, adjusted_y = 0, effective_n = 0;
    long long backfill_n = 0, total_n = 0;
    long long delay_value = 0;
    double scale_weighted_sum = 0.0;
    double scale_weight_total = 0.0;
    double profile_confidence = 0.5;
    int profile_points = 0;
    bool profile_fit = false;
    for (const auto& [key, cell] : input.cells) {
      if (sliceId(key.site_type, key.time_band) != id) continue;
      delay_value = cell.median_delay_ms();
      auto profile_it = delay_profiles.find(delay_value);
      if (profile_it != delay_profiles.end()) {
        profile_confidence = profile_it->second.confidence;
        profile_points = static_cast<int>(profile_it->second.points.size());
        profile_fit = profile_it->second.fit;
      }
      const CellCorrection& correction = corrections[key];
      if (correction.scale <= 1.02) continue;
      attribution.affected_rounds.push_back(key.round);
      ordinary_y += cell.ordinary_rare;
      ordinary_n += cell.ordinary_total;
      adjusted_y += static_cast<long long>(std::llround(correction.adjusted_rare));
      effective_n += static_cast<long long>(correction.effective_total);
      backfill_n += cell.backfill_total;
      total_n += cell.total_calls;
      scale_weighted_sum += correction.scale * static_cast<double>(cell.ordinary_total);
      scale_weight_total += static_cast<double>(cell.ordinary_total);
    }
    std::sort(attribution.affected_rounds.begin(), attribution.affected_rounds.end());
    attribution.affected_rounds.erase(std::unique(attribution.affected_rounds.begin(),
                                                  attribution.affected_rounds.end()),
                                       attribution.affected_rounds.end());
    if (!attribution.affected_rounds.empty()) {
      attribution.start_round = attribution.affected_rounds.front();
      attribution.end_round = attribution.affected_rounds.back();
    }
    attribution.delay_ms = delay_value;
    attribution.naive_early_rate = ordinary_n > 0 ? static_cast<double>(ordinary_y) / ordinary_n : 0.0;
    attribution.corrected_rate = effective_n > 0 ? static_cast<double>(adjusted_y) / effective_n : 0.0;
    attribution.estimated_underestimation_pp =
        100.0 * (attribution.corrected_rate - attribution.naive_early_rate);
    attribution.confidence = profile_confidence;
    attribution.correction_scale = scale_weight_total > kRatioEpsilon
        ? scale_weighted_sum / scale_weight_total : 1.0;
    attribution.backfill_share = total_n > 0 ? static_cast<double>(backfill_n) / total_n : 0.0;
    attribution.classification = attribution.estimated_underestimation_pp > 0.2 &&
                                          profile_confidence >= 0.5
                                      ? "fixed_report_delay_systematic_underestimate_corrected"
                                      : "fixed_report_delay_signature_needs_calibration";
    attribution.evidence = "fixed median delay=" + std::to_string(delay_value) +
                           " ms; weighted recovery profile points=" +
                           std::to_string(profile_points) +
                           (profile_fit ? " pooled across same delay class" : " local fallback") +
                           "; naive ordinary rate=" +
                           std::to_string(attribution.naive_early_rate) +
                           "; corrected=" + std::to_string(attribution.corrected_rate);
    result.delay_attributions.push_back(attribution);
  }

  for (const std::string& site : result.site_types) {
    double site_raw_total = 0.0;
    double site_raw_rare = 0.0;
    std::map<std::string, double> slice_raw_total;
    std::map<std::string, double> slice_corr_y;
    std::map<std::string, double> slice_corr_n;
    std::map<std::string, double> target_sum;
    double weight_total = 0.0;
    for (const std::string& id : result.slice_ids) {
      if (id.rfind(site + "|", 0) != 0) continue;
      double w = weightFor(aux, site, id.substr(id.find('|') + 1));
      target_sum[id] = w;
      weight_total += w;
    }
    for (const auto& [key, cell] : input.cells) {
      if (key.site_type != site) continue;
      std::string id = sliceId(site, key.time_band);
      slice_raw_total[id] += cell.total_calls;
      slice_corr_y[id] += corrections[key].adjusted_rare;
      slice_corr_n[id] += corrections[key].effective_total;
      site_raw_total += cell.total_calls;
      site_raw_rare += cell.rare_calls;
    }
    double design_season = 0.0;
    for (const auto& [id, w] : target_sum) {
      double q = slice_corr_n[id] > 0 ? slice_corr_y[id] / slice_corr_n[id] : 0.0;
      design_season += (w / std::max(weight_total, kRatioEpsilon)) * q;
    }
    double pooled_season = site_raw_total > 0 ? site_raw_rare / site_raw_total : 0.0;
    double composition_bias_pp = 100.0 * (design_season - pooled_season);

    for (const auto& [id, target_weight] : target_sum) {
      double raw_total = slice_raw_total[id];
      double observed_weight = site_raw_total > 0 ? raw_total / site_raw_total : 0.0;
      double normalized_target = target_weight / std::max(weight_total, kRatioEpsilon);
      double gap = observed_weight - normalized_target;
      if (std::abs(gap) <= 0.035) continue;
      RepresentativenessAttribution attribution;
      attribution.slice_id = id;
      attribution.site_type = site;
      attribution.time_band = id.substr(id.find('|') + 1);
      attribution.target_weight = normalized_target;
      attribution.observed_weight = observed_weight;
      attribution.weight_gap = gap;
      attribution.weighted_rate = slice_corr_n[id] > 0 ? slice_corr_y[id] / slice_corr_n[id] : 0.0;
      attribution.pooled_rate = raw_total > 0 ?
          static_cast<double>([&] {
            long long y = 0;
            for (const auto& [key, cell] : input.cells) {
              if (sliceId(key.site_type, key.time_band) == id) y += cell.rare_calls;
            }
            return y;
          }()) / raw_total : 0.0;
      attribution.composition_bias_pp = composition_bias_pp;
      for (int round : result.rounds) {
        double round_total = 0.0;
        double slice_round_total = 0.0;
        for (const auto& [key, cell] : input.cells) {
          if (key.round != round || key.site_type != site) continue;
          round_total += cell.total_calls;
          if (key.time_band == attribution.time_band) slice_round_total += cell.total_calls;
        }
        if (round_total > 0 &&
            std::abs(slice_round_total / round_total - normalized_target) > 0.06) {
          attribution.affected_rounds.push_back(round);
        }
      }
      std::sort(attribution.affected_rounds.begin(), attribution.affected_rounds.end());
      attribution.affected_rounds.erase(std::unique(attribution.affected_rounds.begin(),
                                                    attribution.affected_rounds.end()),
                                       attribution.affected_rounds.end());
      if (!attribution.affected_rounds.empty()) {
        attribution.start_round = attribution.affected_rounds.front();
        attribution.end_round = attribution.affected_rounds.back();
      } else if (!result.rounds.empty()) {
        attribution.affected_rounds = result.rounds;
        attribution.start_round = result.rounds.front();
        attribution.end_round = result.rounds.back();
      }
      attribution.evidence = "design weight=" + std::to_string(normalized_target) +
                             "; reported call share=" + std::to_string(observed_weight) +
                             "; duration/sampling composition gap";
      result.representativeness_attributions.push_back(attribution);
    }
  }

  result.edge.round_count = static_cast<int>(result.rounds.size());
  result.edge.catalog_slice_count = static_cast<int>(aux.catalog.size());
  result.edge.observed_cell_count = static_cast<int>(input.cells.size());
  std::map<std::string, long long> site_row_counts;
  std::map<int, long long> round_totals;
  std::map<std::string, long long> slice_row_counts;
  for (const auto& [key, cell] : input.cells) {
    site_row_counts[key.site_type] += cell.row_count;
    round_totals[key.round] += cell.total_calls;
    slice_row_counts[sliceId(key.site_type, key.time_band)] += cell.row_count;
  }
  for (const auto& site : result.site_types) {
    if (site_row_counts[site] == 0) ++result.edge.zero_season_sites;
  }
  for (const auto& [round, total] : round_totals) {
    if (total == 0) ++result.edge.zero_total_rounds;
  }
  for (const auto& [slice_id, row_count] : slice_row_counts) {
    if (row_count == 1) ++result.edge.single_observation_slices;
  }
  result.edge.notes.push_back("quantiles use Hyndman-Fan type 7 linear interpolation");
  if (result.edge.zero_season_sites > 0)
    result.edge.notes.push_back("zero-season sites use explicit prior fallback and are not treated as measured zeros");
  if (result.edge.zero_total_rounds > 0)
    result.edge.notes.push_back("zero-total rounds are imputed from same-site observed median or configured prior");
  if (result.edge.single_observation_slices > 0)
    result.edge.notes.push_back("single-observation slices have degenerate quantiles equal to the sole observed rate");

  std::map<std::string, RecollectItem> recollect_map;
  auto priority_rank = [](const std::string& priority) {
    if (priority == "P0") return 0;
    if (priority == "P1") return 1;
    return 2;
  };
  auto add_recollect = [&](const std::string& site, const std::vector<std::string>& slices,
                           const std::string& priority, const std::vector<int>& rounds,
                           const std::string& reason, const std::string& action) {
    RecollectItem& item = recollect_map[site];
    item.site_type = site;
    if (item.priority.empty() || priority_rank(priority) < priority_rank(item.priority)) {
      item.priority = priority;
    }
    item.action = action;
    for (const auto& slice : slices) {
      if (std::find(item.slices.begin(), item.slices.end(), slice) == item.slices.end())
        item.slices.push_back(slice);
    }
    for (int round : rounds) {
      if (std::find(item.rounds.begin(), item.rounds.end(), round) == item.rounds.end())
        item.rounds.push_back(round);
    }
    if (std::find(item.reasons.begin(), item.reasons.end(), reason) == item.reasons.end())
      item.reasons.push_back(reason);
  };
  for (const std::string& site : result.site_types) {
    if (site_row_counts[site] > 0) continue;
    std::vector<std::string> slices;
    for (const auto& slice : result.slice_ids)
      if (slice.rfind(site + "|", 0) == 0) slices.push_back(slice);
    add_recollect(site, slices, "P0", result.rounds, "entire_season_zero_reports",
                  "schedule complete stratified recollect");
  }
  for (const auto& [key, cell] : input.cells) {
    if (cell.row_count != 1) continue;
    add_recollect(key.site_type, {sliceId(key.site_type, key.time_band)}, "P0",
                  {key.round}, "single_observation_slice", "add independent replicate");
  }
  if (result.edge.zero_total_rounds > 0) {
    std::vector<int> zero_rounds;
    for (const auto& [round, total] : round_totals)
      if (total == 0) zero_rounds.push_back(round);
    for (const std::string& site : result.site_types) {
      if (site_row_counts[site] > 0)
        add_recollect(site, {}, "P1", zero_rounds, "round_with_zero_valid_counts",
                      "recover recorder and upload logs");
    }
  }
  for (const DriftEvent& event : result.drift_events) {
    std::vector<int> rounds;
    for (int r = event.first_round; r <= event.last_round; ++r) rounds.push_back(r);
    add_recollect(event.site_type, event.responsible_slices,
                  event.confidence >= 0.6 ? "P1" : "P0", rounds,
                  "persistent_signal_change_requires_targeted_verification",
                  "run targeted supplementary acoustic sampling");
  }
  for (const DelayAttribution& attribution : result.delay_attributions) {
    add_recollect(attribution.site_type, {attribution.slice_id}, "P2",
                  attribution.affected_rounds,
                  "fixed_report_delay_systematic_low_bias",
                  "apply recovery weights and collect delay calibration");
  }
  for (const RepresentativenessAttribution& attribution :
       result.representativeness_attributions) {
    add_recollect(attribution.site_type, {attribution.slice_id}, "P2",
                  attribution.affected_rounds,
                  "time_band_undersampling_or_weight_mismatch",
                  "reweight design margins and expand under-sampled time band");
  }
  for (auto& [site, item] : recollect_map) {
    std::sort(item.slices.begin(), item.slices.end());
    std::sort(item.rounds.begin(), item.rounds.end());
  }
  result.recollect_list.reserve(recollect_map.size());
  for (auto& [site, item] : recollect_map) result.recollect_list.push_back(std::move(item));
  std::sort(result.recollect_list.begin(), result.recollect_list.end(),
            [](const RecollectItem& a, const RecollectItem& b) {
              if (a.priority != b.priority) return a.priority < b.priority;
              return a.site_type < b.site_type;
            });

  for (const SiteSeries& series : result.site_series) {
    std::vector<AcceptanceInterval> intervals;
    int start = 0;
    int previous = 0;
    for (const RoundEstimate& estimate : series.rounds) {
      if (!estimate.acceptable) {
        if (start != 0) {
          intervals.push_back({series.site_type, start, previous, previous - start + 1, "accepted"});
          start = 0;
        }
        continue;
      }
      if (start == 0) start = estimate.round;
      previous = estimate.round;
    }
    if (start != 0)
      intervals.push_back({series.site_type, start, previous, previous - start + 1, "accepted"});
    result.acceptable_intervals.insert(result.acceptable_intervals.end(),
                                       intervals.begin(), intervals.end());
  }

  auto end_time = std::chrono::steady_clock::now();
  result.runtime.wall_seconds =
      std::chrono::duration<double>(end_time - start_time).count();
  result.runtime.peak_rss_kb = peakRssKb();
  return result;
}

}  // namespace acoustic
