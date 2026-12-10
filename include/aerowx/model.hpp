#pragma once

#include <cstdint>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

namespace aerowx {

enum class Decision : uint8_t {
    Accepted,
    Duplicate,
    Rejected
};

enum class RejectReason : uint8_t {
    None,
    InvalidHeader,
    IncompleteHeader,
    AmbiguousEndMarker,
    TrailingEscape,
    EscapedEndMarker,
    TruncatedUtf8,
    InvalidUtf8,
    MissingEndMarker,
    StrayBytes,
    ReorderGap,
    ReorderCapacity,
    OverlapMismatch
};

std::string_view decision_name(Decision value);
std::string_view reject_reason_name(RejectReason value);

struct Header {
    std::string type;
    std::string station;
    std::string revision;
    std::uint64_t revision_offset = 0;
    std::uint32_t revision_token_index = 0;
    std::uint64_t header_end = 0;
    std::uint64_t line_end = 0;
};

struct Record {
    std::uint64_t sequence = 0;
    std::uint64_t start = 0;
    std::uint64_t end = 0;
    std::uint64_t header_end = 0;
    std::uint64_t body_start = 0;
    std::uint64_t body_end = 0;
    std::uint64_t marker_offset = 0;
    Header header;
    std::string body;
    std::string raw_body;
    std::vector<std::uint64_t> decoded_offsets;
    Decision decision = Decision::Rejected;
    RejectReason reject = RejectReason::None;
    std::uint64_t reject_offset = 0;
    std::uint64_t duplicate_of = 0;
    bool has_duplicate_of = false;
    bool utf8_valid = true;
};

struct PendingView {
    bool active = false;
    std::uint64_t record_start = 0;
    std::uint64_t body_start = 0;
    std::uint64_t last_byte = 0;
    std::uint64_t wait_anchor = 0;
    std::string reason;
};

struct RunStats {
    std::uint64_t stream_bytes = 0;
    std::uint64_t records_total = 0;
    std::uint64_t accepted_records = 0;
    std::uint64_t duplicate_records = 0;
    std::uint64_t rejected_records = 0;
    std::uint64_t broadcastable_unique = 0;
    std::uint64_t pending_observations = 0;
    std::uint64_t pending_after_finish = 0;
    std::uint64_t pending_peak = 0;
    std::uint64_t reassembled_bytes = 0;
    std::uint64_t reorder_queued_bytes = 0;
    std::uint64_t reorder_peak_bytes = 0;
    std::uint64_t pending_unresolved_at_finish = 0;
    std::uint64_t last_pending_record_start = 0;
    std::uint64_t last_pending_last_byte = 0;
    std::uint64_t last_pending_anchor = 0;
};

class RecordSink {
public:
    virtual ~RecordSink() = default;
    virtual void on_record(const Record& record) = 0;
};

} // namespace aerowx
