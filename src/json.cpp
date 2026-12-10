#include "archaeodensity/json.hpp"

#include <cctype>
#include <cmath>
#include <cstdlib>
#include <fstream>
#include <iomanip>
#include <limits>
#include <sstream>

namespace ad {

namespace {

[[noreturn]] void fail(const std::string& message, std::size_t pos) {
    throw std::runtime_error("JSON parse error at byte " + std::to_string(pos) + ": " + message);
}

void append_utf8(std::string& out, unsigned int cp) {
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

int hex_digit(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

}  // namespace

class JsonParser {
public:
    explicit JsonParser(const std::string& text) : text_(text), pos_(0) {}

    Json parse() {
        skip_ws();
        Json value = parse_value();
        skip_ws();
        if (pos_ != text_.size()) fail("trailing characters", pos_);
        return value;
    }

private:
    const std::string& text_;
    std::size_t pos_;

    void skip_ws() {
        while (pos_ < text_.size()) {
            const unsigned char c = static_cast<unsigned char>(text_[pos_]);
            if (c == ' ' || c == '\t' || c == '\n' || c == '\r') {
                ++pos_;
            } else {
                break;
            }
        }
    }

    char peek() {
        if (pos_ >= text_.size()) fail("unexpected end of input", pos_);
        return text_[pos_];
    }

    char take() {
        if (pos_ >= text_.size()) fail("unexpected end of input", pos_);
        return text_[pos_++];
    }

    void expect(char c) {
        if (take() != c) fail(std::string("expected '") + c + "'", pos_ - 1);
    }

    Json parse_value() {
        skip_ws();
        const char c = peek();
        switch (c) {
            case '{': return parse_object();
            case '[': return parse_array();
            case '"': {
                Json j;
                j.type_ = Json::Type::String;
                j.string_ = parse_string();
                return j;
            }
            case 't': parse_literal("true"); {
                Json j;
                j.type_ = Json::Type::Bool;
                j.bool_ = true;
                return j;
            }
            case 'f': parse_literal("false"); {
                Json j;
                j.type_ = Json::Type::Bool;
                j.bool_ = false;
                return j;
            }
            case 'n': parse_literal("null"); return Json();
            default:
                if (c == '-' || (c >= '0' && c <= '9')) return parse_number();
                fail("unexpected token", pos_);
        }
    }

    void parse_literal(const char* literal) {
        for (const char* p = literal; *p != '\0'; ++p) {
            if (take() != *p) fail("invalid literal", pos_ - 1);
        }
    }

    Json parse_object() {
        Json j;
        j.type_ = Json::Type::Object;
        expect('{');
        skip_ws();
        if (peek() == '}') {
            ++pos_;
            return j;
        }
        while (true) {
            skip_ws();
            if (peek() != '"') fail("object key must be a string", pos_);
            std::string key = parse_string();
            skip_ws();
            expect(':');
            Json value = parse_value();
            j.object_[std::move(key)] = std::move(value);
            skip_ws();
            const char c = take();
            if (c == '}') break;
            if (c != ',') fail("expected ',' or '}'", pos_ - 1);
        }
        return j;
    }

    Json parse_array() {
        Json j;
        j.type_ = Json::Type::Array;
        expect('[');
        skip_ws();
        if (peek() == ']') {
            ++pos_;
            return j;
        }
        while (true) {
            j.array_.push_back(parse_value());
            skip_ws();
            const char c = take();
            if (c == ']') break;
            if (c != ',') fail("expected ',' or ']'", pos_ - 1);
        }
        return j;
    }

    std::string parse_string() {
        expect('"');
        std::string out;
        while (true) {
            const unsigned char c = static_cast<unsigned char>(take());
            if (c == '"') break;
            if (c == '\\') {
                const char esc = take();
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
                        unsigned int cp = 0;
                        for (int k = 0; k < 4; ++k) {
                            const int h = hex_digit(take());
                            if (h < 0) fail("invalid \\u escape", pos_ - 1);
                            cp = (cp << 4) | static_cast<unsigned int>(h);
                        }
                        append_utf8(out, cp);
                        break;
                    }
                    default: fail("invalid escape", pos_ - 1);
                }
            } else {
                if (c < 0x20) fail("control character in string", pos_ - 1);
                out.push_back(static_cast<char>(c));
            }
        }
        return out;
    }

