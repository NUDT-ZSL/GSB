#pragma once

#include <cctype>
#include <cstdint>
#include <map>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

namespace segmentledger::json {

class Value {
 public:
  enum class Type { Null, Bool, Number, String, Array, Object };

  Type type = Type::Null;
  bool bool_value = false;
  int64_t int_value = 0;
  double number_value = 0.0;
  bool is_integer = true;
  std::string string_value;
  std::vector<Value> array_value;
  std::vector<std::pair<std::string, Value>> object_value;

  const Value* Find(const std::string& key) const {
    if (type != Type::Object) return nullptr;
    for (const auto& [name, value] : object_value) {
      if (name == key) return &value;
    }
    return nullptr;
  }

  const Value& At(const std::string& key) const {
    const Value* value = Find(key);
    if (!value) throw std::runtime_error("missing JSON key: " + key);
    return *value;
  }

  std::string AsString(const std::string& fallback = "") const {
    if (type == Type::String) return string_value;
    if (type == Type::Number && is_integer) return std::to_string(int_value);
    if (type == Type::Number) return std::to_string(number_value);
    return fallback;
  }

  int64_t AsInt(int64_t fallback = 0) const {
    if (type == Type::Number) return is_integer ? int_value : static_cast<int64_t>(number_value);
    if (type == Type::String) {
      try { return std::stoll(string_value); } catch (...) { return fallback; }
    }
    return fallback;
  }

  bool AsBool(bool fallback = false) const {
    if (type == Type::Bool) return bool_value;
    return fallback;
  }

  const std::vector<Value>& AsArray() const {
    if (type != Type::Array) throw std::runtime_error("JSON value is not an array");
    return array_value;
  }

  const std::vector<std::pair<std::string, Value>>& AsObject() const {
    if (type != Type::Object) throw std::runtime_error("JSON value is not an object");
    return object_value;
  }
};

class Parser {
 public:
  explicit Parser(std::string text) : text_(std::move(text)) {}

  Value Parse() {
    SkipWhitespace();
    Value value = ParseValue();
    SkipWhitespace();
    if (position_ != text_.size()) throw std::runtime_error("trailing JSON data");
    return value;
  }

 private:
  std::string text_;
  size_t position_ = 0;

  [[noreturn]] void Fail(const std::string& message) const {
    throw std::runtime_error("JSON parse error at offset " + std::to_string(position_) + ": " + message);
  }

  char Peek() const {
    if (position_ >= text_.size()) throw std::runtime_error("unexpected end of JSON");
    return text_[position_];
  }

  char Consume() {
    if (position_ >= text_.size()) throw std::runtime_error("unexpected end of JSON");
    return text_[position_++];
  }

  void Expect(char expected) {
    if (Consume() != expected) Fail(std::string("expected '") + expected + "'");
  }

  void SkipWhitespace() {
    while (position_ < text_.size() &&
           (text_[position_] == ' ' || text_[position_] == '\t' ||
            text_[position_] == '\n' || text_[position_] == '\r')) {
      ++position_;
    }
  }

  Value ParseValue() {
    SkipWhitespace();
    char c = Peek();
    if (c == '{') return ParseObject();
    if (c == '[') return ParseArray();
    if (c == '"') {
      Value value;
      value.type = Value::Type::String;
      value.string_value = ParseString();
      return value;
    }
    if (c == 't' || c == 'f') return ParseBool();
    if (c == 'n') return ParseNull();
    if (c == '-' || (c >= '0' && c <= '9')) return ParseNumber();
    Fail("unexpected character");
  }

  Value ParseObject() {
    Value value;
    value.type = Value::Type::Object;
    Expect('{');
    SkipWhitespace();
    if (Peek() == '}') { Consume(); return value; }
    while (true) {
      SkipWhitespace();
      std::string key = ParseString();
      SkipWhitespace();
      Expect(':');
      Value member = ParseValue();
      value.object_value.emplace_back(std::move(key), std::move(member));
      SkipWhitespace();
      char separator = Consume();
      if (separator == '}') break;
      if (separator != ',') Fail("expected ',' or '}'");
    }
    return value;
  }

  Value ParseArray() {
    Value value;
    value.type = Value::Type::Array;
    Expect('[');
    SkipWhitespace();
    if (Peek() == ']') { Consume(); return value; }
    while (true) {
      value.array_value.push_back(ParseValue());
      SkipWhitespace();
      char separator = Consume();
      if (separator == ']') break;
      if (separator != ',') Fail("expected ',' or ']'");
    }
    return value;
  }

  std::string ParseString() {
    Expect('"');
    std::string result;
    while (true) {
      char c = Consume();
      if (c == '"') break;
      if (c == '\\') {
        char escape = Consume();
        switch (escape) {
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
              char hex = Consume();
              code <<= 4;
              if (hex >= '0' && hex <= '9') code |= static_cast<unsigned>(hex - '0');
              else if (hex >= 'a' && hex <= 'f') code |= static_cast<unsigned>(hex - 'a' + 10);
              else if (hex >= 'A' && hex <= 'F') code |= static_cast<unsigned>(hex - 'A' + 10);
              else Fail("invalid unicode escape");
            }
            if (code < 0x80) result.push_back(static_cast<char>(code));
            else {
              result.push_back(static_cast<char>(0xC0 | (code >> 6)));
              result.push_back(static_cast<char>(0x80 | (code & 0x3F)));
            }
            break;
          }
          default: Fail("invalid string escape");
        }
      } else {
        result.push_back(c);
      }
    }
    return result;
  }

  Value ParseBool() {
    if (text_.compare(position_, 4, "true") == 0) {
      position_ += 4;
      Value value; value.type = Value::Type::Bool; value.bool_value = true; return value;
    }
    if (text_.compare(position_, 5, "false") == 0) {
      position_ += 5;
      Value value; value.type = Value::Type::Bool; value.bool_value = false; return value;
    }
    Fail("invalid boolean");
  }

  Value ParseNull() {
    if (text_.compare(position_, 4, "null") != 0) Fail("invalid null");
    position_ += 4;
    return Value{};
  }

  Value ParseNumber() {
    size_t begin = position_;
    if (Peek() == '-') ++position_;
    while (position_ < text_.size() &&
           (std::isdigit(static_cast<unsigned char>(text_[position_])) ||
            text_[position_] == '.' || text_[position_] == 'e' ||
            text_[position_] == 'E' || text_[position_] == '+' ||
            text_[position_] == '-')) {
      ++position_;
    }
    std::string token = text_.substr(begin, position_ - begin);
    Value value;
    value.type = Value::Type::Number;
    if (token.find('.') == std::string::npos && token.find('e') == std::string::npos &&
        token.find('E') == std::string::npos) {
      value.is_integer = true;
      value.int_value = std::stoll(token);
      value.number_value = static_cast<double>(value.int_value);
    } else {
      value.is_integer = false;
      value.number_value = std::stod(token);
    }
    return value;
  }
};

inline Value Parse(const std::string& text) { return Parser(text).Parse(); }

}  // namespace segmentledger::json
