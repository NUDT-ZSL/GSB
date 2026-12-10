#include "glaze/kernel.hpp"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdio>
#include <cerrno>
#include <cstring>
#include <endian.h>
#include <fcntl.h>
#include <limits>
#include <numeric>
#include <map>
#include <stdexcept>
#include <unistd.h>

namespace glaze {
namespace {

constexpr std::size_t kHeaderSize = 64;
constexpr std::size_t kRecordHeaderSize = 16;
constexpr u32 kMaxLength = 100'000'000U;

u64 load_le(const unsigned char* p, std::size_t count) {
    u64 value = 0;
    for (std::size_t i = 0; i < count; ++i) {
        value |= static_cast<u64>(p[i]) << (8 * i);
    }
    return value;
}

u32 load_u32_le(const unsigned char* p) {
    return static_cast<u32>(load_le(p, 4));
}

u64 load_u64_le(const unsigned char* p) {
    return load_le(p, 8);
}

void read_exact(int fd, void* destination, std::size_t size) {
    auto* cursor = static_cast<unsigned char*>(destination);
    std::size_t remaining = size;
    while (remaining != 0) {
        ssize_t result = ::read(fd, cursor, remaining);
        if (result == 0) {
            throw std::runtime_error("corpus ended before a complete record");
        }
        if (result < 0) {
            if (errno == EINTR) {
                continue;
            }
            throw std::runtime_error(std::string("corpus read failed: ") +
                                     std::strerror(errno));
        }
        cursor += static_cast<std::size_t>(result);
        remaining -= static_cast<std::size_t>(result);
    }
}

void pread_exact(int fd, void* destination, std::size_t size, u64 offset) {
    auto* cursor = static_cast<unsigned char*>(destination);
    std::size_t remaining = size;
    u64 position = offset;
    while (remaining != 0) {
        ssize_t result = ::pread(fd, cursor, remaining, static_cast<off_t>(position));
        if (result == 0) {
            throw std::runtime_error("corpus random read reached end of file");
        }
        if (result < 0) {
            if (errno == EINTR) {
                continue;
            }
            throw std::runtime_error(std::string("corpus pread failed: ") +
                                     std::strerror(errno));
        }
        cursor += static_cast<std::size_t>(result);
        remaining -= static_cast<std::size_t>(result);
        position += static_cast<u64>(result);
    }
}

class FdHolder {
public:
    explicit FdHolder(int fd) : fd_(fd) {}
    ~FdHolder() {
        if (fd_ >= 0) {
            ::close(fd_);
        }
    }
    FdHolder(const FdHolder&) = delete;
    FdHolder& operator=(const FdHolder&) = delete;
    FdHolder(FdHolder&& other) noexcept : fd_(other.fd_) { other.fd_ = -1; }
    FdHolder& operator=(FdHolder&& other) noexcept {
        if (this != &other) {
            if (fd_ >= 0) {
                ::close(fd_);
            }
            fd_ = other.fd_;
            other.fd_ = -1;
        }
        return *this;
    }
    int get() const { return fd_; }

private:
    int fd_;
};

u64 splitmix64(u64 value) {
    value += 0x9e3779b97f4a7c15ULL;
    value = (value ^ (value >> 30)) * 0xbf58476d1ce4e5b9ULL;
    value = (value ^ (value >> 27)) * 0x94d049bb133111ebULL;
    return value ^ (value >> 31);
}

class DistinctCounter {
public:
    enum class Insert { New, Existing, FirstDuplicate };

    void reset(u32 length) {
        std::size_t capacity = 1;
        const std::size_t needed = std::max<std::size_t>(1, static_cast<std::size_t>(length) * 2);
        while (capacity < needed) {
            capacity <<= 1;
        }
        keys_.assign(capacity, 0);
        repeated_.assign(capacity, 0);
        mask_ = capacity - 1;
    }

    Insert observe(u32 code) {
        const u64 key = static_cast<u64>(code) + 1;
        std::size_t position = splitmix64(key ^ 0x123456789abcdef0ULL) & mask_;
        while (keys_[position] != 0) {
            if (keys_[position] == key) {
                if (repeated_[position] == 0) {
                    repeated_[position] = 1;
                    return Insert::FirstDuplicate;
                }
                return Insert::Existing;
            }
            position = (position + 1) & mask_;
        }
        keys_[position] = key;
        return Insert::New;
    }

private:
    std::vector<u64> keys_;
    std::vector<unsigned char> repeated_;
    std::size_t mask_ = 0;
};

struct TrieNode {
    u32 parent = 0;
    u32 code = 0;
    u32 first_child = kInvalidIndex;
    u32 next_sibling = kInvalidIndex;
    u32 terminal_head = kInvalidIndex;
    u32 depth = 0;
};

struct TerminalRef {
    u32 batch_index = 0;
    u32 next = kInvalidIndex;
};

class PrefixTrie {
public:
    PrefixTrie() {
        nodes_.push_back(TrieNode{});
    }

