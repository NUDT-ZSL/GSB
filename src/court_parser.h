#ifndef COURT_STREAM_PARSER_H
#define COURT_STREAM_PARSER_H

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

namespace courtstream {

using u8 = std::uint8_t;
using u32 = std::uint32_t;
using u64 = std::uint64_t;

enum class Verdict { Accepted, Rejected, ResendRequired };

inline const char *verdictName(Verdict verdict) {
    switch (verdict) {
    case Verdict::Accepted: return "accepted";
    case Verdict::Rejected: return "rejected";
    case Verdict::ResendRequired: return "resend_required";
    }
    return "unknown";
}

struct FieldRecord {
    u64 object_index = 0;
    u64 field_index = 0;
    std::string path;
    std::string value_type;
    std::string lexical_type;
    std::string value_json = "null";
    std::string partial_value_json;
    std::string raw_lexeme;
    bool has_key = false;
    u64 key_start_byte = 0;
    u64 key_end_byte = 0;
    u64 start_byte = 0;
    u64 end_byte = 0;
    u64 evidence_start_byte = 0;
    u64 evidence_end_byte = 0;
    Verdict verdict = Verdict::Rejected;
    std::string reason_code;
    std::string reason;
};

struct ResendItem {
    u64 object_index = 0;
    u64 field_index = 0;
    std::string path;
    std::string category;
    std::string reason;
    u64 start_byte = 0;
    u64 end_byte = 0;
    u64 basis_start_byte = 0;
    u64 basis_end_byte = 0;
};

struct AuditEntry {
    u64 seq = 0;
    u64 object_index = 0;
    u64 field_index = 0;
    std::string path;
    std::string value_type;
    std::string verdict;
    std::string reason_code;
    u64 start_byte = 0;
    u64 end_byte = 0;
    u64 evidence_start_byte = 0;
    u64 evidence_end_byte = 0;
};

class RecordSink {
public:
    virtual ~RecordSink() = default;
    virtual void onObjectStarted(u64 object_index, u64 start_byte) = 0;
    virtual void onObjectCompleted(u64 object_index, u64 start_byte,
                                   u64 end_byte, u64 field_count) = 0;
    virtual void onField(const FieldRecord &record) = 0;
    virtual void onResend(const ResendItem &item) = 0;
    virtual void onSyntaxError(u64 byte_offset, const std::string &message) {
        (void)byte_offset;
        (void)message;
    }
};

inline void appendJsonQuotedBytes(std::string &out, const char *value,
                                 size_t value_size) {
    out.push_back('"');
    size_t i = 0;
    while (i < value_size) {
        const unsigned char ch = static_cast<unsigned char>(value[i]);
        if (ch == '"') { out += "\\\""; ++i; continue; }
        if (ch == '\\') { out += "\\\\"; ++i; continue; }
        if (ch == '\b') { out += "\\b"; ++i; continue; }
        if (ch == '\f') { out += "\\f"; ++i; continue; }
        if (ch == '\n') { out += "\\n"; ++i; continue; }
        if (ch == '\r') { out += "\\r"; ++i; continue; }
        if (ch == '\t') { out += "\\t"; ++i; continue; }
        if (ch < 0x20) {
            char buffer[8];
            std::snprintf(buffer, sizeof(buffer), "\\u%04x",
                          static_cast<unsigned>(ch));
            out += buffer;
            ++i;
            continue;
        }
        if (ch < 0x80) {
            out.push_back(static_cast<char>(ch));
            ++i;
            continue;
        }

        size_t sequence_length = 0;
        u32 codepoint = 0;
        if ((ch & 0xe0u) == 0xc0u) {
            sequence_length = 2;
            codepoint = ch & 0x1fu;
        } else if ((ch & 0xf0u) == 0xe0u) {
            sequence_length = 3;
            codepoint = ch & 0x0fu;
        } else if ((ch & 0xf8u) == 0xf0u) {
            sequence_length = 4;
            codepoint = ch & 0x07u;
        }
        bool valid_utf8 = sequence_length != 0 &&
                          i + sequence_length <= value_size;
        if (valid_utf8) {
            for (size_t k = 1; k < sequence_length; ++k) {
                const unsigned char continuation =
                    static_cast<unsigned char>(value[i + k]);
                if ((continuation & 0xc0u) != 0x80u) {
                    valid_utf8 = false;
                    break;
                }
                codepoint = (codepoint << 6) | (continuation & 0x3fu);
            }
            if (codepoint > 0x10ffffu ||
                (codepoint >= 0xd800u && codepoint <= 0xdfffu)) {
                valid_utf8 = false;
            }
            if (sequence_length == 2 && codepoint < 0x80u) valid_utf8 = false;
            if (sequence_length == 3 && codepoint < 0x800u) valid_utf8 = false;
            if (sequence_length == 4 && codepoint < 0x10000u) valid_utf8 = false;
        }

        if (valid_utf8) {
            out.append(value + i, sequence_length);
            i += sequence_length;
        } else {
            out += "\\ufffd";
            ++i;
        }
    }
    out.push_back('"');
}

inline void appendJsonQuoted(std::string &out, const std::string &value) {
    appendJsonQuotedBytes(out, value.data(), value.size());
}

inline void appendJsonQuotedCString(std::string &out, const char *value) {
    appendJsonQuotedBytes(out, value, std::strlen(value));
}

inline std::string quoteJson(const std::string &value) {
    std::string result;
    result.reserve(value.size() + 2);
    appendJsonQuoted(result, value);
    return result;
}

inline bool isJsonDigit(u8 ch) { return ch >= '0' && ch <= '9'; }

inline bool isNumberTerminator(u8 ch) {
    return ch == ' ' || ch == '\t' || ch == '\n' || ch == '\r' ||
           ch == ',' || ch == '}' || ch == ']';
}

struct NumberCheck {
    bool valid = false;
    bool syntactically_incomplete = false;
    const char *code = "invalid_number";
    std::string message;
    u64 error_rel_start = 0;
    u64 error_rel_end = 0;
};

inline NumberCheck checkJsonNumber(const std::string &raw) {
    NumberCheck result;
    size_t i = 0;
    if (!raw.empty() && raw[0] == '-') {
        i = 1;
        if (i == raw.size()) {
            result.syntactically_incomplete = true;
            result.code = "incomplete_number";
            result.message = "number has a minus sign but no digits";
            result.error_rel_start = 0;
            result.error_rel_end = raw.size();
            return result;
        }
    }

    const size_t integer_start = i;
    if (i < raw.size() && isJsonDigit(static_cast<u8>(raw[i]))) {
        if (raw[i] == '0') {
            ++i;
            const size_t zero_end = i;
            while (i < raw.size() && isJsonDigit(static_cast<u8>(raw[i]))) {
                ++i;
            }
            if (zero_end < i) {
                result.code = "leading_zero";
                result.message = "JSON number has an illegal leading zero";
                result.error_rel_start = integer_start;
                result.error_rel_end = i;
                return result;
            }
        } else {
            while (i < raw.size() && isJsonDigit(static_cast<u8>(raw[i]))) {
                ++i;
            }
        }
    } else {
        result.code = "invalid_number";
        result.message = "integer part is missing";
        result.error_rel_start = i;
        result.error_rel_end = std::min(raw.size(), i + 1);
        return result;
    }

    if (i < raw.size() && raw[i] == '.') {
        const size_t dot = i++;
        if (i >= raw.size() || !isJsonDigit(static_cast<u8>(raw[i]))) {
            result.syntactically_incomplete = (i >= raw.size());
            result.code = "invalid_fraction";
            result.message = "fraction part requires one or more digits";
            result.error_rel_start = dot;
            result.error_rel_end = std::min(raw.size(), i + 1);
            return result;
        }
        while (i < raw.size() && isJsonDigit(static_cast<u8>(raw[i]))) {
            ++i;
        }
    }

    if (i < raw.size() && (raw[i] == 'e' || raw[i] == 'E')) {
        const size_t exponent = i++;
        if (i < raw.size() && (raw[i] == '+' || raw[i] == '-')) {
            ++i;
        }
        if (i >= raw.size() || !isJsonDigit(static_cast<u8>(raw[i]))) {
            result.syntactically_incomplete = (i >= raw.size());
            result.code = "exponent_missing_digits";
            result.message = "exponent marker has no exponent digits";
            result.error_rel_start = exponent;
            result.error_rel_end = i;
            return result;
        }
        while (i < raw.size() && isJsonDigit(static_cast<u8>(raw[i]))) {
            ++i;
        }
    }

    if (i < raw.size()) {
        result.code = "trailing_non_separator";
        result.message = "number is followed by a non-separator character";
        result.error_rel_start = i;
        result.error_rel_end = raw.size();
        return result;
    }

    result.valid = true;
    result.code = "valid_number";
    result.message = "number lexical form is complete and valid";
    return result;
}

struct PathSegment {
    std::string key;
    u64 index = 0;
    bool is_index = false;
};

inline std::string pathToString(const std::vector<PathSegment> &path) {
    if (path.empty()) {
        return "$";
    }
    std::string result;
    for (const PathSegment &segment : path) {
        if (segment.is_index) {
            result.push_back('[');
            result += std::to_string(segment.index);
            result.push_back(']');
        } else {
            bool simple = !segment.key.empty() &&
                          (segment.key[0] == '_' || segment.key[0] == '$' ||
                           (segment.key[0] >= 'A' && segment.key[0] <= 'Z') ||
                           (segment.key[0] >= 'a' && segment.key[0] <= 'z'));
            for (char ch : segment.key) {
                if (!(ch == '_' || ch == '$' ||
                      (ch >= '0' && ch <= '9') ||
                      (ch >= 'A' && ch <= 'Z') ||
                      (ch >= 'a' && ch <= 'z'))) {
                    simple = false;
                    break;
                }
            }
            if (simple) {
                if (!result.empty()) {
                    result.push_back('.');
                }
                result += segment.key;
            } else {
                result += '[';
                appendJsonQuoted(result, segment.key);
                result.push_back(']');
            }
        }
    }
    return result;
}

inline std::string pathWithKey(const std::vector<PathSegment> &path,
                               const std::string &key) {
    std::vector<PathSegment> extended = path;
    extended.push_back(PathSegment{key, 0, false});
    return pathToString(extended);
}

inline std::string pathWithIndex(const std::vector<PathSegment> &path,
                                 u64 index) {
    std::vector<PathSegment> extended = path;
    extended.push_back(PathSegment{"", index, true});
    return pathToString(extended);
}

enum FramePhase : u8 {
    P_KEY = 0,
    P_COLON = 1,
    P_VALUE = 2,
    P_AFTER = 3
};

struct Frame {
    char container = '{';
    u8 phase = P_KEY;
    std::string key;
    u64 key_start = 0;
    u64 key_end = 0;
    u64 open_start = 0;
    size_t path_depth = 0;
    u64 array_index = 0;
    u64 member_count = 0;
};

enum class StringState { Normal, Escape, Unicode };

struct StringScan {
    bool active = false;
    bool as_key = false;
    bool has_error = false;
    u64 start = 0;
    u64 escape_start = 0;
    std::string decoded;
    std::string raw;
    StringState state = StringState::Normal;
    int unicode_count = 0;
    u32 unicode_value = 0;
    u32 high_surrogate = 0;
    bool has_high_surrogate = false;
};

struct NumberScan {
    bool active = false;
    u64 start = 0;
    std::string raw;
};

struct LiteralScan {
    bool active = false;
    u64 start = 0;
    std::string raw;
};

class StreamParser {
public:
    explicit StreamParser(RecordSink &sink) : sink_(sink) {}

