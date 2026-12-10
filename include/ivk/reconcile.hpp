#pragma once

#include "ivk/model.hpp"

#include <string>
#include <vector>

namespace ivk {

struct ReconcileOptions {
    std::string selection_reference_path;
    std::string coverage_reference_path;
    std::string mismatch_output_path;
    bool normalize_sample_identifiers = false;
    double coverage_relative_tolerance = 1e-9;
};

struct ReconcileReport {
    std::size_t mismatch_count = 0;
    bool ok = true;
};

ReconcileReport reconcile_against_reference(
    const BatchResult& result,
    const std::vector<SampleRecord>& samples,
    const ReconcileOptions& options);

}  // namespace ivk
