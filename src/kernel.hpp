#ifndef GS_KERNEL_HPP
#define GS_KERNEL_HPP

#include <cstddef>
#include <cstdint>
#include <iosfwd>
#include <string>
#include <string_view>
#include <vector>

namespace gsk {

using u64 = std::uint64_t;
using u128 = unsigned __int128;

struct Entry {
    u64 id = 0;
    std::string volume;
    std::string reverse_text;
    u64 records = 0;
    bool active = true;
};

struct RangeStats {
    u64 active_count = 0;
    u64 active_min_id = 0;
    u64 active_max_id = 0;
    u64 all_count = 0;
    u64 all_min_id = 0;
    u64 all_max_id = 0;
    u64 record_count = 0;
};

struct QueryRow {
    u64 query_id = 0;
    std::string batch_id;
    std::string fragment;
    u64 weight = 0;
    std::size_t group_index = 0;
};

struct BatchAudit {
    std::string batch_id;
    u64 occurrences = 0;
};

struct QueryGroup {
    std::size_t group_no = 0;
    std::string fragment;
    std::string reverse_fragment;
    std::vector<u64> query_ids;
    std::vector<BatchAudit> batches;
    u128 weight_sum = 0;
};

struct QueryBatch {
    std::vector<QueryRow> rows;
    std::vector<QueryGroup> groups;
    std::string batch_count_display;
};

struct GroupResult {
    u64 hit_count = 0;
    u64 matching_count = 0;
    u64 record_count = 0;
    u64 min_entry_id = 0;
    u64 max_entry_id = 0;
    u64 matching_min_entry_id = 0;
    u64 matching_max_entry_id = 0;
    u64 excluded_count = 0;
    u128 merged_weighted_sum = 0;
};

struct RunResult {
    std::vector<GroupResult> groups;
    u128 own_weighted_sum = 0;
    u128 merged_weighted_sum = 0;
    u128 record_count_sum = 0;
    u64 hit_count_sum = 0;
    u64 excluded_count_sum = 0;
};

class SuffixIndex {
public:
    SuffixIndex() = default;
    explicit SuffixIndex(std::vector<Entry> entries);

    void build(std::vector<Entry> entries);
    const std::vector<Entry>& entries() const { return entries_; }
    std::size_t size() const { return entries_.size(); }
    std::size_t active_size() const { return static_cast<std::size_t>(active_count_total_); }
    std::size_t void_size() const { return size() - active_size(); }

    std::pair<std::size_t, std::size_t> match_range(std::string_view reverse_fragment) const;
    RangeStats range_stats(std::size_t lo, std::size_t hi) const;

private:
    class BlockMinMax {
    public:
        void build(const std::vector<u64>& values, u64 sentinel);
        void range(std::size_t lo, std::size_t hi, u64& out_min, u64& out_max) const;
        std::size_t size() const { return values_.size(); }

    private:
        static constexpr std::size_t kBlockSize = 64;
        std::vector<u64> values_;
        std::vector<std::vector<u64>> min_levels_;
        std::vector<std::vector<u64>> max_levels_;
    };

    std::vector<Entry> entries_;
    std::vector<u64> pref_active_count_;
    std::vector<u64> pref_record_count_;
    BlockMinMax active_minmax_;
    BlockMinMax all_minmax_;
    u64 active_count_total_ = 0;
};

void group_queries(QueryBatch& batch);
RunResult execute_query_batch(const SuffixIndex& index, const QueryBatch& batch);
RunResult execute_query_batch_naive(const std::vector<Entry>& entries,
                                    const QueryBatch& batch);

std::string format_u128(u128 value);
std::string escape_field(std::string_view value);
std::string unescape_field(std::string_view value);

} // namespace gsk

#endif