    void feed(const u8 *data, size_t size) {
        for (size_t i = 0; i < size; ++i) {
            const u64 offset = cursor_++;
            step(data[i], offset);
        }
    }

    void finish() {
        if (string_.active) {
            finishUnterminatedString(cursor_);
        }
        if (number_.active) {
            finishNumber(cursor_, false);
        }
        if (literal_.active) {
            finishLiteral(cursor_, false);
        }
        finished_ = true;
    }

    u64 byte_count() const { return cursor_; }
    u64 object_count() const { return object_index_; }
    u64 syntax_error_count() const { return syntax_errors_; }
    bool finished() const { return finished_; }

private:
    RecordSink &sink_;
    u64 cursor_ = 0;
    u64 object_index_ = 0;
    u64 field_sequence_ = 0;
    u64 syntax_errors_ = 0;
    bool finished_ = false;

    std::vector<Frame> stack_;
    std::vector<PathSegment> path_;
    StringScan string_;
    NumberScan number_;
    LiteralScan literal_;

    FieldRecord baseRecord() const {
        FieldRecord record;
        record.object_index = object_index_;
        return record;
    }

    void syntaxError(u64 offset, const std::string &message) {
        ++syntax_errors_;
        sink_.onSyntaxError(offset, message);
    }

    static void appendUtf8(u32 codepoint, std::string &output) {
        if (codepoint <= 0x7f) {
            output.push_back(static_cast<char>(codepoint));
        } else if (codepoint <= 0x7ff) {
            output.push_back(static_cast<char>(0xc0 | (codepoint >> 6)));
            output.push_back(static_cast<char>(0x80 | (codepoint & 0x3f)));
        } else if (codepoint <= 0xffff) {
            output.push_back(static_cast<char>(0xe0 | (codepoint >> 12)));
            output.push_back(static_cast<char>(0x80 | ((codepoint >> 6) & 0x3f)));
            output.push_back(static_cast<char>(0x80 | (codepoint & 0x3f)));
        } else {
            output.push_back(static_cast<char>(0xf0 | (codepoint >> 18)));
            output.push_back(static_cast<char>(0x80 | ((codepoint >> 12) & 0x3f)));
            output.push_back(static_cast<char>(0x80 | ((codepoint >> 6) & 0x3f)));
            output.push_back(static_cast<char>(0x80 | (codepoint & 0x3f)));
        }
    }

