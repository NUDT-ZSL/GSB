#pragma once
// Minimal recursive-descent JSON parser for the GSB channel bundle config
// files (cuts.json, revisions.json). Integer numbers are exposed as int64.
#include <cstdint>
#include <map>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

namespace gsbjson {

struct Value {
    enum Type { Null, Bool, Num, Str, Arr, Obj } type = Null;
    bool b = false;
    int64_t i = 0;
    double d = 0.0;
    bool isInt = true;
    std::string s;
    std::vector<Value> arr;
    std::vector<std::pair<std::string, Value>> obj;

    const Value* find(const std::string& key) const {
        if (type != Obj) return nullptr;
        for (const auto& kv : obj)
            if (kv.first == key) return &kv.second;
        return nullptr;
    }
    const Value& at(const std::string& key) const {
        const Value* v = find(key);
        if (!v) throw std::runtime_error("json missing key: " + key);
        return *v;
    }
    int64_t asInt(int64_t fallback = 0) const {
        if (type == Num) return isInt ? i : (int64_t)d;
        if (type == Bool) return b ? 1 : 0;
        return fallback;
    }
    const std::string& asStr() const { return s; }
};

class Parser {
public:
    explicit Parser(const std::string& text) : t_(text) {}
    Value parse() {
        skipWs();
        Value v = parseValue();
        skipWs();
        if (pos_ != t_.size()) throw std::runtime_error("json trailing data at " + std::to_string(pos_));
        return v;
    }

private:
    const std::string& t_;
    size_t pos_ = 0;

    [[noreturn]] void fail(const std::string& msg) {
        throw std::runtime_error("json parse error at " + std::to_string(pos_) + ": " + msg);
    }
    char peek() const { return pos_ < t_.size() ? t_[pos_] : '\0'; }
    char get() { return pos_ < t_.size() ? t_[pos_++] : '\0'; }
    void skipWs() {
        while (pos_ < t_.size()) {
            char c = t_[pos_];
            if (c == ' ' || c == '\t' || c == '\n' || c == '\r') ++pos_;
            else break;
        }
    }
    void expect(char c) {
        skipWs();
        if (peek() != c) fail(std::string("expected '") + c + "'");
        ++pos_;
    }

    Value parseValue() {
        skipWs();
        char c = peek();
        if (c == '{') return parseObj();
        if (c == '[') return parseArr();
        if (c == '"') { Value v; v.type = Value::Str; v.s = parseStr(); return v; }
        if (c == 't' || c == 'f') return parseBool();
        if (c == 'n') return parseNull();
        if (c == '-' || (c >= '0' && c <= '9')) return parseNum();
        fail("unexpected character");
    }

    Value parseObj() {
        Value v; v.type = Value::Obj;
        get(); // {
        skipWs();
        if (peek() == '}') { get(); return v; }
        while (true) {
            skipWs();
            if (peek() != '"') fail("object key must be string");
            std::string key = parseStr();
            expect(':');
            Value val = parseValue();
            v.obj.emplace_back(std::move(key), std::move(val));
            skipWs();
            char c = get();
            if (c == ',') continue;
            if (c == '}') break;
            fail("expected ',' or '}'");
        }
        return v;
    }

    Value parseArr() {
        Value v; v.type = Value::Arr;
        get(); // [
        skipWs();
        if (peek() == ']') { get(); return v; }
        while (true) {
            v.arr.push_back(parseValue());
            skipWs();
            char c = get();
            if (c == ',') continue;
            if (c == ']') break;
            fail("expected ',' or ']'");
        }
        return v;
    }

    std::string parseStr() {
        get(); // opening quote
        std::string out;
        while (pos_ < t_.size()) {
            char c = get();
            if (c == '"') return out;
            if (c == '\\') {
                char e = get();
                switch (e) {
                    case '"': out.push_back('"'); break;
                    case '\\': out.push_back('\\'); break;
                    case '/': out.push_back('/'); break;
                    case 'b': out.push_back('\b'); break;
                    case 'f': out.push_back('\f'); break;
                    case 'n': out.push_back('\n'); break;
                    case 'r': out.push_back('\r'); break;
                    case 't': out.push_back('\t'); break;
                    case 'u': {
                        if (pos_ + 4 > t_.size()) fail("bad \\u");
                        unsigned code = 0;
                        for (int k = 0; k < 4; ++k) {
                            char h = get();
                            code <<= 4;
                            if (h >= '0' && h <= '9') code |= (unsigned)(h - '0');
                            else if (h >= 'a' && h <= 'f') code |= (unsigned)(h - 'a' + 10);
                            else if (h >= 'A' && h <= 'F') code |= (unsigned)(h - 'A' + 10);
                            else fail("bad hex");
                        }
                        if (code < 0x80) out.push_back((char)code);
                        else if (code < 0x800) {
                            out.push_back((char)(0xC0 | (code >> 6)));
                            out.push_back((char)(0x80 | (code & 0x3F)));
                        } else {
                            out.push_back((char)(0xE0 | (code >> 12)));
                            out.push_back((char)(0x80 | ((code >> 6) & 0x3F)));
                            out.push_back((char)(0x80 | (code & 0x3F)));
                        }
                        break;
                    }
                    default: out.push_back(e); break;
                }
            } else {
                out.push_back(c);
            }
        }
        fail("unterminated string");
    }

    Value parseBool() {
        Value v; v.type = Value::Bool;
        if (t_.compare(pos_, 4, "true") == 0) { v.b = true; pos_ += 4; }
        else if (t_.compare(pos_, 5, "false") == 0) { v.b = false; pos_ += 5; }
        else fail("bad bool");
        return v;
    }

    Value parseNull() {
        if (t_.compare(pos_, 4, "null") != 0) fail("bad null");
        pos_ += 4;
        return Value{};
    }

    Value parseNum() {
        size_t start = pos_;
        if (peek() == '-') ++pos_;
        bool integer = true;
        while (pos_ < t_.size()) {
            char c = t_[pos_];
            if (c >= '0' && c <= '9') ++pos_;
            else if (c == '.' || c == 'e' || c == 'E' || c == '+' || c == '-') {
                integer = false; ++pos_;
            } else break;
        }
        std::string num = t_.substr(start, pos_ - start);
        Value v; v.type = Value::Num;
        if (integer) {
            v.isInt = true;
            try { v.i = std::stoll(num); } catch (...) { v.isInt = false; v.d = std::stod(num); }
        } else {
            v.isInt = false;
            v.d = std::stod(num);
        }
        return v;
    }
};

inline Value parse(const std::string& text) { return Parser(text).parse(); }

} // namespace gsbjson
