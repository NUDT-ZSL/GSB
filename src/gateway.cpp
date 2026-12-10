#include "aerowx/gateway.hpp"

#include <algorithm>
#include <array>
#include <limits>
#include <map>
#include <string_view>
#include <unordered_map>
#include <utility>
#include <vector>

namespace aerowx {
namespace {

constexpr std::array<std::string_view, 3> kTypes = {"METAR", "TAF", "SPECI"};

bool known_type(std::string_view text) {
    for (const auto type : kTypes) {
        if (text == type) {
            return true;
        }
    }
    return false;
}

bool plausible_station(std::string_view text) {
    if (text.size() < 2U || text.size() > 12U) {
        return false;
    }
    for (const char c : text) {
        const bool ok = (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
                        (c >= '0' && c <= '9');
        if (!ok) {
            return false;
        }
    }
    return true;
}

bool is_revision_token(std::string_view text) {
    if (text == "COR" || text == "AMD" || text == "REV" || text == "REVISION") {
        return true;
    }
    if (text.size() >= 4U && text.substr(0, 3U) == "REV") {
        for (const char c : text.substr(3)) {
            const bool ok = (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
                            (c >= '0' && c <= '9') || c == '-' || c == '_' || c == '.';
            if (!ok) {
                return false;
            }
        }
        return true;
    }
    if (text.size() >= 2U && text[0] == 'R') {
        for (const char c : text.substr(1)) {
            if (c < '0' || c > '9') {
                return false;
            }
        }
        return true;
    }
    return false;
}

struct Token {
    std::size_t begin = 0;
    std::size_t end = 0;
};

std::vector<Token> tokenize(std::string_view line) {
    std::vector<Token> tokens;
    std::size_t i = 0;
    while (i < line.size()) {
        while (i < line.size() && (line[i] == ' ' || line[i] == '\t')) {
            ++i;
        }
        if (i == line.size()) {
            break;
        }
        const std::size_t begin = i;
        while (i < line.size() && line[i] != ' ' && line[i] != '\t') {
            ++i;
        }
        tokens.push_back({begin, i});
    }
    return tokens;
}

std::string_view token_text(std::string_view line, const Token& token) {
    return line.substr(token.begin, token.end - token.begin);
}

bool parse_header(std::string_view raw_line, std::uint64_t line_offset,
                  std::uint64_t header_end, Header& out) {
    if (!raw_line.empty() && raw_line.back() == '\r') {
        raw_line.remove_suffix(1);
    }

    const auto tokens = tokenize(raw_line);
    if (tokens.size() < 2U) {
        return false;
    }

    const std::string_view type = token_text(raw_line, tokens[0]);
    if (!known_type(type)) {
        return false;
    }

    std::size_t station_index = 1U;
    std::size_t revision_index = std::numeric_limits<std::size_t>::max();
    if (type == "TAF" && tokens.size() >= 3U &&
        is_revision_token(token_text(raw_line, tokens[1]))) {
        revision_index = 1U;
        station_index = 2U;
    }

    const std::string_view station = token_text(raw_line, tokens[station_index]);
    if (!plausible_station(station)) {
        return false;
    }

    if (revision_index == std::numeric_limits<std::size_t>::max()) {
        for (std::size_t i = station_index + 1U; i < tokens.size(); ++i) {
            if (is_revision_token(token_text(raw_line, tokens[i]))) {
                revision_index = i;
                break;
            }
        }
    }

    out = Header{};
    out.type.assign(type);
    out.station.assign(station);
    if (revision_index != std::numeric_limits<std::size_t>::max()) {
        out.revision.assign(token_text(raw_line, tokens[revision_index]));
        out.revision_offset =
            line_offset + static_cast<std::uint64_t>(tokens[revision_index].begin);
        out.revision_token_index = static_cast<std::uint32_t>(revision_index);
    }
    out.header_end = header_end;
    out.line_end = line_offset + static_cast<std::uint64_t>(raw_line.size());
    return true;
}

std::string dedup_key(const Record& record) {
    if (record.header.revision.empty()) {
        return {};
    }
    std::string key = record.header.station;
    key.push_back('\x1f');
    key += record.header.revision;
    return key;
}

} // namespace

struct Gateway::Impl {
    enum class State : std::uint8_t { Seek, Header, Body };

    explicit Impl(GatewayOptions opts, RecordSink* record_sink)
        : options(opts), sink(record_sink) {
        body.reserve(8192U);
        raw_body.reserve(8192U);
        decoded_offsets.reserve(8192U);
        header_line.reserve(256U);
        line_start_pos = 0;
    }

    GatewayOptions options;
    RecordSink* sink = nullptr;
    RunStats run{};
    State state = State::Seek;
    std::uint64_t next_pos = 0;
    std::uint64_t current_start = 0;
    Header current_header;
    std::string header_line;
    std::uint64_t header_line_start = 0;

    std::string body;
    std::string raw_body;
    std::vector<std::uint64_t> decoded_offsets;
    std::uint64_t body_start = 0;
    std::uint64_t line_body_index = 0;
    std::uint64_t line_raw_index = 0;
    std::uint64_t line_start_pos = 0;
    std::uint64_t line_content_len = 0;
    std::uint64_t line_preceding_break_len = 0;
    bool line_first_unescaped_eq = false;
    bool line_first_eq_escaped = false;
    bool escaped = false;
    std::uint64_t escape_slash_pos = 0;
    bool last_decoded_cr_unescaped = false;
    bool ambiguous = false;
    std::uint64_t ambiguous_offset = 0;
    bool escaped_end_seen = false;
    std::uint64_t escaped_end_offset = 0;

    bool utf8_valid = true;
    std::uint8_t utf8_need = 0;
    std::uint8_t utf8_next_min = 0x80U;
    std::uint8_t utf8_next_max = 0xBFU;
    std::uint64_t utf8_seq_start_raw = 0;
    std::uint64_t utf8_invalid_raw = 0;

    std::unordered_map<std::string, std::uint64_t> seen;
    PendingView pending_view;

    std::map<std::uint64_t, std::vector<std::uint8_t>> reorder_queue;
    std::size_t reorder_bytes = 0;
    bool failed_flag = false;
    std::string failure;
    bool pending_was_active = false;

    void reset_body() {
        body.clear();
        raw_body.clear();
        decoded_offsets.clear();
        line_body_index = 0;
        line_raw_index = 0;
        line_start_pos = body_start;
        line_content_len = 0;
        line_preceding_break_len = 0;
        line_first_unescaped_eq = false;
        line_first_eq_escaped = false;
        escaped = false;
        escape_slash_pos = 0;
        last_decoded_cr_unescaped = false;
        ambiguous = false;
        ambiguous_offset = 0;
        escaped_end_seen = false;
        escaped_end_offset = 0;
        utf8_valid = true;
        utf8_need = 0;
        utf8_next_min = 0x80U;
        utf8_next_max = 0xBFU;
        utf8_seq_start_raw = 0;
        utf8_invalid_raw = 0;
    }

    void append_decoded(std::uint8_t value, std::uint64_t raw_offset,
                        bool was_escaped) {
        body.push_back(static_cast<char>(value));
        if (options.capture_decoded_offsets) {
            decoded_offsets.push_back(raw_offset);
        }

        if (line_content_len == 0U) {
            line_first_unescaped_eq = !was_escaped && value == '=';
            line_first_eq_escaped = was_escaped && value == '=';
        }
        ++line_content_len;
        if (!was_escaped) {
            last_decoded_cr_unescaped = value == '\r';
        }

        if (!utf8_valid) {
            return;
        }
        if (utf8_need == 0U) {
            if (value < 0x80U) {
                return;
            }
            if (value >= 0xC2U && value <= 0xDFU) {
                utf8_need = 1U;
                utf8_next_min = 0x80U;
                utf8_next_max = 0xBFU;
            } else if (value >= 0xE0U && value <= 0xEFU) {
                utf8_need = 2U;
                utf8_next_min = 0x80U;
                utf8_next_max = 0xBFU;
                if (value == 0xE0U) {
                    utf8_next_min = 0xA0U;
                } else if (value == 0xEDU) {
                    utf8_next_max = 0x9FU;
                }
            } else if (value >= 0xF0U && value <= 0xF4U) {
                utf8_need = 3U;
                utf8_next_min = 0x80U;
                utf8_next_max = 0xBFU;
                if (value == 0xF0U) {
                    utf8_next_min = 0x90U;
                } else if (value == 0xF4U) {
                    utf8_next_max = 0x8FU;
                }
            } else {
                utf8_valid = false;
                utf8_invalid_raw = raw_offset;
                return;
            }
            utf8_seq_start_raw = raw_offset;
            return;
        }

        if (value < utf8_next_min || value > utf8_next_max) {
            utf8_valid = false;
            utf8_invalid_raw = utf8_seq_start_raw;
            utf8_need = 0U;
            return;
        }
        utf8_next_min = 0x80U;
        utf8_next_max = 0xBFU;
        --utf8_need;
    }

    void append_plain_ascii(std::uint8_t value, bool was_escaped) {
        if (line_content_len == 0U) {
            line_first_unescaped_eq = !was_escaped && value == '=';
            line_first_eq_escaped = was_escaped && value == '=';
        }
        body.push_back(static_cast<char>(value));
        ++line_content_len;
        last_decoded_cr_unescaped = !was_escaped && value == '\r';
    }

    std::string_view line_view() const {
        return std::string_view(body).substr(
            static_cast<std::size_t>(line_body_index),
            static_cast<std::size_t>(line_content_len));
    }

    bool trim_cr_before_lf() {
        if (!last_decoded_cr_unescaped || line_content_len == 0U) {
            return false;
        }
        if (!body.empty() && body.back() == '\r') {
            body.pop_back();
            if (options.capture_decoded_offsets && !decoded_offsets.empty()) {
                decoded_offsets.pop_back();
            }
        }
        --line_content_len;
        last_decoded_cr_unescaped = false;
        return true;
    }

    void trim_preceding_break() {
        if (line_preceding_break_len == 0U) {
            return;
        }
        if (!body.empty() && body.back() == '\n') {
            body.pop_back();
            if (options.capture_decoded_offsets && !decoded_offsets.empty()) {
                decoded_offsets.pop_back();
            }
        }
        if (options.capture_raw_body &&
            raw_body.size() >= line_preceding_break_len) {
            raw_body.resize(raw_body.size() -
                            static_cast<std::size_t>(line_preceding_break_len));
        }
    }

    RejectReason current_body_reject() const {
        if (!utf8_valid) {
            return RejectReason::InvalidUtf8;
        }
        if (escaped) {
            return RejectReason::TrailingEscape;
        }
        if (ambiguous) {
            return RejectReason::AmbiguousEndMarker;
        }
        if (utf8_need != 0U) {
            return RejectReason::TruncatedUtf8;
        }
        if (escaped_end_seen) {
            return RejectReason::EscapedEndMarker;
        }
        return RejectReason::MissingEndMarker;
    }

    std::uint64_t current_body_reject_offset(RejectReason reason) const {
        switch (reason) {
        case RejectReason::InvalidUtf8:
            return utf8_invalid_raw;
        case RejectReason::TrailingEscape:
            return escape_slash_pos;
        case RejectReason::AmbiguousEndMarker:
            return ambiguous_offset;
        case RejectReason::TruncatedUtf8:
            return utf8_seq_start_raw;
        case RejectReason::EscapedEndMarker:
            return escaped_end_offset;
        case RejectReason::MissingEndMarker:
            return next_pos;
        default:
            return next_pos;
        }
    }

    void start_record(std::uint64_t start) {
        current_start = start;
        header_line.clear();
        header_line_start = start;
        current_header = Header{};
        state = State::Header;
    }

    void start_body(const Header& header, std::uint64_t body_begin) {
        current_header = header;
        body_start = body_begin;
        current_header.header_end = body_begin;
        reset_body();
        state = State::Body;
    }

    void emit_record(Record& record) {
        record.sequence = run.records_total++;
        if (record.decision == Decision::Accepted) {
            const std::string key = dedup_key(record);
            if (!key.empty()) {
                const auto found = seen.find(key);
                if (found != seen.end()) {
                    record.decision = Decision::Duplicate;
                    record.has_duplicate_of = true;
                    record.duplicate_of = found->second;
                    ++run.duplicate_records;
                } else {
                    seen.emplace(key, record.sequence);
                    ++run.accepted_records;
                    ++run.broadcastable_unique;
                }
            } else {
                ++run.accepted_records;
                ++run.broadcastable_unique;
            }
        } else if (record.decision == Decision::Duplicate) {
            ++run.duplicate_records;
        } else {
            ++run.rejected_records;
        }
        if (sink != nullptr) {
            sink->on_record(record);
        }
    }

    void emit_rejected_current(std::uint64_t end, RejectReason reason,
                               std::uint64_t reason_offset) {
        Record record;
        record.start = current_start;
        record.end = end;
        record.header_end = current_header.header_end;
        record.body_start = body_start;
        record.body_end = options.capture_raw_body
            ? body_start + static_cast<std::uint64_t>(raw_body.size())
            : end;
        record.marker_offset = 0;
        record.header = current_header;
        record.body = body;
        record.raw_body = raw_body;
        if (options.capture_decoded_offsets) {
            record.decoded_offsets = decoded_offsets;
        }
        record.decision = Decision::Rejected;
        record.reject = reason;
        record.reject_offset = reason_offset;
        record.utf8_valid = utf8_valid && utf8_need == 0U;
        emit_record(record);
    }

    void emit_header_failure(std::uint64_t end, RejectReason reason,
                             std::uint64_t reason_offset) {
        Record record;
        record.start = current_start;
        record.end = end;
        record.header_end = end;
        record.body_start = end;
        record.body_end = end;
        record.decision = Decision::Rejected;
        record.reject = reason;
        record.reject_offset = reason_offset;
        current_header.type.clear();
        current_header.station.clear();
        current_header.revision.clear();
        record.header = current_header;
        emit_record(record);
    }

    void consume_header_byte(std::uint8_t value, std::uint64_t pos) {
        if (value == '\n') {
            header_line.push_back(static_cast<char>(value));
            std::string_view line(header_line);
            if (!line.empty() && line.back() == '\n') {
                line.remove_suffix(1);
            }
            if (!line.empty() && line.back() == '\r') {
                line.remove_suffix(1);
            }
            Header parsed;
            const std::uint64_t end = pos + 1U;
            if (parse_header(line, header_line_start, end, parsed)) {
                start_body(parsed, end);
            } else {
                RejectReason reason = RejectReason::InvalidHeader;
                const auto tokens = tokenize(line);
                if (tokens.empty() || !known_type(token_text(line, tokens[0]))) {
                    reason = RejectReason::StrayBytes;
                }
                emit_header_failure(end, reason, header_line_start);
                state = State::Seek;
            }
            return;
        }
        header_line.push_back(static_cast<char>(value));
    }

    void finalize_marker(std::uint64_t marker_pos, std::uint64_t marker_end) {
        body.resize(static_cast<std::size_t>(line_body_index));
        if (options.capture_raw_body) {
            raw_body.resize(static_cast<std::size_t>(line_raw_index));
        }
        if (options.capture_decoded_offsets) {
            decoded_offsets.resize(static_cast<std::size_t>(line_body_index));
        }
        trim_preceding_break();

        Record record;
        record.start = current_start;
        record.end = marker_end;
        record.header_end = current_header.header_end;
        record.body_start = body_start;
        if (options.capture_raw_body) {
            record.body_end =
                body_start + static_cast<std::uint64_t>(raw_body.size());
        } else {
            record.body_end =
                marker_pos >= line_preceding_break_len
                    ? marker_pos - line_preceding_break_len
                    : marker_pos;
            if (record.body_end < body_start) {
                record.body_end = body_start;
            }
        }
        record.marker_offset = marker_pos;
        record.header = current_header;
        record.body = body;
        record.raw_body = raw_body;
        if (options.capture_decoded_offsets) {
            record.decoded_offsets = decoded_offsets;
        }

        RejectReason reason = RejectReason::None;
        std::uint64_t reason_offset = marker_pos;
        if (!utf8_valid) {
            reason = RejectReason::InvalidUtf8;
            reason_offset = utf8_invalid_raw;
        } else if (utf8_need != 0U) {
            reason = RejectReason::TruncatedUtf8;
            reason_offset = utf8_seq_start_raw;
        } else if (ambiguous) {
            reason = RejectReason::AmbiguousEndMarker;
            reason_offset = ambiguous_offset;
        }

        record.decision = reason == RejectReason::None
            ? Decision::Accepted
            : Decision::Rejected;
        record.reject = reason;
        record.reject_offset = reason_offset;
        record.utf8_valid = utf8_valid && utf8_need == 0U;
        emit_record(record);
        state = State::Seek;
        reset_body();
    }

    bool maybe_recover_at_line(std::uint64_t pos) {
        if (!options.recover_at_header_line || line_content_len < 5U) {
            return false;
        }
        const std::string_view line = line_view();
        if (!line.starts_with("METAR ") && !line.starts_with("TAF ") &&
            !line.starts_with("SPECI ")) {
            return false;
        }
        Header parsed;
        if (!parse_header(line, line_start_pos, pos + 1U, parsed)) {
            return false;
        }

        const RejectReason reason = current_body_reject();
        const std::uint64_t reason_offset =
            reason == RejectReason::MissingEndMarker
                ? line_start_pos
                : current_body_reject_offset(reason);
        body.resize(static_cast<std::size_t>(line_body_index));
        if (options.capture_raw_body) {
            raw_body.resize(static_cast<std::size_t>(line_raw_index));
        }
        if (options.capture_decoded_offsets) {
            decoded_offsets.resize(static_cast<std::size_t>(line_body_index));
        }
        emit_rejected_current(line_start_pos, reason, reason_offset);

        current_start = line_start_pos;
        start_body(parsed, pos + 1U);
        return true;
    }

    void consume_body_byte(std::uint8_t value, std::uint64_t pos) {
        if (escaped) {
            if (options.capture_raw_body) {
                raw_body.push_back(static_cast<char>(value));
            }
            append_decoded(value, pos, true);
            escaped = false;
            return;
        }

        if (value == '\\') {
            if (options.capture_raw_body) {
                raw_body.push_back('\\');
            }
            escaped = true;
            escape_slash_pos = pos;
            return;
        }

        if (value == '\n') {
            if (options.capture_raw_body) {
                raw_body.push_back('\n');
            }
            const bool crlf = trim_cr_before_lf();
            const std::uint64_t break_len = crlf ? 2U : 1U;
            const std::string_view line = line_view();
            const bool exact_unescaped_end =
                line.size() == 1U && line[0] == '=' && !line_first_eq_escaped;
            const bool exact_escaped_end =
                line.size() == 1U && line[0] == '=' && line_first_eq_escaped;

            if (exact_unescaped_end) {
                finalize_marker(line_start_pos, pos + 1U);
                return;
            }

            if (exact_escaped_end) {
                escaped_end_seen = true;
                escaped_end_offset = line_start_pos;
            } else if (line_first_unescaped_eq && line.size() != 1U && !ambiguous) {
                ambiguous = true;
                ambiguous_offset = line_start_pos;
            }

            if (maybe_recover_at_line(pos)) {
                return;
            }

            append_decoded('\n', pos, false);
            line_body_index = body.size();
            line_raw_index = raw_body.size();
            line_start_pos = pos + 1U;
            line_content_len = 0U;
            line_first_unescaped_eq = false;
            line_first_eq_escaped = false;
            last_decoded_cr_unescaped = false;
            line_preceding_break_len = break_len;
            return;
        }

        if (options.capture_raw_body) {
            raw_body.push_back(static_cast<char>(value));
        }
        append_decoded(value, pos, false);
        if (value != '\r') {
            last_decoded_cr_unescaped = false;
        }
    }

    void consume_byte(std::uint8_t value, std::uint64_t pos) {
        switch (state) {
        case State::Seek:
            if (value == '\n' || value == '\r') {
                return;
            }
            start_record(pos);
            consume_header_byte(value, pos);
            return;
        case State::Header:
            consume_header_byte(value, pos);
            return;
        case State::Body:
            consume_body_byte(value, pos);
            return;
        }
    }

    void update_pending_view() {
        pending_view.active = true;
        pending_view.record_start = current_start;
        pending_view.body_start = state == State::Body ? body_start : 0U;
        pending_view.last_byte = next_pos == 0U ? 0U : next_pos - 1U;
        pending_view.wait_anchor = next_pos;
        if (state == State::Body && escaped) {
            pending_view.wait_anchor = escape_slash_pos;
        } else if (state == State::Body && utf8_need != 0U) {
            pending_view.wait_anchor = utf8_seq_start_raw;
        }
        run.last_pending_record_start = pending_view.record_start;
        run.last_pending_last_byte = pending_view.last_byte;
        run.last_pending_anchor = pending_view.wait_anchor;
    }

    void note_feed_end() {
        if (state != State::Seek) {
            if (!pending_was_active) {
                ++run.pending_observations;
                if (run.pending_peak < 1U) {
                    run.pending_peak = 1U;
                }
                pending_was_active = true;
                update_pending_view();
            }
        } else {
            pending_was_active = false;
            pending_view = PendingView{};
        }
    }

    void feed_byte(std::uint8_t value) {
        const bool plain = state == State::Body &&
                           !options.capture_raw_body &&
                           !options.capture_decoded_offsets && value < 0x80U &&
                           utf8_need == 0U;
        if (plain && (escaped || (value != '\\' && value != '\n'))) {
            append_plain_ascii(value, escaped);
            escaped = false;
        } else {
            consume_byte(value, next_pos);
        }
        ++next_pos;
        ++run.stream_bytes;
        note_feed_end();
    }

    std::size_t consume_ascii_run(const std::uint8_t* data, std::size_t size) {
        if (state != State::Body || escaped || options.capture_raw_body ||
            options.capture_decoded_offsets || utf8_need != 0U) {
            return 0U;
        }
        std::size_t count = 0U;
        while (count < size) {
            const std::uint8_t value = data[count];
            if (value == '\\' || value == '\n' || value >= 0x80U) {
                break;
            }
            ++count;
        }
        if (count == 0U) {
            return 0U;
        }
        if (line_content_len == 0U) {
            line_first_unescaped_eq = data[0] == '=';
            line_first_eq_escaped = false;
        }
        body.append(reinterpret_cast<const char*>(data), count);
        line_content_len += count;
        last_decoded_cr_unescaped = data[count - 1U] == '\r';
        return count;
    }

    void feed(const std::uint8_t* data, std::size_t size) {
        std::size_t i = 0U;
        while (i < size) {
            const std::size_t segment =
                consume_ascii_run(data + i, size - i);
            if (segment != 0U) {
                i += segment;
                next_pos += segment;
                continue;
            }
            if (state == State::Body && !escaped &&
                !options.capture_raw_body && !options.capture_decoded_offsets &&
                utf8_need == 0U && data[i] == '\\' && i + 1U < size &&
                data[i + 1U] < 0x80U) {
                append_plain_ascii(data[i + 1U], true);
                i += 2U;
                next_pos += 2U;
                continue;
            }
            consume_byte(data[i], next_pos);
            ++next_pos;
            ++i;
        }
        run.stream_bytes += size;
        note_feed_end();
    }

    void finish_impl() {
        if (state == State::Header) {
            RejectReason reason = RejectReason::IncompleteHeader;
            if (!header_line.empty()) {
                std::string_view line(header_line);
                if (!line.empty() && line.back() == '\r') {
                    line.remove_suffix(1);
                }
                const auto tokens = tokenize(line);
                if (tokens.empty() || !known_type(token_text(line, tokens[0]))) {
                    reason = RejectReason::StrayBytes;
                }
            }
            emit_header_failure(
                next_pos, reason,
                header_line.empty() ? current_start : header_line_start);
            state = State::Seek;
        } else if (state == State::Body) {
            if (!escaped && !ambiguous && utf8_valid && utf8_need == 0U) {
                const std::string_view line = line_view();
                if (line.size() == 1U && line[0] == '=' && !line_first_eq_escaped) {
                    finalize_marker(line_start_pos, next_pos);
                } else if (line.size() == 1U && line[0] == '=' &&
                           line_first_eq_escaped) {
                    escaped_end_seen = true;
                    escaped_end_offset = line_start_pos;
                } else if (line_first_unescaped_eq && line.size() != 1U) {
                    ambiguous = true;
                    ambiguous_offset = line_start_pos;
                }
            }
            if (state == State::Body) {
                const RejectReason reason = current_body_reject();
                const std::uint64_t reason_offset = current_body_reject_offset(reason);
                emit_rejected_current(next_pos, reason, reason_offset);
                state = State::Seek;
            }
        }
        if (state != State::Seek) {
            ++run.pending_unresolved_at_finish;
        }
        pending_view.active = false;
        run.pending_after_finish = 0U;
    }

    bool queue_chunk(std::uint64_t offset, const std::uint8_t* data,
                     std::size_t size, std::string* error) {
        if (offset < next_pos) {
            const std::uint64_t skip64 = next_pos - offset;
            if (skip64 >= size) {
                return true;
            }
            const std::size_t skip = static_cast<std::size_t>(skip64);
            data += skip;
            size -= skip;
            offset = next_pos;
        }

        const auto existing = reorder_queue.find(offset);
        if (existing != reorder_queue.end()) {
            if (existing->second.size() >= size) {
                return true;
            }
            reorder_bytes -= existing->second.size();
            existing->second.assign(data, data + size);
            reorder_bytes += size;
            return true;
        }

        if (reorder_bytes + size > options.reorder_capacity_bytes) {
            failed_flag = true;
            failure = "reorder window capacity exceeded";
            if (error != nullptr) {
                *error = failure;
            }
            return false;
        }

        reorder_queue.emplace(offset, std::vector<std::uint8_t>(data, data + size));
        reorder_bytes += size;
        run.reorder_queued_bytes += size;
        if (run.reorder_peak_bytes < reorder_bytes) {
            run.reorder_peak_bytes = reorder_bytes;
        }
        return true;
    }

    void drain_queue() {
        while (true) {
            auto it = reorder_queue.begin();
            if (it == reorder_queue.end() || it->first != next_pos) {
                break;
            }
            std::vector<std::uint8_t> chunk = std::move(it->second);
            reorder_queue.erase(it);
            reorder_bytes -= chunk.size();
            run.reassembled_bytes += chunk.size();
            feed(chunk.data(), chunk.size());
        }
    }
};

std::string_view decision_name(Decision value) {
    switch (value) {
    case Decision::Accepted:
        return "accepted";
    case Decision::Duplicate:
        return "duplicate_superseded";
    case Decision::Rejected:
        return "rejected";
    }
    return "unknown";
}

std::string_view reject_reason_name(RejectReason value) {
    switch (value) {
    case RejectReason::None:
        return "none";
    case RejectReason::InvalidHeader:
        return "INVALID_HEADER";
    case RejectReason::IncompleteHeader:
        return "INCOMPLETE_HEADER";
    case RejectReason::AmbiguousEndMarker:
        return "AMBIGUOUS_END_MARKER";
    case RejectReason::TrailingEscape:
        return "TRAILING_ESCAPE";
    case RejectReason::EscapedEndMarker:
        return "ESCAPED_END_MARKER";
    case RejectReason::TruncatedUtf8:
        return "TRUNCATED_UTF8";
    case RejectReason::InvalidUtf8:
        return "INVALID_UTF8";
    case RejectReason::MissingEndMarker:
        return "MISSING_END_MARKER";
    case RejectReason::StrayBytes:
        return "STRAY_BYTES";
    case RejectReason::ReorderGap:
        return "REORDER_GAP";
    case RejectReason::ReorderCapacity:
        return "REORDER_CAPACITY";
    case RejectReason::OverlapMismatch:
        return "OVERLAP_MISMATCH";
    }
    return "UNKNOWN";
}

Gateway::Gateway(GatewayOptions options, RecordSink* sink)
    : impl_(std::make_unique<Impl>(options, sink)) {}

Gateway::~Gateway() = default;

bool Gateway::receive(std::uint64_t wire_offset, const std::uint8_t* data,
                      std::size_t size, std::string* error) {
    if (impl_->failed_flag) {
        if (error != nullptr) {
            *error = impl_->failure;
        }
        return false;
    }
    if (size == 0U) {
        return true;
    }
    if (wire_offset == impl_->next_pos) {
        impl_->feed(data, size);
        if (!impl_->reorder_queue.empty()) {
            impl_->drain_queue();
        }
        return true;
    }
    if (wire_offset < impl_->next_pos) {
        const std::uint64_t overlap = impl_->next_pos - wire_offset;
        if (overlap >= size) {
            return true;
        }
        data += static_cast<std::size_t>(overlap);
        size -= static_cast<std::size_t>(overlap);
        wire_offset += overlap;
        impl_->feed(data, size);
        if (!impl_->reorder_queue.empty()) {
            impl_->drain_queue();
        }
        return true;
    }
    return impl_->queue_chunk(wire_offset, data, size, error);
}

void Gateway::receive_in_order(const std::uint8_t* data, std::size_t size) {
    if (size != 0U) {
        impl_->feed(data, size);
    }
}

void Gateway::receive_byte_in_order(std::uint8_t value) {
    impl_->feed_byte(value);
}

void Gateway::receive_byte_run_in_order(const std::uint8_t* data,
                                        std::size_t size) {
    if (size != 0U) {
        impl_->feed(data, size);
    }
}

void Gateway::finish() {
    if (impl_->failed_flag) {
        return;
    }
    if (!impl_->reorder_queue.empty()) {
        impl_->failed_flag = true;
        impl_->failure = "stream finished with a reorder gap";
        Record record;
        record.start = impl_->next_pos;
        record.end = impl_->next_pos;
        record.decision = Decision::Rejected;
        record.reject = RejectReason::ReorderGap;
        record.reject_offset = impl_->reorder_queue.begin()->first;
        impl_->emit_record(record);
    }
    impl_->finish_impl();
}

const RunStats& Gateway::stats() const {
    return impl_->run;
}

PendingView Gateway::pending() const {
    PendingView view = impl_->pending_view;
    if (view.active) {
        if (impl_->state == Impl::State::Header) {
            view.reason = "awaiting_header_line_feed";
        } else if (impl_->escaped) {
            view.reason = "awaiting_escape_continuation";
        } else if (impl_->utf8_need != 0U) {
            view.reason = "awaiting_utf8_continuation";
        } else {
            view.reason = "awaiting_bulletin_end_marker";
        }
    }
    return view;
}

std::uint64_t Gateway::next_expected_offset() const {
    return impl_->next_pos;
}

bool Gateway::failed() const {
    return impl_->failed_flag;
}

std::string Gateway::failure_reason() const {
    return impl_->failure;
}

} // namespace aerowx