    void completeUnicodeEscape() {
        const u32 codepoint = string_.unicode_value;
        if (codepoint >= 0xd800 && codepoint <= 0xdbff) {
            string_.high_surrogate = codepoint;
            string_.has_high_surrogate = true;
            return;
        }
        if (string_.has_high_surrogate && codepoint >= 0xdc00 &&
            codepoint <= 0xdfff) {
            const u32 combined = 0x10000u +
                ((string_.high_surrogate - 0xd800u) << 10) +
                (codepoint - 0xdc00u);
            appendUtf8(combined, string_.decoded);
            string_.has_high_surrogate = false;
            string_.high_surrogate = 0;
            return;
        }
        if (string_.has_high_surrogate) {
            string_.has_high_surrogate = false;
            string_.high_surrogate = 0;
        }
        appendUtf8(codepoint, string_.decoded);
    }

    void startString(bool as_key, u64 offset) {
        string_ = StringScan{};
        string_.active = true;
        string_.as_key = as_key;
        string_.start = offset;
        string_.raw.push_back('"');
    }

    void attachKeyPositions(FieldRecord &record) const {
        if (!stack_.empty() && stack_.back().container == '{' &&
            !stack_.back().key.empty()) {
            const Frame &frame = stack_.back();
            record.has_key = true;
            record.key_start_byte = frame.key_start;
            record.key_end_byte = frame.key_end;
        }
    }

