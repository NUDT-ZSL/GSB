#include "ink/json.hpp"

#include <array>
#include <charconv>
#include <cstddef>
#include <limits>
#include <string>
#include <string_view>
#include <unordered_set>

namespace ink {
namespace {

constexpr std::uint32_t kParserDepthLimit = 512;

void append_utf8(std::string& out, std::uint32_t cp) {
    if (cp <= 0x7f) {
        out.push_back(static_cast<char>(cp));
    } else if (cp <= 0x7ff) {
        out.push_back(static_cast<char>(0xc0 | (cp >> 6)));
        out.push_back(static_cast<char>(0x80 | (cp & 0x3f)));
    } else if (cp <= 0xffff) {
        out.push_back(static_cast<char>(0xe0 | (cp >> 12)));
        out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3f)));
        out.push_back(static_cast<char>(0x80 | (cp & 0x3f)));
    } else {
        out.push_back(static_cast<char>(0xf0 | (cp >> 18)));
        out.push_back(static_cast<char>(0x80 | ((cp >> 12) & 0x3f)));
        out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3f)));
        out.push_back(static_cast<char>(0x80 | (cp & 0x3f)));
    }
}

char hex_digit(unsigned value) {
    return static_cast<char>(value < 10 ? '0' + value : 'a' + (value - 10));
}

void append_escaped(std::string& out, std::string_view value) {
    out.push_back('"');
    for (unsigned char c : value) {
        switch (c) {
            case '"':
                out += "\\\"";
                break;
            case '\\':
                out += "\\\\";
                break;
            case '\b':
                out += "\\b";
                break;
            case '\f':
                out += "\\f";
                break;
            case '\n':
                out += "\\n";
                break;
            case '\r':
                out += "\\r";
                break;
            case '\t':
                out += "\\t";
                break;
            default:
                if (c < 0x20) {
                    out += "\\u00";
                    out.push_back(hex_digit(c >> 4));
                    out.push_back(hex_digit(c & 0x0f));
                } else {
                    out.push_back(static_cast<char>(c));
                }
                break;
        }
    }
    out.push_back('"');
}

class Parser {
public:
    explicit Parser(const JsonParseContext& context)
        : context_(context), payload_(context.payload) {}

    ParsedNotification parse() {
        skip_ws();
        if (!consume('{')) {
            fail("notification payload is not a JSON object", 0);
            return out_;
        }

        std::unordered_set<std::string> seen_top_keys;
        bool have_msg = false;
        bool have_print = false;
        bool have_order = false;
        bool have_declared = false;
        bool have_params = false;
        bool have_marker = false;

        skip_ws();
        if (!consume('}')) {
            while (ok_) {
                const std::size_t key_offset = position_absolute();
                std::string key;
                if (!parse_string(key)) {
                    break;
                }
                if (!seen_top_keys.insert(key).second) {
                    fail("duplicate top-level key: " + key, 0, key_offset);
                    break;
                }
                skip_ws();
                if (!consume(':')) {
                    fail("expected ':' after top-level key", 0);
                    break;
                }
                skip_ws();
                if (key == "msg") {
                    have_msg = parse_string(out_.message_id);
                } else if (key == "print") {
                    have_print = parse_string(out_.print_id);
                } else if (key == "order") {
                    have_order = parse_string(out_.order_id);
                } else if (key == "declaredDepth") {
                    have_declared = parse_uint32(out_.declared_depth);
                } else if (key == "params") {
                    if (have_params) {
                        fail("duplicate params field", 0);
                        break;
                    }
                    have_params = true;
                    skip_ws();
                    if (pos_ >= payload_.size() || payload_[pos_] != '{') {
                        fail("params must be an object", 0);
                        break;
                    }
                    const std::size_t saved = out_.expanded_value.size();
                    if (!parse_value_canonical(1, true, saved, 1)) {
                        break;
                    }
                } else if (key == "ref") {
                    if (consume_literal("null")) {
                        out_.has_ref = false;
                        out_.ref.clear();
                    } else {
                        out_.has_ref = parse_string(out_.ref);
                    }
                } else if (key == "marker") {
                    have_marker = parse_string(out_.marker);
                } else if (!skip_value(1)) {
                    break;
                }

                if (!ok_) {
                    break;
                }
                skip_ws();
                if (consume('}')) {
                    break;
                }
                if (!consume(',')) {
                    fail("expected ',' or '}' in notification object", depth_);
                    break;
                }
                skip_ws();
            }
        }

        skip_ws();
        if (ok_ && pos_ != payload_.size()) {
            fail("trailing bytes after notification object", depth_);
        }

        if (ok_ && !have_msg) {
            fail("missing msg field", 0);
        }
        if (ok_ && !have_print) {
            fail("missing print field", 0);
        }
        if (ok_ && !have_order) {
            fail("missing order field", 0);
        }
        if (ok_ && !have_declared) {
            fail("missing declaredDepth field", 0);
        }
        if (ok_ && !have_params) {
            fail("missing params field", 0);
        }
        if (ok_ && !have_marker) {
            fail("missing marker field", 0);
        }

        out_.expanded_bytes = out_.expanded_value.size();
        out_.actual_depth = actual_depth_;
        out_.member_count = total_members_;
        out_.max_members_per_object = max_direct_members_;
        if (root_member_count_ == 0) {
            out_.shape = Shape::EmptyParams;
        } else if (root_member_count_ == 1) {
            out_.shape = Shape::SingleMember;
        } else {
            out_.shape = Shape::Normal;
        }
        out_.ok = ok_;
        if (!ok_) {
            out_.error = error_;
            out_.error_level = error_level_;
            out_.error_payload_offset = error_offset_;
        }
        return out_;
    }

private:
    void fail(std::string message, std::uint32_t level, std::size_t at = std::string::npos) {
        if (!ok_) {
            return;
        }
        ok_ = false;
        error_ = std::move(message);
        error_level_ = level;
        const std::size_t p = at == std::string::npos ? pos_ : at;
        error_offset_ = static_cast<std::uint32_t>(
            std::min<std::size_t>(p, payload_.size()));
    }

