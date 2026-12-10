#include "energyledger/model.hpp"

#include <cmath>
#include <ctime>
#include <filesystem>
#include <iostream>
#include <limits>
#include <set>
#include <string>

using namespace energyledger;
namespace fs = std::filesystem;

namespace {

int g_failures = 0;
int g_checks = 0;

void Check(bool condition, const std::string& message) {
  ++g_checks;
  if (!condition) {
    ++g_failures;
    std::cerr << "FAIL: " << message << '\n';
  }
}

void TestDecimalExactArithmetic() {
  Decimal left = ParseDecimal("1200.250");
  Decimal base = ParseDecimal("1200");
  Decimal delta = DecimalSubtract(left, base);
  Decimal energy = DecimalMultiply(delta, ParseDecimal("4"));
  Check(DecimalEquals(delta, ParseDecimal("0.250")), "decimal subtraction scale");
  Check(DecimalEquals(energy, ParseDecimal("1.000")), "decimal multiplication exact value");
  Check(DecimalCompare(ParseDecimal("10"), ParseDecimal("9.99")) > 0, "decimal compare");
  Check(!ParseDecimal("nan").finite, "nan marked non-finite");
}

void TestGeneratedCorpusAnalysis() {
  fs::path directory = fs::temp_directory_path() /
                       ("energyledger_core_test_" + std::to_string(std::time(nullptr)));
  GenerateOptions generation;
  generation.out_dir = directory.string();
  generation.seed = 20261211;
  GenerateCorpus(generation);

  Ledger ledger = ParseLedgerFile((directory / "ledger.txt").string());
  AnalysisReport report = AnalyzeLedger(ledger, AnalysisOptions{});

  Check(report.reading_count > 15000, "standard corpus has hundreds of periods per meter");
  Check(report.canonical_meter_count >= 50, "standard corpus has dozens of meters");
  Check(report.recompute_mismatches == 0, "clean period recomputation matches recorded values");
  Check(report.source_conflicts.size() >= 20, "mixed-source inconsistent periods detected");
  Check(report.merges.size() == 5, "five duplicate meter groups merged");
  Check(report.metrics.count("duplicate_merge_consistency") > 0 &&
            report.metrics.at("duplicate_merge_consistency") >= 0.90,
        "duplicate merge consistency above 0.90");

  std::set<std::string> boundary_types;
  for (const BoundaryEvent& event : report.boundary_events) {
    boundary_types.insert(event.type);
    Check(event.finite && std::isfinite(event.contribution_kwh), "boundary contribution finite");
  }
  Check(boundary_types.count("CONSTANT_READING") > 0, "constant reading handled");
  Check(boundary_types.count("ROLLBACK_REPAIRED") > 0, "rollback handled");
  Check(boundary_types.count("MISSING_SEGMENT") > 0, "missing segment handled");
  Check(boundary_types.count("SINGLE_POINT") > 0, "single-point meter handled");

  Check(report.sweeps.size() == 6, "six error levels executed");
  double minimum_gap = std::numeric_limits<double>::infinity();
  double maximum_gap = 0.0;
  for (const SweepResult& sweep : report.sweeps) {
    double sum = 0.0;
    bool finite = true;
    for (const auto& [category, share] : sweep.shares) {
      sum += share;
      finite = finite && std::isfinite(share);
      auto energy = sweep.energies_kwh.find(category);
      finite = finite && energy != sweep.energies_kwh.end() && std::isfinite(energy->second);
    }
    Check(std::abs(sum - 1.0) < 1e-10, "category shares sum to 100%");
    Check(finite, "all sweep outputs finite");
    Check(sweep.max_deviation_pp <= 1.5 + 1e-9, "calibration deviation within 1.5 pp");
    Check(sweep.top_category == "AC", "highest-share category remains AC");
    minimum_gap = std::min(minimum_gap, sweep.ac_light_gap_pp);
    maximum_gap = std::max(maximum_gap, sweep.ac_light_gap_pp);
  }
  Check(maximum_gap >= 0.5 * minimum_gap, "AC-LIGHT discrimination retained");
  Check(report.monotonic_transition_ratio >= 0.70, "monotonic transition ratio at least 70%");
  Check(report.unexplained_jump_count == 0, "no unexplained final jumps");
  Check(report.nonfinite_output_count == 0, "no non-finite aggregate output");
  Check(report.undeclared_deleted_meter_count == 0, "no undeclared deleted meters");
  Check(report.passed_internal_checks, "internal report checks pass");

  bool jump_location_listed = false;
  for (const FollowupItem& item : report.followups) {
    if (item.meter_id.find("POWER-JUMP") != std::string::npos &&
        item.period_start == "D060-P1" && item.period_end == "D062-P4") {
      jump_location_listed = true;
    }
  }
  Check(jump_location_listed, "jump meter and period range appear in follow-up list");

  fs::remove_all(directory);
}

}  // namespace

int main() {
  TestDecimalExactArithmetic();
  TestGeneratedCorpusAnalysis();
  std::cout << "energy_core tests: " << g_checks - g_failures << "/" << g_checks
            << " checks passed\n";
  if (g_failures != 0) {
    std::cerr << g_failures << " checks failed\n";
    return 1;
  }
  return 0;
}
