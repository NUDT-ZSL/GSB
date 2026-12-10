#pragma once

#include "aerowx/model.hpp"

#include <cstdio>
#include <deque>
#include <string>
#include <vector>

namespace aerowx {

class JsonlRecordSink : public RecordSink {
public:
    explicit JsonlRecordSink(const std::string& path);
    ~JsonlRecordSink() override;

    void on_record(const Record& record) override;
    bool ok() const;
    const std::string& error() const;

private:
    std::FILE* file_ = nullptr;
    bool close_file_ = false;
    bool ok_ = true;
    std::string error_;
};

class MultiSink : public RecordSink {
public:
    explicit MultiSink(std::vector<RecordSink*> sinks);
    void on_record(const Record& record) override;

private:
    std::vector<RecordSink*> sinks_;
};

class AuditTrail : public RecordSink {
public:
    static constexpr std::uint64_t kArchiveLimit = 8U * 1024U * 1024U;
    static constexpr std::size_t kRecentDetailLimit = 2000U;

    AuditTrail() = default;
    ~AuditTrail() override;

    struct Entry {
        std::uint64_t sequence = 0;
        std::uint64_t start = 0;
        std::uint64_t end = 0;
        std::uint64_t header_end = 0;
        std::uint64_t body_start = 0;
        std::uint64_t body_end = 0;
        std::uint64_t marker_offset = 0;
        std::uint64_t revision_offset = 0;
        std::uint64_t reject_offset = 0;
        std::uint64_t duplicate_of = 0;
        std::string type;
        std::string station;
        std::string revision;
        Decision decision = Decision::Rejected;
        RejectReason reject = RejectReason::None;
        std::uint32_t revision_token = 0;
        bool has_duplicate = false;
    };

    void on_record(const Record& record) override;

    bool write(const std::string& path, const RunStats& stats,
               const PendingView& pending_view);

    std::uint64_t archive_bytes() const;
    std::uint64_t retained_details() const;
    std::uint64_t retained_reject_anchors() const;
    std::uint64_t dropped_details() const;
    std::uint64_t dropped_reject_anchors() const;
    bool truncated() const;

private:
    static std::string entry_line(const Entry& entry, bool detail);
    void append_entry(const Record& record);
    void trim_details();

    std::deque<Entry> details_;
    std::deque<Entry> reject_anchors_;
    std::uint64_t detail_bytes_ = 0;
    std::uint64_t anchor_bytes_ = 0;
    std::uint64_t dropped_details_ = 0;
    std::uint64_t dropped_reject_anchors_ = 0;
    std::uint64_t archive_bytes_ = 0;
    bool truncated_ = false;
    bool detail_capped_ = false;
};

} // namespace aerowx