    std::size_t position_absolute() const {
        return static_cast<std::size_t>(context_.absolute_payload_base + pos_);
    }

    void skip_ws() {
        while (pos_ < payload_.size()) {
            const char c = payload_[pos_];
            if (c != ' ' && c != '\t' && c != '\n' && c != '\r') {
                break;
            }
            ++pos_;
        }
    }

    bool consume(char expected) {
        if (pos_ < payload_.size() && payload_[pos_] == expected) {
            ++pos_;
            return true;
        }
        return false;
    }

    bool consume_literal(std::string_view literal) {
        if (payload_.substr(pos_, literal.size()) == literal) {
            pos_ += literal.size();
            return true;
        }
        return false;
    }

    bool parse_hex4(std::uint32_t& value) {
        if (payload_.size() - pos_ < 4) {
            fail("truncated \\u escape", depth_);
            return false;
        }
        value = 0;
        for (int i = 0; i < 4; ++i) {
            const char c = payload_[pos_++];
            unsigned digit = 0;
            if (c >= '0' && c <= '9') {
                digit = static_cast<unsigned>(c - '0');
            } else if (c >= 'a' && c <= 'f') {
                digit = static_cast<unsigned>(c - 'a' + 10);
            } else if (c >= 'A' && c <= 'F') {
                digit = static_cast<unsigned>(c - 'A' + 10);
            } else {
                fail("invalid hexadecimal digit in \\u escape", depth_);
                return false;
            }
            value = (value << 4) | digit;
        }
        return true;
    }

