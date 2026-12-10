#pragma once

#include <cstdint>
#include <fstream>
#include <iterator>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace dfk {

class Json {
public:
    enum class Type { Null, Bool, Number, String, Array, Object };

    Type type = Type::Null;
    bool boolean = false;
    double number = 0.0;
    std::string string;
    std::vector<Json> array;
    std::vector<std::pair<std::string, Json>> object;

    const Json* find(const std::string& key) const {
        if (type != Type::Object) return nullptr;
        for (const auto& [name, value] : object) {
            if (name == key) return &value;
        }
        return nullptr;
    }

    std::string as_string(const std::string& fallback = "") const {
        return type == Type::String ? string : fallback;
    }

    int64_t as_int(const int64_t fallback = 0) const {
        if (type == Type::Number) return static_cast<int64_t>(number);
        if (type == Type::Bool) return boolean ? 1 : 0;
        return fallback;
    }

    bool as_bool(const bool fallback = false) const {
        if (type == Type::Bool) return boolean;
        if (type == Type::Number) return number != 0.0;
        return fallback;
    }

    const Json& at(const std::string& key) const {
        const Json* value = find(key);
        if (value == nullptr) throw std::runtime_error("missing JSON key: " + key);
        return *value;
    }
};

class JsonParser {
public:
    explicit JsonParser(std::string text) : text_(std::move(text)) {}

    Json parse() {
        skip_ws();
        Json value = parse_value();
        skip_ws();
        if (pos_ != text_.size()) {
            throw error("trailing characters");
        }
        return value;
    }

private:
    std::string text_;
    size_t pos_ = 0;

    [[noreturn]] Json parse_error(const std::string& message) const {
        throw std::runtime_error("JSON parse error at " + std::to_string(pos_) + ": " + message);
    }

    std::runtime_error error(const std::string& message) const {
        return std::runtime_error("JSON parse error at " + std::to_string(pos_) + ": " + message);
    }

    char peek() const {
        if (pos_ >= text_.size()) throw error("unexpected end");
        return text_[pos_];
    }

    char consume() {
        char ch = peek();
        ++pos_;
        return ch;
    }

    void expect(char expected) {
        if (pos_ >= text_.size() || text_[pos_] != expected) {
            throw error(std::string("expected '") + expected + "'");
        }
        ++pos_;
    }

    void skip_ws() {
        while (pos_ < text_.size()) {
            const char ch = text_[pos_];
            if (ch == ' ' || ch == '\t' || ch == '\n' || ch == '\r') {
                ++pos_;
            } else {
                break;
            }
        }
    }

    Json parse_value() {
        skip_ws();
        if (pos_ >= text_.size()) throw error("expected value");
        switch (text_[pos_]) {
            case '{': return parse_object();
            case '[': return parse_array();
            case '"': return Json{Json::Type::String, false, 0.0, parse_string(), {}, {}};
            case 't': consume_literal("true", true); return Json{Json::Type::Bool, true, 0.0, "", {}, {}};
            case 'f': consume_literal("false", false); return Json{Json::Type::Bool, false, 0.0, "", {}, {}};
            case 'n': consume_literal("null", false); return Json{};
            default: return parse_number();
        }
    }

    void consume_literal(const char* literal, bool expected) {
        for (size_t i = 0; literal[i] != '\0'; ++i) {
            if (pos_ >= text_.size() || text_[pos_] != literal[i]) {
                throw error("invalid literal");
            }
            ++pos_;
        }
        (void)expected;
    }

    std::string parse_string() {
        expect('"');
        std::string result;
        while (true) {
            const char ch = consume();
            if (ch == '"') break;
            if (ch == '\\') {
                const char escaped = consume();
                switch (escaped) {
                    case '"': result.push_back('"'); break;
                    case '\\': result.push_back('\\'); break;
                    case '/': result.push_back('/'); break;
                    case 'b': result.push_back('\b'); break;
                    case 'f': result.push_back('\f'); break;
                    case 'n': result.push_back('\n'); break;
                    case 'r': result.push_back('\r'); break;
                    case 't': result.push_back('\t'); break;
                    case 'u': {
                        uint32_t codepoint = parse_hex4();
                        if (codepoint >= 0xD800 && codepoint <= 0xDBFF) {
                            if (consume() != '\\' || consume() != 'u') {
                                throw error("invalid UTF-16 surrogate");
                            }
                            const uint32_t low = parse_hex4();
                            if (low < 0xDC00 || low > 0xDFFF) throw error("invalid low surrogate");
                            codepoint = 0x10000 + ((codepoint - 0xD800) << 10) + (low - 0xDC00);
                        }
                        append_utf8(result, codepoint);
                        break;
                    }
                    default: throw error("invalid escape");
                }
            } else {
                result.push_back(ch);
            }
        }
        return result;
    }

