#pragma once

#include "landscape/model.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace landscape {

struct ScaleSpec {
  std::string name;
  uint32_t point_count;
  uint64_t seed;
  int domain_m;
};

struct RepeatDistribution {
  uint64_t calls = 0;
  uint64_t unique_queries = 0;
  uint64_t repeat_calls = 0;
  double repeat_rate = 0.0;
  uint64_t max_multiplicity = 0;
  std::vector<uint64_t> multiplicity_histogram;
  std::string description;
};

struct GeneratedDataset {
  std::vector<PointFileRow> points;
  std::vector<QueryFileRow> correctness_queries;
  std::vector<QueryFileRow> latency_queries;
  RepeatDistribution correctness_repeats;
  RepeatDistribution latency_repeats;
  std::string manifest_json;
};

std::vector<ScaleSpec> scale_specs();
const ScaleSpec& scale_spec_by_name(const std::string& name);

// Deterministic: the same ScaleSpec always produces field-identical rows.
GeneratedDataset generate_dataset(const ScaleSpec& spec,
                                  uint32_t latency_count = 50000);

// Builds the 50,000-call high-frequency sequence with a fixed repeat mix.
std::vector<QueryFileRow> generate_latency_queries(const ScaleSpec& spec,
                                                    uint32_t count = 50000);

std::string repeat_distribution_json(const RepeatDistribution& distribution);

}  // namespace landscape
