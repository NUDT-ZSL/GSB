#pragma once

#include "ivk/model.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace ivk {

struct OutputPaths {
    std::string interval_results = "interval_results.jsonl";
    std::string coverage = "coverage.jsonl";
    std::string gaps = "gaps.jsonl";
    std::string summary = "summary.json";
    std::string mismatches = "mismatches.jsonl";
};

void write_interval_results_jsonl(const std::string& path,
                                  const BatchResult& result,
                                  const std::vector<SampleRecord>& samples);
void write_coverage_jsonl(const std::string& path, const BatchResult& result);
void write_gaps_jsonl(const std::string& path, const BatchResult& result);
void write_summary_json(const std::string& path,
                        const BatchResult& result,
                        const OutputPaths& paths,
                        std::int64_t elapsed_ns);

}  // namespace ivk