    void attachParentKeyPositions(FieldRecord &record) const {
        if (record.has_key || stack_.size() < 2) return;
        const Frame &parent = stack_[stack_.size() - 2];
        if (parent.container == '{' && !parent.key.empty()) {
            record.has_key = true;
            record.key_start_byte = parent.key_start;
            record.key_end_byte = parent.key_end;
        }
    }

    void finishString(u64 end_offset) {
        if (string_.as_key) {
            Frame &frame = stack_.back();
            frame.key = string_.decoded;
            frame.key_start = string_.start;
            frame.key_end = end_offset;
            frame.phase = P_COLON;
            ++frame.member_count;
            string_.active = false;
            return;
        }

        FieldRecord record = baseRecord();
        record.field_index = ++field_sequence_;
        record.path = pathForCurrentValue();
        record.start_byte = string_.start;
        record.end_byte = end_offset;
        record.evidence_start_byte = string_.start;
        record.evidence_end_byte = end_offset;
        record.value_type = "string";
        record.lexical_type = "string";
        record.raw_lexeme = string_.raw;
        record.value_json = quoteJson(string_.decoded);
        attachKeyPositions(record);

        if (string_.has_error) {
            record.verdict = Verdict::Rejected;
            record.reason_code = "invalid_string_escape";
            record.reason = "string contains an invalid escape sequence";
        } else {
            record.verdict = Verdict::Accepted;
            record.reason_code = "valid_string";
            record.reason = "string closed and all escape sequences resolved";
        }

        if (!stack_.empty()) {
            stack_.back().phase = P_AFTER;
            if (stack_.back().container == '[') {
                ++stack_.back().member_count;
            }
        }

        sink_.onField(record);
        string_.active = false;
    }

