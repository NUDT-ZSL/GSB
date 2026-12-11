#pragma once

#include <cstdint>
#include <functional>
#include <string>
#include <vector>

namespace brm {

using ByteOffset = std::uint64_t;

struct ByteRange {
    ByteOffset begin = 0;
    ByteOffset end = 0;
    bool operator==(const ByteRange&) const = default;
};

struct Attribute {
    std::string name;
    std::string value;
    ByteRange range{};
};

struct SourceSegment {
    std::string kind;
    std::string text;
    ByteRange range{};
    ByteRange token_range{};
    std::string path;
    std::vector<Attribute> attributes;
    std::string pending_id;
};

struct Diagnostic {
    std::string code;
    std::string category;
    std::string severity;
    std::string message;
    ByteRange range{};
    std::string path;
};

struct PendingFragment {
    std::string id;
    std::string kind;
    ByteRange range{};
    std::string record_id;
    std::string path;
    std::string hex_prefix;
    std::string detail;
};

struct RecordResult {
    std::uint64_t ordinal = 0;
    std::string record_id;
    std::string observation_point;
    std::string path;
    std::string xpath;
    ByteRange record_range{};
    ByteRange description_range{};
    ByteRange content_range{};
    std::string merged_text;
    std::vector<SourceSegment> sources;
    std::vector<std::string> source_sequence;
    std::vector<ByteRange> source_ranges;
    std::vector<std::string> merge_source_sequence;
    std::vector<ByteRange> merge_source_ranges;
    std::vector<std::string> resolved_pending_ids;
    std::string status;
    std::string verdict;
    std::string reason_code;
    std::string reason_category;
    std::vector<Diagnostic> diagnostics;
    std::uint64_t finalize_ns = 0;
    bool tail_truncated = false;
    bool empty_description = false;
};

struct ParserOptions {
    std::vector<std::string> record_names = {
        "record", "observation-record", "recapture-record", "capture-record",
        "记录", "观测记录", "重捕记录"
    };
    std::vector<std::string> description_names = {
        "description", "desc", "free-text", "free_text", "narrative",
        "remarks", "remark", "note", "notes", "描述", "自由文本", "备注", "说明"
    };
    std::vector<std::string> id_attribute_names = {
        "id", "record-id", "record_id", "record-no", "record_no",
        "record-number", "记录编号", "编号"
    };
    std::vector<std::string> station_attribute_names = {
        "station", "station-id", "station_id", "station-code",
        "observation-point", "observation_point", "site", "site-id",
        "point", "location", "观测点", "站点", "观测站点"
    };
    std::vector<std::string> pending_markers = {
        "【待补】", "【待核实】", "【待补充】", "【待补录】", "【待确认】",
        "TODO", "TBD", "PENDING", "UNKNOWN", "{{PENDING}}", "${PENDING}",
        "__MISSING__", "待补充", "待核实", "信息缺失"
    };
    bool normalize_line_endings = true;
    bool recover_malformed = false;
};

struct ParseMetrics {
    std::uint64_t bytes = 0;
    std::uint64_t records_started = 0;
    std::uint64_t results = 0;
    std::uint64_t ready = 0;
    std::uint64_t resend = 0;
    std::uint64_t reject = 0;
    std::uint64_t incomplete = 0;
    std::vector<std::uint64_t> finalize_latencies_ns;
};

using RecordSink = std::function<void(const RecordResult&)>;

constexpr const char* kStatusReady = "READY";
constexpr const char* kStatusResend = "RESEND";
constexpr const char* kStatusReject = "REJECT";
constexpr const char* kStatusIncomplete = "INCOMPLETE";

constexpr const char* kVerdictFinalizable = "FINALIZABLE";
constexpr const char* kVerdictNeedResend = "NEED_RESEND";
constexpr const char* kVerdictRejected = "REJECTED";
constexpr const char* kVerdictUnconverged = "UNCONVERGED";

} // namespace brm
