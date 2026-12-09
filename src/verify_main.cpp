#include "landscape/candidate_kernel.hpp"
#include "landscape/cli.hpp"
#include "landscape/model.hpp"
#include "landscape/verifier.hpp"

#include <fstream>
#include <iostream>
#include <string>
#include <vector>

using namespace landscape;
using namespace landscape::cli;

namespace {

std::vector<Point> load_kernel_points(const std::string& path) {
  const std::vector<PointFileRow> rows = read_points_tsv(path);
  std::vector<Point> points;
  points.reserve(rows.size());
  for (const PointFileRow& row : rows) {
    Point point;
    point.id = row.id;
    point.category = row.category;
    point.x_m = static_cast<double>(row.x_m);
    point.y_m = static_cast<double>(row.y_m);
    point.crown_dm = static_cast<double>(row.crown_dm);
    point.height_dm = static_cast<double>(row.height_dm);
    points.push_back(std::move(point));
  }
  return points;
}

int run_compare(int argc, char** argv) {
  const std::string queries_path = option_value(argc, argv, "--queries", "queries.tsv");
  const std::string reference_path =
      option_value(argc, argv, "--reference", "reference.tsv");
  const std::string candidate_path =
      option_value(argc, argv, "--candidate", "kernel.tsv");
  const std::string report_path = option_value(argc, argv, "--report", "diff.json");

  const ComparisonReport report =
      compare_result_files(queries_path, reference_path, candidate_path);
  std::ofstream report_file(report_path, std::ios::trunc);
  if (!report_file.good()) fail("cannot write report: " + report_path);
  report_file << report.json;

  std::cout << "compare ok=" << (report.ok ? "true" : "false")
            << " queries=" << report.queries_checked
            << " missing=" << report.missing_entries
            << " extra=" << report.extra_entries
            << " order_differences=" << report.order_differences
            << " report=" << report_path << '\n';
  if (report.first_mismatch) {
    const FirstMismatch& first = *report.first_mismatch;
    std::cerr << "first mismatch query_order_1_based=" << first.query_order + 1
              << " query_id=" << first.query_id << " category=" << first.category
              << " missing=" << first.missing_count
              << " extra=" << first.extra_count << '\n';
  }
  return report.ok ? 0 : 1;
}

int run_stability(int argc, char** argv) {
  const std::string points_path = option_value(argc, argv, "--points", "points.tsv");
  const std::string queries_path =
      option_value(argc, argv, "--queries", "queries.tsv");
  const std::string report_path =
      option_value(argc, argv, "--report", "stability.json");
  const uint32_t rounds =
      static_cast<uint32_t>(parse_int(option_value(argc, argv, "--rounds", "10"), 10));
  if (rounds < 2) fail("--rounds must be at least 2");

  CandidateKernel kernel(load_kernel_points(points_path));
  const std::vector<QueryFileRow> all_queries = read_queries_tsv(queries_path);
  std::vector<QueryFileRow> stable_rows;
  for (const QueryFileRow& row : all_queries) {
    if (row.group == "stability") stable_rows.push_back(row);
  }
  if (stable_rows.empty()) fail("no stability queries found");

  std::vector<Query> queries;
  queries.reserve(stable_rows.size());
  for (const QueryFileRow& row : stable_rows) {
    int32_t category_id = -1;
    if (!row.category.empty()) {
      category_id = kernel.category_id(row.category);
      if (category_id < 0) category_id = 65535;
    }
    queries.push_back(query_from_file_row(row, category_id));
  }

  QueryResult result;
  std::vector<std::vector<uint32_t>> baseline(queries.size());
  for (size_t i = 0; i < queries.size(); ++i) {
    kernel.query_into(queries[i], result);
    baseline[i].reserve(result.hits.size());
    for (const Hit& hit : result.hits) baseline[i].push_back(hit.point_index);
  }

  uint64_t mismatches = 0;
  int first_round = -1;
  std::string first_query_id;
  std::vector<uint32_t> first_expected;
  std::vector<uint32_t> first_actual;

  for (uint32_t round = 1; round < rounds && mismatches == 0; ++round) {
    for (size_t i = 0; i < queries.size(); ++i) {
      kernel.query_into(queries[i], result);
      std::vector<uint32_t> actual;
      actual.reserve(result.hits.size());
      for (const Hit& hit : result.hits) actual.push_back(hit.point_index);
      if (actual != baseline[i]) {
        mismatches = 1;
        first_round = static_cast<int>(round + 1);
        first_query_id = stable_rows[i].query_id;
        first_expected = baseline[i];
        first_actual = std::move(actual);
        break;
      }
    }
  }

  std::ofstream report(report_path, std::ios::trunc);
  if (!report.good()) fail("cannot write stability report: " + report_path);
  report << "{\n"
         << "  \"ok\": " << (mismatches == 0 ? "true" : "false") << ",\n"
         << "  \"rounds\": " << rounds << ",\n"
         << "  \"stable_queries\": " << queries.size() << ",\n"
         << "  \"calls\": " << static_cast<uint64_t>(rounds) * queries.size() << ",\n"
         << "  \"mismatches\": " << mismatches << ",\n";
  if (mismatches == 0) {
    report << "  \"first_mismatch\": null\n}\n";
  } else {
    report << "  \"first_mismatch\": {\n"
           << "    \"round\": " << first_round << ",\n"
           << "    \"query_id\": \"" << first_query_id << "\"\n"
           << "    \"expected_indices\": [\n";
    for (size_t i = 0; i < first_expected.size(); ++i) {
      if (i) report << ',';
      if (i % 16 == 0) report << "\n      ";
      report << first_expected[i];
    }
    report << "\n    ],\n    \"actual_indices\": [\n";
    for (size_t i = 0; i < first_actual.size(); ++i) {
      if (i) report << ',';
      if (i % 16 == 0) report << "\n      ";
      report << first_actual[i];
    }
    report << "\n    ]\n  }\n}\n";
  }

  std::cout << "stability rounds=" << rounds << " queries=" << queries.size()
            << " mismatches=" << mismatches << " report=" << report_path << '\n';
  return mismatches == 0 ? 0 : 1;
}

}  // namespace

int main(int argc, char** argv) {
  try {
    const std::string command = argc > 1 ? argv[1] : "compare";
    if (command == "compare") return run_compare(argc, argv);
    if (command == "stability") return run_stability(argc, argv);
    fail("unknown verify command: " + command);
  } catch (const std::exception& error) {
    fail(error.what());
  }
}
