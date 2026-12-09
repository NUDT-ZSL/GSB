#include <iostream>
#include <string>

#include "acoustic/diagnostic.hpp"

namespace {

std::string optionValue(int argc, char** argv, const std::string& name,
                        const std::string& fallback) {
  for (int i = 1; i + 1 < argc; ++i) {
    if (name == argv[i]) return argv[i + 1];
  }
  return fallback;
}

double optionDouble(int argc, char** argv, const std::string& name, double fallback) {
  std::string value = optionValue(argc, argv, name, "");
  if (value.empty()) return fallback;
  try {
    return std::stod(value);
  } catch (...) {
    return fallback;
  }
}

}  // namespace

int main(int argc, char** argv) {
  if (argc == 2 && (std::string(argv[1]) == "--help" || std::string(argv[1]) == "-h")) {
    std::cout << "Usage: acoustic_diagnose --reports reports.csv --schemes schemes.csv "
                 "--catalog catalog.csv --weights weights.csv --out result.json "
                 "[--delay-threshold-ms 20000] [--drift-min-gain 24]\n";
    return 0;
  }
  try {
    acoustic::DiagnosticConfig config;
    config.reports_path = optionValue(argc, argv, "--reports", "reports.csv");
    config.schemes_path = optionValue(argc, argv, "--schemes", "schemes.csv");
    config.catalog_path = optionValue(argc, argv, "--catalog", "catalog.csv");
    config.weights_path = optionValue(argc, argv, "--weights", "weights.csv");
    config.output_path = optionValue(argc, argv, "--out", "diagnostic_result.json");
    config.delay_threshold_ms = optionDouble(argc, argv, "--delay-threshold-ms",
                                             config.delay_threshold_ms);
    config.drift_min_effect = optionDouble(argc, argv, "--drift-min-effect",
                                            config.drift_min_effect);
    config.drift_min_gain = optionDouble(argc, argv, "--drift-min-gain",
                                         config.drift_min_gain);
    config.slice_drift_min_effect = optionDouble(argc, argv, "--slice-drift-min-effect",
                                                 config.slice_drift_min_effect);
    config.slice_drift_min_gain = optionDouble(argc, argv, "--slice-drift-min-gain",
                                               config.slice_drift_min_gain);
    acoustic::DiagnosticResult result = acoustic::analyzeDiagnostic(config);
    int write_status = acoustic::writeDiagnosticJson(config.output_path, result);
    if (write_status != 0) {
      std::cerr << "failed to write result: " << config.output_path << '\n';
      return write_status;
    }
    std::cout << "diagnostic_ok out=" << config.output_path
              << " rows=" << result.runtime.input_rows
              << " cells=" << result.runtime.cell_count
              << " events=" << result.drift_events.size()
              << " recollect=" << result.recollect_list.size()
              << " rss_kb=" << result.runtime.peak_rss_kb << '\n';
    return 0;
  } catch (const std::exception& error) {
    std::cerr << "acoustic_diagnose failed: " << error.what() << '\n';
    return 1;
  }
}
