#ifndef GS_REPORT_HPP
#define GS_REPORT_HPP

#include "kernel.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace gsk {

struct ComparisonResult {
    u64 diff_queries = 0;
    u64 weighted_bias_entries = 0;
    u64 missing_expected = 0;
    u64 extra_expected = 0;
    std::vector<std::string> rerun_batches;
};

void write_result_files(const SuffixIndex& index, const QueryBatch& batch,
                        const RunResult& result, const std::string& output_dir);

ComparisonResult compare_expected_file(const std::string& expected_path,
                                       const QueryBatch& batch,
                                       const RunResult& result,
                                       const std::string& output_dir);

std::vector<std::size_t> sorted_group_order(const QueryBatch& batch);
std::string group_batches_display(const QueryGroup& group);

} // namespace gsk

#endif
