#pragma once

#include <cmath>
#include <cctype>
#include <cstdint>
#include <cstdio>
#include <fstream>
#include <iomanip>
#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace sectorledger {

class JsonValue {
public:
  enum class Type { Null, Boolean, Number, String, Array, Object };

  using Array = std::vector<JsonValue>;
  using Object = std::vector<std::pair<std::string, JsonValue>>;

  JsonValue() : type_(Type::Null), number_(0.0), boolean_(false) {}
  explicit JsonValue(bool value) : type_(Type::Boolean), number_(0.0), boolean_(value) {}
  explicit JsonValue(double value) : type_(Type::Number), number_(value), boolean_(false) {}
  explicit JsonValue(int value) : type_(Type::Number), number_(static_cast<double>(value)), boolean_(false) {}
  explicit JsonValue(int64_t value) : type_(Type::Number), number_(static_cast<double>(value)), boolean_(false) {}
  explicit JsonValue(uint64_t value) : type_(Type::Number), number_(static_cast<double>(value)), boolean_(false) {}
  explicit JsonValue(std::string value)
      : type_(Type::String), number_(0.0), boolean_(false), string_(std::move(value)) {}
  explicit JsonValue(const char* value)
      : type_(Type::String), number_(0.0), boolean_(false), string_(value ? value : "") {}
  explicit JsonValue(Array value)
      : type_(Type::Array), number_(0.0), boolean_(false), array_(std::move(value)) {}
  explicit JsonValue(Object value)
      : type_(Type::Object), number_(0.0), boolean_(false), object_(std::move(value)) {}

  Type type() const { return type_; }
  bool isNull() const { return type_ == Type::Null; }
  bool isBool() const { return type_ == Type::Boolean; }
  bool isNumber() const { return type_ == Type::Number; }
  bool isString() const { return type_ == Type::String; }
  bool isArray() const { return type_ == Type::Array; }
  bool isObject() const { return type_ == Type::Object; }

  bool asBool(bool fallback = false) const {
    return isBool() ? boolean_ : fallback;
  }

  double asNumber(double fallback = 0.0) const {
    return isNumber() ? number_ : fallback;
  }

  int64_t asInt(int64_t fallback = 0) const {
    return isNumber() ? static_cast<int64_t>(number_) : fallback;
  }

  const std::string& asString(const std::string& fallback = "") const {
    return isString() ? string_ : fallback;
  }

  const Array& asArray() const {
    if (!isArray()) throw std::runtime_error("JSON value is not an array");
    return array_;
  }

  const Object& asObject() const {
    if (!isObject()) throw std::runtime_error("JSON value is not an object");
    return object_;
  }

  const JsonValue* find(const std::string& key) const {
    if (!isObject()) return nullptr;
    for (const auto& member : object_) {
      if (member.first == key) return &member.second;
    }
    return nullptr;
  }

  JsonValue* find(const std::string& key) {
    if (!isObject()) return nullptr;
    for (auto& member : object_) {
      if (member.first == key) return &member.second;
    }
    return nullptr;
  }

  std::string pretty(int indent = 0) const;

private:
  Type type_;
  double number_;
  bool boolean_;
  std::string string_;
  Array array_;
  Object object_;
};

class JsonParser {
public:
  explicit JsonParser(std::string text) : text_(std::move(text)) {}

  JsonValue parse() {
    skipWhitespace();
    JsonValue value = parseValue();
    skipWhitespace();
    if (position_ != text_.size()) {
      throw error("trailing characters");
    }
    return value;
  }

private:
  std::string text_;
  size_t position_ = 0;

  [[noreturn]] void fail(const std::string& message) const {
    throw std::runtime_error("JSON parse error at byte " + std::to_string(position_) + ": " + message);
  }

  std::runtime_error error(const std::string& message) const {
    return std::runtime_error("JSON parse error at byte " + std::to_string(position_) + ": " + message);
  }

  char peek() const {
    if (position_ >= text_.size()) throw error("unexpected end of input");
    return text_[position_];
  }

  char take() {
    if (position_ >= text_.size()) throw error("unexpected end of input");
    return text_[position_++];
  }

  void expect(char expected) {
    char actual = take();
    if (actual != expected) throw error(std::string("expected '") + expected + "'");
  }

  void skipWhitespace() {
    while (position_ < text_.size()) {
      char ch = text_[position_];
      if (ch == ' ' || ch == '\t' || ch == '\n' || ch == '\r') ++position_;
      else break;
    }
  }

  JsonValue parseValue() {
    skipWhitespace();
    if (position_ >= text_.size()) throw error("expected value");
    char ch = peek();
    if (ch == '{') return parseObject();
    if (ch == '[') return parseArray();
    if (ch == '"') return JsonValue(parseString());
    if (ch == 't' || ch == 'f') return parseBool();
    if (ch == 'n') return parseNull();
    return parseNumber();
  }

  JsonValue parseObject() {
    expect('{');
    JsonValue::Object object;
    skipWhitespace();
    if (peek() == '}') { take(); return JsonValue(std::move(object)); }
    while (true) {
      skipWhitespace();
      std::string key = parseString();
      skipWhitespace();
      expect(':');
      JsonValue value = parseValue();
      object.emplace_back(std::move(key), std::move(value));
      skipWhitespace();
      char separator = take();
      if (separator == '}') break;
      if (separator != ',') throw error("expected ',' or '}'");
    }
    return JsonValue(std::move(object));
  }

