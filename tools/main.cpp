#include <chrono>
#include <cstdint>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <string>
#include <vector>

#include "diagnostics.h"
#include "evidence.h"
#include "ingest.h"
#include "kernel.h"
#include "types.h"

namespace {

void printUsage() {
  std::cerr
      << "usage:\n"
      << "  rbd_diag run --shards f1 [f2 ...] [--scale COEF] "
         "[--evidence PATH] [--run-id N]\n"
      << "  rbd_diag read-evidence PATH\n";
}

void printReport(const rbd::DiagnosticReport& report) {
  std::cout << std::setprecision(9);
  std::cout << "GLOBAL_VERDICT " << rbd::verdictName(report.global_verdict)
            << '\n'
            << "GLOBAL_BASIS " << report.global_rationale << '\n';
  for (const auto& kv : report.bands) {
    const rbd::BandReport& band = kv.second;
    std::cout << "BAND " << band.band_config << " verdict="
              << rbd::verdictName(band.verdict)
              << " baseline=" << band.baseline_ratio
              << " oob=" << band.oob_count
              << " first_divergence="
              << (band.first_divergence.empty() ? "-"
                                                : band.first_divergence)
              << '\n'
              << "  BASIS " << band.rationale << '\n';
    for (const auto& e : band.experiments) {
      std::cout << "  EXP " << e.experiment_id
                << " blocks=" << e.block_count
                << " ratio=" << e.ratio_estimate
                << " weight=" << e.total_weight
                << " oob=" << (e.out_of_bounds ? 1 : 0)
                << " reason=" << rbd::reasonName(e.reason)
                << " drift=" << e.drift
                << " interval=[" << e.drift_lo << ',' << e.drift_hi << "]"
                << '\n';
    }
  }
}

int runMode(int argc, char** argv) {
  std::vector<std::string> shards;
  std::string evidence_path;
  double scale = 1.0;
  std::uint64_t run_id = 1;
  for (int i = 2; i < argc; ++i) {
    std::string arg = argv[i];
    if (arg == "--shards") {
      while (i + 1 < argc && argv[i + 1][0] != '-') {
        shards.emplace_back(argv[++i]);
      }
    } else if (arg == "--scale") {
      scale = std::stod(argv[++i]);
    } else if (arg == "--evidence") {
      evidence_path = argv[++i];
    } else if (arg == "--run-id") {
      run_id = std::stoull(argv[++i]);
    } else {
      std::cerr << "unknown argument: " << arg << '\n';
      printUsage();
      return 2;
    }
  }
  if (shards.empty()) {
    printUsage();
    return 2;
  }

  auto start = std::chrono::steady_clock::now();
  auto records = rbd::readAndCanonicalize(shards);
  if (scale != 1.0) {
    records = rbd::scaleWeights(records, scale);
  }
  rbd::DiagnosticsConfig cfg;
  auto report = rbd::runDiagnostics(records, cfg);

  if (!evidence_path.empty()) {
    rbd::EvidenceStore store(cfg.max_entries_per_experiment);
    std::ifstream existing(evidence_path);
    if (existing.good()) {
      existing.close();
      store = rbd::EvidenceStore::readFrom(
          evidence_path, cfg.max_entries_per_experiment);
    }
    store.appendRun(run_id, report);
    store.writeTo(evidence_path);
  }
  auto end = std::chrono::steady_clock::now();
  double seconds =
      std::chrono::duration<double>(end - start).count();

  printReport(report);
  std::cout << "ELAPSED_SECONDS " << std::setprecision(6) << seconds
            << '\n';
  return 0;
}

int readEvidenceMode(const std::string& path) {
  auto store = rbd::EvidenceStore::readFrom(path);
  std::cout << "EVIDENCE_EXPERIMENTS " << store.experimentCount()
            << " ENTRIES " << store.totalEntries() << '\n';
  return 0;
}

}  // namespace

int main(int argc, char** argv) {
  if (argc < 2) {
    printUsage();
    return 2;
  }
  std::string mode = argv[1];
  try {
    if (mode == "run") {
      return runMode(argc, argv);
    }
    if (mode == "read-evidence" && argc == 3) {
      return readEvidenceMode(argv[2]);
    }
    printUsage();
    return 2;
  } catch (const std::exception& ex) {
    std::cerr << "error: " << ex.what() << '\n';
    return 1;
  }
}