    void finishUnterminatedString(u64 end_offset) {
        FieldRecord record = baseRecord();
        record.field_index = ++field_sequence_;
        record.path = pathForCurrentValue();
        record.value_type = "string";
        record.lexical_type = "string";
        record.value_json = "null";
        if (!string_.decoded.empty()) {
            record.partial_value_json = quoteJson(string_.decoded);
        }
        record.raw_lexeme = string_.raw;
        record.start_byte = string_.start;
        record.end_byte = end_offset;
        attachKeyPositions(record);

        std::string category;
        if (string_.state == StringState::Unicode) {
            category = "incomplete_unicode_escape";
            record.evidence_start_byte = string_.escape_start;
            record.evidence_end_byte = end_offset;
            record.reason_code = category;
            record.reason = "Unicode escape did not receive four hexadecimal digits";
        } else if (string_.state == StringState::Escape) {
            category = "incomplete_escape_sequence";
            record.evidence_start_byte = string_.escape_start;
            record.evidence_end_byte = end_offset;
            record.reason_code = category;
            record.reason = "escape sequence has no escape character";
        } else {
            category = "unterminated_string";
            record.evidence_start_byte = string_.start;
            record.evidence_end_byte = end_offset;
            record.reason_code = category;
            record.reason = "string closing quote is missing at stream boundary";
        }
        record.verdict = Verdict::ResendRequired;
        sink_.onField(record);

        ResendItem item;
        item.object_index = record.object_index;
        item.field_index = record.field_index;
        item.path = record.path;
        item.category = category;
        item.reason = record.reason;
        item.start_byte = record.start_byte;
        item.end_byte = record.end_byte;
        item.basis_start_byte = record.evidence_start_byte;
        item.basis_end_byte = record.evidence_end_byte;
        sink_.onResend(item);
        string_.active = false;
    }

    void handleStringByte(u8 byte, u64 offset) {
        string_.raw.push_back(static_cast<char>(byte));
        switch (string_.state) {
        case StringState::Normal:
            if (byte == '"') {
                finishString(offset + 1);
            } else if (byte == '\\') {
                string_.state = StringState::Escape;
                string_.escape_start = offset;
            } else {
                string_.decoded.push_back(static_cast<char>(byte));
            }
            break;
        case StringState::Escape:
            switch (byte) {
            case '"': string_.decoded.push_back('"'); break;
            case '\\': string_.decoded.push_back('\\'); break;
            case '/': string_.decoded.push_back('/'); break;
            case 'b': string_.decoded.push_back('\b'); break;
            case 'f': string_.decoded.push_back('\f'); break;
            case 'n': string_.decoded.push_back('\n'); break;
            case 'r': string_.decoded.push_back('\r'); break;
            case 't': string_.decoded.push_back('\t'); break;
            case 'u':
                string_.state = StringState::Unicode;
                string_.unicode_count = 0;
                string_.unicode_value = 0;
                break;
            default:
                string_.has_error = true;
                syntaxError(offset, "invalid JSON string escape");
                break;
            }
            if (string_.state == StringState::Escape) {
                string_.state = StringState::Normal;
            }
            break;
        case StringState::Unicode: {
            int value = -1;
            if (byte >= '0' && byte <= '9') value = byte - '0';
            else if (byte >= 'a' && byte <= 'f') value = byte - 'a' + 10;
            else if (byte >= 'A' && byte <= 'F') value = byte - 'A' + 10;
            if (value < 0) {
                string_.has_error = true;
                syntaxError(offset, "invalid Unicode escape hexadecimal digit");
                string_.state = StringState::Normal;
            } else {
                string_.unicode_value = (string_.unicode_value << 4) |
                                        static_cast<u32>(value);
                ++string_.unicode_count;
                if (string_.unicode_count == 4) {
                    completeUnicodeEscape();
                    string_.state = StringState::Normal;
                }
            }
            break;
        }
        }
    }

