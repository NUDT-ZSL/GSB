#include "birdsum/core.hpp"

#include <algorithm>
#include <cmath>
#include <fstream>
#include <iostream>
#include <map>
#include <set>
#include <sstream>
#include <tuple>
#include <vector>

namespace {

struct Truth {
  std::string site;
  int round = 0;
  std::string scenario;
  double rate = 0.0;
  double effort = 0.0;
  double count = 0.0;
  int change_window = 0;
  bool all_invalid = false;
  bool included = true;
};

struct Expected {
  double count = 0.0;
  double effort = 0.0;
  int windows = 0;
};

std::vector<std::vector<std::string>> read_tsv(const std::string& path,
                                               std::string& error) {
  std::ifstream in(path, std::ios::binary);
  std::vector<std::vector<std::string>> rows;
  if (!in) {
    error = "cannot open " + path;
    return rows;
  }
  std::string line;
  while (std::getline(in, line)) {
    if (!line.empty() && line.back() == '\r') line.pop_back();
    if (line.empty()) continue;
    std::vector<std::string> cols;
    std::size_t start = 0;
    for (std::size_t i = 0; i <= line.size(); ++i) {
      if (i == line.size() || line[i] == '\t') {
        cols.push_back(line.substr(start, i - start));
        start = i + 1;
      }
    }
    rows.push_back(std::move(cols));
  }
  return rows;
}

std::map<std::string, int> header_index(
    const std::vector<std::string>& header) {
  std::map<std::string, int> m;
  for (int i = 0; i < static_cast<int>(header.size()); ++i) m[header[i]] = i;
  return m;
}

std::string get(const std::vector<std::string>& row,
                const std::map<std::string, int>& idx, const std::string& key) {
  auto it = idx.find(key);
  if (it == idx.end() || it->second < 0 ||
      it->second >= static_cast<int>(row.size())) {
    return std::string();
  }
  return row[static_cast<std::size_t>(it->second)];
}

double number(const std::vector<std::string>& row,
              const std::map<std::string, int>& idx, const std::string& key,
              double fallback = 0.0) {
  const std::string s = get(row, idx, key);
  if (s.empty() || s == "NA") return fallback;
  try {
    return std::stod(s);
  } catch (...) {
    return fallback;
  }
}

int integer(const std::vector<std::string>& row,
            const std::map<std::string, int>& idx, const std::string& key,
            int fallback = 0) {
  const std::string s = get(row, idx, key);
  if (s.empty() || s == "NA") return fallback;
  try {
    return std::stoi(s);
  } catch (...) {
    return fallback;
  }
}

}  // namespace

