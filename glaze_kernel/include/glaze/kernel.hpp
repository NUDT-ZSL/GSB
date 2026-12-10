#ifndef GLAZE_KERNEL_HPP
#define GLAZE_KERNEL_HPP

#include <array>
#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace glaze {

using u32 = std::uint32_t;
using u64 = std::uint64_t;
using u16 = std::uint16_t;
using u128 = unsigned __int128;

inline constexpr u32 kInvalidIndex = UINT32_MAX;
inline constexpr u32 kDefaultCutoff = 4;
inline constexpr const char* kPolicyName = "lexicographic_prefix_gap_v1";

struct Options {
    u32 cutoff = kDefaultCutoff;
    bool collect_observations = false;
};

struct Reduction {
    u128 sum = 0;
    u32 min_code = UINT32_MAX;
    u32 max_code = 0;
    u32 length = 0;
    u32 distinct_codes = 0;
    u32 duplicate_excess = 0;
    u32 duplicate_value_count = 0;
};

struct CodeState {
    bool ended = false;
    u32 code = 0;
};

struct BatchConflict {
    bool present = false;
    u32 position = 0;
    u32 ordinal = 0;
    std::string kind;
    CodeState batch_state;
    CodeState anchor_state;
    u64 anchor_batch_id = 0;
};

struct BatchAccount {
    u64 batch_id = 0;
    u32 sort_position = 0;
    u32 group_index = 0;
    u32 group_lcp = 0;
    Reduction reduction;
    std::array<u32, 4> prefix4{};
    u32 prefix4_len = 0;
    u32 anchor_lcp = 0;
    BatchConflict conflict;

    u32 input_index = 0;
    u64 code_offset = 0;
    u32 trie_node = 0;
    u32 group_conflict_position = kInvalidIndex;
    CodeState group_conflict_state;
};

struct ConflictSide {
    bool ended = false;
    u32 code = 0;
    std::vector<u64> batch_ids;
};

struct GroupConflict {
    bool present = false;
    u32 position = 0;
    u32 ordinal = 0;
    std::vector<ConflictSide> sides;
    std::vector<u64> involved_batch_ids;
};

struct GroupAccount {
    u32 index = 0;
    std::string group_id;
    u32 lcp = 0;
    u32 batch_count = 0;
    std::vector<u64> batch_ids;
    std::vector<u32> batch_indices;
    std::vector<u32> common_prefix;
    Reduction reduction;
    u64 duplicate_excess = 0;
    u32 length_min = 0;
    u32 length_max = 0;
    u64 length_sum = 0;
    u32 exact_sequence_count = 0;
    u32 duplicate_sequence_extra = 0;
    GroupConflict conflict;
};

struct Summary {
    std::string policy = kPolicyName;
    u32 cutoff = kDefaultCutoff;
    u64 batch_count = 0;
    u64 group_count = 0;
    u64 total_codes = 0;
    u64 batch_conflict_count = 0;
    u64 group_conflict_count = 0;
    u64 duplicate_sequence_extra = 0;
};

struct BatchObservation {
    u64 batch_id = 0;
    u32 length = 0;
    u64 processing_elapsed_ns = 0;
    u64 rss_kib_after_batch = 0;
};

struct AnalysisResult {
    std::vector<std::string> input_paths;
    std::vector<BatchAccount> batches;
    std::vector<GroupAccount> groups;
    std::vector<BatchObservation> observations;
    Summary summary;
};

struct InputBatch {
    u64 batch_id = 0;
    std::vector<u32> codes;
};

std::string format_u128(u128 value);
std::string batch_label(u64 batch_id);
std::string group_label(u32 group_index);

AnalysisResult analyze_paths(const std::vector<std::string>& paths,
                             const Options& options = Options{});

AnalysisResult analyze_batches(std::vector<InputBatch> batches,
                               const Options& options = Options{});

double monotonic_milliseconds();
double percentile_nearest_rank(std::vector<double> values, double fraction);
u64 current_rss_kib();
u64 current_peak_rss_kib();

}  // namespace glaze

#endif
