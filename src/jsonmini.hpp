#pragma once

#include <cmath>
#include <cstdint>
#include <cstdio>
#include <iomanip>
#include <map>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace gsb {

class Json {
public:
    enum Type { Null, Bool, Number, String, Array, Object };

    Type type = Null;
    bool boolean = false;
    double number = 0.0;
    std::string text;
    std::vector<Json> items;
    std::map<std::string, Json> fields;

    static Json nullValue() { Json j; j.type = Null; return j; }
    static Json boolValue(bool value) { Json j; j.type = Bool; j.boolean = value; return j; }
    static Json numberValue(double value) { Json j; j.type = Number; j.number = value; return j; }
    static Json stringValue(std::string value) {
        Json j; j.type = String; j.text = std::move(value); return j;
    }
    static Json arrayValue() { Json j; j.type = Array; return j; }
    static Json objectValue() { Json j; j.type = Object; return j; }

    bool isNull() const { return type == Null; }
    bool isBool() const { return type == Bool; }
    bool isNumber() const { return type == Number; }
    bool isString() const { return type == String; }
    bool isArray() const { return type == Array; }
    bool isObject() const { return type == Object; }

    void push(Json value) {
        if (type != Array) throw std::runtime_error("Json::push on non-array");
        items.push_back(std::move(value));
    }

    void set(const std::string& key, Json value) {
        if (type != Object) throw std::runtime_error("Json::set on non-object");
        fields[key] = std::move(value);
    }

    const Json* find(const std::string& key) const {
        if (type != Object) return nullptr;
        auto it = fields.find(key);
        return it == fields.end() ? nullptr : &it->second;
    }

    Json* find(const std::string& key) {
        if (type != Object) return nullptr;
        auto it = fields.find(key);
        return it == fields.end() ? nullptr : &it->second;
    }

    std::string dump(int indent = 2) const {
        std::ostringstream out;
        write(out, indent, 0);
        out << '\n';
        return out.str();
    }

    std::string dumpCompact() const {
        std::ostringstream out;
        writeCompact(out);
        return out.str();
    }

    static Json parse(const std::string& source) {
        Parser parser(source);
        parser.skipWhitespace();
        Json value = parser.parseValue();
        parser.skipWhitespace();
        if (parser.pos != source.size()) {
            throw std::runtime_error("JSON parse error: trailing content at offset " +
                                     std::to_string(parser.pos));
        }
        return value;
    }

private:
    void writeCompact(std::ostringstream& out) const {
        switch (type) {
            case Null: out << "null"; break;
            case Bool: out << (boolean ? "true" : "false"); break;
            case Number: out << formatNumber(number); break;
            case String: appendEscaped(out, text); break;
            case Array:
                out << '[';
                for (size_t i = 0; i < items.size(); ++i) {
                    if (i) out << ',';
                    items[i].writeCompact(out);
                }
                out << ']';
                break;
            case Object:
                out << '{';
                size_t index = 0;
                for (const auto& [key, value] : fields) {
                    if (index++) out << ',';
                    appendEscaped(out, key);
                    out << ':';
                    value.writeCompact(out);
                }
                out << '}';
                break;
        }
    }

    static void appendEscaped(std::ostringstream& out, const std::string& value) {
        out << '"';
        for (char ch : value) {
            auto uc = static_cast<unsigned char>(ch);
            switch (ch) {
                case '"': out << "\\\""; break;
                case '\\': out << "\\\\"; break;
                case '\b': out << "\\b"; break;
                case '\f': out << "\\f"; break;
                case '\n': out << "\\n"; break;
                case '\r': out << "\\r"; break;
                case '\t': out << "\\t"; break;
                default:
                    if (uc < 0x20) {
                        char buf[8];
                        std::snprintf(buf, sizeof(buf), "\\u%04x", uc);
                        out << buf;
                    } else {
                        out << ch;
                    }
            }
        }
        out << '"';
    }