    static bool isIntegerLexeme(const std::string &raw) {
        for (char ch : raw) {
            if (ch == '.' || ch == 'e' || ch == 'E') return false;
        }
        return true;
    }

    void finishNumber(u64 end_offset, bool terminated_by_delimiter) {
        const NumberCheck check = checkJsonNumber(number_.raw);
        FieldRecord record = baseRecord();
        record.field_index = ++field_sequence_;
        record.path = pathForCurrentValue();
        record.value_type = "number";
        record.lexical_type = isIntegerLexeme(number_.raw) ? "integer" : "float";
        record.raw_lexeme = number_.raw;
        record.start_byte = number_.start;
        record.end_byte = end_offset;
        record.evidence_start_byte = number_.start + check.error_rel_start;
        record.evidence_end_byte = number_.start + check.error_rel_end;
        attachKeyPositions(record);

        if (check.valid) {
            record.verdict = Verdict::Accepted;
            record.reason_code = "valid_number";
            record.reason = check.message;
            record.value_json = number_.raw;
            record.evidence_start_byte = record.start_byte;
            record.evidence_end_byte = record.end_byte;
        } else if (!terminated_by_delimiter && check.syntactically_incomplete) {
            record.verdict = Verdict::ResendRequired;
            record.reason_code = check.code;
            record.reason = check.message + " at stream boundary";
            record.value_json = "null";
            sink_.onField(record);

            ResendItem item;
            item.object_index = record.object_index;
            item.field_index = record.field_index;
            item.path = record.path;
            item.category = check.code;
            item.reason = record.reason;
            item.start_byte = record.start_byte;
            item.end_byte = record.end_byte;
            item.basis_start_byte = record.evidence_start_byte;
            item.basis_end_byte = record.evidence_end_byte;
            sink_.onResend(item);
            number_.active = false;
            return;
        } else {
            record.verdict = Verdict::Rejected;
            record.reason_code = check.code;
            record.reason = check.message;
            record.value_json = "null";
        }

        if (!stack_.empty()) {
            stack_.back().phase = P_AFTER;
            if (stack_.back().container == '[') {
                ++stack_.back().member_count;
            }
        }
        sink_.onField(record);
        number_.active = false;
    }

    void handleNumberByte(u8 byte, u64 offset) {
        if (isNumberTerminator(byte)) {
            finishNumber(offset, true);
            handleFrameByte(byte, offset);
        } else {
            number_.raw.push_back(static_cast<char>(byte));
        }
    }

    void finishLiteral(u64 end_offset, bool terminated_by_delimiter) {
        const std::string &raw = literal_.raw;
        bool valid = raw == "true" || raw == "false" || raw == "null";
        FieldRecord record = baseRecord();
        record.field_index = ++field_sequence_;
        record.path = pathForCurrentValue();
        record.start_byte = literal_.start;
        record.end_byte = end_offset;
        record.evidence_start_byte = literal_.start;
        record.evidence_end_byte = end_offset;
        record.raw_lexeme = raw;
        attachKeyPositions(record);

        if (valid) {
            record.value_type = raw == "null" ? "null" : "boolean";
            record.lexical_type = record.value_type;
            record.value_json = raw;
            record.verdict = Verdict::Accepted;
            record.reason_code = "valid_literal";
            record.reason = "JSON literal is complete";
        } else {
            record.value_type = "literal";
            record.value_json = "null";
            record.verdict = Verdict::Rejected;
            record.reason_code = "invalid_literal";
            record.reason = "expected true, false, or null";
        }
        if (!stack_.empty()) {
            stack_.back().phase = P_AFTER;
            if (stack_.back().container == '[') {
                ++stack_.back().member_count;
            }
        }
        sink_.onField(record);
        literal_.active = false;
        (void)terminated_by_delimiter;
    }

    void handleLiteralByte(u8 byte, u64 offset) {
        if (isNumberTerminator(byte)) {
            finishLiteral(offset, true);
            handleFrameByte(byte, offset);
        } else {
            literal_.raw.push_back(static_cast<char>(byte));
        }
    }

