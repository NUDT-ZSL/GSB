#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <unordered_map>
#include <vector>

namespace peak_review {

using i64 = std::int64_t;
using u64 = std::uint64_t;

struct LedgerRow {
  i64 batch = 0;
  i64 group = 0;
  i64 injection = 0;
  i64 scan = 0;
  i64 position = 0;
  i64 intensity = 0;
  i64 window = 0;
  i64 match = 0;
  i64 duration = 0;
  i64 complete = 1;
  i64 arrival = 0;
  i64 line_no = 0;
};

struct ExtremeSample {
  i64 batch = 0;
  i64 group = 0;
  i64 injection = 0;
  i64 scan = 0;
  i64 position = 0;
  i64 intensity = 0;
  i64 window = 0;
  i64 match = 0;
  i64 arrival = 0;
  i64 line_no = 0;
  double zscore = 0.0;
  bool retained = true;
};

struct MaintenanceEvent {
  i64 batch = -1;
  i64 kind = 0;
  i64 date = 0;
  std::string raw;
};

struct InjectionAgg {
  i64 id = 0;
  u64 records = 0;
  u64 matched = 0;
  u64 incomplete = 0;
  u64 missing_complete = 0;
  u64 duration_sum = 0;
  u64 duration_count = 0;
  i64 scan_min = 0;
  i64 scan_max = -1;

  void add_scan(i64 scan) {
    if (scan_max < scan_min) {
      scan_min = scan;
      scan_max = scan;
    } else {
      if (scan < scan_min) scan_min = scan;
      if (scan > scan_max) scan_max = scan;
    }
  }

  i64 scan_span() const {
    if (scan_max < scan_min) return 0;
    return scan_max - scan_min + 1;
  }
};

struct GroupAgg {
  i64 batch = 0;
  i64 group = 0;
  u64 records = 0;
  u64 valid = 0;
  u64 matched = 0;
  u64 incomplete = 0;
  u64 missing_complete = 0;
  u64 out_of_order_rows = 0;
  u64 zero_or_negative_intensity = 0;
  u64 max_intensity = 0;
  double intensity_sum = 0.0;
  double intensity_sumsq = 0.0;
  u64 intensity_count = 0;
  u64 last_arrival = 0;
  bool have_arrival = false;
  std::unordered_map<i64, InjectionAgg> injections;
  std::vector<ExtremeSample> top_intensities;
  std::vector<ExtremeSample> bottom_intensities;
};

struct BatchAgg {
  i64 batch = 0;
  u64 records = 0;
  u64 incomplete = 0;
  u64 out_of_order_rows = 0;
  std::unordered_map<i64, GroupAgg> groups;
  std::vector<MaintenanceEvent> events;
};

struct FactValue {
  bool present = false;
  double proportion = 0.0;
  i64 injections = -1;
};

struct ParseStats {
  u64 lines = 0;
  u64 ledger_rows = 0;
  u64 skipped_lines = 0;
  u64 malformed_lines = 0;
  u64 event_lines = 0;
  u64 total_bytes = 0;
  std::vector<std::string> warnings;
};

}  // namespace peak_review
