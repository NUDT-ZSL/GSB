#include "pollinator/estimator.hpp"
#include "pollinator/generator.hpp"
#include "pollinator/ledger.hpp"
#include "pollinator/report.hpp"

#include <algorithm>
#include <cmath>
#include <chrono>
#include <fstream>
#include <filesystem>
#include <iostream>
#include <map>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

std::map<std::string, std::string> parse_flags(int argc, char** argv, int start) {
  std::map<std::string, std::string> flags;
  for (int index = start; index < argc; ++index) {
    std::string argument = argv[index];
    if (argument.rfind("--", 0) != 0) {
      throw std::runtime_error("unexpected argument: " + argument);
    }
    std::string key = argument.substr(2);
    if (index + 1 >= argc) {
      throw std::runtime_error("missing value for --" + key);
    }
    flags[key] = argv[++index];
  }
  return flags;
}

long read_peak_rss_kib() {
  std::ifstream status("/proc/self/status");
  std::string line;
  while (std::getline(status, line)) {
    if (line.rfind("VmHWM:", 0) == 0) {
      std::istringstream parser(line.substr(6));
      long value = 0;
      parser >> value;
      return value;
    }
  }
  return 0;
}

double percentile95(std::vector<double> samples) {
  if (samples.empty()) {
    return 0.0;
  }
  std::sort(samples.begin(), samples.end());
  const std::size_t index =
      std::min(samples.size() - 1,
               static_cast<std::size_t>(std::ceil(0.95 * static_cast<double>(samples.size())) -
                                        1.0));
  return samples[index];
}

double elapsed_ms(const std::chrono::steady_clock::time_point& start,
                  const std::chrono::steady_clock::time_point& end) {
  return std::chrono::duration<double, std::milli>(end - start).count();
}

void print_usage() {
  std::cout
      << "pollinator-kernel commands:\n"
      << "  generate --out DIR --seed N --scale 1|3\n"
      << "  analyze  --ledger FILE [--out FILE]\n"
      << "  bench    --ledger FILE --repeat N [--out FILE]\n"
      << "  validate --ledger FILE\n";
}

int command_generate(int argc, char** argv) {
  const auto flags = parse_flags(argc, argv, 2);
  if (flags.count("out") == 0) {
    throw std::runtime_error("generate requires --out DIR");
  }
  pollinator::GeneratorOptions options;
  if (flags.count("seed")) {
    options.seed = std::stoi(flags.at("seed"));
  }
  if (flags.count("scale")) {
    options.scale = std::stoi(flags.at("scale"));
  }
  const std::filesystem::path directory = flags.at("out");
  std::filesystem::create_directories(directory);
  const pollinator::GeneratedCorpus corpus = pollinator::generate_corpus(options);
  pollinator::write_ledger((directory / "ledger.txt").string(), corpus.ledger);
  pollinator::write_text_file((directory / "corpus.json").string(),
                              pollinator::generate_corpus_json(corpus, options));
  std::cout << "generated " << corpus.ledger.records.size() << " records in "
            << (directory / "ledger.txt") << "\n";
  return 0;
}

int command_analyze(int argc, char** argv) {
  const auto flags = parse_flags(argc, argv, 2);
  if (flags.count("ledger") == 0) {
    throw std::runtime_error("analyze requires --ledger FILE");
  }
  const std::string ledger_path = flags.at("ledger");
  const pollinator::Ledger ledger = pollinator::read_ledger(ledger_path);
  const pollinator::AnalysisReport report =
      pollinator::analyze_ledger(ledger, ledger_path, 0);
  const std::string json = pollinator::analysis_report_json(report);
  if (flags.count("out")) {
    pollinator::write_text_file(flags.at("out"), json);
    std::cout << "wrote " << flags.at("out") << "\n";
  } else {
    std::cout << json;
  }
  return 0;
}

int command_bench(int argc, char** argv) {
  const auto flags = parse_flags(argc, argv, 2);
  if (flags.count("ledger") == 0) {
    throw std::runtime_error("bench requires --ledger FILE");
  }
  const std::string ledger_path = flags.at("ledger");
  int repeat = 20;
  if (flags.count("repeat")) {
    repeat = std::max(1, std::stoi(flags.at("repeat")));
  }
  std::vector<double> samples;
  samples.reserve(static_cast<std::size_t>(repeat));
  const auto overall_start = std::chrono::steady_clock::now();
  for (int iteration = 0; iteration < repeat; ++iteration) {
    const auto start = std::chrono::steady_clock::now();
    const pollinator::Ledger ledger = pollinator::read_ledger(ledger_path);
    const pollinator::AnalysisReport report =
        pollinator::analyze_ledger(ledger, ledger_path, 0);
    volatile std::size_t sink = report.tiers.size();
    (void)sink;
    samples.push_back(elapsed_ms(start, std::chrono::steady_clock::now()));
  }
  const auto overall_end = std::chrono::steady_clock::now();
  pollinator::BankRun run;
  run.wall_ms = elapsed_ms(overall_start, overall_end);
  run.p95_ms = percentile95(samples);
  run.max_ms = *std::max_element(samples.begin(), samples.end());
  double sum = 0.0;
  for (double sample : samples) {
    sum += sample;
  }
  run.mean_ms = sum / static_cast<double>(samples.size());
  run.peak_rss_kib = read_peak_rss_kib();
  const std::string output = pollinator::bank_run_json(run, ledger_path, repeat);
  if (flags.count("out")) {
    pollinator::write_text_file(flags.at("out"), output);
    std::cout << "wrote " << flags.at("out") << "\n";
  } else {
    std::cout << output;
  }
  return 0;
}

int command_validate(int argc, char** argv) {
  const auto flags = parse_flags(argc, argv, 2);
  if (flags.count("ledger") == 0) {
    throw std::runtime_error("validate requires --ledger FILE");
  }
  const pollinator::Ledger ledger = pollinator::read_ledger(flags.at("ledger"));
  const pollinator::LedgerValidation validation = pollinator::validate_ledger(ledger);
  std::cout << "records=" << ledger.records.size()
            << " periods=" << pollinator::unique_periods(ledger).size()
            << " plots=" << pollinator::unique_plots(ledger).size()
            << " groups=" << pollinator::unique_groups(ledger).size()
            << " valid=" << (validation.ok ? "true" : "false") << "\n";
  for (const std::string& error : validation.errors) {
    std::cerr << "validation error: " << error << "\n";
  }
  return validation.ok ? 0 : 3;
}

}  // namespace

int main(int argc, char** argv) {
  try {
    if (argc < 2) {
      print_usage();
      return 2;
    }
    const std::string command = argv[1];
    if (command == "generate") {
      return command_generate(argc, argv);
    }
    if (command == "analyze") {
      return command_analyze(argc, argv);
    }
    if (command == "bench") {
      return command_bench(argc, argv);
    }
    if (command == "validate") {
      return command_validate(argc, argv);
    }
    if (command == "help" || command == "--help" || command == "-h") {
      print_usage();
      return 0;
    }
    throw std::runtime_error("unknown command: " + command);
  } catch (const std::exception& error) {
    std::cerr << "error: " << error.what() << "\n";
    return 2;
  }
}