  JsonValue parseArray() {
    expect('[');
    JsonValue::Array array;
    skipWhitespace();
    if (peek() == ']') { take(); return JsonValue(std::move(array)); }
    while (true) {
      array.push_back(parseValue());
      skipWhitespace();
      char separator = take();
      if (separator == ']') break;
      if (separator != ',') throw error("expected ',' or ']'");
    }
    return JsonValue(std::move(array));
  }

  std::string parseString() {
    expect('"');
    std::string result;
    while (true) {
      char ch = take();
      if (ch == '"') break;
      if (ch == '\\') {
        char escaped = take();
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
            unsigned code = 0;
            for (int i = 0; i < 4; ++i) {
              char hex = take();
              code <<= 4;
              if (hex >= '0' && hex <= '9') code |= static_cast<unsigned>(hex - '0');
              else if (hex >= 'a' && hex <= 'f') code |= static_cast<unsigned>(hex + 10 - 'a');
              else if (hex >= 'A' && hex <= 'F') code |= static_cast<unsigned>(hex + 10 - 'A');
              else throw error("invalid unicode escape");
            }
            appendUtf8(result, code);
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

  JsonValue parseBool() {
    if (text_.compare(position_, 4, "true") == 0) {
      position_ += 4;
      return JsonValue(true);
    }
    if (text_.compare(position_, 5, "false") == 0) {
      position_ += 5;
      return JsonValue(false);
    }
    throw error("invalid boolean");
  }

  JsonValue parseNull() {
    if (text_.compare(position_, 4, "null") == 0) {
      position_ += 4;
      return JsonValue();
    }
    throw error("invalid null");
  }

  JsonValue parseNumber() {
    size_t start = position_;
    if (peek() == '-' || peek() == '+') ++position_;
    bool hasDigit = false;
    while (position_ < text_.size() && std::isdigit(static_cast<unsigned char>(text_[position_]))) {
      hasDigit = true;
      ++position_;
    }
    if (position_ < text_.size() && text_[position_] == '.') {
      ++position_;
      while (position_ < text_.size() && std::isdigit(static_cast<unsigned char>(text_[position_]))) {
        hasDigit = true;
        ++position_;
      }
    }
    if (position_ < text_.size() && (text_[position_] == 'e' || text_[position_] == 'E')) {
      ++position_;
      if (position_ < text_.size() && (text_[position_] == '+' || text_[position_] == '-')) ++position_;
      while (position_ < text_.size() && std::isdigit(static_cast<unsigned char>(text_[position_]))) {
        ++position_;
      }
    }
    if (!hasDigit) throw error("invalid number");
    std::string token = text_.substr(start, position_ - start);
    try {
      return JsonValue(std::stod(token));
    } catch (...) {
      throw error("number out of range");
    }
  }

  static void appendUtf8(std::string& output, unsigned code) {
    if (code < 0x80) {
      output.push_back(static_cast<char>(code));
    } else if (code < 0x800) {
      output.push_back(static_cast<char>(0xC0 | (code >> 6)));
      output.push_back(static_cast<char>(0x80 | (code & 0x3F)));
    } else if (code < 0x10000) {
      output.push_back(static_cast<char>(0xE0 | (code >> 12)));
      output.push_back(static_cast<char>(0x80 | ((code >> 6) & 0x3F)));
      output.push_back(static_cast<char>(0x80 | (code & 0x3F)));
    } else {
      output.push_back(static_cast<char>(0xF0 | (code >> 18)));
      output.push_back(static_cast<char>(0x80 | ((code >> 12) & 0x3F)));
      output.push_back(static_cast<char>(0x80 | ((code >> 6) & 0x3F)));
      output.push_back(static_cast<char>(0x80 | (code & 0x3F)));
    }
  }
};

inline JsonValue parseJsonString(const std::string& text) {
  return JsonParser(text).parse();
}

inline JsonValue parseJsonFile(const std::string& path) {
  std::ifstream input(path, std::ios::binary);
  if (!input) throw std::runtime_error("cannot open JSON file: " + path);
  std::ostringstream buffer;
  buffer << input.rdbuf();
  return parseJsonString(buffer.str());
}

inline std::string jsonEscape(const std::string& value) {
  std::string output;
  output.reserve(value.size() + 8);
  for (unsigned char ch : value) {
    switch (ch) {
      case '"': output += "\\\""; break;
      case '\\': output += "\\\\"; break;
      case '\b': output += "\\b"; break;
      case '\f': output += "\\f"; break;
      case '\n': output += "\\n"; break;
      case '\r': output += "\\r"; break;
      case '\t': output += "\\t"; break;
      default:
        if (ch < 0x20) {
          char hex[7];
          std::snprintf(hex, sizeof(hex), "\\u%04x", ch);
          output += hex;
        } else {
          output.push_back(static_cast<char>(ch));
        }
    }
  }
  return output;
}

inline void appendJsonNumber(std::string& output, double value) {
  if (!std::isfinite(value)) {
    output += "0";
    return;
  }
  char buffer[40];
  int length = std::snprintf(buffer, sizeof(buffer), "%.17g", value);
  if (length > 0) output.append(buffer, static_cast<size_t>(length));
}

inline std::string formatJsonNumber(double value) {
  std::string output;
  appendJsonNumber(output, value);
  return output;
}

}  // namespace sectorledger