    void reserve_nodes(std::size_t expected) {
        nodes_.reserve(std::min<std::size_t>(expected + 1, 2'000'000));
    }

    u32 insert(const std::vector<u32>& codes, u32 batch_index) {
        u32 node = 0;
        for (u32 code : codes) {
            const u32 parent = node;
            u32 previous = kInvalidIndex;
            u32 child = nodes_[node].first_child;
            while (child != kInvalidIndex && nodes_[child].code < code) {
                previous = child;
                child = nodes_[child].next_sibling;
            }

            if (child != kInvalidIndex && nodes_[child].code == code) {
                node = child;
                continue;
            }

            const u32 created = static_cast<u32>(nodes_.size());
            TrieNode new_node;
            new_node.parent = parent;
            new_node.code = code;
            new_node.first_child = kInvalidIndex;
            new_node.next_sibling = child;
            new_node.terminal_head = kInvalidIndex;
            new_node.depth = nodes_[parent].depth + 1;
            nodes_.push_back(new_node);

            if (previous == kInvalidIndex) {
                nodes_[parent].first_child = created;
            } else {
                nodes_[previous].next_sibling = created;
            }
            node = created;
        }

        const u32 ref_index = static_cast<u32>(terminal_refs_.size());
        terminal_refs_.push_back(TerminalRef{batch_index, nodes_[node].terminal_head});
        nodes_[node].terminal_head = ref_index;
        return node;
    }

    u32 lcp_depth(u32 left, u32 right) const {
        u32 a = left;
        u32 b = right;
        u32 depth_a = nodes_[a].depth;
        u32 depth_b = nodes_[b].depth;
        while (depth_a > depth_b) {
            a = nodes_[a].parent;
            --depth_a;
        }
        while (depth_b > depth_a) {
            b = nodes_[b].parent;
            --depth_b;
        }
        while (a != b) {
            a = nodes_[a].parent;
            b = nodes_[b].parent;
        }
        return nodes_[a].depth;
    }

    const std::vector<TrieNode>& nodes() const { return nodes_; }
    const std::vector<TerminalRef>& terminal_refs() const { return terminal_refs_; }

private:
    std::vector<TrieNode> nodes_;
    std::vector<TerminalRef> terminal_refs_;
};

class CodeAccess {
public:
    virtual ~CodeAccess() = default;
    virtual bool read_code(const BatchAccount& batch, u32 position, u32& code) const = 0;
    virtual bool read_prefix(const BatchAccount& batch, u32 length,
                             std::vector<u32>& prefix) const = 0;
};

class FileCodeAccess final : public CodeAccess {
public:
    explicit FileCodeAccess(const std::vector<FdHolder>& fds) : fds_(fds) {}

    bool read_code(const BatchAccount& batch, u32 position, u32& code) const override {
        const int fd = fds_[batch.input_index].get();
        unsigned char raw[4]{};
        pread_exact(fd, raw, sizeof(raw), batch.code_offset + static_cast<u64>(position) * 4);
        code = le32toh(load_u32_le(raw));
        return true;
    }

    bool read_prefix(const BatchAccount& batch, u32 length,
                     std::vector<u32>& prefix) const override {
        prefix.assign(length, 0);
        if (length == 0) {
            return true;
        }
        const int fd = fds_[batch.input_index].get();
        pread_exact(fd, prefix.data(), static_cast<std::size_t>(length) * 4, batch.code_offset);
        for (u32& code : prefix) {
            code = le32toh(code);
        }
        return true;
    }

private:
    const std::vector<FdHolder>& fds_;
};

class MemoryCodeAccess final : public CodeAccess {
public:
    explicit MemoryCodeAccess(const std::vector<InputBatch>& batches) : batches_(batches) {}

    bool read_code(const BatchAccount& batch, u32 position, u32& code) const override {
        const InputBatch& source = batches_[static_cast<std::size_t>(batch.code_offset)];
        if (position >= source.codes.size()) {
            return false;
        }
        code = source.codes[position];
        return true;
    }

