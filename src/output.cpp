#include "aerowx/output.hpp"

#include "aerowx/base64.hpp"
#include "aerowx/json.hpp"

#include <cerrno>
#include <cstring>
#include <string_view>
#include <utility>

namespace aerowx {
namespace {

constexpr std::uint64_t kDetailSoftCap = 6U * 1024U * 1024U;
constexpr std::uint64_t kAnchorSoftCap = 2U * 1024U * 1024U;
constexpr std::uint64_t kFooterReserve = 768U;

std::uint64_t entry_size(const std::string& line) {
    return static_cast<std::uint64_t>(line.size()) + 16U;
}

} // namespace

std::string AuditTrail::entry_line(const Entry& record, bool detail) {
    std::string line;
    line.reserve(detail ? 320U : 160U);
    line += "{\"kind\":\"";
    line += detail ? "boundary_record" : "rejected_anchor";
    line += "\",\"seq\":" + json_number(record.sequence);
    line += ",\"start\":" + json_number(record.start);
    line += ",\"end\":" + json_number(record.end);
    if (detail) {
        line += ",\"header_end\":" + json_number(record.header_end);
        line += ",\"body_start\":" + json_number(record.body_start);
        line += ",\"body_end\":" + json_number(record.body_end);
        line += ",\"marker_offset\":" + json_number(record.marker_offset);
        line += ",\"type\":" + json_quote(record.type);
        line += ",\"station\":" + json_quote(record.station);
        line += ",\"revision\":";
        line += json_nullable_string(record.revision, !record.revision.empty());
        line += ",\"revision_offset\":" + json_number(record.revision_offset);
        line += ",\"revision_rule\":";
        if (record.revision.empty()) {
            line += "\"absent\"";
        } else {
            line += json_quote("header_token_" +
                               std::to_string(record.revision_token));
        }
        line += ",\"start_rule\":\"first_nonblank_header_byte\"";
        line += ",\"end_rule\":";
        if (record.decision == Decision::Rejected) {
            line += "\"reject_or_recovery_boundary\"";
        } else {
            line += "\"unescaped_single_equals_line\"";
        }
    }
    line += ",\"decision\":";
    line += json_quote(decision_name(record.decision));
    line += ",\"can_broadcast\":";
    line += json_bool(record.decision == Decision::Accepted);
    line += ",\"reject_reason\":";
    line += json_quote(reject_reason_name(record.reject));
    line += ",\"reject_offset\":";
    if (record.decision == Decision::Rejected) {
        line += json_number(record.reject_offset);
    } else {
        line += "null";
    }
    line += ",\"duplicate_of\":";
    if (record.has_duplicate) {
        line += json_number(record.duplicate_of);
    } else {
        line += "null";
    }
    if (detail) {
        line += ",\"resolution\":";
        if (record.decision == Decision::Duplicate) {
            line += "\"first_complete_message_wins\"";
        } else if (record.decision == Decision::Rejected) {
            line += "\"request_source_retransmission\"";
        } else {
            line += "\"unique_broadcastable\"";
        }
    }
    line += "}\n";
    return line;
}

JsonlRecordSink::JsonlRecordSink(const std::string& path) {
    if (path == "-") {
        file_ = stdout;
    } else {
        file_ = std::fopen(path.c_str(), "wb");
        close_file_ = true;
    }
    if (file_ == nullptr) {
        ok_ = false;
        error_ = "unable to open record output: " + std::string(std::strerror(errno));
    }
}

JsonlRecordSink::~JsonlRecordSink() {
    if (close_file_ && file_ != nullptr) {
        std::fclose(file_);
    }
}

void JsonlRecordSink::on_record(const Record& record) {
    if (!ok_) {
        return;
    }
    std::string line;
    line.reserve(256U + record.body.size() * 2U);
    line += "{\"seq\":" + json_number(record.sequence);
    line += ",\"start\":" + json_number(record.start);
    line += ",\"end\":" + json_number(record.end);
    line += ",\"header_end\":" + json_number(record.header_end);
    line += ",\"body_start\":" + json_number(record.body_start);
    line += ",\"body_end\":" + json_number(record.body_end);
    line += ",\"marker_offset\":" + json_number(record.marker_offset);
    line += ",\"type\":" + json_quote(record.header.type);
    line += ",\"station\":" + json_quote(record.header.station);
    line += ",\"revision\":";
    line += json_nullable_string(record.header.revision,
                                 !record.header.revision.empty());
    line += ",\"revision_offset\":" + json_number(record.header.revision_offset);
    line += ",\"revision_token_index\":" +
            json_number(record.header.revision_token_index);
    line += ",\"body_utf8_valid\":" + json_bool(record.utf8_valid);
    if (record.utf8_valid) {
        line += ",\"body\":" + json_quote(record.body);
    } else {
        line += ",\"body\":null";
    }
    line += ",\"body_b64\":" + json_quote(base64_encode(record.body));
    line += ",\"raw_body_b64\":" + json_quote(base64_encode(record.raw_body));
    line += ",\"decision\":" + json_quote(decision_name(record.decision));
    line += ",\"can_broadcast\":" +
            json_bool(record.decision == Decision::Accepted);
    line += ",\"reject_reason\":" +
            json_quote(reject_reason_name(record.reject));
    line += ",\"reject_offset\":";
    if (record.decision == Decision::Rejected) {
        line += json_number(record.reject_offset);
    } else {
        line += "null";
    }
    line += ",\"duplicate_of\":";
    if (record.has_duplicate_of) {
        line += json_number(record.duplicate_of);
    } else {
        line += "null";
    }
    line += "}\n";
    if (std::fwrite(line.data(), 1U, line.size(), file_) != line.size()) {
        ok_ = false;
        error_ = "record output write failure";
    }
}

bool JsonlRecordSink::ok() const {
    return ok_;
}

const std::string& JsonlRecordSink::error() const {
    return error_;
}

MultiSink::MultiSink(std::vector<RecordSink*> sinks) : sinks_(std::move(sinks)) {}

AuditTrail::~AuditTrail() = default;

void AuditTrail::on_record(const Record& record) {
    append_entry(record);
}

void MultiSink::on_record(const Record& record) {
    for (auto sink : sinks_) {
        sink->on_record(record);
    }
}

void AuditTrail::append_entry(const Record& record) {
    Entry entry;
    entry.sequence = record.sequence;
    entry.start = record.start;
    entry.end = record.end;
    entry.header_end = record.header_end;
    entry.body_start = record.body_start;
    entry.body_end = record.body_end;
    entry.marker_offset = record.marker_offset;
    entry.revision_offset = record.header.revision_offset;
    entry.reject_offset = record.reject_offset;
    entry.duplicate_of = record.duplicate_of;
    entry.type = record.header.type;
    entry.station = record.header.station;
    entry.revision = record.header.revision;
    entry.decision = record.decision;
    entry.reject = record.reject;
    entry.revision_token = record.header.revision_token_index;
    entry.has_duplicate = record.has_duplicate_of;

    const std::string detail_line = entry_line(entry, true);
    const std::uint64_t size = entry_size(detail_line);
    if (record.decision == Decision::Rejected) {
        const std::string anchor_line = entry_line(entry, false);
        const std::uint64_t anchor_size = entry_size(anchor_line);
        if (anchor_bytes_ + anchor_size <= kAnchorSoftCap) {
            reject_anchors_.push_back(entry);
            anchor_bytes_ += anchor_size;
        } else {
            ++dropped_reject_anchors_;
            truncated_ = true;
        }
    }

    details_.push_back(std::move(entry));
    detail_bytes_ += size;
    if (detail_bytes_ > kDetailSoftCap) {
        trim_details();
    }
    if (detail_capped_) {
        trim_details();
    }
}

void AuditTrail::trim_details() {
    while (details_.size() > kRecentDetailLimit) {
        const std::string line = entry_line(details_.front(), true);
        const std::uint64_t size = entry_size(line);
        detail_bytes_ = detail_bytes_ >= size ? detail_bytes_ - size : 0U;
        details_.pop_front();
        ++dropped_details_;
        truncated_ = true;
    }
    detail_capped_ = true;
}

bool AuditTrail::write(const std::string& path, const RunStats& stats,
                       const PendingView& pending_view) {
    std::FILE* file = std::fopen(path.c_str(), "wb");
    if (file == nullptr) {
        return false;
    }
    archive_bytes_ = 0U;

    auto write_line = [&](const std::string& line) {
        if (archive_bytes_ + line.size() + kFooterReserve > kArchiveLimit) {
            truncated_ = true;
            return false;
        }
        if (std::fwrite(line.data(), 1U, line.size(), file) != line.size()) {
            return false;
        }
        archive_bytes_ += line.size();
        return true;
    };

    std::string header;
    header += "{\"kind\":\"archive_header\",\"version\":1";
    header += ",\"archive_limit_bytes\":" + json_number(kArchiveLimit);
    header += ",\"records_total\":" + json_number(stats.records_total);
    header += ",\"accepted\":" + json_number(stats.accepted_records);
    header += ",\"duplicates\":" + json_number(stats.duplicate_records);
    header += ",\"rejected\":" + json_number(stats.rejected_records);
    header += ",\"pending_observations\":" +
              json_number(stats.pending_observations);
    header += ",\"pending_after_finish\":" +
              json_number(stats.pending_after_finish);
    header += ",\"last_pending_record_start\":" +
              json_number(stats.last_pending_record_start);
    header += ",\"last_pending_last_byte\":" +
              json_number(stats.last_pending_last_byte);
    header += ",\"last_pending_anchor\":" +
              json_number(stats.last_pending_anchor);
    header += ",\"pending_active_after_run\":" + json_bool(pending_view.active);
    header += ",\"dedup_rule\":\"first_complete_message_wins\"";
    header += ",\"byte_offsets\":\"half_open\"}\n";
    if (!write_line(header)) {
        std::fclose(file);
        return false;
    }

    const std::uint64_t detail_front =
        details_.empty() ? 0U : details_.front().sequence;
    const std::uint64_t detail_back =
        details_.empty() ? 0U : details_.back().sequence;
    bool stopped = false;
    std::uint64_t written_anchors = 0U;
    for (const auto& anchor : reject_anchors_) {
        if (!details_.empty() && anchor.sequence >= detail_front &&
            anchor.sequence <= detail_back) {
            continue;
        }
        const std::string line = entry_line(anchor, false);
        if (!write_line(line)) {
            stopped = true;
            break;
        }
        ++written_anchors;
    }
    std::uint64_t written_details = 0U;
    if (!stopped) {
        for (const auto& entry : details_) {
            const std::string line = entry_line(entry, true);
            if (!write_line(line)) {
                stopped = true;
                break;
            }
            ++written_details;
        }
    }

    std::string footer;
    footer += "{\"kind\":\"archive_end\",\"bytes\":" +
              json_number(archive_bytes_);
    footer += ",\"retained_details\":" + json_number(written_details);
    footer += ",\"retained_reject_anchors\":" +
              json_number(written_anchors);
    footer += ",\"dropped_details\":" + json_number(dropped_details_);
    footer += ",\"dropped_reject_anchors\":" +
              json_number(dropped_reject_anchors_);
    footer += ",\"truncated\":" + json_bool(truncated_);
    footer += "}\n";
    if (!write_line(footer)) {
        std::fclose(file);
        return false;
    }
    return std::fclose(file) == 0;
}

std::uint64_t AuditTrail::archive_bytes() const {
    return archive_bytes_;
}

std::uint64_t AuditTrail::retained_details() const {
    return details_.size();
}

std::uint64_t AuditTrail::retained_reject_anchors() const {
    return reject_anchors_.size();
}

std::uint64_t AuditTrail::dropped_details() const {
    return dropped_details_;
}

std::uint64_t AuditTrail::dropped_reject_anchors() const {
    return dropped_reject_anchors_;
}

bool AuditTrail::truncated() const {
    return truncated_;
}

} // namespace aerowx
