#include "landscape/candidate_kernel.hpp"
#include "landscape/cli.hpp"
#include "landscape/model.hpp"

#include <chrono>
#include <fstream>
#include <iomanip>
#include <iostream>

using namespace landscape;
using namespace landscape::cli;

int main(int argc, char** argv) {
  try {
    const std::string points_path = option_value(argc, argv, "--points", "points.tsv");
    const std::string queries_path =
        option_value(argc, argv, "--queries", "queries.tsv");
    const std::string output_path = option_value(argc, argv, "--output", "kernel.tsv");
    const std::string stats_path = option_value(argc, argv, "--stats", "");

    const std::vector<PointFileRow> point_rows = read_points_tsv(points_path);
    std::vector<Point> points;
    points.reserve(point_rows.size());
    for (const PointFileRow& row : point_rows) {
      Point point;
      point.id = row.id;
      point.category = row.category;
      point.x_m = static_cast<double>(row.x_m);
      point.y_m = static_cast<double>(row.y_m);
      point.crown_dm = static_cast<double>(row.crown_dm);
      point.height_dm = static_cast<double>(row.height_dm);
      points.push_back(std::move(point));
    }

    const auto build_start = std::chrono::steady_clock::now();
    CandidateKernel kernel(std::move(points));
    const auto build_end = std::chrono::steady_clock::now();

    const std::vector<QueryFileRow> query_rows = read_queries_tsv(queries_path);
    std::ofstream output(output_path, std::ios::trunc);
    if (!output.good()) fail("cannot write kernel result: " + output_path);
    output << "# landscape-kernel-result-v1\n";
    output << "query_id\trank\tpoint_index\tpoint_id\tdistance_squared\n";
    output << std::setprecision(17);

    QueryResult reusable_result;
    uint64_t result_rows = 0;
    uint64_t evaluated = 0;
    const auto query_start = std::chrono::steady_clock::now();
    for (const QueryFileRow& row : query_rows) {
      int32_t category_id = -1;
      if (!row.category.empty()) {
        category_id = kernel.category_id(row.category);
        if (category_id < 0) category_id = 65535;
      }
      const Query query = query_from_file_row(row, category_id);
      kernel.query_into(query, reusable_result);
      evaluated += reusable_result.grid_points_evaluated;

      for (uint32_t rank = 0; rank < reusable_result.hits.size(); ++rank) {
        const Hit& hit = reusable_result.hits[rank];
        output << row.query_id << '\t' << rank << '\t' << hit.point_index << '\t'
               << kernel.point_id(hit.point_index) << '\t'
               << hit.distance_squared_m2 << '\n';
        ++result_rows;
      }
    }
    const auto query_end = std::chrono::steady_clock::now();

    std::cout << "kernel points=" << kernel.size()
              << " queries=" << query_rows.size()
              << " result_rows=" << result_rows
              << " grid_evaluations=" << evaluated
              << " cell_size_m=" << kernel.cell_size_m()
              << " grid_cells=" << kernel.grid_cell_count()
              << " -> " << output_path << '\n';

    if (!stats_path.empty()) {
      std::ofstream stats(stats_path, std::ios::trunc);
      if (!stats.good()) fail("cannot write stats: " + stats_path);
      const double build_ns =
          std::chrono::duration<double, std::nano>(build_end - build_start).count();
      const double query_ns =
          std::chrono::duration<double, std::nano>(query_end - query_start).count();
      stats << "{\n"
            << "  \"points\": " << kernel.size() << ",\n"
            << "  \"queries\": " << query_rows.size() << ",\n"
            << "  \"result_rows\": " << result_rows << ",\n"
            << "  \"build_ns\": " << build_ns << ",\n"
            << "  \"query_wall_ns\": " << query_ns << ",\n"
            << "  \"cell_size_m\": " << kernel.cell_size_m() << ",\n"
            << "  \"grid_cells\": " << kernel.grid_cell_count() << "\n}\n";
    }
    return 0;
  } catch (const std::exception& error) {
    fail(error.what());
  }
}