    static std::string formatNumber(double value) {
        if (std::isfinite(value) && value == std::floor(value) &&
            std::fabs(value) < 1.0e15) {
            return std::to_string(static_cast<long long>(value));
        }
        std::ostringstream out;
        out << std::setprecision(17) << value;
        return out.str();
    }

    void write(std::ostringstream& out, int indent, int depth) const {
        std::string pad(static_cast<size_t>(indent * depth), ' ');
        std::string childPad(static_cast<size_t>(indent * (depth + 1)), ' ');
        switch (type) {
            case Null: out << "null"; break;
            case Bool: out << (boolean ? "true" : "false"); break;
            case Number: out << formatNumber(number); break;
            case String: appendEscaped(out, text); break;
            case Array:
                if (items.empty()) { out << "[]"; break; }
                out << '[';
                for (size_t i = 0; i < items.size(); ++i) {
                    out << (i == 0 ? '\n' : ',') << childPad;
                    items[i].write(out, indent, depth + 1);
                }
                out << '\n' << pad << ']';
                break;
            case Object:
                if (fields.empty()) { out << "{}"; break; }
                out << '{';
                size_t index = 0;
                for (const auto& [key, value] : fields) {
                    out << (index++ == 0 ? '\n' : ',') << childPad;
                    appendEscaped(out, key);
                    out << ": ";
                    value.write(out, indent, depth + 1);
                }
                out << '\n' << pad << '}';
                break;
        }
    }

    struct Parser {
        const std::string& src;
        size_t pos = 0;

        explicit Parser(const std::string& source) : src(source) {}

        [[noreturn]] void fail(const std::string& message) const {
            throw std::runtime_error("JSON parse error at offset " + std::to_string(pos) +
                                     ": " + message);
        }

        char peek() const {
            if (pos >= src.size()) throw std::runtime_error("JSON parse error: unexpected end");
            return src[pos];
        }

        void skipWhitespace() {
            while (pos < src.size()) {
                char ch = src[pos];
                if (ch == ' ' || ch == '\t' || ch == '\n' || ch == '\r') ++pos;
                else break;
            }
        }

        void expectLiteral(const char* literal) {
            size_t len = std::char_traits<char>::length(literal);
            if (src.compare(pos, len, literal) != 0) fail(std::string("expected ") + literal);
            pos += len;
        }

        Json parseValue() {
            skipWhitespace();
            if (pos >= src.size()) fail("expected value");
            char ch = src[pos];
            if (ch == '{') return parseObject();
            if (ch == '[') return parseArray();
            if (ch == '"') return Json::stringValue(parseString());
            if (ch == 't') { expectLiteral("true"); return Json::boolValue(true); }
            if (ch == 'f') { expectLiteral("false"); return Json::boolValue(false); }
            if (ch == 'n') { expectLiteral("null"); return Json::nullValue(); }
            return parseNumber();
        }

        Json parseObject() {
            Json result = Json::objectValue();
            ++pos;
            skipWhitespace();
            if (peek() == '}') { ++pos; return result; }
            while (true) {
                skipWhitespace();
                if (peek() != '"') fail("expected string key");
                std::string key = parseString();
                skipWhitespace();
                if (peek() != ':') fail("expected ':'");
                ++pos;
                Json value = parseValue();
                result.fields[key] = std::move(value);
                skipWhitespace();
                char separator = peek();
                if (separator == ',') { ++pos; continue; }
                if (separator == '}') { ++pos; break; }
                fail("expected ',' or '}'");
            }
            return result;
        }

        Json parseArray() {
            Json result = Json::arrayValue();
            ++pos;
            skipWhitespace();
            if (peek() == ']') { ++pos; return result; }
            while (true) {
                result.push(parseValue());
                skipWhitespace();
                char separator = peek();
                if (separator == ',') { ++pos; continue; }
                if (separator == ']') { ++pos; break; }
                fail("expected ',' or ']'");
            }
            return result;
        }

