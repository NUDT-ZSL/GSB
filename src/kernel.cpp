#include "kernel.hpp"

#include <algorithm>
#include <array>
#include <cstring>
#include <limits>
#include <stdexcept>
#include <unordered_map>

namespace gsk {
namespace {

int compare_prefix(const std::string& value, std::string_view prefix) {
    const std::size_t common = std::min(value.size(), prefix.size());
    if (common != 0) {
        const int cmp = std::memcmp(value.data(), prefix.data(), common);
        if (cmp != 0) {
            return cmp < 0 ? -1 : 1;
        }
    }
    if (value.size() >= prefix.size()) {
        return 0;
    }
    return -1;
}

unsigned floor_log2(std::size_t value) {
    return static_cast<unsigned>(63U - static_cast<unsigned>(__builtin_clzll(value)));
}

bool suffix_matches(std::string_view reverse_text, std::string_view reverse_fragment) {
    if (reverse_fragment.size() > reverse_text.size()) {
        return false;
    }
    return std::memcmp(reverse_text.data(), reverse_fragment.data(),
                       reverse_fragment.size()) == 0;
}

} // namespace

void SuffixIndex::BlockMinMax::build(const std::vector<u64>& values, u64 sentinel) {
    values_ = values;
    const std::size_t blocks = (values_.size() + kBlockSize - 1) / kBlockSize;
    std::vector<u64> block_min(blocks, sentinel);
    std::vector<u64> block_max(blocks, 0);
    for (std::size_t block = 0; block < blocks; ++block) {
        const std::size_t begin = block * kBlockSize;
        const std::size_t end = std::min(values_.size(), begin + kBlockSize);
        for (std::size_t i = begin; i < end; ++i) {
            if (values_[i] == sentinel) {
                continue;
            }
            block_min[block] = std::min(block_min[block], values_[i]);
            block_max[block] = std::max(block_max[block], values_[i]);
        }
    }

    min_levels_.clear();
    max_levels_.clear();
    if (blocks == 0) {
        return;
    }
    min_levels_.push_back(std::move(block_min));
    max_levels_.push_back(std::move(block_max));
    for (std::size_t width = 2; width <= blocks; width <<= 1) {
        const std::size_t previous = min_levels_.size() - 1;
        const std::size_t offset = std::size_t{1} << previous;
        const std::size_t count = blocks - width + 1;
        std::vector<u64> next_min(count);
        std::vector<u64> next_max(count);
        for (std::size_t i = 0; i < count; ++i) {
            next_min[i] = std::min(min_levels_[previous][i],
                                   min_levels_[previous][i + offset]);
            next_max[i] = std::max(max_levels_[previous][i],
                                   max_levels_[previous][i + offset]);
        }
        min_levels_.push_back(std::move(next_min));
        max_levels_.push_back(std::move(next_max));
    }
}

void SuffixIndex::BlockMinMax::range(std::size_t lo, std::size_t hi, u64& out_min,
                                     u64& out_max) const {
    constexpr u64 kSentinel = std::numeric_limits<u64>::max();
    out_min = kSentinel;
    out_max = 0;
    if (lo >= hi) {
        out_min = 0;
        return;
    }

    const std::size_t first_full = (lo + kBlockSize - 1) / kBlockSize;
    const std::size_t after_last_full = hi / kBlockSize;

    if (first_full >= after_last_full) {
        for (std::size_t i = lo; i < hi; ++i) {
            if (values_[i] == kSentinel) {
                continue;
            }
            out_min = std::min(out_min, values_[i]);
            out_max = std::max(out_max, values_[i]);
        }
    } else {
        const std::size_t left_end = first_full * kBlockSize;
        for (std::size_t i = lo; i < left_end; ++i) {
            if (values_[i] == kSentinel) {
                continue;
            }
            out_min = std::min(out_min, values_[i]);
            out_max = std::max(out_max, values_[i]);
        }

        const std::size_t block_count = after_last_full - first_full;
        const unsigned level = floor_log2(block_count);
        const std::size_t width = std::size_t{1} << level;
        out_min = std::min(out_min, min_levels_[level][first_full]);
        out_min = std::min(out_min, min_levels_[level][after_last_full - width]);
        out_max = std::max(out_max, max_levels_[level][first_full]);
        out_max = std::max(out_max, max_levels_[level][after_last_full - width]);

        for (std::size_t i = after_last_full * kBlockSize; i < hi; ++i) {
            if (values_[i] == kSentinel) {
                continue;
            }
            out_min = std::min(out_min, values_[i]);
            out_max = std::max(out_max, values_[i]);
        }
    }

    if (out_min == kSentinel) {
        out_min = 0;
        out_max = 0;
    }
}

SuffixIndex::SuffixIndex(std::vector<Entry> entries) {
    build(std::move(entries));
}

void SuffixIndex::build(std::vector<Entry> entries) {
    entries_ = std::move(entries);
    std::sort(entries_.begin(), entries_.end(), [](const Entry& lhs, const Entry& rhs) {
        if (lhs.reverse_text != rhs.reverse_text) {
            return lhs.reverse_text < rhs.reverse_text;
        }
        return lhs.id < rhs.id;
    });

    pref_active_count_.assign(entries_.size() + 1, 0);
    pref_record_count_.assign(entries_.size() + 1, 0);
    std::vector<u64> active_ids(entries_.size(), std::numeric_limits<u64>::max());
    std::vector<u64> all_ids(entries_.size(), std::numeric_limits<u64>::max());
    active_count_total_ = 0;

    for (std::size_t i = 0; i < entries_.size(); ++i) {
        const Entry& entry = entries_[i];
        pref_active_count_[i + 1] = pref_active_count_[i];
        pref_record_count_[i + 1] = pref_record_count_[i];
        all_ids[i] = entry.id;
        if (entry.active) {
            if (entry.records >
                std::numeric_limits<u64>::max() - pref_record_count_[i + 1]) {
                throw std::runtime_error("entry record total overflows uint64");
            }
            pref_record_count_[i + 1] += entry.records;
            ++pref_active_count_[i + 1];
            ++active_count_total_;
            active_ids[i] = entry.id;
        }
    }

    active_minmax_.build(active_ids, std::numeric_limits<u64>::max());
    all_minmax_.build(all_ids, std::numeric_limits<u64>::max());
}

std::pair<std::size_t, std::size_t> SuffixIndex::match_range(
    std::string_view reverse_fragment) const {
    const auto lo_it = std::lower_bound(
        entries_.begin(), entries_.end(), reverse_fragment,
        [](const Entry& entry, std::string_view prefix) {
            return compare_prefix(entry.reverse_text, prefix) < 0;
        });
    const auto hi_it = std::lower_bound(
        entries_.begin(), entries_.end(), reverse_fragment,
        [](const Entry& entry, std::string_view prefix) {
            return compare_prefix(entry.reverse_text, prefix) <= 0;
        });
    return {static_cast<std::size_t>(lo_it - entries_.begin()),
            static_cast<std::size_t>(hi_it - entries_.begin())};
}

RangeStats SuffixIndex::range_stats(std::size_t lo, std::size_t hi) const {
    RangeStats stats;
    if (lo >= hi || hi > entries_.size()) {
        return stats;
    }
    stats.active_count = pref_active_count_[hi] - pref_active_count_[lo];
    stats.record_count = pref_record_count_[hi] - pref_record_count_[lo];

    u64 active_min = 0;
    u64 active_max = 0;
    active_minmax_.range(lo, hi, active_min, active_max);
    stats.active_min_id = active_min;
    stats.active_max_id = active_max;

    u64 all_min = 0;
    u64 all_max = 0;
    all_minmax_.range(lo, hi, all_min, all_max);
    stats.all_min_id = all_min;
    stats.all_max_id = all_max;
    stats.all_count = static_cast<u64>(hi - lo);
    return stats;
}

void group_queries(QueryBatch& batch) {
    batch.groups.clear();
    std::unordered_map<std::string, std::size_t> group_by_fragment;
    group_by_fragment.reserve(batch.rows.size());

    for (std::size_t i = 0; i < batch.rows.size(); ++i) {
        QueryRow& row = batch.rows[i];
        auto found = group_by_fragment.find(row.fragment);
        std::size_t group_index = batch.groups.size();
        if (found == group_by_fragment.end()) {
            QueryGroup group;
            group.group_no = group_index;
            group.fragment = row.fragment;
            group.reverse_fragment.assign(group.fragment.rbegin(),
                                          group.fragment.rend());
            batch.groups.push_back(std::move(group));
            group_by_fragment.emplace(row.fragment, group_index);
        } else {
            group_index = found->second;
        }
        row.group_index = group_index;
        batch.groups[group_index].weight_sum += row.weight;
    }

    for (const QueryRow& row : batch.rows) {
        QueryGroup& group = batch.groups[row.group_index];
        group.query_ids.push_back(row.query_id);
        auto batch_it = std::find_if(
            group.batches.begin(), group.batches.end(),
            [&](const BatchAudit& audit) { return audit.batch_id == row.batch_id; });
        if (batch_it == group.batches.end()) {
            group.batches.push_back(BatchAudit{row.batch_id, 1});
        } else {
            ++batch_it->occurrences;
        }
    }
    for (QueryGroup& group : batch.groups) {
        std::sort(group.query_ids.begin(), group.query_ids.end());
        std::sort(group.batches.begin(), group.batches.end(),
                  [](const BatchAudit& lhs, const BatchAudit& rhs) {
                      return lhs.batch_id < rhs.batch_id;
                  });
    }

    std::sort(batch.rows.begin(), batch.rows.end(), [](const QueryRow& lhs, const QueryRow& rhs) {
        return lhs.query_id < rhs.query_id;
    });
}

RunResult execute_query_batch(const SuffixIndex& index, const QueryBatch& batch) {
    RunResult result;
    result.groups.assign(batch.groups.size(), GroupResult{});
    for (std::size_t g = 0; g < batch.groups.size(); ++g) {
        const QueryGroup& group = batch.groups[g];
        const auto [lo, hi] = index.match_range(group.reverse_fragment);
        const RangeStats stats = index.range_stats(lo, hi);
        GroupResult& out = result.groups[g];
        out.hit_count = stats.active_count;
        out.matching_count = stats.all_count;
        out.record_count = stats.record_count;
        out.min_entry_id = stats.active_min_id;
        out.max_entry_id = stats.active_max_id;
        out.matching_min_entry_id = stats.all_min_id;
        out.matching_max_entry_id = stats.all_max_id;
        out.excluded_count = stats.all_count - stats.active_count;
        out.merged_weighted_sum = group.weight_sum * static_cast<u128>(stats.record_count);
        result.record_count_sum += static_cast<u128>(stats.record_count);
        result.hit_count_sum += stats.active_count;
        result.excluded_count_sum += out.excluded_count;
        result.merged_weighted_sum += out.merged_weighted_sum;
    }

    for (const QueryRow& row : batch.rows) {
        const GroupResult& group = result.groups[row.group_index];
        result.own_weighted_sum +=
            static_cast<u128>(row.weight) * static_cast<u128>(group.record_count);
    }
    return result;
}

RunResult execute_query_batch_naive(const std::vector<Entry>& entries,
                                    const QueryBatch& batch) {
    RunResult result;
    result.groups.assign(batch.groups.size(), GroupResult{});
    for (std::size_t g = 0; g < batch.groups.size(); ++g) {
        const QueryGroup& group = batch.groups[g];
        GroupResult& out = result.groups[g];
        std::size_t matching_count = 0;
        for (const Entry& entry : entries) {
            if (!suffix_matches(entry.reverse_text, group.reverse_fragment)) {
                continue;
            }
            ++matching_count;
            if (!entry.active) {
                ++out.excluded_count;
                continue;
            }
            ++out.hit_count;
            out.record_count += entry.records;
            if (out.min_entry_id == 0 || entry.id < out.min_entry_id) {
                out.min_entry_id = entry.id;
            }
            if (entry.id > out.max_entry_id) {
                out.max_entry_id = entry.id;
            }
            if (out.matching_min_entry_id == 0 ||
                entry.id < out.matching_min_entry_id) {
                out.matching_min_entry_id = entry.id;
            }
            if (entry.id > out.matching_max_entry_id) {
                out.matching_max_entry_id = entry.id;
            }
        }
        out.matching_count = static_cast<u64>(matching_count);
        if (matching_count != out.excluded_count + out.hit_count) {
            throw std::logic_error("naive match accounting mismatch");
        }
        out.merged_weighted_sum = group.weight_sum * static_cast<u128>(out.record_count);
        result.record_count_sum += static_cast<u128>(out.record_count);
        result.hit_count_sum += out.hit_count;
        result.excluded_count_sum += out.excluded_count;
        result.merged_weighted_sum += out.merged_weighted_sum;
    }
    for (const QueryRow& row : batch.rows) {
        const GroupResult& group = result.groups[row.group_index];
        result.own_weighted_sum +=
            static_cast<u128>(row.weight) * static_cast<u128>(group.record_count);
    }
    return result;
}

std::string format_u128(u128 value) {
    if (value == 0) {
        return "0";
    }
    std::string out;
    while (value != 0) {
        const unsigned digit = static_cast<unsigned>(value % 10);
        out.push_back(static_cast<char>('0' + digit));
        value /= 10;
    }
    std::reverse(out.begin(), out.end());
    return out;
}

std::string escape_field(std::string_view value) {
    std::string out;
    out.reserve(value.size());
    for (char ch : value) {
        switch (ch) {
        case '\\': out += "\\\\"; break;
        case '\t': out += "\\t"; break;
        case '\n': out += "\\n"; break;
        case '\r': out += "\\r"; break;
        default: out.push_back(ch); break;
        }
    }
    return out;
}

std::string unescape_field(std::string_view value) {
    std::string out;
    out.reserve(value.size());
    for (std::size_t i = 0; i < value.size(); ++i) {
        if (value[i] != '\\') {
            out.push_back(value[i]);
            continue;
        }
        if (i + 1 >= value.size()) {
            throw std::runtime_error("dangling escape in field");
        }
        const char next = value[++i];
        switch (next) {
        case '\\': out.push_back('\\'); break;
        case 't': out.push_back('\t'); break;
        case 'n': out.push_back('\n'); break;
        case 'r': out.push_back('\r'); break;
        default:
            throw std::runtime_error("unsupported field escape");
        }
    }
    return out;
}

} // namespace gsk
