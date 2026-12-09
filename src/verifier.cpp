#include "landscape/verifier.hpp"

#include <algorithm>
#include <cstdio>
#include <fstream>
#include <sstream>
#include <unordered_map>
#include <vector>

namespace landscape {
namespace {

std::string json_escape(const std::string& value) {
  std::string out;
  out.reserve(value.size() + 8);
  for (char ch : value) {
    switch (ch) {
      case '"': out += "\\\""; break;
      case '\\': out += "\\\\"; break;
      case '\n': out += "\\n"; break;
      case '\r': out += "\\r"; break;
      case '\t': out += "\\t"; break;
      default:
        if (static_cast<unsigned char>(ch) < 0x20) {
          char buffer[8];
          std::snprintf(buffer, sizeof(buffer), "\\u%04x",
                        static_cast<unsigned char>(ch));
          out += buffer;
        } else {
          out.push_back(ch);
        }
    }
  }
  return out;
}

std::string uint_array_json(const std::vector<uint32_t>& values, std::size_t limit) {
  std::ostringstream out;
  out << '[';
  const std::size_t count = std::min(values.size(), limit);
  for (std::size_t i = 0; i < count; ++i) {
    if (i) out << ',';
    out << values[i];
  }
  if (values.size() > limit) out << ",...";
  out << ']';
  return out.str();
}

std::vector<uint32_t> ordered_indices(const std::vector<ResultRow>& rows) {
  std::vector<ResultRow> sorted = rows;
  std::sort(sorted.begin(), sorted.end(), [](const ResultRow& left, const ResultRow& right) {
    return left.rank < right.rank;
  });
  std::vector<uint32_t> indices;
  indices.reserve(sorted.size());
  for (const ResultRow& row : sorted) indices.push_back(row.point_index);
  return indices;
}

std::vector<uint32_t> sorted_unique(std::vector<uint32_t> values) {
  std::sort(values.begin(), values.end());
  values.erase(std::unique(values.begin(), values.end()), values.end());
  return values;
}

}  // namespace

std::string comparison_report_json(const ComparisonReport& report) {
  std::ostringstream out;
  out << "{\n"
      << "  \"ok\": " << (report.ok ? "true" : "false") << ",\n"
      << "  \"queries_checked\": " << report.queries_checked << ",\n"
      << "  \"result_rows_checked\": " << report.result_rows_checked << ",\n"
      << "  \"missing_entries\": " << report.missing_entries << ",\n"
      << "  \"extra_entries\": " << report.extra_entries << ",\n"
      << "  \"order_differences\": " << report.order_differences << ",\n"
      << "  \"malformed_groups\": " << report.malformed_groups << ",\n";
  if (!report.first_mismatch) {
    out << "  \"first_mismatch\": null\n}\n";
    return out.str();
  }

  const FirstMismatch& first = *report.first_mismatch;
  out << "  \"first_mismatch\": {\n"
      << "    \"query_order_1_based\": " << first.query_order + 1 << ",\n"
      << "    \"query_id\": \"" << json_escape(first.query_id) << "\",\n"
      << "    \"category\": \"" << json_escape(first.category) << "\",\n"
      << "    \"missing_count\": " << first.missing_count << ",\n"
      << "    \"extra_count\": " << first.extra_count << ",\n"
      << "    \"missing_indices\": " << uint_array_json(first.missing_indices, 32) << ",\n"
      << "    \"extra_indices\": " << uint_array_json(first.extra_indices, 32) << ",\n"
      << "    \"expected_indices\": " << uint_array_json(first.expected_indices, 32) << ",\n"
      << "    \"actual_indices\": " << uint_array_json(first.actual_indices, 32) << "\n"
      << "  }\n}\n";
  return out.str();
}

ComparisonReport compare_result_files(const std::string& queries_path,
                                      const std::string& reference_path,
                                      const std::string& candidate_path) {
  const std::vector<QueryFileRow> queries = read_queries_tsv(queries_path);
  const std::vector<ResultRow> reference_rows = read_result_tsv(reference_path);
  const std::vector<ResultRow> candidate_rows = read_result_tsv(candidate_path);

  std::unordered_map<std::string, std::vector<ResultRow>> reference_groups;
  std::unordered_map<std::string, std::vector<ResultRow>> candidate_groups;
  reference_groups.reserve(queries.size() * 2 + 1);
  candidate_groups.reserve(queries.size() * 2 + 1);
  for (const ResultRow& row : reference_rows) reference_groups[row.query_id].push_back(row);
  for (const ResultRow& row : candidate_rows) candidate_groups[row.query_id].push_back(row);

  ComparisonReport report;
  report.queries_checked = queries.size();
  report.result_rows_checked = reference_rows.size() + candidate_rows.size();

  for (int64_t order = 0; order < static_cast<int64_t>(queries.size()); ++order) {
    const QueryFileRow& query = queries[static_cast<size_t>(order)];
    const auto reference_found = reference_groups.find(query.query_id);
    const auto candidate_found = candidate_groups.find(query.query_id);
    const std::vector<ResultRow>* ref_rows = nullptr;
    const std::vector<ResultRow>* actual_rows = nullptr;
    if (reference_found != reference_groups.end()) ref_rows = &reference_found->second;
    if (candidate_found != candidate_groups.end()) actual_rows = &candidate_found->second;

    const std::vector<uint32_t> expected =
        ref_rows ? ordered_indices(*ref_rows) : std::vector<uint32_t>{};
    const std::vector<uint32_t> actual =
        actual_rows ? ordered_indices(*actual_rows) : std::vector<uint32_t>{};

    if (expected == actual) continue;

    const std::vector<uint32_t> expected_set = sorted_unique(expected);
    const std::vector<uint32_t> actual_set = sorted_unique(actual);
    std::vector<uint32_t> missing;
    std::vector<uint32_t> extra;
    std::set_difference(expected_set.begin(), expected_set.end(),
                        actual_set.begin(), actual_set.end(),
                        std::back_inserter(missing));
    std::set_difference(actual_set.begin(), actual_set.end(),
                        expected_set.begin(), expected_set.end(),
                        std::back_inserter(extra));

    report.missing_entries += missing.size();
    report.extra_entries += extra.size();
    if (missing.empty() && extra.empty()) {
      ++report.order_differences;
    }

    if (!report.first_mismatch) {
      FirstMismatch first;
      first.query_order = order;
      first.query_id = query.query_id;
      first.missing_count = missing.size();
      first.extra_count = extra.size();
      first.missing_indices = std::move(missing);
      first.extra_indices = std::move(extra);
      first.expected_indices = expected;
      first.actual_indices = actual;
      if (!first.missing_indices.empty()) {
        first.category = "missing";
      } else if (!first.extra_indices.empty()) {
        first.category = "extra";
      } else {
        first.category = "order";
      }
      report.first_mismatch = std::move(first);
    }
  }

  std::size_t known_query_ids = 0;
  for (const QueryFileRow& query : queries) {
    if (reference_groups.count(query.query_id) ||
        candidate_groups.count(query.query_id)) {
      ++known_query_ids;
    }
  }
  report.malformed_groups =
      static_cast<uint64_t>(reference_groups.size() + candidate_groups.size() -
                            known_query_ids * 2);

  report.ok = report.missing_entries == 0 && report.extra_entries == 0 &&
              report.order_differences == 0 && report.malformed_groups == 0;
  report.json = comparison_report_json(report);
  return report;
}

}  // namespace landscape
