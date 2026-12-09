#pragma once

#include "landscape/model.hpp"

#include <cstdint>
#include <optional>
#include <string>
#include <vector>

namespace landscape {

struct FirstMismatch {
  int64_t query_order = -1;
  std::string query_id;
  std::string category;  // missing | extra | order
  uint64_t missing_count = 0;
  uint64_t extra_count = 0;
  std::vector<uint32_t> missing_indices;
  std::vector<uint32_t> extra_indices;
  std::vector<uint32_t> expected_indices;
  std::vector<uint32_t> actual_indices;
};

struct ComparisonReport {
  bool ok = false;
  uint64_t queries_checked = 0;
  uint64_t result_rows_checked = 0;
  uint64_t missing_entries = 0;
  uint64_t extra_entries = 0;
  uint64_t order_differences = 0;
  uint64_t malformed_groups = 0;
  std::optional<FirstMismatch> first_mismatch;
  std::string json;
};

ComparisonReport compare_result_files(const std::string& queries_path,
                                      const std::string& reference_path,
                                      const std::string& candidate_path);

std::string comparison_report_json(const ComparisonReport& report);

}  // namespace landscape