    uint32_t parse_hex4() {
        uint32_t value = 0;
        for (int i = 0; i < 4; ++i) {
            const char ch = consume();
            value <<= 4;
            if (ch >= '0' && ch <= '9') value += static_cast<uint32_t>(ch - '0');
            else if (ch >= 'a' && ch <= 'f') value += static_cast<uint32_t>(ch - 'a' + 10);
            else if (ch >= 'A' && ch <= 'F') value += static_cast<uint32_t>(ch - 'A' + 10);
            else throw error("invalid hex digit");
        }
        return value;
    }

    static void append_utf8(std::string& out, uint32_t codepoint) {
        if (codepoint <= 0x7f) {
            out.push_back(static_cast<char>(codepoint));
        } else if (codepoint <= 0x7ff) {
            out.push_back(static_cast<char>(0xc0 | (codepoint >> 6)));
            out.push_back(static_cast<char>(0x80 | (codepoint & 0x3f)));
        } else if (codepoint <= 0xffff) {
            out.push_back(static_cast<char>(0xe0 | (codepoint >> 12)));
            out.push_back(static_cast<char>(0x80 | ((codepoint >> 6) & 0x3f)));
            out.push_back(static_cast<char>(0x80 | (codepoint & 0x3f)));
        } else {
            out.push_back(static_cast<char>(0xf0 | (codepoint >> 18)));
            out.push_back(static_cast<char>(0x80 | ((codepoint >> 12) & 0x3f)));
            out.push_back(static_cast<char>(0x80 | ((codepoint >> 6) & 0x3f)));
            out.push_back(static_cast<char>(0x80 | (codepoint & 0x3f)));
        }
    }

    Json parse_number() {
        const size_t start = pos_;
        if (peek() == '-') ++pos_;
        while (pos_ < text_.size()) {
            const char ch = text_[pos_];
            if ((ch >= '0' && ch <= '9') || ch == '.' || ch == 'e' || ch == 'E' ||
                ch == '+' || ch == '-') {
                ++pos_;
            } else {
                break;
            }
        }
        const std::string token = text_.substr(start, pos_ - start);
        Json value;
        value.type = Json::Type::Number;
        try {
            value.number = std::stod(token);
        } catch (...) {
            throw error("invalid number: " + token);
        }
        return value;
    }

    Json parse_array() {
        expect('[');
        Json value;
        value.type = Json::Type::Array;
        skip_ws();
        if (peek() == ']') {
            ++pos_;
            return value;
        }
        while (true) {
            value.array.push_back(parse_value());
            skip_ws();
            const char separator = consume();
            if (separator == ']') break;
            if (separator != ',') throw error("expected ',' or ']'");
            skip_ws();
        }
        return value;
    }

    Json parse_object() {
        expect('{');
        Json value;
        value.type = Json::Type::Object;
        skip_ws();
        if (peek() == '}') {
            ++pos_;
            return value;
        }
        while (true) {
            skip_ws();
            const std::string key = parse_string();
            skip_ws();
            expect(':');
            Json child = parse_value();
            value.object.emplace_back(key, std::move(child));
            skip_ws();
            const char separator = consume();
            if (separator == '}') break;
            if (separator != ',') throw error("expected ',' or '}'");
        }
        return value;
    }
};

inline Json parse_json_file(const std::string& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) throw std::runtime_error("cannot open JSON file: " + path);
    std::string text((std::istreambuf_iterator<char>(input)),
                     std::istreambuf_iterator<char>());
    return JsonParser(std::move(text)).parse();
}

}  // namespace dfk
