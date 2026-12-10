#pragma once

#include <cstdint>
#include <stdexcept>
#include <string>
#include <vector>

namespace ivk {

class FormatError : public std::runtime_error {
public:
    explicit FormatError(const std::string& message) : std::runtime_error(message) {}
};

struct SampleRecord {
    std::string sample_id;
    std::string group_label;
    std::vector<std::string> labels;
    std::vector<std::int64_t> positions;
    std::vector<std::int64_t> depths;
};

struct IntervalDeclaration {
    std::size_t row_index = 0;
    std::string declaration_uid;
    std::string interval_id;
    std::int64_t start = 0;
    std::int64_t end = 0;
    std::vector<std::string> target_labels;
};

enum class ViewKind {
    CoordinateMembership,
    DepthAtLeast,
};

struct ViewSpec {
    std::string name;
    ViewKind kind = ViewKind::CoordinateMembership;
    std::int64_t min_depth = 0;
};

struct CoverageLedger {
    std::uint64_t selected_samples = 0;
    std::uint64_t covered_sites = 0;
    std::uint64_t depth_sum = 0;
    double mean_depth = 0.0;
};

struct GapCandidate {
    std::uint32_t sample_index = 0;
    std::string sample_id;
    std::string group_label;
    std::vector<std::string> matched_labels;
    bool inside_interval = false;
    bool selected_in_view = false;
    std::uint64_t overlapping_sites = 0;
    std::int64_t best_depth = 0;
    std::string recommendation;
};

struct GapReport {
    std::string view_name;
    ViewKind view_kind = ViewKind::CoordinateMembership;
    std::int64_t min_depth = 0;
    bool fulfilled = true;
    std::vector<std::string> missing_labels;
    std::uint64_t gap_sample_count = 0;
    std::vector<GapCandidate> candidates;
};

struct IntervalResult {
    const IntervalDeclaration* declaration = nullptr;
    std::vector<std::vector<std::uint32_t>> selected_indices;
    std::vector<std::vector<std::uint8_t>> packed_masks;
    std::vector<CoverageLedger> coverage;
    std::vector<GapReport> gaps;
};

struct BatchResult {
    std::size_t sample_count = 0;
    std::vector<ViewSpec> views;
    std::vector<IntervalResult> intervals;
    std::uint64_t endpoint_contacts = 0;
    std::uint64_t duplicate_declaration_rows = 0;
};

struct ReconcileMismatch {
    std::string kind;
    std::size_t declaration_index = 0;
    std::string declaration_uid;
    std::string interval_id;
    std::string view;
    std::string sample_id;
    std::string expected;
    std::string actual;
    std::int64_t position = -1;
};

}  // namespace ivk
