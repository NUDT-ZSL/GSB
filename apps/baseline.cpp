#include <chrono>
#include <fstream>
#include <iostream>
#include <map>
#include <string>
#include <tuple>
#include <vector>

#include "acoustic/csv.hpp"
#include "acoustic/json.hpp"
#include "acoustic/stats.hpp"
#include "acoustic/types.hpp"

namespace {

std::string optionValue(int argc, char** argv, const std::string& name,
                        const std::string& fallback) {
  for (int i = 1; i + 1 < argc; ++i) {
    if (name == argv[i]) return argv[i + 1];
  }
  return fallback;
}

size_t column(const acoustic::CsvTable& table, const std::string& name) {
  for (size_t i = 0; i < table.headers.size(); ++i) {
    if (acoustic::toLowerAscii(acoustic::trimString(table.headers[i])) == name)
      return i;
  }
  return static_cast<size_t>(-1);
}

struct Aggregate {
  long long rare = 0;
  long long total = 0;
};

acoustic::Json quantileJson(const acoustic::QuantileReport& q) {
  acoustic::Json value = acoustic::Json::object();
  value["defined"] = q.defined;
  value["sample_size"] = static_cast<long long>(q.sample_size);
  value["q05"] = q.q05;
  value["q25"] = q.q25;
  value["q50"] = q.q50;
  value["q75"] = q.q75;
  value["q95"] = q.q95;
  value["method"] = q.method;
  return value;
}

}  // namespace

int main(int argc, char** argv) {
  if (argc == 2 && (std::string(argv[1]) == "--help" || std::string(argv[1]) == "-h")) {
    std::cout << "Usage: acoustic_baseline --full-sequence full_sequence.csv --out baseline.json\n";
    return 0;
  }
  try {
    auto start = std::chrono::steady_clock::now();
    std::string input = optionValue(argc, argv, "--full-sequence", "full_sequence.csv");
    std::string output = optionValue(argc, argv, "--out", "baseline.json");
    acoustic::CsvTable table = acoustic::readCsvFile(input);
    size_t round_col = column(table, "round");
    size_t site_col = column(table, "site_type");
    size_t band_col = column(table, "time_band");
    size_t rare_col = column(table, "rare_calls");
    size_t total_col = column(table, "total_calls");
    if (round_col == static_cast<size_t>(-1) || site_col == static_cast<size_t>(-1) ||
        rare_col == static_cast<size_t>(-1) || total_col == static_cast<size_t>(-1)) {
      std::cerr << "baseline requires round, site_type, rare_calls, total_calls columns\n";
      return 2;
    }

    std::map<std::pair<int, std::string>, Aggregate> site_agg;
    std::map<std::tuple<int, std::string, std::string>, Aggregate> slice_agg;
    size_t rows = 0;
    for (const auto& row : table.rows) {
      if (round_col >= row.size() || site_col >= row.size() || rare_col >= row.size() ||
          total_col >= row.size())
        continue;
      int round = static_cast<int>(acoustic::parseLongLong(row[round_col], 0));
      std::string site = acoustic::trimString(row[site_col]);
      std::string band = band_col < row.size() ? acoustic::trimString(row[band_col]) : "";
      long long rare = acoustic::parseLongLong(row[rare_col], 0);
      long long total = acoustic::parseLongLong(row[total_col], 0);
      if (round <= 0 || site.empty()) continue;
      ++rows;
      site_agg[{round, site}].rare += rare;
      site_agg[{round, site}].total += total;
      slice_agg[{round, site, band}].rare += rare;
      slice_agg[{round, site, band}].total += total;
    }

    acoustic::Json root = acoustic::Json::object();
    root["tool"] = "acoustic_full_order_baseline";
    root["input"] = input;
    root["rows"] = static_cast<long long>(rows);
    root["order"] = "file_order_scan_then_canonical_sorted_output";

    acoustic::Json site_rounds = acoustic::Json::array();
    std::map<std::string, std::vector<double>> site_rates;
    std::map<std::string, acoustic::Json> site_quantile_objects;
    for (const auto& [key, agg] : site_agg) {
      double ratio = agg.total > 0 ? static_cast<double>(agg.rare) / agg.total : 0.0;
      acoustic::Json item = acoustic::Json::object();
      item["round"] = key.first;
      item["site_type"] = key.second;
      item["true_ratio"] = ratio;
      item["rare_calls"] = agg.rare;
      item["total_calls"] = agg.total;
      site_rounds.push(item);
      site_rates[key.second].push_back(ratio);
    }
    root["site_rounds"] = site_rounds;

    acoustic::Json slice_rounds = acoustic::Json::array();
    for (const auto& [key, agg] : slice_agg) {
      double ratio = agg.total > 0 ? static_cast<double>(agg.rare) / agg.total : 0.0;
      acoustic::Json item = acoustic::Json::object();
      item["round"] = std::get<0>(key);
      item["site_type"] = std::get<1>(key);
      item["time_band"] = std::get<2>(key);
      item["true_ratio"] = ratio;
      item["rare_calls"] = agg.rare;
      item["total_calls"] = agg.total;
      slice_rounds.push(item);
    }
    root["slice_rounds"] = slice_rounds;

    acoustic::Json quantiles = acoustic::Json::object();
    for (const auto& [site, rates] : site_rates) {
      quantiles[site] = quantileJson(acoustic::makeQuantileReport(rates, "full-order rounds"));
    }
    root["site_quantiles"] = quantiles;

    auto end = std::chrono::steady_clock::now();
    root["runtime"] = [&] {
      acoustic::Json runtime = acoustic::Json::object();
      runtime["wall_seconds"] = std::chrono::duration<double>(end - start).count();
      runtime["peak_rss_kb"] = acoustic::peakRssKb();
      runtime["peak_rss_mib"] = static_cast<double>(acoustic::peakRssKb()) / 1024.0;
      return runtime;
    }();

    std::ofstream out(output, std::ios::binary | std::ios::trunc);
    if (!out) {
      std::cerr << "cannot write baseline output: " << output << '\n';
      return 2;
    }
    out << root.dump(2);
    std::cout << "baseline_ok out=" << output << " rows=" << rows << '\n';
    return 0;
  } catch (const std::exception& error) {
    std::cerr << "acoustic_baseline failed: " << error.what() << '\n';
    return 1;
  }
}