    bool parse_string(std::string& decoded) {
        decoded.clear();
        if (!consume('"')) {
            fail("expected JSON string", depth_);
            return false;
        }
        while (ok_ && pos_ < payload_.size()) {
            const unsigned char c = static_cast<unsigned char>(payload_[pos_++]);
            if (c == '"') {
                return true;
            }
            if (c == '\\') {
                if (pos_ >= payload_.size()) {
                    fail("truncated string escape", depth_);
                    return false;
                }
                const char esc = payload_[pos_++];
                switch (esc) {
                    case '"':
                        decoded.push_back('"');
                        break;
                    case '\\':
                        decoded.push_back('\\');
                        break;
                    case '/':
                        decoded.push_back('/');
                        break;
                    case 'b':
                        decoded.push_back('\b');
                        break;
                    case 'f':
                        decoded.push_back('\f');
                        break;
                    case 'n':
                        decoded.push_back('\n');
                        break;
                    case 'r':
                        decoded.push_back('\r');
                        break;
                    case 't':
                        decoded.push_back('\t');
                        break;
                    case 'u': {
                        std::uint32_t cp = 0;
                        if (!parse_hex4(cp)) {
                            return false;
                        }
                        if (cp >= 0xd800 && cp <= 0xdbff) {
                            if (payload_.size() - pos_ < 2 || payload_[pos_] != '\\' ||
                                payload_[pos_ + 1] != 'u') {
                                fail("high surrogate without low surrogate", depth_);
                                return false;
                            }
                            pos_ += 2;
                            std::uint32_t low = 0;
                            if (!parse_hex4(low)) {
                                return false;
                            }
                            if (low < 0xdc00 || low > 0xdfff) {
                                fail("invalid low surrogate", depth_);
                                return false;
                            }
                            cp = 0x10000 + ((cp - 0xd800) << 10) + (low - 0xdc00);
                        } else if (cp >= 0xdc00 && cp <= 0xdfff) {
                            fail("lone low surrogate", depth_);
                            return false;
                        }
                        append_utf8(decoded, cp);
                        break;
                    }
                    default:
                        fail("unsupported JSON escape", depth_);
                        return false;
                }
                continue;
            }
            if (c < 0x20) {
                fail("unescaped control byte in string", depth_);
                return false;
            }
            decoded.push_back(static_cast<char>(c));
        }
        fail("unterminated string", depth_);
        return false;
    }

    bool parse_uint32(std::uint32_t& out) {
        const std::size_t begin = pos_;
        if (pos_ < payload_.size() && payload_[pos_] == '-') {
            fail("declaredDepth cannot be negative", depth_, begin);
            return false;
        }
        std::uint64_t value = 0;
        while (pos_ < payload_.size() && payload_[pos_] >= '0' && payload_[pos_] <= '9') {
            if (value > (std::numeric_limits<std::uint32_t>::max() -
                         static_cast<std::uint64_t>(payload_[pos_] - '0')) /
                            10) {
                fail("declaredDepth is out of range", depth_, begin);
                return false;
            }
            value = value * 10 + static_cast<std::uint64_t>(payload_[pos_] - '0');
            ++pos_;
        }
        if (begin == pos_) {
            fail("expected unsigned integer", depth_, begin);
            return false;
        }
        out = static_cast<std::uint32_t>(value);
        return true;
    }

    bool parse_number(std::string& token) {
        const std::size_t begin = pos_;
        if (pos_ < payload_.size() && payload_[pos_] == '-') {
            ++pos_;
        }
        if (pos_ >= payload_.size()) {
            fail("truncated number", depth_, begin);
            return false;
        }
        if (payload_[pos_] == '0') {
            ++pos_;
        } else if (payload_[pos_] >= '1' && payload_[pos_] <= '9') {
            while (pos_ < payload_.size() && payload_[pos_] >= '0' &&
                   payload_[pos_] <= '9') {
                ++pos_;
            }
        } else {
            fail("invalid number", depth_, begin);
            return false;
        }
        if (pos_ < payload_.size() && payload_[pos_] == '.') {
            ++pos_;
            const std::size_t fraction_begin = pos_;
            while (pos_ < payload_.size() && payload_[pos_] >= '0' &&
                   payload_[pos_] <= '9') {
                ++pos_;
            }
            if (pos_ == fraction_begin) {
                fail("invalid fraction", depth_, begin);
                return false;
            }
        }
        if (pos_ < payload_.size() &&
            (payload_[pos_] == 'e' || payload_[pos_] == 'E')) {
            ++pos_;
            if (pos_ < payload_.size() &&
                (payload_[pos_] == '+' || payload_[pos_] == '-')) {
                ++pos_;
            }
            const std::size_t exponent_begin = pos_;
            while (pos_ < payload_.size() && payload_[pos_] >= '0' &&
                   payload_[pos_] <= '9') {
                ++pos_;
            }
            if (pos_ == exponent_begin) {
                fail("invalid exponent", depth_, begin);
                return false;
            }
        }
        token.assign(payload_.substr(begin, pos_ - begin));
        return true;
    }

    void note_depth(std::uint32_t level, std::size_t source_offset) {
        if (depth_hit_) {
            return;
        }
        depth_hit_ = true;
        out_.budget_hits.push_back(
            {"depth_budget", level, static_cast<std::uint64_t>(source_offset)});
    }