    std::string pathForCurrentValue() const {
        if (stack_.empty()) {
            return "$";
        }
        const Frame &frame = stack_.back();
        if (frame.container == '{') {
            return pathWithKey(path_, frame.key);
        }
        return pathWithIndex(path_, frame.array_index);
    }

    void beginContainer(char container, u64 offset) {
        if (stack_.empty()) {
            ++object_index_;
            field_sequence_ = 0;
            sink_.onObjectStarted(object_index_, offset);
            Frame frame;
            frame.container = container;
            frame.phase = container == '{' ? P_KEY : P_VALUE;
            frame.open_start = offset;
            frame.path_depth = path_.size();
            stack_.push_back(frame);
        } else {
            Frame &parent = stack_.back();
            const size_t parent_path_depth = path_.size();
            if (parent.container == '{') {
                path_.push_back(PathSegment{parent.key, 0, false});
            } else {
                path_.push_back(PathSegment{"", parent.array_index, true});
            }
            Frame frame;
            frame.container = container;
            frame.phase = container == '{' ? P_KEY : P_VALUE;
            frame.open_start = offset;
            frame.path_depth = parent_path_depth;
            stack_.push_back(frame);
        }
    }

    void emitEmptyContainer(const Frame &frame, u64 end_offset) {
        FieldRecord record = baseRecord();
        record.field_index = ++field_sequence_;
        record.path = pathToString(path_);
        record.start_byte = frame.open_start;
        record.end_byte = end_offset;
        record.evidence_start_byte = frame.open_start;
        record.evidence_end_byte = end_offset;
        record.raw_lexeme = frame.container == '{' ? "{}" : "[]";
        attachKeyPositions(record);
        attachParentKeyPositions(record);

        if (frame.container == '{') {
            record.value_type = "object";
            record.lexical_type = "empty_object";
            record.value_json = "{}";
            record.verdict = Verdict::ResendRequired;
            record.reason_code = "empty_object";
            record.reason = "empty object carries no field and must be resent";
            sink_.onField(record);

            ResendItem item;
            item.object_index = record.object_index;
            item.field_index = record.field_index;
            item.path = record.path;
            item.category = "empty_object";
            item.reason = record.reason;
            item.start_byte = record.start_byte;
            item.end_byte = record.end_byte;
            item.basis_start_byte = record.start_byte;
            item.basis_end_byte = record.end_byte;
            sink_.onResend(item);
        } else {
            record.value_type = "array";
            record.lexical_type = "empty_array";
            record.value_json = "[]";
            record.verdict = Verdict::Accepted;
            record.reason_code = "empty_array";
            record.reason = "empty array is complete";
            sink_.onField(record);
        }
    }

    void closeContainer(u64 offset) {
        const u64 end_offset = offset + 1;
        const Frame frame = stack_.back();
        if (frame.container == '{' && frame.member_count == 0) {
            emitEmptyContainer(frame, end_offset);
        } else if (frame.container == '[' && frame.member_count == 0) {
            emitEmptyContainer(frame, end_offset);
        }

        stack_.pop_back();
        path_.resize(frame.path_depth);
        if (stack_.empty()) {
            sink_.onObjectCompleted(object_index_, frame.open_start,
                                    end_offset, frame.member_count);
        } else {
            if (stack_.back().container == '[') {
                ++stack_.back().member_count;
            }
            stack_.back().phase = P_AFTER;
        }
    }

