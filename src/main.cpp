#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <memory>
#include <sstream>
#include <string>
#include <tuple>
#include <vector>

#include "peak_review/output.hpp"
#include "peak_review/parser.hpp"
#include "peak_review/reviewer.hpp"

#if defined(__unix__) || defined(__APPLE__)
#include <sys/resource.h>
#include <unistd.h>
#endif

namespace {

using peak_review::Facts;
using peak_review::MaintenanceEvent;
using peak_review::OutputOptions;
using peak_review::ReviewConfig;
using peak_review::Reviewer;
using peak_review::ReviewResult;
using peak_review::i64;
using peak_review::u64;

struct Args {
  std::vector<std::string> ledgers;
  std::vector<std::string> ledger_dirs;
  std::string facts_path;
  std::string events_path;
  std::string json_path;
  std::string csv_path;
  std::string format = "json";
  ReviewConfig config;
  bool quiet = false;
  bool pretty = true;
  bool selftest = false;
  bool strict_fields = false;
  bool include_facts = true;
  bool include_validation = true;
  bool include_extremes = true;
  bool include_events = true;
  u64 repetitions = 1;
};

void usage(std::ostream& out) {
  out << "peak_review - deterministic chromatogram/MS peak-attribution review kernel\n"
         "\n"
         "Usage:\n"
         "  peak_review [options] LEDGER [LEDGER ...]\n"
         "  peak_review --input DIR --facts FACTS [options]\n"
         "\n"
         "Input:\n"
         "  LEDGER                      Fixed-integer ledger file(s). A directory is expanded.\n"
         "  --input, --ledger PATH      Add a ledger file or directory (repeatable).\n"
         "  --facts PATH                Independent per-batch/per-group proportion facts.\n"
         "  --events PATH               Optional tuning/column-change date markers.\n"
         "\n"
         "Output:\n"
         "  --format json|csv|jsonl|none   Default: json\n"
         "  --json PATH                 Write JSON to PATH instead of stdout.\n"
         "  --csv PATH                  Write per-group CSV to PATH (may be combined with JSON).\n"
         "  --quiet                     Suppress summary diagnostics on stderr.\n"
         "  --no-pretty                 Emit compact JSON (currently only affects whitespace).\n"
         "\n"
         "Review:\n"
         "  --min-injections N          Minimum replicate injections for release (default 3).\n"
         "  --match-nonzero             Treat any non-zero attribution flag as a match.\n"
         "  --expected-start N          Expected first injection sequence number (default 1).\n"
         "  --strict-fields             Reject rows that do not have exactly 11 integers.\n"
         "  --merge-mode NAME           canonical|by-injection|by-window|by-arrival (all invariant).\n"
         "  --arrival-mode NAME         canonical|as-is|reverse (all invariant).\n"
         "  --benchmark-repeats N       Run the input N times for throughput measurement.\n"
         "  --selftest                  Run an internal correctness smoke test and exit.\n"
         "  --help                      Show this help.\n";
}

bool starts_with(const std::string& value, const std::string& prefix) {
  return value.size() >= prefix.size() &&
         value.compare(0, prefix.size(), prefix) == 0;
}

std::string lowercase(std::string value) {
  std::transform(value.begin(), value.end(), value.begin(),
                 [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
  return value;
}

bool parse_u64(const std::string& text, u64& out) {
  if (text.empty()) return false;
  char* end = nullptr;
  errno = 0;
  const unsigned long long v = std::strtoull(text.c_str(), &end, 10);
  if (errno != 0 || end == text.c_str() || *end != '\0') return false;
  out = static_cast<u64>(v);
  return true;
}

bool parse_i64(const std::string& text, peak_review::i64& out) {
  if (text.empty()) return false;
  char* end = nullptr;
  errno = 0;
  const long long v = std::strtoll(text.c_str(), &end, 10);
  if (errno != 0 || end == text.c_str() || *end != '\0') return false;
  out = static_cast<peak_review::i64>(v);
  return true;
}

bool parse_args(int argc, char** argv, Args& args, std::string& error) {
  for (int i = 1; i < argc; ++i) {
    const std::string arg = argv[i];
    auto need_value = [&](std::string& value) -> bool {
      if (i + 1 >= argc) {
        error = "missing value for " + arg;
        return false;
      }
      value = argv[++i];
      return true;
    };

    if (arg == "--help" || arg == "-h") {
      usage(std::cout);
      std::exit(0);
    } else if (arg == "--selftest") {
      args.selftest = true;
    } else if (arg == "--quiet") {
      args.quiet = true;
    } else if (arg == "--no-pretty") {
      args.pretty = false;
    } else if (arg == "--strict-fields") {
      args.strict_fields = true;
      args.config.strict_fields = true;
    } else if (arg == "--match-nonzero") {
      args.config.match_nonzero = true;
    } else if (arg == "--facts") {
      if (!need_value(args.facts_path)) return false;
    } else if (arg == "--events") {
      if (!need_value(args.events_path)) return false;
    } else if (arg == "--json" || arg == "--out") {
      if (!need_value(args.json_path)) return false;
    } else if (arg == "--csv") {
      if (!need_value(args.csv_path)) return false;
    } else if (arg == "--format") {
      if (!need_value(args.format)) return false;
    } else if (arg == "--input" || arg == "--ledger") {
      std::string value;
      if (!need_value(value)) return false;
      args.ledgers.push_back(value);
    } else if (arg == "--min-injections") {
      std::string value;
      if (!need_value(value)) return false;
      peak_review::i64 n = 0;
      if (!parse_i64(value, n) || n < 1 || n > 1000000) {
        error = "invalid --min-injections";
        return false;
      }
      args.config.min_injections = static_cast<int>(n);
    } else if (arg == "--expected-start") {
      std::string value;
      if (!need_value(value)) return false;
      if (!parse_i64(value, args.config.expected_injection_start)) {
        error = "invalid --expected-start";
        return false;
      }
    } else if (arg == "--merge-mode") {
      if (!need_value(args.config.merge_mode)) return false;
    } else if (arg == "--arrival-mode") {
      if (!need_value(args.config.arrival_mode)) return false;
    } else if (arg == "--benchmark-repeats") {
      std::string value;
      if (!need_value(value)) return false;
      if (!parse_u64(value, args.repetitions) || args.repetitions == 0) {
        error = "invalid --benchmark-repeats";
        return false;
      }
    } else if (arg == "--no-facts-output") {
      args.include_facts = false;
    } else if (arg == "--no-validation") {
      args.include_validation = false;
    } else if (arg == "--no-events") {
      args.include_events = false;
    } else if (arg == "--no-extremes") {
      args.include_extremes = false;
    } else if (starts_with(arg, "--")) {
      error = "unknown option: " + arg;
      return false;
    } else {
      const std::string lower = lowercase(std::filesystem::path(arg).filename().string());
      if (lower.find("fact") != std::string::npos || lower.find("truth") != std::string::npos) {
        if (args.facts_path.empty()) args.facts_path = arg;
        else args.ledgers.push_back(arg);
      } else if (lower.find("event") != std::string::npos ||
                 lower.find("maint") != std::string::npos ||
                 lower.find("tun") != std::string::npos ||
                 lower.find("column") != std::string::npos) {
        if (args.events_path.empty()) args.events_path = arg;
        else args.ledgers.push_back(arg);
      } else {
        args.ledgers.push_back(arg);
      }
    }
  }
  return true;
}

bool is_ledger_extension(const std::filesystem::path& path) {
  std::string ext = path.extension().string();
  std::transform(ext.begin(), ext.end(), ext.begin(),
                 [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
  return ext == ".txt" || ext == ".csv" || ext == ".tsv" || ext == ".dat" ||
         ext == ".ledger" || ext == ".log" || ext == ".rows" || ext.empty();
}

bool is_auxiliary_file(const std::filesystem::path& path) {
  const std::string name = lowercase(path.filename().string());
  return name.find("fact") != std::string::npos || name.find("truth") != std::string::npos ||
         name.find("event") != std::string::npos || name.find("maint") != std::string::npos ||
         name.find("manifest") != std::string::npos || name.find("readme") != std::string::npos ||
         name.find("metric") != std::string::npos || name.find("summary") != std::string::npos;
}

void expand_ledger_path(const std::string& path, std::vector<std::string>& files) {
  std::error_code ec;
  const std::filesystem::path p(path);
  if (std::filesystem::is_directory(p, ec)) {
    std::vector<std::string> found;
    for (const auto& entry : std::filesystem::directory_iterator(p, ec)) {
      if (ec) break;
      if (!entry.is_regular_file(ec)) continue;
      const std::string name = entry.path().filename().string();
      if (!name.empty() && name.front() == '.') continue;
      if (is_auxiliary_file(entry.path())) continue;
      if (is_ledger_extension(entry.path())) found.push_back(entry.path().string());
    }
    std::sort(found.begin(), found.end());
    files.insert(files.end(), found.begin(), found.end());
  } else {
    files.push_back(path);
  }
}

void discover_default_paths(Args& args) {
  std::vector<std::filesystem::path> dirs = {
      ".", "data", "input", "inputs", "artifacts", "work"};
  std::vector<std::string> ledgers;
  std::vector<std::string> facts;
  std::vector<std::string> events;
  for (const auto& dir : dirs) {
    std::error_code ec;
    if (!std::filesystem::is_directory(dir, ec)) continue;
    for (const auto& entry : std::filesystem::directory_iterator(dir, ec)) {
      if (ec || !entry.is_regular_file(ec)) continue;
      const std::string name = lowercase(entry.path().filename().string());
      if (name.find("fact") != std::string::npos || name.find("truth") != std::string::npos) {
        facts.push_back(entry.path().string());
      } else if (name.find("event") != std::string::npos ||
                 name.find("maint") != std::string::npos ||
                 name.find("tun") != std::string::npos) {
        events.push_back(entry.path().string());
      } else if ((name.find("ledger") != std::string::npos ||
                  name.find("peak") != std::string::npos ||
                  name.find("match") != std::string::npos) &&
                 is_ledger_extension(entry.path())) {
        ledgers.push_back(entry.path().string());
      }
    }
    if (!ledgers.empty()) break;
  }
  if (args.ledgers.empty()) {
    std::sort(ledgers.begin(), ledgers.end());
    args.ledgers = ledgers;
  }
  if (args.facts_path.empty() && !facts.empty()) {
    std::sort(facts.begin(), facts.end());
    args.facts_path = facts.front();
  }
  if (args.events_path.empty() && !events.empty()) {
    std::sort(events.begin(), events.end());
    args.events_path = events.front();
  }
}

u64 peak_rss_kib() {
#if defined(__unix__) || defined(__APPLE__)
  struct rusage usage {};
  if (::getrusage(RUSAGE_SELF, &usage) == 0) {
    return static_cast<u64>(usage.ru_maxrss);
  }
#endif
  return 0;
}

double elapsed_ms(std::chrono::steady_clock::time_point begin,
                  std::chrono::steady_clock::time_point end) {
  return std::chrono::duration<double, std::milli>(end - begin).count();
}

bool run_selftest(std::ostream& out) {
  std::ostringstream ledger;
  constexpr int kInjections = 4;
  constexpr int kScans = 3;
  constexpr int kPeaks = 10;
  const double p_values[2] = {0.80, 0.60};
  for (int batch = 1; batch <= 2; ++batch) {
    for (int group = 1; group <= 2; ++group) {
      const double p = p_values[group - 1];
      const int matched_per_injection = static_cast<int>(p * kScans * kPeaks + 0.5);
      for (int injection = 1; injection <= kInjections; ++injection) {
        for (int scan = 1; scan <= kScans; ++scan) {
          for (int peak = 1; peak <= kPeaks; ++peak) {
            const int index = (scan - 1) * kPeaks + peak;
            const int match = index <= matched_per_injection ? 1 : 0;
            ledger << batch << ' ' << group << ' ' << injection << ' ' << scan << ' '
                   << (1000 + scan * 100 + peak) << ' ' << (10000 + scan * 1000 + peak)
                   << ' ' << (1 + (peak % 3)) << ' ' << match << ' ' << (120 + injection)
                   << " 1 " << (batch * 100000 + group * 10000 + injection * 100 + scan)
                   << '\n';
          }
        }
      }
    }
  }
  // A one-injection group must remain distinct and be marked for re-injection.
  for (int scan = 1; scan <= 2; ++scan) {
    for (int peak = 1; peak <= 5; ++peak) {
      ledger << 1 << ' ' << 3 << ' ' << 1 << ' ' << scan << ' ' << (2000 + peak) << ' '
             << (9000 + peak) << ' ' << 1 << ' ' << (peak <= 4 ? 1 : 0) << ' ' << 120
             << " 1 " << (999000 + scan * 10 + peak) << '\n';
    }
  }

  Reviewer reviewer;
  std::string error;
  const std::string text = ledger.str();
  if (!reviewer.add_ledger_buffer(text.data(), text.size(), "selftest", &error)) {
    out << "selftest: parse failed: " << error << "\n";
    return false;
  }
  ReviewResult result = reviewer.finish();
  if (result.total_groups != 5) {
    out << "selftest: expected 5 groups, got " << result.total_groups << "\n";
    return false;
  }
  bool saw_single = false;
  for (const auto& batch : result.batches) {
    for (const auto& group : batch.groups) {
      if (group.group == 3) {
        saw_single = group.injection_count == 1 && group.decision == "reinject";
      } else if (group.injection_count != 4) {
        out << "selftest: expected 4 injections for group " << group.group << "\n";
        return false;
      } else if (std::abs(group.proportion - (group.group == 1 ? 0.80 : 0.60)) > 1e-9) {
        out << "selftest: proportion mismatch for group " << group.group << ": "
            << group.proportion << "\n";
        return false;
      }
    }
  }
  if (!saw_single) {
    out << "selftest: single-injection group was not isolated\n";
    return false;
  }
  const std::string json = peak_review::to_json(result);
  if (json.find("\"schema\":\"gsb.peak-review.v1\"") == std::string::npos) {
    out << "selftest: JSON schema marker missing\n";
    return false;
  }
  out << "selftest: ok (" << result.total_records << " records, " << result.total_groups
      << " groups)\n";
  return true;
}

}  // namespace

int main(int argc, char** argv) {
  Args args;
  std::string error;
  if (!parse_args(argc, argv, args, error)) {
    std::cerr << "peak_review: " << error << "\n\n";
    usage(std::cerr);
    return 2;
  }
  if (args.selftest) return run_selftest(std::cout) ? 0 : 1;

  discover_default_paths(args);
  std::vector<std::string> ledger_files;
  for (const auto& path : args.ledgers) expand_ledger_path(path, ledger_files);
  if (ledger_files.empty() && args.ledgers.empty()) {
#if defined(__unix__) || defined(__APPLE__)
    if (!::isatty(STDIN_FILENO)) ledger_files.push_back("-");
#endif
  }
  if (ledger_files.empty()) {
    std::cerr << "peak_review: no ledger input; pass a file/directory or --input DIR\n";
    return 2;
  }
  if (args.format != "json" && args.format != "csv" && args.format != "jsonl" &&
      args.format != "none") {
    std::cerr << "peak_review: invalid --format " << args.format << "\n";
    return 2;
  }

  Facts facts;
  std::vector<std::string> load_warnings;
  if (!args.facts_path.empty()) {
    if (!peak_review::load_facts_file(args.facts_path, facts, load_warnings)) {
      std::cerr << "peak_review: cannot read facts: " << args.facts_path << "\n";
      return 2;
    }
  }
  std::vector<MaintenanceEvent> events;
  if (!args.events_path.empty()) {
    peak_review::load_events_file(args.events_path, events, load_warnings);
  }

  ReviewResult final_result;
  double parse_ms_total = 0.0;
  double review_ms_total = 0.0;
  u64 all_records = 0;
  const auto wall_begin = std::chrono::steady_clock::now();

  for (u64 repetition = 0; repetition < args.repetitions; ++repetition) {
    Reviewer reviewer(args.config);
    reviewer.set_facts(facts);
    if (!events.empty()) reviewer.add_events(events);
    const auto parse_begin = std::chrono::steady_clock::now();
    bool parse_ok = true;
    for (const auto& file : ledger_files) {
      std::string parse_error;
      if (file == "-") {
        std::ostringstream buffer;
        buffer << std::cin.rdbuf();
        const std::string text = buffer.str();
        if (!reviewer.add_ledger_buffer(text.data(), text.size(), "stdin", &parse_error)) {
          std::cerr << "peak_review: " << parse_error << "\n";
          parse_ok = false;
          break;
        }
      } else if (!reviewer.add_ledger_file(file, &parse_error)) {
        std::cerr << "peak_review: " << parse_error << "\n";
        parse_ok = false;
        break;
      }
    }
    const auto parse_end = std::chrono::steady_clock::now();
    if (!parse_ok) return 3;

    const auto review_begin = std::chrono::steady_clock::now();
    ReviewResult result = reviewer.finish();
    const auto review_end = std::chrono::steady_clock::now();

    parse_ms_total += elapsed_ms(parse_begin, parse_end);
    review_ms_total += elapsed_ms(review_begin, review_end);
    all_records += result.total_records;
    for (const auto& warning : load_warnings) result.warnings.push_back(warning);
    final_result = std::move(result);
  }

  const auto wall_end = std::chrono::steady_clock::now();
  const double wall_ms = elapsed_ms(wall_begin, wall_end);
  final_result.timing.parse_ms = parse_ms_total;
  final_result.timing.review_ms = review_ms_total;
  final_result.timing.total_ms = wall_ms;
  final_result.timing.records = all_records;
  final_result.timing.records_per_second =
      wall_ms > 0.0 ? static_cast<double>(all_records) * 1000.0 / wall_ms : 0.0;
  final_result.timing.peak_rss_kib = peak_rss_kib();
  final_result.timing.repetitions = args.repetitions;

  OutputOptions output_options;
  output_options.pretty = args.pretty;
  output_options.include_facts = args.include_facts;
  output_options.include_validation = args.include_validation;
  output_options.include_extremes = args.include_extremes;
  output_options.include_events = args.include_events;

  std::string primary_output;
  if (args.format == "json") primary_output = peak_review::to_json(final_result, output_options);
  else if (args.format == "csv") primary_output = peak_review::to_csv(final_result, true);
  else if (args.format == "jsonl") primary_output = peak_review::to_jsonl(final_result, output_options);

  bool wrote_something = false;
  if (!args.json_path.empty()) {
    std::ofstream out(args.json_path, std::ios::binary);
    if (!out) {
      std::cerr << "peak_review: cannot write " << args.json_path << "\n";
      return 3;
    }
    out << peak_review::to_json(final_result, output_options);
    wrote_something = true;
  }
  if (!args.csv_path.empty()) {
    std::ofstream out(args.csv_path, std::ios::binary);
    if (!out) {
      std::cerr << "peak_review: cannot write " << args.csv_path << "\n";
      return 3;
    }
    out << peak_review::to_csv(final_result, true);
    wrote_something = true;
  }
  if (args.format != "none" && args.json_path.empty() && args.csv_path.empty()) {
    std::cout << primary_output;
    if (primary_output.empty() || primary_output.back() != '\n') std::cout << '\n';
    wrote_something = true;
  }
  (void)wrote_something;

  if (!args.quiet) {
    std::cerr << "peak_review: " << final_result.total_records << " records, "
              << final_result.total_groups << " groups, " << final_result.batches.size()
              << " batches, " << final_result.reinject_list.size() << " reinject, "
              << final_result.accept_list.size() << " accept"
              << std::fixed << std::setprecision(2)
              << ", " << final_result.timing.records_per_second << " records/s"
              << ", peak RSS " << (static_cast<double>(final_result.timing.peak_rss_kib) / 1024.0)
              << " MiB\n";
  }
  return 0;
}
