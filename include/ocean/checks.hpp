#pragma once

#include "ocean/attribution.hpp"

#include <cstdint>
#include <string>

namespace ocean {

int runPendingCheck(const std::string& input_path, ChunkMode mode, uint64_t seed,
                    const std::string& report_path);

int runEdgeCheck(const std::string& root_dir, const std::string& report_path);

int runBench(const std::string& input_path, const std::string& tier,
             const std::string& output_path, uint64_t repeat_count, uint64_t seed);

}  // namespace ocean