    void note_member(std::uint32_t level, std::size_t source_offset) {
        if (member_hit_) {
            return;
        }
        member_hit_ = true;
        out_.budget_hits.push_back(
            {"member_budget", level, static_cast<std::uint64_t>(source_offset)});
    }

    void note_volume(std::size_t before, std::size_t after, std::size_t source_offset,
                     std::uint32_t level) {
        if (volume_hit_) {
            return;
        }
        if (before <= context_.budgets.max_expanded_bytes &&
            after > context_.budgets.max_expanded_bytes) {
            volume_hit_ = true;
            out_.budget_hits.push_back(
                {"volume_budget", level, static_cast<std::uint64_t>(source_offset)});
        }
    }

    bool parse_value_canonical(std::uint32_t value_depth, bool inside_params,
                               std::size_t segment_begin, std::uint32_t owner_depth) {
        if (value_depth > kParserDepthLimit) {
            note_depth(value_depth, position_absolute());
            fail("JSON nesting exceeds parser safety limit", value_depth);
            return false;
        }
        if (pos_ >= payload_.size()) {
            fail("truncated JSON value", owner_depth);
            return false;
        }

        const std::size_t value_source = position_absolute();
        const char c = payload_[pos_];
        if (c == '{') {
            if (inside_params && value_depth > context_.budgets.max_depth) {
                note_depth(value_depth, value_source);
            }
            if (inside_params) {
                actual_depth_ = std::max(actual_depth_, value_depth);
            }
            ++pos_;
            out_.expanded_value.push_back('{');
            skip_ws();
            if (consume('}')) {
                out_.expanded_value.push_back('}');
                note_volume(segment_begin, out_.expanded_value.size(), value_source,
                            owner_depth);
                return true;
            }
            std::unordered_set<std::string> seen_keys;
            std::uint32_t direct_members = 0;
            while (ok_) {
                const std::size_t key_source = position_absolute();
                std::string key;
                if (!parse_string(key)) {
                    return false;
                }
                if (!seen_keys.insert(key).second) {
                    fail("duplicate parameter key: " + key, value_depth, key_source);
                    return false;
                }
                ++direct_members;
                if (inside_params) {
                    ++total_members_;
                    max_direct_members_ = std::max(max_direct_members_, direct_members);
                    if (direct_members > context_.budgets.max_members_per_object) {
                        note_member(value_depth, key_source);
                    }
                }
                append_escaped(out_.expanded_value, key);
                skip_ws();
                if (!consume(':')) {
                    fail("expected ':' in parameter object", value_depth);
                    return false;
                }
                skip_ws();
                out_.expanded_value.push_back(':');
                const std::size_t child_begin = out_.expanded_value.size();
                const std::size_t child_source = position_absolute();
                if (!parse_value_canonical(value_depth + 1, inside_params, child_begin,
                                           value_depth)) {
                    return false;
                }
                note_volume(child_begin, out_.expanded_value.size(), child_source,
                            value_depth);
                skip_ws();
                if (consume('}')) {
                    out_.expanded_value.push_back('}');
                    break;
                }
                if (!consume(',')) {
                    fail("expected ',' or '}' in parameter object", value_depth);
                    return false;
                }
                out_.expanded_value.push_back(',');
                skip_ws();
            }
            if (inside_params && value_depth == 1 && owner_depth == 1) {
                root_member_count_ = direct_members;
            }
            return ok_;
        }

        if (c == '[') {
            ++pos_;
            out_.expanded_value.push_back('[');
            skip_ws();
            if (consume(']')) {
                out_.expanded_value.push_back(']');
                note_volume(segment_begin, out_.expanded_value.size(), value_source,
                            owner_depth);
                return true;
            }
            while (ok_) {
                const std::size_t child_begin = out_.expanded_value.size();
                const std::size_t child_source = position_absolute();
                if (!parse_value_canonical(value_depth, inside_params, child_begin,
                                           owner_depth)) {
                    return false;
                }
                note_volume(child_begin, out_.expanded_value.size(), child_source,
                            owner_depth);
                skip_ws();
                if (consume(']')) {
                    out_.expanded_value.push_back(']');
                    break;
                }
                if (!consume(',')) {
                    fail("expected ',' or ']' in array", owner_depth);
                    return false;
                }
                out_.expanded_value.push_back(',');
                skip_ws();
            }
            return ok_;
        }

        if (c == '"') {
            std::string value;
            if (!parse_string(value)) {
                return false;
            }
            append_escaped(out_.expanded_value, value);
        } else if (c == 't' && consume_literal("true")) {
            out_.expanded_value += "true";
        } else if (c == 'f' && consume_literal("false")) {
            out_.expanded_value += "false";
        } else if (c == 'n' && consume_literal("null")) {
            out_.expanded_value += "null";
        } else if (c == '-' || (c >= '0' && c <= '9')) {
            std::string token;
            if (!parse_number(token)) {
                return false;
            }
            out_.expanded_value += token;
        } else {
            fail("invalid JSON value", owner_depth);
            return false;
        }

        note_volume(segment_begin, out_.expanded_value.size(), value_source, owner_depth);
        return ok_;
    }

