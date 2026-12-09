#include "landscape/candidate_kernel.hpp"
#include "landscape/generator.hpp"
#include "landscape/model.hpp"
#include "landscape/reference.hpp"

#include <cstdint>
#include <iostream>
#include <string>
#include <unordered_map>
#include <vector>

using namespace landscape;

namespace {

int failures = 0;

void check(bool condition, const std::string& message) {
  if (!condition) {
    ++failures;
    std::cerr << "FAIL: " << message << '\n';
  }
}

std::vector<Point> to_points(const std::vector<PointFileRow>& rows) {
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

std::unordered_map<std::string, std::vector<uint32_t>> reference_index_groups(
    const ReferenceReport& report) {
  std::unordered_map<std::string, std::vector<uint32_t>> groups;
  for (const ResultRow& row : report.rows) groups[row.query_id].push_back(row.point_index);
  return groups;
}

int test_synthetic_total_order() {
  std::vector<PointFileRow> rows = {
      {"P2", "tree", 10, 0, 50, 100, "synthetic"},
      {"P1", "tree", 10, 0, 50, 100, "synthetic"},
      {"P0", "tree", 11, 0, 50, 100, "synthetic"},
      {"P3", "shrub", 10, 1, 20, 30, "synthetic"},
  };
  std::vector<QueryFileRow> queries = {
      {"Q1", "synthetic", "all", 0, "", 10, 0, 2, 10, "", false, false, 0, 0, false, false, 0, 0},
      {"Q2", "synthetic", "tree", 1, "", 10, 0, 2, 10, "tree", false, false, 0, 0, false, false, 0, 0},
      {"Q3", "synthetic", "crown", 2, "", 10, 0, 2, 10, "", true, true, 0, 40, false, false, 0, 0},
  };

  CandidateKernel kernel(to_points(rows));
  const ReferenceReport reference = run_brute_force_reference(rows, queries);
  const auto expected = reference_index_groups(reference);

  for (const QueryFileRow& row : queries) {
    int32_t category_id = -1;
    if (!row.category.empty()) category_id = kernel.category_id(row.category);
    Query query = query_from_file_row(row, category_id);
    QueryResult result;
    kernel.query_into(query, result);
    std::vector<uint32_t> actual;
    for (const Hit& hit : result.hits) actual.push_back(hit.point_index);
    const auto it = expected.find(row.query_id);
    check(it != expected.end() && actual == it->second,
          "synthetic mismatch for " + row.query_id);
  }

  Query query;
  query.x_m = 10;
  query.y_m = 0;
  query.radius_m = 2;
  query.limit = 10;
  std::vector<std::vector<uint32_t>> rounds;
  for (int round = 0; round < 10; ++round) {
    QueryResult result;
    kernel.query_into(query, result);
    std::vector<uint32_t> indices;
    for (const Hit& hit : result.hits) indices.push_back(hit.point_index);
    rounds.push_back(std::move(indices));
  }
  for (std::size_t round = 1; round < rounds.size(); ++round) {
    check(rounds[round] == rounds[0], "synthetic tie order changed in round");
  }
  const std::vector<uint32_t> expected_synthetic = {1, 0, 2, 3};
  if (rounds[0] != expected_synthetic) {
    std::cerr << "synthetic actual order:";
    for (uint32_t index : rounds[0]) std::cerr << ' ' << index;
    std::cerr << '\n';
  }
  check(rounds[0] == expected_synthetic,
        "expected distance then ID then index total order");
  return failures;
}

int test_generated_small_differential_and_determinism() {
  const ScaleSpec spec = scale_spec_by_name("small");
  GeneratedDataset first = generate_dataset(spec, 1000);
  GeneratedDataset second = generate_dataset(spec, 1000);
  check(first.points == second.points, "generator points not field-identical");
  check(first.correctness_queries == second.correctness_queries,
        "correctness queries not field-identical");
  check(first.latency_queries == second.latency_queries,
        "latency queries not field-identical");
  check(first.manifest_json == second.manifest_json, "manifest not reproducible");
  check(first.correctness_repeats.repeat_rate == 0.6, "repeat60 rate is not 0.6");
  check(first.correctness_repeats.repeat_calls == 600, "repeat60 count mismatch");

  CandidateKernel kernel(to_points(first.points));
  const ReferenceReport reference =
      run_brute_force_reference(first.points, first.correctness_queries);
  const auto expected = reference_index_groups(reference);

  uint64_t checked = 0;
  for (const QueryFileRow& row : first.correctness_queries) {
    int32_t category_id = -1;
    if (!row.category.empty()) {
      category_id = kernel.category_id(row.category);
      if (category_id < 0) category_id = 65535;
    }
    Query query = query_from_file_row(row, category_id);
    QueryResult result;
    kernel.query_into(query, result);
    std::vector<uint32_t> actual;
    actual.reserve(result.hits.size());
    for (const Hit& hit : result.hits) actual.push_back(hit.point_index);
    const auto it = expected.find(row.query_id);
    std::vector<uint32_t> expected_indices;
    if (it != expected.end()) expected_indices = it->second;
    if (actual != expected_indices) {
      std::cerr << "expected:";
      for (uint32_t index : expected_indices) std::cerr << ' ' << index;
      std::cerr << "\nactual:";
      for (uint32_t index : actual) std::cerr << ' ' << index;
      std::cerr << '\n';
      check(false, "generated differential mismatch at " + row.query_id +
                        " order=" + std::to_string(row.order));
      if (failures > 5) break;
    }
    ++checked;
  }
  std::cout << "generated small differential queries checked=" << checked << '\n';
  return failures;
}

}  // namespace

int main() {
  test_synthetic_total_order();
  test_generated_small_differential_and_determinism();
  if (failures == 0) {
    std::cout << "test_kernel: all checks passed\n";
    return 0;
  }
  std::cerr << "test_kernel: " << failures << " failure(s)\n";
  return 1;
}
