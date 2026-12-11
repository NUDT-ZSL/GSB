#include <cmath>
#include <iostream>
#include <sstream>
#include <string>

#include "peak_review/output.hpp"
#include "peak_review/reviewer.hpp"
#include "peak_review/statistics.hpp"

namespace {

int failures = 0;

void check(bool condition, const std::string& message) {
  if (!condition) {
    ++failures;
    std::cerr << "FAIL: " << message << "\n";
  }
}

std::string make_ledger() {
  std::ostringstream out;
  for (int batch = 1; batch <= 3; ++batch) {
    for (int group = 1; group <= 4; ++group) {
      const double p = 0.2 + 0.15 * static_cast<double>(group);
      const int injections = (group == 4 && batch == 1) ? 1 : 5;
      for (int injection = 1; injection <= injections; ++injection) {
        const int id = (batch == 2 && group == 2) ? injection + 4 : injection;
        for (int scan = 1; scan <= 4; ++scan) {
          for (int peak = 1; peak <= 10; ++peak) {
            const int matched = peak <= static_cast<int>(p * 10.0 + 0.5) ? 1 : 0;
            const int arrival = (scan * 7 + peak * 3) % 11;
            out << batch << ' ' << group << ' ' << id << ' ' << scan << ' '
                << (100 + scan * 10 + peak) << ' ' << (1000 + peak * peak) << ' '
                << (1 + peak % 3) << ' ' << matched << ' ' << (120 + injection)
                << " 1 " << arrival << '\n';
          }
        }
      }
    }
  }
  // Deliberately repeat a group id and interleave arrival order.
  for (int scan = 1; scan <= 2; ++scan) {
    for (int peak = 1; peak <= 5; ++peak) {
      out << 3 << ' ' << 1 << ' ' << 1 << ' ' << scan << ' ' << (900 + peak) << ' '
          << (5000 + peak) << " 2 0 122 1 9999\n";
    }
  }
  return out.str();
}

}  // namespace

int main() {
  using namespace peak_review;

  const Interval w = clustered_proportion_interval(0.5, {0.5, 0.5, 0.5}, 300, 3, false, 0.0);
  check(w.low < 0.5 && w.high > 0.5, "interval must contain point");
  check(w.width <= 0.75, "all-same injections should not produce a huge interval");

  const std::string ledger = make_ledger();
  Reviewer reviewer;
  std::string error;
  check(reviewer.add_ledger_buffer(ledger.data(), ledger.size(), "test", &error), error);
  ReviewResult result = reviewer.finish();
  check(result.total_records > 0, "records parsed");
  check(result.total_groups == 12, "three batches times four groups");

  bool saw_single = false;
  bool saw_offset = false;
  for (const auto& batch : result.batches) {
    for (const auto& group : batch.groups) {
      if (batch.batch == 1 && group.group == 4) {
        saw_single = group.injection_count == 1 && group.decision == "reinject";
        check(group.valid_records > 0, "single injection still has a proportion");
      }
      if (batch.batch == 2 && group.group == 2) {
        saw_offset = group.bias.sequence_offset && group.bias.offset == 4;
      }
      check(group.interval.low <= group.proportion + 1e-12, "interval low");
      check(group.interval.high >= group.proportion - 1e-12, "interval high");
    }
  }
  check(saw_single, "single-injection group isolated and flagged");
  check(saw_offset, "sequence offset localized");

  const std::string json = to_json(result);
  check(json.find("gsb.peak-review.v1") != std::string::npos, "json schema");
  check(json.find("\"groups_over_deviation_limit\":0") != std::string::npos,
        "unexpected deviation summary");

  const std::string csv = to_csv(result);
  check(csv.find("batch_id,group_id") == 0, "csv header");

  if (failures) {
    std::cerr << failures << " test(s) failed\n";
    return 1;
  }
  std::cout << "all review tests passed\n";
  return 0;
}