    bool skip_value(std::uint32_t depth) {
        if (depth > kParserDepthLimit) {
            fail("JSON nesting exceeds parser safety limit", depth);
            return false;
        }
        skip_ws();
        if (pos_ >= payload_.size()) {
            fail("truncated JSON value", depth);
            return false;
        }
        const char c = payload_[pos_];
        if (c == '"') {
            std::string ignored;
            return parse_string(ignored);
        }
        if (c == '{') {
            ++pos_;
            skip_ws();
            if (consume('}')) {
                return true;
            }
            while (ok_) {
                std::string key;
                if (!parse_string(key)) {
                    return false;
                }
                skip_ws();
                if (!consume(':')) {
                    fail("expected ':' in object", depth);
                    return false;
                }
                if (!skip_value(depth + 1)) {
                    return false;
                }
                skip_ws();
                if (consume('}')) {
                    return true;
                }
                if (!consume(',')) {
                    fail("expected ',' or '}' in object", depth);
                    return false;
                }
                skip_ws();
            }
            return false;
        }
        if (c == '[') {
            ++pos_;
            skip_ws();
            if (consume(']')) {
                return true;
            }
            while (ok_) {
                if (!skip_value(depth + 1)) {
                    return false;
                }
                skip_ws();
                if (consume(']')) {
                    return true;
                }
                if (!consume(',')) {
                    fail("expected ',' or ']' in array", depth);
                    return false;
                }
                skip_ws();
            }
            return false;
        }
        if (c == 't') {
            return consume_literal("true") || (fail("invalid literal", depth), false);
        }
        if (c == 'f') {
            return consume_literal("false") || (fail("invalid literal", depth), false);
        }
        if (c == 'n') {
            return consume_literal("null") || (fail("invalid literal", depth), false);
        }
        if (c == '-' || (c >= '0' && c <= '9')) {
            std::string token;
            return parse_number(token);
        }
        fail("invalid JSON value", depth);
        return false;
    }

    const JsonParseContext& context_;
    std::string_view payload_;
    std::size_t pos_ = 0;
    bool ok_ = true;
    std::string error_;
    std::uint32_t error_level_ = 0;
    std::uint32_t error_offset_ = 0;
    std::uint32_t depth_ = 0;
    std::uint32_t actual_depth_ = 0;
    std::uint64_t total_members_ = 0;
    std::uint32_t max_direct_members_ = 0;
    std::uint32_t root_member_count_ = 0;
    bool depth_hit_ = false;
    bool member_hit_ = false;
    bool volume_hit_ = false;
    ParsedNotification out_;
};

std::array<std::uint32_t, 256> make_crc_table() {
    std::array<std::uint32_t, 256> table{};
    for (std::uint32_t i = 0; i < 256; ++i) {
        std::uint32_t value = i;
        for (int bit = 0; bit < 8; ++bit) {
            value = (value & 1U) ? (0xedb88320U ^ (value >> 1U)) : (value >> 1U);
        }
        table[i] = value;
    }
    return table;
}

}  // namespace

ParsedNotification parse_notification(const JsonParseContext& context) {
    Parser parser(context);
    return parser.parse();
}

std::uint32_t crc32(std::string_view bytes) {
    static const std::array<std::uint32_t, 256> table = make_crc_table();
    std::uint32_t crc = 0xffffffffU;
    for (unsigned char c : bytes) {
        crc = table[(crc ^ c) & 0xffU] ^ (crc >> 8U);
    }
    return crc ^ 0xffffffffU;
}

}  // namespace ink
