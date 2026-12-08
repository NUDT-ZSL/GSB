#pragma once

#include <string>
#include <vector>

#include "gsb/Json.h"
#include "gsb/Model.h"

namespace gsb {

struct FrameComparison {
    std::uint32_t sequence = 0;
    bool matched = true;
    std::vector<std::string> differences;
};

struct ComparisonReport {
    bool pass = false;
    std::uint32_t truth_frame_count = 0;
    std::uint32_t account_frame_count = 0;
    std::uint32_t truth_recoverable_count = 0;
    std::uint32_t account_recoverable_count = 0;
    std::uint32_t field_mismatch_frames = 0;
    std::uint32_t offset_mismatch_frames = 0;
    std::uint32_t flag_mismatch_count = 0;
    std::uint32_t header_field_mismatch_count = 0;
    std::uint32_t index_mismatch_frames = 0;
    std::uint32_t context_mismatch_frames = 0;
    std::uint32_t extension_mismatch_frames = 0;
    std::uint32_t content_hash_mismatch_frames = 0;
    std::uint32_t bit_offset_wrong_count = 0;
    std::uint32_t bit_fault_missing_count = 0;
    std::uint32_t bit_fault_extra_count = 0;
    std::uint32_t reexport_false_positive_count = 0;
    std::uint32_t reexport_false_negative_count = 0;
    std::uint32_t boundary_mismatch_count = 0;
    std::uint32_t boundary_missing_count = 0;
    std::uint32_t boundary_extra_count = 0;
    std::uint32_t good_frame_false_unavailable_count = 0;
    double recovered_ratio = 1.0;
    double good_frame_false_rate = 0.0;
    std::uint32_t allowed_good_false_count = 0;
    std::vector<FrameComparison> frame_comparisons;

    JsonValue toJson() const;
    std::string summaryLine() const;
};

ComparisonReport compareManifests(const TruthManifest& truth,
                                  const std::vector<FrameAccount>& accounts,
                                  const DecodeSummary* summary = nullptr);

std::string buildComparisonText(const TruthManifest& truth,
                                const std::vector<FrameAccount>& accounts,
                                const ComparisonReport& report);

}  // namespace gsb