int main(int argc, char** argv) {
  std::string outdir;
  std::string truth_path;
  std::string corpus_path;
  std::string json_path;
  int require_sites = 0;
  for (int i = 1; i < argc; ++i) {
    const std::string a = argv[i];
    auto next = [&](std::string& v) {
      if (i + 1 >= argc) return false;
      v = argv[++i];
      return true;
    };
    if (a == "--out") {
      if (!next(outdir)) return 2;
    } else if (a == "--truth") {
      if (!next(truth_path)) return 2;
    } else if (a == "--corpus") {
      if (!next(corpus_path)) return 2;
    } else if (a == "--json") {
      if (!next(json_path)) return 2;
    } else if (a == "--min-sites") {
      std::string v;
      if (!next(v)) return 2;
      require_sites = std::stoi(v);
    } else if (a == "--help" || a == "-h") {
      std::cout << "check_acceptance --out DIR --truth truth.tsv "
                   "--corpus corpus.tsv [--json report.json]\n";
      return 0;
    } else {
      std::cerr << "unknown option " << a << "\n";
      return 2;
    }
  }
  if (outdir.empty() || truth_path.empty() || corpus_path.empty()) {
    std::cerr << "--out --truth --corpus are required\n";
    return 2;
  }

  std::string error;
  auto site_rows = read_tsv(outdir + "/site_summary.tsv", error);
  auto round_rows = read_tsv(outdir + "/site_round_summary.tsv", error);
  auto seg_rows = read_tsv(outdir + "/site_segment_summary.tsv", error);
  auto change_rows = read_tsv(outdir + "/change_points.tsv", error);
  auto include_rows = read_tsv(outdir + "/include_sites.tsv", error);
  auto resample_rows = read_tsv(outdir + "/resample_list.tsv", error);
  auto truth_rows = read_tsv(truth_path, error);
  if (!error.empty()) {
    std::cerr << error << "\n";
    return 1;
  }
  if (site_rows.empty() || round_rows.empty() || truth_rows.empty()) {
    std::cerr << "missing required result or truth tables\n";
    return 1;
  }

  const auto si = header_index(site_rows[0]);
  const auto ci = change_rows.empty() ? std::map<std::string, int>()
                                      : header_index(change_rows[0]);
  const auto ti = header_index(truth_rows[0]);
  const auto ii = include_rows.empty() ? std::map<std::string, int>()
                                      : header_index(include_rows[0]);
  const auto rsi = resample_rows.empty() ? std::map<std::string, int>()
                                        : header_index(resample_rows[0]);

  std::vector<Truth> truth;
  for (std::size_t i = 1; i < truth_rows.size(); ++i) {
    Truth t;
    t.site = get(truth_rows[i], ti, "site");
    t.round = integer(truth_rows[i], ti, "round");
    t.scenario = get(truth_rows[i], ti, "scenario");
    t.rate = number(truth_rows[i], ti, "true_rate");
    t.effort = number(truth_rows[i], ti, "true_effort");
    t.count = number(truth_rows[i], ti, "true_count");
    t.change_window = integer(truth_rows[i], ti, "change_window");
    t.all_invalid = integer(truth_rows[i], ti, "all_invalid") != 0;
    t.included = integer(truth_rows[i], ti, "included") != 0;
    truth.push_back(t);
  }

  // Direct conversion target recomputed from the corpus itself.
  birdsum::Corpus corpus;
  birdsum::Config cfg;
  if (!birdsum::parse_corpus(corpus_path, cfg, corpus, error)) {
    std::cerr << error << "\n";
    return 1;
  }
  std::map<std::string,
           std::map<std::tuple<int, int>, const birdsum::RawRow*>>
      groups;
  for (const birdsum::RawRow& r : corpus.rows) {
    if (r.definition_only) continue;
    const auto key = std::make_tuple(r.round, r.window);
    const birdsum::RawRow*& cur = groups[r.site][key];
    if (!cur) {
      cur = &r;
    } else {
      const bool better = (r.valid && !r.duplicate) &&
                          !(cur->valid && !cur->duplicate);
      if (better) cur = &r;
    }
  }
  std::map<std::string, Expected> expected_site;
  for (const auto& skv : groups) {
    for (const auto& wkv : skv.second) {
      const birdsum::RawRow* r = wkv.second;
      if (!r || !r->valid || r->duplicate) continue;
      const double effort =
          r->has_declaration ? r->declared_net_hours : r->net_hours;
      if (!(effort > 0.0)) continue;
      Expected& e = expected_site[skv.first];
      e.count += r->weight * r->count;
      e.effort += r->weight * effort;
      ++e.windows;
    }
  }

  std::map<std::string, std::vector<std::string>> site_out;
  for (std::size_t i = 1; i < site_rows.size(); ++i) {
    site_out[get(site_rows[i], si, "site")] = site_rows[i];
  }
  std::set<std::string> all_sites;
  for (const auto& kv : site_out) all_sites.insert(kv.first);
  for (const Truth& t : truth) all_sites.insert(t.site);

  std::set<std::string> included_list, resample_list;
  std::map<std::string, std::string> resample_reason;
  for (std::size_t i = 1; i < include_rows.size(); ++i) {
    included_list.insert(get(include_rows[i], ii, "site"));
  }
  for (std::size_t i = 1; i < resample_rows.size(); ++i) {
    const std::string s = get(resample_rows[i], rsi, "site");
    resample_list.insert(s);
    resample_reason[s] = get(resample_rows[i], rsi, "reason_code");
  }

  int list_missing = 0;
  int empty_missing = 0;
  int single_missing = 0;
  for (const std::string& s : all_sites) {
    if (!included_list.count(s) && !resample_list.count(s)) ++list_missing;
  }
  for (const auto& kv : site_out) {
    const std::string& s = kv.first;
    const std::string status = get(kv.second, si, "status");
    if (status == "empty_site" &&
        (!resample_list.count(s) || resample_reason[s] != "empty_site")) {
      ++empty_missing;
    }
    if (status == "single_window_included" && !included_list.count(s) &&
        !resample_list.count(s)) {
      ++single_missing;
    }
  }

  int count_outliers = 0;
  int cpue_outliers = 0;
  int effort_bad = 0;
  int width_bad = 0;
  int derived_invalid_bad = 0;
  int checked_sites = 0;
  double max_count_rel = 0.0;
  double max_cpue_rel = 0.0;
  for (const auto& kv : site_out) {
    const std::string& s = kv.first;
    const auto& row = kv.second;
    const std::string status = get(row, si, "status");
    if (integer(row, si, "n_derived_invalid") > 0) ++derived_invalid_bad;
    if (status == "segmented_pending" || status == "empty_site" ||
        status == "all_windows_invalid" || status == "no_valid_windows") {
      continue;
    }
    ++checked_sites;
    const double out_count = number(row, si, "recapture_count", -1.0);
    const double out_cpue = number(row, si, "cpue", -1.0);
    const double out_effort = number(row, si, "net_hours", -1.0);
    const double rel_effort =
        number(row, si, "effort_accounting_rel_error", 1.0);
    if (rel_effort > 1e-6) ++effort_bad;
    if (number(row, si, "width_ratio", 99.0) > 1.5 + 1e-9) ++width_bad;
    auto eit = expected_site.find(s);
    if (eit == expected_site.end() || eit->second.effort <= 0.0) continue;
    const Expected& e = eit->second;
    const double exp_cpue = e.count / e.effort;
    const double rel_count =
        std::fabs(e.count) > 1e-12
            ? std::fabs(out_count - e.count) / std::fabs(e.count)
            : std::fabs(out_count - e.count);
    const double rel_cpue = std::fabs(out_cpue - exp_cpue) /
                            std::max(1e-12, std::fabs(exp_cpue));
    max_count_rel = std::max(max_count_rel, rel_count);
    max_cpue_rel = std::max(max_cpue_rel, rel_cpue);
    if (rel_count > 0.01 ||
        std::fabs(out_effort - e.effort) > 1e-6 * std::max(1.0, e.effort)) {
      ++count_outliers;
    }
    if (rel_cpue > 0.02) ++cpue_outliers;
  }

  std::map<std::string, Truth> site_truth;
  for (const Truth& t : truth) {
    Truth& a = site_truth[t.site];
    a.site = t.site;
    a.scenario = t.scenario;
    a.rate = t.rate;
    if (t.included) {
      a.effort += t.effort;
      a.count += t.rate * t.effort;
    }
    a.change_window = std::max(a.change_window, t.change_window);
    a.all_invalid = a.all_invalid || t.all_invalid;
  }
  int coverage_n = 0, coverage_count = 0, coverage_cpue = 0;
  for (const auto& kv : site_truth) {
    auto it = site_out.find(kv.first);
    if (it == site_out.end()) continue;
    const std::string status = get(it->second, si, "status");
    if (status == "segmented_pending" || status == "empty_site" ||
        status == "all_windows_invalid" || status == "no_valid_windows") {
      continue;
    }
    const Truth& t = kv.second;
    if (t.effort <= 0.0) continue;
    const double lo = number(it->second, si, "count_ci_lower", -1e300);
    const double hi = number(it->second, si, "count_ci_upper", 1e300);
    const double clo = number(it->second, si, "cpue_ci_lower", -1e300);
    const double chi = number(it->second, si, "cpue_ci_upper", 1e300);
    ++coverage_n;
    if (lo <= t.count && t.count <= hi) ++coverage_count;
    if (clo <= t.rate && t.rate <= chi) ++coverage_cpue;
  }
  const double coverage_count_ratio =
      coverage_n ? static_cast<double>(coverage_count) / coverage_n : 1.0;
  const double coverage_cpue_ratio =
      coverage_n ? static_cast<double>(coverage_cpue) / coverage_n : 1.0;

  std::set<std::tuple<std::string, int, int>> truth_changes;
  for (const Truth& t : truth) {
    if (t.change_window > 0) {
      truth_changes.insert(std::make_tuple(t.site, t.round, t.change_window));
    }
  }
  std::set<std::tuple<std::string, int, int>> detected_changes;
  for (std::size_t i = 1; i < change_rows.size(); ++i) {
    detected_changes.insert(
        std::make_tuple(get(change_rows[i], ci, "site"),
                        integer(change_rows[i], ci, "round"),
                        integer(change_rows[i], ci, "change_window")));
  }
  int change_false_positive = 0;
  int change_false_negative = 0;
  for (const auto& c : detected_changes) {
    if (!truth_changes.count(c)) ++change_false_positive;
  }
  for (const auto& c : truth_changes) {
    if (!detected_changes.count(c)) ++change_false_negative;
  }

  int zero_bad = 0;
  int zero_sites = 0;
  int alt_bad = 0;
  int alt_sites = 0;
  for (const auto& kv : site_truth) {
    const std::string& s = kv.first;
    auto it = site_out.find(s);
    if (it == site_out.end()) continue;
    if (kv.second.scenario == "zero_chain") {
      ++zero_sites;
      const double z = number(it->second, si, "n_zero_included", 0.0);
      const double rel =
          number(it->second, si, "effort_accounting_rel_error", 1.0);
      if (z <= 0.0 || rel > 1e-6) ++zero_bad;
    }
    if (kv.second.scenario == "alternating") {
      ++alt_sites;
      const double z = number(it->second, si, "n_zero_included", 0.0);
      const double rel =
          number(it->second, si, "effort_accounting_rel_error", 1.0);
      const double short_n = number(it->second, si, "n_short_included", 0.0);
      if (z <= 0.0 || rel > 1e-6 || short_n <= 0.0) ++alt_bad;
    }
  }

  const bool pass =
      list_missing == 0 && empty_missing == 0 && single_missing == 0 &&
      effort_bad == 0 && width_bad == 0 && derived_invalid_bad == 0 &&
      count_outliers == 0 && cpue_outliers <= checked_sites / 100 &&
      coverage_count_ratio >= 0.92 && coverage_cpue_ratio >= 0.92 &&
      change_false_positive == 0 && change_false_negative == 0 &&
      zero_bad == 0 && alt_bad == 0 &&
      (require_sites == 0 ||
       static_cast<int>(all_sites.size()) >= require_sites);

  std::ostringstream report;
  report << "{\n";
  report << "  \"sites\": " << all_sites.size() << ",\n";
  report << "  \"checked_sites\": " << checked_sites << ",\n";
  report << "  \"list_missing\": " << list_missing << ",\n";
  report << "  \"empty_missing\": " << empty_missing << ",\n";
  report << "  \"single_window_missing\": " << single_missing << ",\n";
  report << "  \"count_outliers\": " << count_outliers << ",\n";
  report << "  \"cpue_outliers\": " << cpue_outliers << ",\n";
  report << "  \"max_count_rel_deviation\": " << max_count_rel << ",\n";
  report << "  \"max_cpue_rel_deviation\": " << max_cpue_rel << ",\n";
  report << "  \"effort_accounting_bad_sites\": " << effort_bad << ",\n";
  report << "  \"width_ratio_bad_sites\": " << width_bad << ",\n";
  report << "  \"derived_invalid_bad_sites\": " << derived_invalid_bad << ",\n";
  report << "  \"coverage_n\": " << coverage_n << ",\n";
  report << "  \"coverage_count\": " << coverage_count_ratio << ",\n";
  report << "  \"coverage_cpue\": " << coverage_cpue_ratio << ",\n";
  report << "  \"change_false_positive\": " << change_false_positive << ",\n";
  report << "  \"change_false_negative\": " << change_false_negative << ",\n";
  report << "  \"zero_chain_sites\": " << zero_sites << ",\n";
  report << "  \"zero_chain_bad\": " << zero_bad << ",\n";
  report << "  \"alternating_sites\": " << alt_sites << ",\n";
  report << "  \"alternating_bad\": " << alt_bad << ",\n";
  report << "  \"pass\": " << (pass ? "true" : "false") << "\n";
  report << "}\n";

  std::cout << report.str();
  if (!json_path.empty()) {
    std::ofstream out(json_path, std::ios::binary);
    if (!out) {
      std::cerr << "cannot write " << json_path << "\n";
      return 1;
    }
    out << report.str();
  }
  return pass ? 0 : 1;
}
