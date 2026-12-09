#include "landscape/cli.hpp"
#include "landscape/generator.hpp"
#include "landscape/model.hpp"

#include <fstream>
#include <iostream>

using namespace landscape;
using namespace landscape::cli;

int main(int argc, char** argv) {
  try {
    const std::string scale_name = option_value(argc, argv, "--scale", "xlarge");
    const std::string points_path = option_value(argc, argv, "--points", "points.tsv");
    const std::string queries_path = option_value(argc, argv, "--queries", "queries.tsv");
    const std::string latency_path =
        option_value(argc, argv, "--latency-queries", "latency.tsv");
    const std::string manifest_path =
        option_value(argc, argv, "--manifest", "manifest.json");
    const uint32_t latency_count =
        static_cast<uint32_t>(parse_int(option_value(argc, argv, "--latency-count", "50000"),
                                        50000));

    const ScaleSpec& spec = scale_spec_by_name(scale_name);
    GeneratedDataset dataset = generate_dataset(spec, latency_count);
    write_points_tsv(points_path, dataset.points);
    write_queries_tsv(queries_path, dataset.correctness_queries);
    write_queries_tsv(latency_path, dataset.latency_queries);
    std::ofstream manifest(manifest_path, std::ios::trunc);
    if (!manifest.good()) fail("cannot write manifest: " + manifest_path);
    manifest << dataset.manifest_json;

    std::cout << "generated scale=" << scale_name
              << " points=" << dataset.points.size()
              << " correctness_queries=" << dataset.correctness_queries.size()
              << " latency_queries=" << dataset.latency_queries.size()
              << " repeat_rate=" << dataset.correctness_repeats.repeat_rate
              << " -> " << points_path << ", " << queries_path << ", "
              << latency_path << ", " << manifest_path << '\n';
    return 0;
  } catch (const std::exception& error) {
    fail(error.what());
  }
}
