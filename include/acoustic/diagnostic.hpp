#pragma once

#include <string>

#include "acoustic/types.hpp"
#include "acoustic/json.hpp"

namespace acoustic {

struct DiagnosticConfig {
  std::string reports_path;
  std::string schemes_path;
  std::string catalog_path;
  std::string weights_path;
  std::string output_path;
  double delay_threshold_ms = 20000.0;
  double drift_min_effect = 0.010;
  double drift_min_gain = 24.0;
  double slice_drift_min_effect = 0.006;
  double slice_drift_min_gain = 8.0;
};

DiagnosticResult analyzeDiagnostic(const DiagnosticConfig& config);
Json resultToJson(const DiagnosticResult& result);
int writeDiagnosticJson(const std::string& path, const DiagnosticResult& result);

}  // namespace acoustic
