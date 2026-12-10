#include "aerowx/reference.hpp"

#include "aerowx/base64.hpp"

#include <algorithm>
#include <charconv>
#include <sstream>
#include <string_view>

namespace aerowx {
namespace {

bool parse_u64(std::string_view text, std::uint64_t& value) {
    if (text.empty()) {
        return false;
    }
    const auto result =
        std::from_chars(text.data(), text.data() + text.size(), value);
    return result.ec == std::errc{} && result.ptr == text.data() + text.size();
}

std::vector<std::string> split_tabs(const std::string& line) {
    std::vector<std::string> fields;
    std::size_t start = 0U;
    while (true) {
        const std::size_t tab = line.find('\t', start);
        if (tab == std::string::npos) {
            fields.push_back(line.substr(start));
            break;
        }
        fields.push_back(line.substr(start, tab - start));
        start = tab + 1U;
    }
    return fields;
}

} // namespace

ReferenceReader::ReferenceReader(const std::string& path) : stream_(path) {}

bool ReferenceReader::is_open() const {
    return stream_.is_open();
}

bool ReferenceReader::next(RefRecord& out, std::string* error) {
    std::string line;
    while (std::getline(stream_, line)) {
        if (!line.empty() && line.back() == '\r') {
            line.pop_back();
        }
        if (line.empty() || line[0] == '#') {
            continue;
        }
        const auto fields = split_tabs(line);
        if (fields.size() != 18U || fields[0] != "R") {
            pending_error_ =
                "malformed reference row at record " + std::to_string(consumed_);
            if (error != nullptr) {
                *error = pending_error_;
            }
            return false;
        }

        RefRecord record;
        if (!parse_u64(fields[1], record.sequence) ||
            !parse_u64(fields[2], record.start) ||
            !parse_u64(fields[3], record.end) ||
            !parse_u64(fields[4], record.header_end) ||
            !parse_u64(fields[5], record.body_start) ||
            !parse_u64(fields[6], record.body_end) ||
            !parse_u64(fields[7], record.marker_offset) ||
            !parse_u64(fields[11], record.revision_offset)) {
            pending_error_ =
                "invalid numeric reference field at record " +
                std::to_string(consumed_);
            if (error != nullptr) {
                *error = pending_error_;
            }
            return false;
        }
        if (fields[13] != "-") {
            if (!parse_u64(fields[13], record.duplicate_of)) {
                pending_error_ = "invalid duplicate reference field";
                if (error != nullptr) {
                    *error = pending_error_;
                }
                return false;
            }
            record.has_duplicate = true;
        }
        if (fields[15] != "-") {
            if (!parse_u64(fields[15], record.reject_offset)) {
                pending_error_ = "invalid reject offset reference field";
                if (error != nullptr) {
                    *error = pending_error_;
                }
                return false;
            }
            record.has_reject_offset = true;
        }
        record.type = fields[8];
        record.station = fields[9];
        record.revision = fields[10] == "-" ? "" : fields[10];
        record.decision = fields[12];
        record.reject = fields[14];
        if (!base64_decode(fields[16], record.body) ||
            !base64_decode(fields[17], record.raw_body)) {
            pending_error_ = "invalid base64 body in reference";
            if (error != nullptr) {
                *error = pending_error_;
            }
            return false;
        }
        out = std::move(record);
        ++consumed_;
        return true;
    }
    return false;
}

std::uint64_t ReferenceReader::consumed() const {
    return consumed_;
}

const std::string& ReferenceReader::error() const {
    return pending_error_;
}

bool read_reference_boundaries(const std::string& path,
                               std::vector<std::uint64_t>& boundaries,
                               std::string* error) {
    ReferenceReader reader(path);
    if (!reader.is_open()) {
        if (error != nullptr) {
            *error = "unable to open reference file";
        }
        return false;
    }
    boundaries.clear();
    RefRecord record;
    while (reader.next(record, error)) {
        boundaries.push_back(record.start);
        boundaries.push_back(record.end);
    }
    if (!reader.error().empty()) {
        if (error != nullptr) {
            *error = reader.error();
        }
        return false;
    }
    std::sort(boundaries.begin(), boundaries.end());
    boundaries.erase(std::unique(boundaries.begin(), boundaries.end()),
                     boundaries.end());
    return true;
}

ReferenceCompareSink::ReferenceCompareSink(const std::string& path)
    : reader_(path) {}

bool ReferenceCompareSink::opened() const {
    return reader_.is_open();
}

void ReferenceCompareSink::mark_difference(const Record& record,
                                           std::uint64_t offset,
                                           const std::string& field,
                                           const std::string& detail) {
    const std::uint64_t candidate =
        offset >= record.start ? offset : record.start;
    if (!result_.has_first_diff || candidate < result_.first_diff_byte) {
        result_.first_diff_byte = candidate;
        result_.first_diff_field = field;
        result_.has_first_diff = true;
    }
    if (result_.sample_differences.size() < 12U) {
        result_.sample_differences.push_back(
            "seq=" + std::to_string(record.sequence) + " field=" + field +
            " offset=" + std::to_string(offset) + " " + detail);
    }
}

void ReferenceCompareSink::on_record(const Record& actual) {
    ++result_.actual_records;
    if (done_) {
        result_.actual_extra = true;
        ++result_.differing_records;
        mark_difference(actual, actual.start, "extra_record",
                        "reference ended before actual stream");
        return;
    }

    RefRecord expected;
    std::string error;
    if (!reader_.next(expected, &error)) {
        done_ = true;
        result_.actual_extra = true;
        ++result_.differing_records;
        mark_difference(actual, actual.start, "extra_record",
                        error.empty() ? "reference ended" : error);
        return;
    }
    ++result_.expected_records;

    bool differs = false;
    auto check_u64 = [&](std::uint64_t lhs, std::uint64_t rhs,
                         const std::string& field) {
        if (lhs != rhs) {
            differs = true;
            mark_difference(actual, std::min(lhs, rhs), field,
                            "actual=" + std::to_string(lhs) +
                                " expected=" + std::to_string(rhs));
        }
    };
    auto check_string = [&](const std::string& lhs, const std::string& rhs,
                            const std::string& field) {
        if (lhs != rhs) {
            differs = true;
            mark_difference(actual, actual.start, field,
                            "actual=" + lhs + " expected=" + rhs);
        }
    };

    check_u64(actual.sequence, expected.sequence, "sequence");
    check_u64(actual.start, expected.start, "start");
    check_u64(actual.end, expected.end, "end");
    check_u64(actual.header_end, expected.header_end, "header_end");
    check_u64(actual.body_start, expected.body_start, "body_start");
    check_u64(actual.body_end, expected.body_end, "body_end");
    check_u64(actual.marker_offset, expected.marker_offset, "marker_offset");
    check_string(actual.header.type, expected.type, "type");
    check_string(actual.header.station, expected.station, "station");
    check_string(actual.header.revision, expected.revision, "revision");
    check_u64(actual.header.revision_offset, expected.revision_offset,
              "revision_offset");
    check_string(std::string(decision_name(actual.decision)), expected.decision,
                 "decision");
    check_string(std::string(reject_reason_name(actual.reject)),
                 expected.reject, "reject_reason");

    if (expected.decision == "accepted") {
        ++result_.expected_accepted;
        if (actual.decision == Decision::Rejected) {
            ++result_.false_reject;
        }
    } else if (expected.decision == "duplicate_superseded") {
        ++result_.expected_duplicates;
    } else {
        ++result_.expected_rejected;
    }
    if (actual.decision == Decision::Accepted &&
        expected.decision != "accepted") {
        ++result_.false_broadcast;
    }

    if (actual.has_duplicate_of != expected.has_duplicate ||
        (actual.has_duplicate_of &&
         actual.duplicate_of != expected.duplicate_of)) {
        differs = true;
        mark_difference(actual, actual.start, "duplicate_of",
                        "actual=" + std::to_string(actual.duplicate_of) +
                            " expected=" + std::to_string(expected.duplicate_of));
    }

    if (actual.reject_offset != expected.reject_offset &&
        !(actual.reject == RejectReason::None &&
          !expected.has_reject_offset)) {
        differs = true;
        mark_difference(actual, actual.reject_offset, "reject_offset",
                        "actual=" + std::to_string(actual.reject_offset) +
                            " expected=" + std::to_string(expected.reject_offset));
    }

    if (actual.raw_body != expected.raw_body) {
        differs = true;
        std::size_t index = 0U;
        const std::size_t common =
            std::min(actual.raw_body.size(), expected.raw_body.size());
        while (index < common && actual.raw_body[index] == expected.raw_body[index]) {
            ++index;
        }
        const std::uint64_t at = actual.body_start + index;
        mark_difference(actual, at, "raw_body",
                        "first differing raw body byte=" + std::to_string(at) +
                            " actual_len=" + std::to_string(actual.raw_body.size()) +
                            " expected_len=" + std::to_string(expected.raw_body.size()));
    }

    if (actual.body != expected.body) {
        differs = true;
        std::size_t index = 0U;
        const std::size_t common =
            std::min(actual.body.size(), expected.body.size());
        while (index < common && actual.body[index] == expected.body[index]) {
            ++index;
        }
        std::uint64_t at = actual.body_start + index;
        if (index < actual.decoded_offsets.size()) {
            at = actual.decoded_offsets[index];
        }
        mark_difference(actual, at, "body",
                        "first differing decoded body byte=" + std::to_string(at) +
                            " actual_len=" + std::to_string(actual.body.size()) +
                            " expected_len=" + std::to_string(expected.body.size()));
    }

    if (differs) {
        ++result_.differing_records;
    }
}

CompareResult ReferenceCompareSink::finish() {
    if (!done_) {
        RefRecord extra;
        std::string error;
        while (reader_.next(extra, &error)) {
            result_.reference_extra = true;
            ++result_.expected_records;
            ++result_.differing_records;
            if (!result_.has_first_diff ||
                extra.start < result_.first_diff_byte) {
                result_.first_diff_byte = extra.start;
                result_.has_first_diff = true;
                result_.first_diff_field = "missing_record";
            }
            if (result_.sample_differences.size() < 12U) {
                result_.sample_differences.push_back(
                    "missing seq=" + std::to_string(extra.sequence) +
                    " at=" + std::to_string(extra.start));
            }
        }
        done_ = true;
    }
    return result_;
}

} // namespace aerowx
