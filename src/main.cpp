#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>

#include "phyto/diagnosis.hpp"
#include "phyto/output.hpp"
#include "phyto/parser.hpp"

#if defined(__unix__) || defined(__APPLE__)
#include <sys/resource.h>
#include <unistd.h>
#endif

namespace {

using phyto::DiagnosisResult;
using phyto::LedgerParser;
using phyto::OutputOptions;
using phyto::ParseConfig;
using phyto::ParsedState;
using phyto::PriorReport;
using phyto::u64;

struct Args {
  std::vector<std::string> ledgers;
  std::string taxonomy_path;
  std::string length_spec_path;
  std::string previous_report_path;
  std::string json_path;
  std::string csv_path;
  std::string jsonl_path;
  std::string format = "json";
  ParseConfig parse;
  bool quiet = false;
  bool pretty = true;
  bool selftest = false;
  bool include_validation = true;
  bool include_digest = true;
  unsigned repeats = 1;
};

void usage(std::ostream& out) {
  out << "phyto_diagnose - deterministic plankton category-share diagnosis\n"
         "\n"
         "Usage:\n"
         "  phyto_diagnose [options] LEDGER [LEDGER ...]\n"
         "  phyto_diagnose --input DIR --taxonomy CATEGORIES --length-spec LENGTH.txt\n"
         "\n"
         "Input:\n"
         "  LEDGER                      Count ledger file or directory (repeatable).\n"
         "  --input, --ledger PATH      Add a ledger file or directory.\n"
         "  --taxonomy PATH             Local category system/specification.\n"
         "  --length-spec PATH          Effective-length methodology specification.\n"
         "  --previous-report PATH      Prior JSON report; old intervals are marked pending recheck.\n"
         "\n"
         "Output:\n"
         "  --format json|csv|jsonl|none   Default: json\n"
         "  --json, --out PATH          Atomically write JSON to PATH.\n"
         "  --csv PATH                  Write station-category CSV.\n"
         "  --jsonl PATH                Write station-category JSONL.\n"
         "  --quiet                     Suppress stderr diagnostics.\n"
         "  --no-validation             Omit the validation block from JSON.\n"
         "  --no-digest                 Omit the digest block from JSON.\n"
         "\n"
         "Diagnosis:\n"
         "  --strict-fields             Reject rows without the required 8 fields.\n"
         "  --station-order NAME        Accepted for compatibility; canonical order is always used.\n"
         "  --voyage-order NAME         Accepted for compatibility; canonical order is always used.\n"
         "  --benchmark-repeats N       Re-run parsing/diagnosis N times and report timing/RSS.\n"
         "  --selftest                  Run embedded checks and exit.\n"
         "  --help                      Show this help.\n";
}

bool starts_with(const std::string& value, const std::string& prefix) {
  return value.size() >= prefix.size() &&
         value.compare(0, prefix.size(), prefix) == 0;
}

bool parse_unsigned(const std::string& text, unsigned& out) {
  if (text.empty()) return false;
  char* end = nullptr;
  errno = 0;
  const unsigned long value = std::strtoul(text.c_str(), &end, 10);
  if (errno != 0 || end == text.c_str() || *end != '\0' || value == 0 ||
      value > 1000000UL) {
    return false;
  }
  out = static_cast<unsigned>(value);
  return true;
}

bool is_ledger_name(const std::filesystem::path& path) {
  std::string name = path.filename().string();
  std::transform(name.begin(), name.end(), name.begin(),
                 [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
  if (name.find("taxonomy") != std::string::npos ||
      name.find("category") != std::string::npos ||
      name.find("length") != std::string::npos ||
      name.find("method") != std::string::npos ||
      name.find("reference") != std::string::npos ||
      name.find("oracle") != std::string::npos ||
      name.find("report") != std::string::npos) {
    return false;
  }
  const std::string ext = path.extension().string();
  return ext.empty() || ext == ".txt" || ext == ".tsv" || ext == ".csv" ||
         ext == ".dat" || ext == ".ledger" || ext == ".log" || ext == ".rows";
}

void expand_input(const std::string& path, std::vector<std::string>& ledgers,
                  std::string& error) {
  std::error_code ec;
  if (!std::filesystem::exists(path, ec)) {
    error = "input path does not exist: " + path;
    return;
  }
  if (std::filesystem::is_directory(path, ec)) {
    std::vector<std::string> found;
    for (const auto& entry : std::filesystem::directory_iterator(path, ec)) {
      if (ec) break;
      if (entry.is_regular_file() && is_ledger_name(entry.path())) {
        found.push_back(entry.path().string());
      }
    }
    std::sort(found.begin(), found.end());
    ledgers.insert(ledgers.end(), found.begin(), found.end());
  } else {
    ledgers.push_back(path);
  }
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
    } else if (arg == "--pretty") {
      args.pretty = true;
    } else if (arg == "--no-pretty") {
      args.pretty = false;
    } else if (arg == "--strict-fields") {
      args.parse.strict_fields = true;
    } else if (arg == "--no-validation") {
      args.include_validation = false;
    } else if (arg == "--no-digest") {
      args.include_digest = false;
    } else if (arg == "--taxonomy") {
      if (!need_value(args.taxonomy_path)) return false;
    } else if (arg == "--length-spec" || arg == "--methodology") {
      if (!need_value(args.length_spec_path)) return false;
    } else if (arg == "--previous-report" || arg == "--prior-report") {
      if (!need_value(args.previous_report_path)) return false;
    } else if (arg == "--json" || arg == "--out") {
      if (!need_value(args.json_path)) return false;
    } else if (arg == "--csv") {
      if (!need_value(args.csv_path)) return false;
    } else if (arg == "--jsonl") {
      if (!need_value(args.jsonl_path)) return false;
    } else if (arg == "--format") {
      if (!need_value(args.format)) return false;
    } else if (arg == "--input" || arg == "--ledger") {
      std::string value;
      if (!need_value(value)) return false;
      expand_input(value, args.ledgers, error);
      if (!error.empty()) return false;
    } else if (arg == "--station-order") {
      if (!need_value(args.parse.station_order)) return false;
    } else if (arg == "--voyage-order" || arg == "--arrival-mode") {
      if (!need_value(args.parse.voyage_order)) return false;
    } else if (arg == "--benchmark-repeats") {
      std::string value;
      if (!need_value(value) || !parse_unsigned(value, args.repeats)) {
        error = "invalid --benchmark-repeats";
        return false;
      }
    } else if (starts_with(arg, "--")) {
      error = "unknown option: " + arg;
      return false;
    } else {
      expand_input(arg, args.ledgers, error);
      if (!error.empty()) return false;
    }
  }
  if (!args.selftest && args.ledgers.empty() && !args.selftest) {
    error = "no ledger input; use LEDGER or --input PATH";
    return false;
  }
  if (args.format != "json" && args.format != "csv" && args.format != "jsonl" &&
      args.format != "none") {
    error = "unsupported --format: " + args.format;
    return false;
  }
  return true;
}

u64 peak_rss_bytes() {
#if defined(__unix__) || defined(__APPLE__)
  struct rusage usage {};
  if (getrusage(RUSAGE_SELF, &usage) == 0) {
    return static_cast<u64>(usage.ru_maxrss) * 1024ULL;
  }
#endif
  return 0;
}

bool write_atomic(const std::string& path, const std::string& content,
                  std::string& error) {
  const std::filesystem::path target(path);
  if (!target.parent_path().empty()) {
    std::error_code directory_error;
    std::filesystem::create_directories(target.parent_path(), directory_error);
    if (directory_error) {
      error = "cannot create output directory " + target.parent_path().string() +
              ": " + directory_error.message();
      return false;
    }
  }
  const std::filesystem::path temporary =
      target.parent_path() /
      (target.filename().string() + ".tmp." + std::to_string(::getpid()));
  {
    std::ofstream output(temporary, std::ios::binary | std::ios::trunc);
    if (!output) {
      error = "cannot write " + temporary.string();
      return false;
    }
    output.write(content.data(), static_cast<std::streamsize>(content.size()));
    output.flush();
    if (!output) {
      error = "failed while writing " + temporary.string();
      return false;
    }
  }
  std::error_code ec;
  std::filesystem::rename(temporary, target, ec);
  if (ec) {
    std::filesystem::remove(target, ec);
    ec.clear();
    std::filesystem::rename(temporary, target, ec);
  }
  if (ec) {
    error = "cannot replace " + path + ": " + ec.message();
    return false;
  }
  return true;
}

bool run_once(const Args& args, DiagnosisResult& result, std::string& error,
              double& parse_ms, double& diagnosis_ms) {
  ParsedState state;
  LedgerParser parser(args.parse);
  if (!args.length_spec_path.empty() &&
      !parser.load_length_spec(args.length_spec_path, state, error)) {
    return false;
  }
  if (!args.taxonomy_path.empty() &&
      !parser.load_taxonomy(args.taxonomy_path, state, error)) {
    return false;
  }
  const auto parse_start = std::chrono::steady_clock::now();
  for (const auto& ledger : args.ledgers) {
    if (!parser.parse_file(ledger, state, error)) return false;
  }
  const auto parse_end = std::chrono::steady_clock::now();
  PriorReport prior;
  if (!args.previous_report_path.empty() &&
      !parser.load_previous_report(args.previous_report_path, prior, error)) {
    return false;
  }
  const auto diagnosis_start = std::chrono::steady_clock::now();
  result = phyto::diagnose(std::move(state), prior);
  const auto diagnosis_end = std::chrono::steady_clock::now();
  parse_ms = std::chrono::duration<double, std::milli>(parse_end - parse_start).count();
  diagnosis_ms =
      std::chrono::duration<double, std::milli>(diagnosis_end - diagnosis_start).count();
  result.timing.parse_ms = parse_ms;
  result.timing.diagnosis_ms = diagnosis_ms;
  result.timing.total_ms = parse_ms + diagnosis_ms;
  result.timing.records_per_second =
      result.timing.total_ms > 0.0
          ? static_cast<double>(result.validation.records_seen) * 1000.0 /
                result.timing.total_ms
          : 0.0;
  result.timing.peak_rss_bytes = peak_rss_bytes();
  return true;
}

int selftest(bool quiet) {
  const std::string ledger =
      "station,voyage,category,length_bin,effective_length,count,duplicate,missing\n"
      "S1,V1,A,0-100,10,5,0,0\n"
      "S1,V1,B,0-100,10,5,0,0\n"
      "S1,V2,A,100-1000,20,5,0,0\n"
      "S1,V2,B,100-1000,20,5,0,0\n"
      "S2,V1,A,0-100,7,1,0,0\n"
      "S3,V1,A,0-100,4,0,0,0\n"
      "S3,V1,B,0-100,4,3,0,0\n"
      "S1,V1,A,0-100,10,5,1,0\n"
      "S3,V2,B,0-100,4,2,0,1\n";
  std::istringstream input(ledger);
  ParsedState state;
  LedgerParser parser;
  std::string error;
  if (!parser.parse_stream(input, state, error)) {
    std::cerr << "selftest parse failed: " << error << "\n";
    return 1;
  }
  DiagnosisResult result = phyto::diagnose(std::move(state));
  const auto& stations = result.stations;
  bool ok = stations.size() == 3;
  for (const auto& station : stations) {
    for (const auto& category : station.categories) {
      if (station.station == "S1" && category.category == "A") {
        ok = ok && std::abs(category.proportion - 0.5) < 1e-12;
        ok = ok && category.decision == "accepted";
      }
      if (station.station == "S2") {
        ok = ok && category.included_records == 1;
        ok = ok && category.decision == "accepted";
      }
      ok = ok && category.interval.low >= 0.0 && category.interval.high <= 1.0;
    }
  }
  ok = ok && result.result_digest.size() == 16;
  ok = ok && result.validation.records_duplicate_suppressed == 1;
  if (!ok) {
    std::cerr << "selftest assertions failed\n";
    return 1;
  }
  if (!quiet) std::cout << "selftest passed\n";
  return 0;
}

}  // namespace