    void handleFrameByte(u8 byte, u64 offset) {
        if (byte == ' ' || byte == '\t' || byte == '\n' || byte == '\r') {
            return;
        }
        Frame &frame = stack_.back();
        switch (frame.phase) {
        case P_KEY:
            if (byte == '"') {
                startString(true, offset);
            } else if (byte == '}' && frame.container == '{') {
                closeContainer(offset);
            } else {
                syntaxError(offset, "expected object key string or closing brace");
            }
            break;
        case P_COLON:
            if (byte == ':') {
                frame.phase = P_VALUE;
            } else {
                syntaxError(offset, "expected colon after object key");
            }
            break;
        case P_VALUE:
            if (byte == '"') {
                startString(false, offset);
            } else if (byte == '{') {
                beginContainer('{', offset);
            } else if (byte == '[') {
                beginContainer('[', offset);
            } else if (byte == '}' && frame.container == '{') {
                syntaxError(offset, "object key is missing before closing brace");
            } else if (byte == ']' && frame.container == '[') {
                closeContainer(offset);
            } else if (byte == '-' || isJsonDigit(byte)) {
                number_.active = true;
                number_.start = offset;
                number_.raw.clear();
                number_.raw.push_back(static_cast<char>(byte));
            } else if (byte == 't' || byte == 'f' || byte == 'n') {
                literal_.active = true;
                literal_.start = offset;
                literal_.raw.clear();
                literal_.raw.push_back(static_cast<char>(byte));
            } else {
                syntaxError(offset, "unexpected byte in value position");
            }
            break;
        case P_AFTER:
            if (byte == ',') {
                if (frame.container == '{') {
                    frame.phase = P_KEY;
                    frame.key.clear();
                } else {
                    frame.phase = P_VALUE;
                    ++frame.array_index;
                }
            } else if ((frame.container == '{' && byte == '}') ||
                       (frame.container == '[' && byte == ']')) {
                closeContainer(offset);
            } else {
                syntaxError(offset, "expected comma or container closing byte");
            }
            break;
        }
    }

    void handleRootByte(u8 byte, u64 offset) {
        if (byte == ' ' || byte == '\t' || byte == '\n' || byte == '\r') {
            return;
        }
        if (byte == '{') {
            beginContainer('{', offset);
        } else if (byte == '[') {
            beginContainer('[', offset);
        } else if (byte == '"') {
            ++object_index_;
            field_sequence_ = 0;
            sink_.onObjectStarted(object_index_, offset);
            startString(false, offset);
        } else if (byte == '-' || isJsonDigit(byte)) {
            ++object_index_;
            field_sequence_ = 0;
            sink_.onObjectStarted(object_index_, offset);
            number_.active = true;
            number_.start = offset;
            number_.raw.clear();
            number_.raw.push_back(static_cast<char>(byte));
        } else if (byte == 't' || byte == 'f' || byte == 'n') {
            ++object_index_;
            field_sequence_ = 0;
            sink_.onObjectStarted(object_index_, offset);
            literal_.active = true;
            literal_.start = offset;
            literal_.raw.clear();
            literal_.raw.push_back(static_cast<char>(byte));
        } else {
            syntaxError(offset, "unexpected byte between top-level JSON values");
        }
    }

    void step(u8 byte, u64 offset) {
        if (string_.active) {
            handleStringByte(byte, offset);
            return;
        }
        if (number_.active) {
            handleNumberByte(byte, offset);
            return;
        }
        if (literal_.active) {
            handleLiteralByte(byte, offset);
            return;
        }
        if (stack_.empty()) {
            handleRootByte(byte, offset);
        } else {
            handleFrameByte(byte, offset);
        }
    }
};

class LatencyHistogram {
public:
    static constexpr u64 BUCKET_COUNT = 100001;

    void record(u64 nanoseconds) {
        ++count_;
        max_ns_ = std::max(max_ns_, nanoseconds);
        const u64 bucket = nanoseconds < 1000
            ? 0
            : std::min<u64>(BUCKET_COUNT - 1, nanoseconds / 1000);
        ++counts_[static_cast<size_t>(bucket)];
    }

    u64 count() const { return count_; }
    u64 max_ns() const { return max_ns_; }

    u64 percentileUpperNs(double percentile) const {
        if (count_ == 0) return 0;
        const u64 target = static_cast<u64>(
            std::ceil(static_cast<double>(count_) * percentile));
        u64 cumulative = 0;
        for (u64 bucket = 0; bucket < BUCKET_COUNT; ++bucket) {
            cumulative += counts_[static_cast<size_t>(bucket)];
            if (cumulative >= target) {
                if (bucket == 0) return 1000;
                if (bucket == BUCKET_COUNT - 1) return BUCKET_COUNT * 1000;
                return (bucket + 1) * 1000;
            }
        }
        return max_ns_;
    }

private:
    u64 count_ = 0;
    u64 max_ns_ = 0;
    std::vector<u64> counts_ = std::vector<u64>(BUCKET_COUNT, 0);
};

} // namespace courtstream

#endif