    Json parse_number() {
        const std::size_t begin = pos_;
        if (peek() == '-') ++pos_;
        while (pos_ < text_.size() && std::isdigit(static_cast<unsigned char>(text_[pos_]))) ++pos_;
        if (pos_ < text_.size() && text_[pos_] == '.') {
            ++pos_;
            while (pos_ < text_.size() && std::isdigit(static_cast<unsigned char>(text_[pos_]))) ++pos_;
        }
        if (pos_ < text_.size() && (text_[pos_] == 'e' || text_[pos_] == 'E')) {
            ++pos_;
            if (pos_ < text_.size() && (text_[pos_] == '+' || text_[pos_] == '-')) ++pos_;
            while (pos_ < text_.size() && std::isdigit(static_cast<unsigned char>(text_[pos_]))) ++pos_;
        }
        const std::string token = text_.substr(begin, pos_ - begin);
        char* end = nullptr;
        const double value = std::strtod(token.c_str(), &end);
        if (end == nullptr || *end != '\0' || !std::isfinite(value)) fail("invalid number", begin);
        Json j;
        j.type_ = Json::Type::Number;
        j.number_ = value;
        return j;
    }
};

Json Json::parse(const std::string& text) {
    return JsonParser(text).parse();
}

Json Json::parse_file(const std::string& path) {
    std::ifstream in(path, std::ios::binary);
    if (!in) throw std::runtime_error("cannot open JSON file: " + path);
    std::ostringstream ss;
    ss << in.rdbuf();
    return Json::parse(ss.str());
}

double Json::number(double fallback) const {
    return type_ == Type::Number ? number_ : fallback;
}

long long Json::integer(long long fallback) const {
    return type_ == Type::Number ? static_cast<long long>(number_) : fallback;
}

bool Json::boolean(bool fallback) const {
    if (type_ == Type::Bool) return bool_;
    if (type_ == Type::Number) return number_ != 0.0;
    return fallback;
}

const std::string& Json::string() const {
    if (type_ != Type::String) throw std::runtime_error("JSON value is not a string");
    return string_;
}

const std::vector<Json>& Json::array() const {
    if (type_ != Type::Array) throw std::runtime_error("JSON value is not an array");
    return array_;
}

const std::map<std::string, Json>& Json::object() const {
    if (type_ != Type::Object) throw std::runtime_error("JSON value is not an object");
    return object_;
}

const Json* Json::find(const std::string& key) const {
    if (type_ != Type::Object) return nullptr;
    const auto it = object_.find(key);
    return it == object_.end() ? nullptr : &it->second;
}

bool Json::contains(const std::string& key) const {
    return find(key) != nullptr;
}

const Json& Json::at(const std::string& key) const {
    const Json* value = find(key);
    if (value == nullptr) throw std::runtime_error("missing JSON key: " + key);
    return *value;
}

std::string json_escape(const std::string& value) {
    std::string out;
    out.reserve(value.size() + 8);
    for (const unsigned char c : value) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    static const char* hex = "0123456789abcdef";
                    out += "\\u00";
                    out.push_back(hex[(c >> 4) & 0xf]);
                    out.push_back(hex[c & 0xf]);
                } else {
                    out.push_back(static_cast<char>(c));
                }
        }
    }
    return out;
}

std::string format_double(double value, int precision) {
    if (!std::isfinite(value)) return "null";
    if (std::abs(value) < 5e-15) value = 0.0;
    std::ostringstream ss;
    ss << std::setprecision(precision) << std::defaultfloat << value;
    return ss.str();
}

}  // namespace ad