    bool read_prefix(const BatchAccount& batch, u32 length,
                     std::vector<u32>& prefix) const override {
        const InputBatch& source = batches_[static_cast<std::size_t>(batch.code_offset)];
        const u32 available = std::min<u32>(length, static_cast<u32>(source.codes.size()));
        prefix.assign(source.codes.begin(), source.codes.begin() + available);
        prefix.resize(length, 0);
        return true;
    }

private:
    const std::vector<InputBatch>& batches_;
};

Reduction reduce_codes(const std::vector<u32>& codes) {
    Reduction reduction;
    reduction.length = static_cast<u32>(codes.size());
    if (codes.empty()) {
        reduction.min_code = 0;
        return reduction;
    }
    DistinctCounter distinct;
    distinct.reset(reduction.length);
    reduction.min_code = codes[0];
    reduction.max_code = codes[0];
    for (u32 code : codes) {
        reduction.sum += static_cast<u128>(code);
        reduction.min_code = std::min(reduction.min_code, code);
        reduction.max_code = std::max(reduction.max_code, code);
        switch (distinct.observe(code)) {
            case DistinctCounter::Insert::New:
                ++reduction.distinct_codes;
                break;
            case DistinctCounter::Insert::Existing:
                ++reduction.duplicate_excess;
                break;
            case DistinctCounter::Insert::FirstDuplicate:
                ++reduction.duplicate_value_count;
                ++reduction.duplicate_excess;
                break;
        }
    }
    return reduction;
}

void fill_prefix4(BatchAccount& account, const std::vector<u32>& codes) {
    account.prefix4_len = std::min<u32>(4, static_cast<u32>(codes.size()));
    for (u32 i = 0; i < account.prefix4_len; ++i) {
        account.prefix4[i] = codes[i];
    }
}

AnalysisResult finalize_result(Options options,
                               std::vector<BatchAccount> batches,
                               PrefixTrie& trie,
                               const CodeAccess& code_access,
                               std::vector<std::string> input_paths) {
    if (options.cutoff == 0 || options.cutoff > 1024) {
        throw std::runtime_error("cutoff must be in [1, 1024]");
    }

    std::vector<u32> ordered;
    ordered.reserve(batches.size());

    struct Frame {
        u32 node;
        u32 cursor;
        bool entered = false;
    };
    std::vector<Frame> stack;
    stack.reserve(256);
    stack.push_back(Frame{0, trie.nodes()[0].first_child, false});

    auto emit_terminal = [&](u32 node) {
        std::vector<u32> here;
        for (u32 ref = trie.nodes()[node].terminal_head; ref != kInvalidIndex;
             ref = trie.terminal_refs()[ref].next) {
            here.push_back(trie.terminal_refs()[ref].batch_index);
        }
        std::sort(here.begin(), here.end(), [&](u32 left, u32 right) {
            return batches[left].batch_id < batches[right].batch_id;
        });
        for (u32 batch_index : here) {
            batches[batch_index].sort_position = static_cast<u32>(ordered.size() + 1);
            ordered.push_back(batch_index);
        }
    };

    while (!stack.empty()) {
        Frame& frame = stack.back();
        if (!frame.entered) {
            emit_terminal(frame.node);
            frame.entered = true;
        }
        if (frame.cursor == kInvalidIndex) {
            stack.pop_back();
            continue;
        }
        const u32 child = frame.cursor;
        frame.cursor = trie.nodes()[child].next_sibling;
        stack.push_back(Frame{child, trie.nodes()[child].first_child, false});
    }

    if (ordered.size() != batches.size()) {
        throw std::logic_error("trie traversal did not emit every batch");
    }

    std::vector<u32> adjacent_lcp;
    adjacent_lcp.reserve(ordered.empty() ? 0 : ordered.size() - 1);
    for (std::size_t i = 1; i < ordered.size(); ++i) {
        const u32 left_node = batches[ordered[i - 1]].trie_node;
        const u32 right_node = batches[ordered[i]].trie_node;
        adjacent_lcp.push_back(trie.lcp_depth(left_node, right_node));
    }

    std::vector<GroupAccount> groups;
    u32 group_start = 0;
    for (u32 i = 0; i <= ordered.size(); ++i) {
        bool boundary = false;
        if (i == ordered.size()) {
            boundary = true;
        } else if (i > group_start) {
            const u32 lcp = adjacent_lcp[i - 1];
            const BatchAccount& left = batches[ordered[i - 1]];
            const BatchAccount& right = batches[ordered[i]];
            const u32 shorter = std::min(left.reduction.length, right.reduction.length);
            const bool prefix_relation = (lcp == shorter);
            const bool long_prefix = (lcp >= options.cutoff);
            boundary = !prefix_relation && !long_prefix;
        }

        if (!boundary) {
            continue;
        }

        const u32 end = i - 1;
        GroupAccount group;
        group.index = static_cast<u32>(groups.size());
        group.group_id = group_label(group.index);
        group.lcp = (group_start == end)
                        ? batches[ordered[group_start]].reduction.length
                        : *std::min_element(adjacent_lcp.begin() + group_start,
                                            adjacent_lcp.begin() + end);

        for (u32 rank = group_start; rank <= end; ++rank) {
            const u32 batch_index = ordered[rank];
            BatchAccount& batch = batches[batch_index];
            batch.group_index = group.index;
            batch.group_lcp = group.lcp;
            group.batch_indices.push_back(batch_index);
            group.batch_ids.push_back(batch.batch_id);

            const Reduction& reduction = batch.reduction;
            group.reduction.sum += reduction.sum;
            group.reduction.length += reduction.length;
            group.duplicate_excess += reduction.duplicate_excess;
            group.length_sum += reduction.length;
            group.length_min = group.length_min == 0
                                   ? reduction.length
                                   : std::min(group.length_min, reduction.length);
            group.length_max = std::max(group.length_max, reduction.length);
            group.reduction.min_code = std::min(group.reduction.min_code, reduction.min_code);
            group.reduction.max_code = std::max(group.reduction.max_code, reduction.max_code);
            group.reduction.distinct_codes += reduction.distinct_codes;
            group.reduction.duplicate_excess += reduction.duplicate_excess;
            group.reduction.duplicate_value_count += reduction.duplicate_value_count;
        }
        group.batch_count = static_cast<u32>(group.batch_indices.size());

        std::vector<u32> sequence_nodes;
        sequence_nodes.reserve(group.batch_indices.size());
        for (u32 batch_index : group.batch_indices) {
            sequence_nodes.push_back(batches[batch_index].trie_node);
        }
        std::sort(sequence_nodes.begin(), sequence_nodes.end());
        sequence_nodes.erase(std::unique(sequence_nodes.begin(), sequence_nodes.end()),
                             sequence_nodes.end());
        group.exact_sequence_count = static_cast<u32>(sequence_nodes.size());
        group.duplicate_sequence_extra =
            static_cast<u32>(group.batch_indices.size() - group.exact_sequence_count);

        const BatchAccount& anchor = batches[group.batch_indices.front()];
        if (!code_access.read_prefix(anchor, group.lcp, group.common_prefix)) {
            throw std::runtime_error("cannot read group common prefix");
        }

        std::map<std::pair<bool, u32>, std::vector<u64>> state_members;
        for (u32 batch_index : group.batch_indices) {
            BatchAccount& batch = batches[batch_index];
            CodeState state;
            if (batch.reduction.length <= group.lcp) {
                state.ended = true;
                state.code = 0;
                batch.group_conflict_state = state;
            } else {
                if (!code_access.read_code(batch, group.lcp, state.code)) {
                    throw std::runtime_error("cannot read group conflict code");
                }
                batch.group_conflict_state = state;
            }
            state_members[{state.ended, state.code}].push_back(batch.batch_id);
        }

        if (state_members.size() > 1) {
            group.conflict.present = true;
            group.conflict.position = group.lcp;
            group.conflict.ordinal = group.lcp + 1;
            for (auto& [key, ids] : state_members) {
                std::sort(ids.begin(), ids.end());
                ConflictSide side;
                side.ended = key.first;
                side.code = key.second;
                side.batch_ids = std::move(ids);
                group.conflict.sides.push_back(std::move(side));
            }
            group.conflict.involved_batch_ids = group.batch_ids;
            std::sort(group.conflict.involved_batch_ids.begin(),
                      group.conflict.involved_batch_ids.end());
            for (u32 batch_index : group.batch_indices) {
                batches[batch_index].group_conflict_position = group.lcp;
            }
        }

        groups.push_back(std::move(group));
        group_start = i;
    }

    u64 batch_conflict_count = 0;
    for (const GroupAccount& group : groups) {
        const u32 anchor_index = group.batch_indices.front();
        const BatchAccount& anchor = batches[anchor_index];
        for (u32 batch_index : group.batch_indices) {
            BatchAccount& batch = batches[batch_index];
            const u32 p = trie.lcp_depth(batch.trie_node, anchor.trie_node);
            batch.anchor_lcp = p;

            CodeState batch_state;
            CodeState anchor_state;
            batch_state.ended = (p >= batch.reduction.length);
            anchor_state.ended = (p >= anchor.reduction.length);
            if (!batch_state.ended && !code_access.read_code(batch, p, batch_state.code)) {
                throw std::runtime_error("cannot read batch anchor conflict code");
            }
            if (!anchor_state.ended && !code_access.read_code(anchor, p, anchor_state.code)) {
                throw std::runtime_error("cannot read anchor conflict code");
            }

            if (batch_state.ended && anchor_state.ended) {
                batch.conflict.present = false;
                continue;
            }

            batch.conflict.present = true;
            batch.conflict.position = p;
            batch.conflict.ordinal = p + 1;
            batch.conflict.batch_state = batch_state;
            batch.conflict.anchor_state = anchor_state;
            batch.conflict.anchor_batch_id = anchor.batch_id;
            if (batch_state.ended) {
                batch.conflict.kind = "batch_sequence_ended";
            } else if (anchor_state.ended) {
                batch.conflict.kind = "anchor_sequence_ended";
            } else if (batch_state.code != anchor_state.code) {
                batch.conflict.kind = "code_mismatch";
            } else {
                batch.conflict.present = false;
            }
            if (batch.conflict.present) {
                ++batch_conflict_count;
            }
        }
    }

    AnalysisResult result;
    result.input_paths = std::move(input_paths);
    std::vector<BatchAccount> sorted_batches;
    sorted_batches.reserve(batches.size());
    for (u32 batch_index : ordered) {
        sorted_batches.push_back(std::move(batches[batch_index]));
    }
    result.batches = std::move(sorted_batches);
    result.groups = std::move(groups);
    result.summary.policy = kPolicyName;
    result.summary.cutoff = options.cutoff;
    result.summary.batch_count = result.batches.size();
    result.summary.group_count = result.groups.size();
    for (const BatchAccount& batch : result.batches) {
        result.summary.total_codes += batch.reduction.length;
    }
    result.summary.batch_conflict_count = batch_conflict_count;
    result.summary.group_conflict_count +=
        std::count_if(result.groups.begin(), result.groups.end(),
                      [](const GroupAccount& group) { return group.conflict.present; });
    for (const GroupAccount& group : result.groups) {
        result.summary.duplicate_sequence_extra += group.duplicate_sequence_extra;
    }
    return result;
}

BatchAccount make_batch_account(u64 batch_id, u32 input_index, u64 code_offset,
                               const std::vector<u32>& codes) {
    BatchAccount account;
    account.batch_id = batch_id;
    account.input_index = input_index;
    account.code_offset = code_offset;
    account.reduction = reduce_codes(codes);
    fill_prefix4(account, codes);
    return account;
}

}  // namespace

std::string format_u128(u128 value) {
    if (value == 0) {
        return "0";
    }
    std::string output;
    while (value != 0) {
        output.push_back(static_cast<char>('0' + static_cast<unsigned>(value % 10)));
        value /= 10;
    }
    std::reverse(output.begin(), output.end());
    return output;
}

std::string batch_label(u64 batch_id) {
    char buffer[32]{};
    std::snprintf(buffer, sizeof(buffer), "B-%06llu",
                  static_cast<unsigned long long>(batch_id));
    return buffer;
}

std::string group_label(u32 group_index) {
    char buffer[32]{};
    std::snprintf(buffer, sizeof(buffer), "PF-%04u", group_index + 1);
    return buffer;
}

AnalysisResult analyze_batches(std::vector<InputBatch> batches, const Options& options) {
    PrefixTrie trie;
    trie.reserve_nodes(batches.empty() ? 0 : batches.size());
    std::vector<BatchAccount> accounts;
    accounts.reserve(batches.size());

    for (u32 i = 0; i < batches.size(); ++i) {
        BatchAccount account = make_batch_account(batches[i].batch_id, 0, i, batches[i].codes);
        account.trie_node = trie.insert(batches[i].codes, i);
        accounts.push_back(std::move(account));
    }

    MemoryCodeAccess access(batches);
    return finalize_result(options, std::move(accounts), trie, access, {});
}

AnalysisResult analyze_paths(const std::vector<std::string>& paths,
                            const Options& options) {
    if (paths.empty()) {
        throw std::runtime_error("at least one corpus input is required");
    }

    std::vector<FdHolder> fds;
    std::vector<BatchAccount> accounts;
    std::vector<BatchObservation> observations;
    PrefixTrie trie;
    u64 expected_codes = 0;
    u64 expected_batches = 0;

    for (const std::string& path : paths) {
        const int raw_fd = ::open(path.c_str(), O_RDONLY | O_CLOEXEC);
        if (raw_fd < 0) {
            throw std::runtime_error(std::string("cannot open corpus ") + path + ": " +
                                     std::strerror(errno));
        }
        fds.emplace_back(raw_fd);
        const u32 input_index = static_cast<u32>(fds.size() - 1);
        const int fd = fds[input_index].get();

        unsigned char header[kHeaderSize]{};
        pread_exact(fd, header, sizeof(header), 0);
        if (std::memcmp(header, "GLZ1", 4) != 0) {
            throw std::runtime_error(path + " is not a GLZ1 corpus");
        }
        const u16 version = static_cast<u16>(load_le(header + 4, 2));
        const u16 header_size = static_cast<u16>(load_le(header + 6, 2));
        if (version != 1 || header_size < 48 || header_size > 4096) {
            throw std::runtime_error(path + " has unsupported corpus header");
        }
        const u32 header_cutoff = load_u32_le(header + 12);
        if (header_cutoff != 0 && header_cutoff != options.cutoff) {
            throw std::runtime_error(path + " cutoff " + std::to_string(header_cutoff) +
                                     " does not match requested cutoff " +
                                     std::to_string(options.cutoff));
        }
        const u64 file_batch_count = load_u64_le(header + 24);
        const u64 file_total_codes = load_u64_le(header + 32);
        expected_batches += file_batch_count;
        expected_codes += file_total_codes;
        trie.reserve_nodes(static_cast<std::size_t>(
            std::min<u64>(file_total_codes, 2'000'000)));
        accounts.reserve(accounts.size() + static_cast<std::size_t>(file_batch_count));

        if (::lseek(fd, static_cast<off_t>(header_size), SEEK_SET) < 0) {
            throw std::runtime_error(std::string("cannot seek corpus header: ") +
                                     std::strerror(errno));
        }

        for (u64 record = 0; record < file_batch_count; ++record) {
            std::chrono::steady_clock::time_point batch_started;
            if (options.collect_observations) {
                batch_started = std::chrono::steady_clock::now();
            }
            unsigned char record_header[kRecordHeaderSize]{};
            read_exact(fd, record_header, sizeof(record_header));
            const u64 batch_id = load_u64_le(record_header);
            const u32 length = load_u32_le(record_header + 8);
            if (length > kMaxLength) {
                throw std::runtime_error(path + " batch " + std::to_string(batch_id) +
                                         " length exceeds safety limit");
            }
            const u64 code_offset = static_cast<u64>(
                ::lseek(fd, 0, SEEK_CUR));
            if (code_offset == static_cast<u64>(-1)) {
                throw std::runtime_error("cannot determine code offset");
            }

            std::vector<u32> codes(length);
            if (length != 0) {
                read_exact(fd, codes.data(), static_cast<std::size_t>(length) * sizeof(u32));
                for (u32& code : codes) {
                    code = le32toh(code);
                }
            }

            const u32 batch_index = static_cast<u32>(accounts.size());
            BatchAccount account = make_batch_account(batch_id, input_index, code_offset, codes);
            account.trie_node = trie.insert(codes, batch_index);
            accounts.push_back(std::move(account));
            if (options.collect_observations) {
                const auto batch_finished = std::chrono::steady_clock::now();
                const u64 elapsed_ns = static_cast<u64>(
                    std::chrono::duration_cast<std::chrono::nanoseconds>(batch_finished - batch_started)
                        .count());
                observations.push_back(
                    BatchObservation{batch_id, length, elapsed_ns, current_rss_kib()});
            }
        }
    }

    if (accounts.size() != expected_batches) {
        throw std::runtime_error("corpus batch count header does not match records");
    }
    const u64 seen_codes = std::accumulate(
        accounts.begin(), accounts.end(), u64{0},
        [](u64 total, const BatchAccount& batch) {
            return total + batch.reduction.length;
        });
    if (seen_codes != expected_codes) {
        throw std::runtime_error("corpus total code count header does not match codes");
    }

    FileCodeAccess access(fds);
    AnalysisResult result =
        finalize_result(options, std::move(accounts), trie, access, paths);
    result.observations = std::move(observations);
    return result;
}

}  // namespace glaze
