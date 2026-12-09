#ifndef WASTE_JSON_HPP
#define WASTE_JSON_HPP

#include <cassert>
#include <cerrno>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iterator>
#include <limits>
#include <ostream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace waste {
namespace json {

class Value {
public:
    enum class Type { Null, Bool, Number, String, Array, Object };

    Value() : type_(Type::Null), bool_(false) {}

    Type type() const { return type_; }
    bool is_null() const { return type_ == Type::Null; }
    bool is_bool() const { return type_ == Type::Bool; }
    bool is_number() const { return type_ == Type::Number; }
    bool is_string() const { return type_ == Type::String; }
    bool is_array() const { return type_ == Type::Array; }
    bool is_object() const { return type_ == Type::Object; }

    bool as_bool() const {
        require(Type::Bool);
        return bool_;
    }

    const std::string& as_string() const {
        require(Type::String);
        return text_;
    }

    const std::string& number_text() const {
        require(Type::Number);
        return text_;
    }

    long long as_i64() const {
        require(Type::Number);
        errno = 0;
        char* end = nullptr;
        long long value = std::strtoll(text_.c_str(), &end, 10);
        if (errno != 0 || end == text_.c_str() || *end != '\0') {
            throw std::runtime_error("JSON number is not an int64: " + text_);
        }
        return value;
    }

    const std::vector<Value>& as_array() const {
        require(Type::Array);
        return array_;
    }

    const std::vector<std::pair<std::string, Value>>& as_object() const {
        require(Type::Object);
        return object_;
    }

    const Value* find(std::string_view key) const {
        if (type_ != Type::Object) {
            return nullptr;
        }
        for (const auto& item : object_) {
            if (item.first == key) {
                return &item.second;
            }
        }
        return nullptr;
    }

    const Value& at(std::string_view key) const {
        const Value* value = find(key);
        if (value == nullptr) {
            throw std::runtime_error("missing JSON field: " + std::string(key));
        }
        return *value;
    }

    static Value make_bool(bool value) {
        Value out;
        out.type_ = Type::Bool;
        out.bool_ = value;
        return out;
    }

    static Value make_number(std::string text) {
        Value out;
        out.type_ = Type::Number;
        out.text_ = std::move(text);
        return out;
    }

    static Value make_string(std::string text) {
        Value out;
        out.type_ = Type::String;
        out.text_ = std::move(text);
        return out;
    }

    static Value make_array(std::vector<Value> values) {
        Value out;
        out.type_ = Type::Array;
        out.array_ = std::move(values);
        return out;
    }

    static Value make_object(std::vector<std::pair<std::string, Value>> fields) {
        Value out;
        out.type_ = Type::Object;
        out.object_ = std::move(fields);
        return out;
    }

private:
    void require(Type expected) const {
        if (type_ != expected) {
            throw std::runtime_error("unexpected JSON value type");
        }
    }

