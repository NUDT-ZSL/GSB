#pragma once

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace gsb {

class JsonValue {
public:
    enum class Type { Null, Bool, Number, String, Array, Object };

    JsonValue() : type_(Type::Null) {}
    JsonValue(std::nullptr_t) : type_(Type::Null) {}
    JsonValue(bool value) : type_(Type::Bool), bool_(value) {}
    JsonValue(int value) : type_(Type::Number), integer_(value), number_(static_cast<double>(value)) {}
    JsonValue(std::uint32_t value) : type_(Type::Number), integer_(static_cast<std::int64_t>(value)), number_(static_cast<double>(value)) {}
    JsonValue(std::uint64_t value) : type_(Type::Number), integer_(static_cast<std::int64_t>(value)), number_(static_cast<double>(value)) {}
    JsonValue(std::int64_t value) : type_(Type::Number), integer_(value), number_(static_cast<double>(value)) {}
    JsonValue(double value) : type_(Type::Number), integer_(static_cast<std::int64_t>(value)), number_(value) {}
    JsonValue(const char* value) : type_(Type::String), string_(value) {}
    JsonValue(std::string value) : type_(Type::String), string_(std::move(value)) {}
    JsonValue(std::vector<JsonValue> value) : type_(Type::Array), array_(std::move(value)) {}
    JsonValue(std::vector<std::pair<std::string, JsonValue>> value)
        : type_(Type::Object), object_(std::move(value)) {}

    static JsonValue object() { return JsonValue(std::vector<std::pair<std::string, JsonValue>>{}); }
    static JsonValue array() { return JsonValue(std::vector<JsonValue>{}); }

    Type type() const { return type_; }
    bool isObject() const { return type_ == Type::Object; }
    bool isArray() const { return type_ == Type::Array; }
    bool isString() const { return type_ == Type::String; }
    bool isNumber() const { return type_ == Type::Number; }
    bool isBool() const { return type_ == Type::Bool; }
    bool isNull() const { return type_ == Type::Null; }

    bool asBool() const {
        if (type_ != Type::Bool) throw std::runtime_error("JSON value is not bool");
        return bool_;
    }
    std::int64_t asInt() const {
        if (type_ != Type::Number) throw std::runtime_error("JSON value is not number");
        return integer_;
    }
    std::uint64_t asU64() const { return static_cast<std::uint64_t>(asInt()); }
    double asDouble() const {
        if (type_ != Type::Number) throw std::runtime_error("JSON value is not number");
        return number_;
    }
    const std::string& asString() const {
        if (type_ != Type::String) throw std::runtime_error("JSON value is not string");
        return string_;
    }
    const std::vector<JsonValue>& asArray() const {
        if (type_ != Type::Array) throw std::runtime_error("JSON value is not array");
        return array_;
    }
    std::vector<JsonValue>& asArray() {
        if (type_ != Type::Array) throw std::runtime_error("JSON value is not array");
        return array_;
    }
    const std::vector<std::pair<std::string, JsonValue>>& asObject() const {
        if (type_ != Type::Object) throw std::runtime_error("JSON value is not object");
        return object_;
    }

    bool contains(const std::string& key) const {
        if (!isObject()) return false;
        for (const auto& member : object_) if (member.first == key) return true;
        return false;
    }

    const JsonValue& at(const std::string& key) const {
        if (!isObject()) throw std::runtime_error("JSON value is not object: " + key);
        for (const auto& member : object_) if (member.first == key) return member.second;
        throw std::runtime_error("JSON missing key: " + key);
    }

    JsonValue& operator[](const std::string& key) {
        if (type_ == Type::Null) {
            type_ = Type::Object;
            object_.clear();
        }
        if (type_ != Type::Object) throw std::runtime_error("JSON value is not object: " + key);
        for (auto& member : object_) {
            if (member.first == key) return member.second;
        }
        object_.emplace_back(key, JsonValue());
        return object_.back().second;
    }

    void push(JsonValue value) {
        if (type_ == Type::Null) {
            type_ = Type::Array;
            array_.clear();
        }
        if (type_ != Type::Array) throw std::runtime_error("JSON value is not array");
        array_.push_back(std::move(value));
    }

    std::string dump(int indent = -1) const {
        std::string output;
        dumpInto(output, indent, 0);
        return output;
    }

    static JsonValue parse(const std::string& text) {
        Parser parser(text);
        JsonValue value = parser.parseValue();
        parser.skipWhitespace();
        if (parser.position_ != text.size()) throw std::runtime_error("JSON trailing data");
        return value;
    }

private:
    friend class Parser;

    void dumpInto(std::string& out, int indent, int depth) const {
        const std::string pad(indent >= 0 ? static_cast<std::size_t>(indent * depth) : 0, ' ');
        const std::string childPad(indent >= 0 ? static_cast<std::size_t>(indent * (depth + 1)) : 0, ' ');
        switch (type_) {
            case Type::Null: out += "null"; break;
            case Type::Bool: out += bool_ ? "true" : "false"; break;
            case Type::Number:
                if (integer_ == number_) out += std::to_string(integer_);
                else out += std::to_string(number_);
                break;
            case Type::String: appendEscaped(out, string_); break;
            case Type::Array:
                if (array_.empty()) { out += "[]"; break; }
                out += '[';
                if (indent >= 0) out += '\n';
                for (std::size_t i = 0; i < array_.size(); ++i) {
                    if (indent >= 0) out += childPad;
                    array_[i].dumpInto(out, indent, depth + 1);
                    if (i + 1 != array_.size()) out += ',';
                    if (indent >= 0) out += '\n';
                }
                if (indent >= 0) out += pad;
                out += ']';
                break;
            case Type::Object:
                if (object_.empty()) { out += "{}"; break; }
                out += '{';
                if (indent >= 0) out += '\n';
                for (std::size_t i = 0; i < object_.size(); ++i) {
                    if (indent >= 0) out += childPad;
                    appendEscaped(out, object_[i].first);
                    out += ':';
                    if (indent >= 0) out += ' ';
                    object_[i].second.dumpInto(out, indent, depth + 1);
                    if (i + 1 != object_.size()) out += ',';
                    if (indent >= 0) out += '\n';
                }
                if (indent >= 0) out += pad;
                out += '}';
                break;
        }
    }

    static void appendEscaped(std::string& out, const std::string& value) {
        out.push_back('"');
        for (unsigned char ch : value) {
            switch (ch) {
                case '"': out += "\\\""; break;
                case '\\': out += "\\\\"; break;
                case '\b': out += "\\b"; break;
                case '\f': out += "\\f"; break;
                case '\n': out += "\\n"; break;
                case '\r': out += "\\r"; break;
                case '\t': out += "\\t"; break;
                default:
                    if (ch < 0x20) {
                        char buffer[7];
                        std::snprintf(buffer, sizeof(buffer), "\\u%04x", ch);
                        out += buffer;
                    } else {
                        out.push_back(static_cast<char>(ch));
                    }
            }
        }
        out.push_back('"');
    }

    class Parser {
    public:
        explicit Parser(const std::string& text) : text_(text) {}

        void skipWhitespace() {
            while (position_ < text_.size() && (text_[position_] == ' ' || text_[position_] == '\t' ||
                                               text_[position_] == '\n' || text_[position_] == '\r')) {
                ++position_;
            }
        }

        JsonValue parseValue() {
            skipWhitespace();
            if (position_ >= text_.size()) throw std::runtime_error("JSON unexpected EOF");
            const char ch = text_[position_];
            if (ch == '{') return parseObject();
            if (ch == '[') return parseArray();
            if (ch == '"') return JsonValue(parseString());
            if (ch == 't' || ch == 'f') return parseBool();
            if (ch == 'n') return parseNull();
            return parseNumber();
        }

        std::size_t position_ = 0;

    private:
        JsonValue parseObject() {
            expect('{');
            JsonValue object = JsonValue::object();
            skipWhitespace();
            if (peek() == '}') { ++position_; return object; }
            while (true) {
                skipWhitespace();
                std::string key = parseString();
                skipWhitespace();
                expect(':');
                JsonValue value = parseValue();
                object[std::move(key)] = std::move(value);
                skipWhitespace();
                char separator = next();
                if (separator == ',') continue;
                if (separator == '}') break;
                throw std::runtime_error("JSON object expected , or }");
            }
            return object;
        }

        JsonValue parseArray() {
            expect('[');
            JsonValue array = JsonValue::array();
            skipWhitespace();
            if (peek() == ']') { ++position_; return array; }
            while (true) {
                array.push(parseValue());
                skipWhitespace();
                char separator = next();
                if (separator == ',') continue;
                if (separator == ']') break;
                throw std::runtime_error("JSON array expected , or ]");
            }
            return array;
        }

        std::string parseString() {
            expect('"');
            std::string result;
            while (position_ < text_.size()) {
                char ch = text_[position_++];
                if (ch == '"') return result;
                if (ch != '\\') { result.push_back(ch); continue; }
                if (position_ >= text_.size()) throw std::runtime_error("JSON bad escape");
                char escaped = text_[position_++];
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
                        if (position_ + 4 > text_.size()) throw std::runtime_error("JSON bad unicode");
                        unsigned code = static_cast<unsigned>(std::strtoul(text_.substr(position_, 4).c_str(), nullptr, 16));
                        position_ += 4;
                        if (code <= 0x7f) result.push_back(static_cast<char>(code));
                        else if (code <= 0x7ff) {
                            result.push_back(static_cast<char>(0xc0 | (code >> 6)));
                            result.push_back(static_cast<char>(0x80 | (code & 0x3f)));
                        } else {
                            result.push_back(static_cast<char>(0xe0 | (code >> 12)));
                            result.push_back(static_cast<char>(0x80 | ((code >> 6) & 0x3f)));
                            result.push_back(static_cast<char>(0x80 | (code & 0x3f)));
                        }
                        break;
                    }
                    default: throw std::runtime_error("JSON unsupported escape");
                }
            }
            throw std::runtime_error("JSON unterminated string");
        }

        JsonValue parseBool() {
            if (text_.compare(position_, 4, "true") == 0) { position_ += 4; return JsonValue(true); }
            if (text_.compare(position_, 5, "false") == 0) { position_ += 5; return JsonValue(false); }
            throw std::runtime_error("JSON bad boolean");
        }

        JsonValue parseNull() {
            if (text_.compare(position_, 4, "null") == 0) { position_ += 4; return JsonValue(); }
            throw std::runtime_error("JSON bad null");
        }

        JsonValue parseNumber() {
            const std::size_t start = position_;
            if (peek() == '-') ++position_;
            while (position_ < text_.size()) {
                char ch = text_[position_];
                if ((ch >= '0' && ch <= '9') || ch == '.' || ch == 'e' || ch == 'E' || ch == '+' || ch == '-') ++position_;
                else break;
            }
            const std::string token = text_.substr(start, position_ - start);
            if (token.find('.') != std::string::npos || token.find('e') != std::string::npos ||
                token.find('E') != std::string::npos) {
                return JsonValue(std::strtod(token.c_str(), nullptr));
            }
            return JsonValue(static_cast<std::int64_t>(std::strtoll(token.c_str(), nullptr, 10)));
        }

        char peek() const {
            if (position_ >= text_.size()) throw std::runtime_error("JSON unexpected EOF");
            return text_[position_];
        }

        char next() {
            char ch = peek();
            ++position_;
            return ch;
        }

        void expect(char expected) {
            if (peek() != expected) throw std::runtime_error(std::string("JSON expected '") + expected + "'");
            ++position_;
        }

        const std::string& text_;
    };

    Type type_ = Type::Null;
    bool bool_ = false;
    std::int64_t integer_ = 0;
    double number_ = 0.0;
    std::string string_;
    std::vector<JsonValue> array_;
    std::vector<std::pair<std::string, JsonValue>> object_;
};

}  // namespace gsb
