#include "energyledger/model.hpp"
#include "energyledger/report.hpp"

#include <cstdlib>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

using namespace energyledger;

namespace {

std::string GetOption(int argc, char** argv, const std::string& name,
                      const std::string& fallback = "") {
  for (int i = 2; i < argc; ++i) {
    std::string argument = argv[i];
    if (argument == name && i + 1 < argc) return argv[i + 1];
    if (argument.rfind(name + "=", 0) == 0) return argument.substr(name.size() + 1);
  }
  return fallback;
}

int GetIntOption(int argc, char** argv, const std::string& name, int fallback) {
  std::string value = GetOption(argc, argv, name);
  if (value.empty()) return fallback;
  try {
    return std::stoi(value);
  } catch (...) {
    return fallback;
  }
}

uint64_t GetUIntOption(int argc, char** argv, const std::string& name, uint64_t fallback) {
  std::string value = GetOption(argc, argv, name);
  if (value.empty()) return fallback;
  try {
    return std::stoull(value);
  } catch (...) {
    return fallback;
  }
}

std::vector<double> ParseLevels(const std::string& value) {
  std::vector<double> levels;
  if (value.empty()) return levels;
  std::string current;
  for (char ch : value + ",") {
    if (ch == ',') {
      if (!current.empty()) {
        try {
          levels.push_back(std::stod(current));
        } catch (...) {
        }
      }
      current.clear();
    } else {
      current.push_back(ch);
    }
  }
  return levels;
}

void PrintUsage(std::ostream& output) {
  output << "Energy Ledger Kernel (ELT1)\n\n"
         << "Usage:\n"
         << "  energy_ledger generate-corpus --out <dir> [--seed N] [--buildings N]\n"
         << "      [--meters N] [--days N] [--slots N]\n"
         << "  energy_ledger analyze --ledger <ledger.txt> [--out <report.json>]\n"
         << "      [--levels 0.005,0.01,0.02,0.04,0.06,0.08]\n"
         << "  energy_ledger help\n";
}

}  // namespace

int main(int argc, char** argv) {
  if (argc < 2) {
    PrintUsage(std::cerr);
    return 2;
  }
  std::string command = argv[1];
  try {
    if (command == "help" || command == "--help" || command == "-h") {
      PrintUsage(std::cout);
      return 0;
    }
    if (command == "generate-corpus" || command == "generate") {
      GenerateOptions options;
      options.out_dir = GetOption(argc, argv, "--out", "artifacts/corpus/generated");
      options.seed = GetUIntOption(argc, argv, "--seed", options.seed);
      options.buildings = GetIntOption(argc, argv, "--buildings", options.buildings);
      options.regular_meters = GetIntOption(argc, argv, "--meters", options.regular_meters);
      options.days = GetIntOption(argc, argv, "--days", options.days);
      options.slots_per_day = GetIntOption(argc, argv, "--slots", options.slots_per_day);
      GenerateCorpus(options);
      std::cout << "generated corpus at " << options.out_dir << '\n';
      return 0;
    }
    if (command == "analyze") {
      std::string ledger_path = GetOption(argc, argv, "--ledger");
      if (ledger_path.empty()) {
        std::cerr << "error: --ledger is required\n";
        return 2;
      }
      Ledger ledger = ParseLedgerFile(ledger_path);
      AnalysisOptions options;
      options.levels = ParseLevels(GetOption(argc, argv, "--levels"));
      AnalysisReport report = AnalyzeLedger(ledger, options);
      std::string json = BuildReportJson(report);
      std::string output_path = GetOption(argc, argv, "--out");
      if (output_path.empty()) {
        std::cout << json;
      } else if (!WriteTextFile(output_path, json)) {
        std::cerr << "error: cannot write report: " << output_path << '\n';
        return 2;
      } else {
        std::cerr << "report: " << output_path
                  << " | levels=" << report.sweeps.size()
                  << " | conflicts=" << report.source_conflicts.size()
                  << " | merges=" << report.merges.size()
                  << " | boundaries=" << report.boundary_events.size()
                  << " | jumps=" << report.jumps.size()
                  << " | elapsed_ms=" << report.elapsed_ms
                  << " | rss_kib=" << report.peak_rss_kib << '\n';
      }
      return report.passed_internal_checks ? 0 : 3;
    }
    std::cerr << "error: unknown command: " << command << '\n';
    PrintUsage(std::cerr);
    return 2;
  } catch (const std::exception& error) {
    std::cerr << "error: " << error.what() << '\n';
    return 2;
  }
}