        std::string parseString() {
            ++pos;
            std::string result;
            while (pos < src.size()) {
                char ch = src[pos++];
                if (ch == '"') return result;
                if (ch == '\\') {
                    if (pos >= src.size()) fail("bad escape");
                    char escaped = src[pos++];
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
                            if (pos + 4 > src.size()) fail("bad unicode escape");
                            unsigned code = 0;
                            for (int i = 0; i < 4; ++i) {
                                char hex = src[pos++];
                                code <<= 4;
                                if (hex >= '0' && hex <= '9') code += static_cast<unsigned>(hex - '0');
                                else if (hex >= 'a' && hex <= 'f') code += static_cast<unsigned>(hex - 'a' + 10);
                                else if (hex >= 'A' && hex <= 'F') code += static_cast<unsigned>(hex - 'A' + 10);
                                else fail("bad hex digit in unicode escape");
                            }
                            appendUtf8(result, code);
                            break;
                        }
                        default: fail("unsupported escape");
                    }
                } else {
                    result.push_back(ch);
                }
            }
            fail("unterminated string");
        }

        static void appendUtf8(std::string& out, unsigned code) {
            if (code < 0x80) {
                out.push_back(static_cast<char>(code));
            } else if (code < 0x800) {
                out.push_back(static_cast<char>(0xC0 | (code >> 6)));
                out.push_back(static_cast<char>(0x80 | (code & 0x3F)));
            } else if (code < 0x10000) {
                out.push_back(static_cast<char>(0xE0 | (code >> 12)));
                out.push_back(static_cast<char>(0x80 | ((code >> 6) & 0x3F)));
                out.push_back(static_cast<char>(0x80 | (code & 0x3F)));
            } else {
                out.push_back(static_cast<char>(0xF0 | (code >> 18)));
                out.push_back(static_cast<char>(0x80 | ((code >> 12) & 0x3F)));
                out.push_back(static_cast<char>(0x80 | ((code >> 6) & 0x3F)));
                out.push_back(static_cast<char>(0x80 | (code & 0x3F)));
            }
        }

        Json parseNumber() {
            size_t start = pos;
            if (peek() == '-' ) ++pos;
            while (pos < src.size()) {
                char ch = src[pos];
                if ((ch >= '0' && ch <= '9') || ch == '.' || ch == 'e' || ch == 'E' ||
                    ch == '+' || ch == '-') {
                    ++pos;
                } else {
                    break;
                }
            }
            std::string token = src.substr(start, pos - start);
            try {
                size_t consumed = 0;
                double value = std::stod(token, &consumed);
                if (consumed != token.size()) fail("invalid number");
                return Json::numberValue(value);
            } catch (...) {
                fail("invalid number token " + token);
            }
        }
    };
};

inline std::string jsonString(const Json& node, const std::string& key,
                             const std::string& fallback = "") {
    const Json* value = node.find(key);
    if (value == nullptr) return fallback;
    if (value->isString()) return value->text;
    if (value->isNumber()) return Json::numberValue(value->number).dump(0);
    if (value->isBool()) return value->boolean ? "true" : "false";
    return fallback;
}

inline double jsonNumber(const Json& node, const std::string& key, double fallback = 0.0) {
    const Json* value = node.find(key);
    if (value == nullptr || !value->isNumber()) return fallback;
    return value->number;
}

inline bool jsonBool(const Json& node, const std::string& key, bool fallback = false) {
    const Json* value = node.find(key);
    if (value == nullptr || !value->isBool()) return fallback;
    return value->boolean;
}

inline const Json* jsonObject(const Json& node, const std::string& key) {
    const Json* value = node.find(key);
    return (value != nullptr && value->isObject()) ? value : nullptr;
}

inline const Json* jsonArray(const Json& node, const std::string& key) {
    const Json* value = node.find(key);
    return (value != nullptr && value->isArray()) ? value : nullptr;
}

}  // namespace gsb
