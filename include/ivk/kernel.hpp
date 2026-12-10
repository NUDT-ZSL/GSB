#pragma once

#include "ivk/model.hpp"

#include <vector>

namespace ivk {

BatchResult process_batch(const std::vector<SampleRecord>& samples,
                          const std::vector<IntervalDeclaration>& intervals,
                          const std::vector<ViewSpec>& views);

BatchResult process_batch_parallel(
    const std::vector<SampleRecord>& samples,
    const std::vector<IntervalDeclaration>& intervals,
    const std::vector<ViewSpec>& views,
    unsigned thread_count);

std::string render_mismatch_jsonl(const ReconcileMismatch& mismatch);

}  // namespace ivk
