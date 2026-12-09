#include "landscape/cli.hpp"
#include "landscape/model.hpp"
#include "landscape/reference.hpp"

#include <iostream>

using namespace landscape;
using namespace landscape::cli;

int main(int argc, char** argv) {
  try {
    const std::string points_path = option_value(argc, argv, "--points", "points.tsv");
    const std::string queries_path =
        option_value(argc, argv, "--queries", "queries.tsv");
    const std::string output_path = option_value(argc, argv, "--output", "reference.tsv");

    const std::vector<PointFileRow> points = read_points_tsv(points_path);
    const std::vector<QueryFileRow> queries = read_queries_tsv(queries_path);
    const ReferenceReport report = run_brute_force_reference(points, queries);
    write_result_tsv(output_path, report.rows);

    std::cout << "reference points=" << points.size()
              << " queries=" << queries.size()
              << " point_scans=" << report.point_scans
              << " radius_matches=" << report.radius_matches
              << " result_rows=" << report.rows.size()
              << " -> " << output_path << '\n';
    return 0;
  } catch (const std::exception& error) {
    fail(error.what());
  }
}
