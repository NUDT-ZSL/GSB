#pragma once

#include "ink/types.hpp"

#include <cstddef>
#include <cstdint>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

namespace ink {

class Session {
public:
    explicit Session(Budgets budgets = {}, bool collect_chunk_metrics = false);

    void feed(std::string_view chunk);
    void feed_owned(std::string&& chunk);
    void reserve_notifications(std::size_t count);
    void finish();

    const SessionResult& result() const { return result_; }
    SessionResult& result() { return result_; }

private:
    struct Frame {
        ByteRange bytes;
        std::string_view payload;
        bool candidate_valid = false;
    };

    void consume_available(bool at_eof);
    std::size_t available_size() const;
    const char* available_data() const;
    void consume_prefix(std::size_t count);
    void compact_pending();
    bool find_valid_candidate(std::size_t from, std::size_t& candidate_offset,
                              std::size_t& candidate_total) const;
    bool frame_candidate_valid(std::size_t offset, std::size_t& total,
                               std::uint32_t& payload_len) const;
    bool has_plausible_magic_after(std::size_t from) const;
    void record_malformed(ByteRange range, std::string category, std::string detail,
                          std::uint32_t level = 0);
    void record_truncated(ByteRange range);
    void process_payload(ByteRange range, std::string_view payload);
    void add_notification(Notification notification);
    void index_message(const Notification& notification, std::size_t index);
    void resolve_reference_chain(std::size_t start);
    void mark_cycle(const std::vector<std::size_t>& ring);
    void mark_reaches_cycle(std::size_t index, const std::vector<std::string>& path,
                            std::string_view entry);
    void finalize_graph();
    void finalize_duplicates();
    void finalize_reasons();
    void compute_summary();
    void compute_chunk_stats();
    void note_chunk_duration(std::uint64_t duration_ns);

    std::uint64_t next_sequence_ = 1;
    std::uint64_t consumed_offset_ = 0;
    std::uint64_t stream_bytes_seen_ = 0;
    std::string pending_;
    std::size_t pending_pos_ = 0;
    Budgets budgets_;
    SessionResult result_;

    std::unordered_map<std::string_view, std::size_t> message_to_first_;
    std::unordered_map<std::string_view, std::vector<std::size_t>> message_to_all_;
    std::unordered_map<std::string_view, std::vector<std::size_t>> reverse_refs_;
    std::unordered_map<std::string_view, std::size_t> cycle_members_;

    std::vector<std::uint8_t> ref_state_;
    std::vector<std::uint32_t> walk_stamp_;
    std::vector<std::uint32_t> walk_pos_;
    std::uint32_t current_stamp_ = 0;
    bool collect_chunk_metrics_ = false;
    std::vector<std::uint64_t> chunk_histogram_;
    std::uint64_t chunk_max_ns_ = 0;
};

SessionResult analyze_whole_file(std::string_view bytes, const Budgets& budgets);

}  // namespace ink