int main(int argc, char** argv) {
  Args args;
  std::string error;
  if (!parse_args(argc, argv, args, error)) {
    std::cerr << "error: " << error << "\n";
    usage(std::cerr);
    return 2;
  }
  if (args.selftest) return selftest(args.quiet);

  DiagnosisResult result;
  double parse_ms = 0.0;
  double diagnosis_ms = 0.0;
  const auto total_start = std::chrono::steady_clock::now();
  if (!run_once(args, result, error, parse_ms, diagnosis_ms)) {
    std::cerr << "error: " << error << "\n";
    return 1;
  }

  if (args.repeats > 1) {
    std::vector<double> times;
    times.reserve(args.repeats);
    for (unsigned i = 1; i < args.repeats; ++i) {
      DiagnosisResult ignored;
      double parse_i = 0.0;
      double diagnosis_i = 0.0;
      const auto start = std::chrono::steady_clock::now();
      if (!run_once(args, ignored, error, parse_i, diagnosis_i)) {
        std::cerr << "error: " << error << "\n";
        return 1;
      }
      times.push_back(std::chrono::duration<double, std::milli>(
                          std::chrono::steady_clock::now() - start)
                          .count());
    }
    std::sort(times.begin(), times.end());
    const double p95 = times.empty()
                           ? 0.0
                           : times[static_cast<std::size_t>(
                                 std::min<double>(times.size() - 1,
                                                  0.95 * static_cast<double>(times.size())))];
    result.timing.peak_rss_bytes = peak_rss_bytes();
    if (!args.quiet) {
      std::cerr << "benchmark_repeats=" << args.repeats
                << " p95_ms=" << std::fixed << std::setprecision(3) << p95
                << " peak_rss_mib="
                << std::setprecision(3)
                << static_cast<double>(result.timing.peak_rss_bytes) / (1024.0 * 1024.0)
                << "\n";
    }
  }

  const auto total_end = std::chrono::steady_clock::now();
  result.timing.total_ms =
      std::chrono::duration<double, std::milli>(total_end - total_start).count();
  if (result.timing.total_ms > 0.0) {
    result.timing.records_per_second =
        static_cast<double>(result.validation.records_seen) * 1000.0 /
        result.timing.total_ms;
  }
  result.timing.peak_rss_bytes = peak_rss_bytes();

  OutputOptions options;
  options.pretty = args.pretty;
  options.include_validation = args.include_validation;
  options.include_digest = args.include_digest;

  const std::string json = phyto::to_json(result, options);
  if (!args.json_path.empty()) {
    if (!write_atomic(args.json_path, json + "\n", error)) {
      std::cerr << "error: " << error << "\n";
      return 1;
    }
  } else if (args.format == "json") {
    std::cout << json << '\n';
  }

  if (args.format == "csv") {
    std::cout << phyto::to_csv(result);
  } else if (args.format == "jsonl") {
    std::cout << phyto::to_jsonl(result);
  }

  if (!args.csv_path.empty()) {
    if (!write_atomic(args.csv_path, phyto::to_csv(result), error)) {
      std::cerr << "error: " << error << "\n";
      return 1;
    }
  }
  if (!args.jsonl_path.empty()) {
    if (!write_atomic(args.jsonl_path, phyto::to_jsonl(result), error)) {
      std::cerr << "error: " << error << "\n";
      return 1;
    }
  }

  if (!args.quiet && args.json_path.empty() && args.format == "json") {
    std::cerr << "records=" << result.validation.records_seen
              << " stations=" << result.stations.size()
              << " accepted=" << result.validation.accepted
              << " pending=" << result.validation.pending_recheck
              << " resample=" << result.resample_list.size()
              << " digest=" << result.result_digest << "\n";
  }
  return 0;
}