    Type type_;
    bool bool_;
    std::string text_;
    std::vector<Value> array_;
    std::vector<std::pair<std::string, Value>> object_;
};

inline void append_utf8(std::string& out, unsigned int codepoint) {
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

class Parser {
public:
    explicit Parser(std::string_view input) : input_(input), pos_(0) {}

    Value parse() {
        skip_space();
        Value value = parse_value();
        skip_space();
        if (pos_ != input_.size()) {
            fail("trailing characters");
        }
        return value;
    }

private:
    [[noreturn]] void fail(const std::string& message) const {
        throw std::runtime_error("JSON parse error at byte " + std::to_string(pos_) + ": " + message);
    }

    void skip_space() {
        while (pos_ < input_.size()) {
            char c = input_[pos_];
            if (c == ' ' || c == '\t' || c == '\n' || c == '\r') {
                ++pos_;
            } else {
                break;
            }
        }
    }

    char peek() const {
        if (pos_ >= input_.size()) {
            fail("unexpected end of input");
        }
        return input_[pos_];
    }

    char take() {
        char c = peek();
        ++pos_;
        return c;
    }

    bool consume(std::string_view token) {
        if (input_.substr(pos_, token.size()) == token) {
            pos_ += token.size();
            return true;
        }
        return false;
    }

    Value parse_value() {
        if (pos_ >= input_.size()) {
            fail("missing value");
        }
        char c = input_[pos_];
        if (c == '{') {
            return parse_object();
        }
        if (c == '[') {
            return parse_array();
        }
        if (c == '"') {
            return Value::make_string(parse_string());
        }
        if (c == 't') {
            if (!consume("true")) {
                fail("invalid literal");
            }
            return Value::make_bool(true);
        }
        if (c == 'f') {
            if (!consume("false")) {
                fail("invalid literal");
            }
            return Value::make_bool(false);
        }
        if (c == 'n') {
            if (!consume("null")) {
                fail("invalid literal");
            }
            return Value();
        }
        if (c == '-' || (c >= '0' && c <= '9')) {
            return parse_number();
        }
        fail("unexpected character");
    }

    Value parse_object() {
        take();
        std::vector<std::pair<std::string, Value>> fields;
        skip_space();
        if (peek() == '}') {
            take();
            return Value::make_object(std::move(fields));
        }
        while (true) {
            skip_space();
            if (peek() != '"') {
                fail("object key must be a string");
            }
            std::string key = parse_string();
            skip_space();
            if (take() != ':') {
                fail("missing ':' after object key");
            }
            skip_space();
            fields.emplace_back(std::move(key), parse_value());
            skip_space();
            char sep = take();
            if (sep == '}') {
                break;
            }
            if (sep != ',') {
                fail("missing ',' in object");
            }
        }
        return Value::make_object(std::move(fields));
    }

    Value parse_array() {
        take();
        std::vector<Value> values;
        skip_space();
        if (peek() == ']') {
            take();
            return Value::make_array(std::move(values));
        }
        while (true) {
            skip_space();
            values.push_back(parse_value());
            skip_space();
            char sep = take();
            if (sep == ']') {
                break;
            }
            if (sep != ',') {
                fail("missing ',' in array");
            }
        }
        return Value::make_array(std::move(values));
    }

    std::string parse_string() {
        if (take() != '"') {
            fail("string must start with a quote");
        }
        std::string out;
        while (true) {
            char c = take();
            if (c == '"') {
                return out;
            }
            if (static_cast<unsigned char>(c) < 0x20) {
                fail("control character in string");
            }
            if (c != '\\') {
                out.push_back(c);
                continue;
            }
            char esc = take();
            switch (esc) {
                case '"': out.push_back('"'); break;
                case '\\': out.push_back('\\'); break;
                case '/': out.push_back('/'); break;
                case 'b': out.push_back('\b'); break;
                case 'f': out.push_back('\f'); break;
                case 'n': out.push_back('\n'); break;
                case 'r': out.push_back('\r'); break;
                case 't': out.push_back('\t'); break;
                case 'u': {
                    unsigned int value = 0;
                    for (int i = 0; i < 4; ++i) {
                        char digit = take();
                        value <<= 4;
                        if (digit >= '0' && digit <= '9') {
                            value += static_cast<unsigned int>(digit - '0');
                        } else if (digit >= 'a' && digit <= 'f') {
                            value += static_cast<unsigned int>(digit - 'a' + 10);
                        } else if (digit >= 'A' && digit <= 'F') {
                            value += static_cast<unsigned int>(digit - 'A' + 10);
                        } else {
                            fail("invalid unicode escape");
                        }
                    }
                    if (value >= 0xd800 && value <= 0xdbff) {
                        if (!consume("\\u")) {
                            fail("missing low surrogate");
                        }
                        unsigned int low = 0;
                        for (int i = 0; i < 4; ++i) {
                            char digit = take();
                            low <<= 4;
                            if (digit >= '0' && digit <= '9') {
                                low += static_cast<unsigned int>(digit - '0');
                            } else if (digit >= 'a' && digit <= 'f') {
                                low += static_cast<unsigned int>(digit - 'a' + 10);
                            } else if (digit >= 'A' && digit <= 'F') {
                                low += static_cast<unsigned int>(digit - 'A' + 10);
                            } else {
                                fail("invalid low surrogate");
                            }
                        }
                        if (low < 0xdc00 || low > 0xdfff) {
                            fail("invalid low surrogate range");
                        }
                        value = 0x10000 + ((value - 0xd800) << 10) + (low - 0xdc00);
                    }
                    append_utf8(out, value);
                    break;
                }
                default: fail("invalid escape");
            }
        }
    }

    Value parse_number() {
        std::size_t start = pos_;
        if (input_[pos_] == '-') {
            ++pos_;
        }
        if (pos_ >= input_.size()) {
            fail("missing digits");
        }
        if (input_[pos_] == '0') {
            ++pos_;
        } else if (input_[pos_] >= '1' && input_[pos_] <= '9') {
            while (pos_ < input_.size() && input_[pos_] >= '0' && input_[pos_] <= '9') {
                ++pos_;
            }
        } else {
            fail("invalid number");
        }
        if (pos_ < input_.size() && input_[pos_] == '.') {
            ++pos_;
            if (pos_ >= input_.size() || input_[pos_] < '0' || input_[pos_] > '9') {
                fail("missing fraction digits");
            }
            while (pos_ < input_.size() && input_[pos_] >= '0' && input_[pos_] <= '9') {
                ++pos_;
            }
        }
        if (pos_ < input_.size() && (input_[pos_] == 'e' || input_[pos_] == 'E')) {
            ++pos_;
            if (pos_ < input_.size() && (input_[pos_] == '+' || input_[pos_] == '-')) {
                ++pos_;
            }
            if (pos_ >= input_.size() || input_[pos_] < '0' || input_[pos_] > '9') {
                fail("missing exponent digits");
            }
            while (pos_ < input_.size() && input_[pos_] >= '0' && input_[pos_] <= '9') {
                ++pos_;
            }
        }
        return Value::make_number(std::string(input_.substr(start, pos_ - start)));
    }

    std::string_view input_;
    std::size_t pos_;
};

inline Value parse(std::string_view input) {
    return Parser(input).parse();
}

inline Value parse_file(const std::string& path);

inline void write_escaped(std::ostream& out, std::string_view text) {
    out << '"';
    for (char c : text) {
        switch (c) {
            case '"': out << "\\\""; break;
            case '\\': out << "\\\\"; break;
            case '\b': out << "\\b"; break;
            case '\f': out << "\\f"; break;
            case '\n': out << "\\n"; break;
            case '\r': out << "\\r"; break;
            case '\t': out << "\\t"; break;
            default:
                if (static_cast<unsigned char>(c) < 0x20) {
                    static const char hex[] = "0123456789abcdef";
                    unsigned int value = static_cast<unsigned char>(c);
                    out << "\\u00" << hex[(value >> 4) & 0xf] << hex[value & 0xf];
                } else {
                    out << c;
                }
        }
    }
    out << '"';
}

}  // namespace json
}  // namespace waste

namespace waste {
namespace json {

inline Value parse_file(const std::string& path) {
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        throw std::runtime_error("cannot open JSON file: " + path);
    }
    std::string data((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
    return parse(data);
}

}  // namespace json
}  // namespace waste

#endif
