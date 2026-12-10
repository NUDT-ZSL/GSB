#include "nightpatrol/json.hpp"

#include <cmath>
#include <cstdio>
#include <limits>
#include <stdexcept>

namespace nightpatrol::json {

const Value* Value::find(const std::string& key) const {
  if (type != Type::Object) return nullptr;
  for (const auto& member : object) {
    if (member.first == key) return &member.second;
  }
  return nullptr;
}

Value* Value::find(const std::string& key) {
  if (type != Type::Object) return nullptr;
  for (auto& member : object) {
    if (member.first == key) return &member.second;
  }
  return nullptr;
}

std::string Value::as_string(const std::string& fallback) const {
  return type == Type::String ? string : fallback;
}

double Value::as_number(double fallback) const {
  if (type == Type::Number) return number;
  if (type == Type::Boolean) return boolean ? 1.0 : 0.0;
  if (type == Type::String) {
    try {
      return std::stod(string);
    } catch (...) {
      return fallback;
    }
  }
  return fallback;
}

std::int64_t Value::as_integer(std::int64_t fallback) const {
  if (type == Type::Number) return static_cast<std::int64_t>(std::llround(number));
  if (type == Type::Boolean) return boolean ? 1 : 0;
  if (type == Type::String) {
    try {
      return std::stoll(string);
    } catch (...) {
      return fallback;
    }
  }
  return fallback;
}

bool Value::as_boolean(bool fallback) const {
  if (type == Type::Boolean) return boolean;
  if (type == Type::Number) return number != 0.0;
  if (type == Type::String) {
    return string == "true" || string == "TRUE" || string == "1";
  }
  return fallback;
}

const Value& Value::at(std::size_t index) const {
  if (type != Type::Array || index >= array.size()) {
    throw std::out_of_range("json array index out of range");
  }
  return array[index];
}

std::string escape_string(const std::string& value) {
  std::string result;
  result.reserve(value.size() + 8);
  for (unsigned char ch : value) {
    switch (ch) {
      case '"': result += "\\\""; break;
      case '\\': result += "\\\\"; break;
      case '\b': result += "\\b"; break;
      case '\f': result += "\\f"; break;
      case '\n': result += "\\n"; break;
      case '\r': result += "\\r"; break;
      case '\t': result += "\\t"; break;
      default:
        if (ch < 0x20) {
          char buffer[7];
          std::snprintf(buffer, sizeof(buffer), "\\u%04x", ch);
          result += buffer;
        } else {
          result.push_back(static_cast<char>(ch));
        }
    }
  }
  return result;
}

namespace {

class Parser {
 public:
  explicit Parser(const std::string& text) : text_(text) {}

  Value parse() {
    skip_ws();
    Value root = parse_value();
    skip_ws();
    if (pos_ != text_.size()) {
      throw std::runtime_error("trailing characters after JSON value");
    }
    return root;
  }

 private:
  const std::string& text_;
  std::size_t pos_ = 0;

  [[noreturn]] void fail(const std::string& message) const {
    throw std::runtime_error("JSON parse error at offset " + std::to_string(pos_) + ": " + message);
  }

  char peek() const { return pos_ < text_.size() ? text_[pos_] : '\0'; }

  char consume() {
    if (pos_ >= text_.size()) fail("unexpected end of input");
    return text_[pos_++];
  }

  bool consume_literal(const char* literal) {
    std::size_t length = std::char_traits<char>::length(literal);
    if (text_.compare(pos_, length, literal) == 0) {
      pos_ += length;
      return true;
    }
    return false;
  }

  void skip_ws() {
    while (pos_ < text_.size()) {
      char ch = text_[pos_];
      if (ch == ' ' || ch == '\t' || ch == '\n' || ch == '\r') {
        ++pos_;
      } else if (ch == '\xE3' && pos_ + 2 < text_.size() &&
                 static_cast<unsigned char>(text_[pos_ + 1]) == 0x80 &&
                 static_cast<unsigned char>(text_[pos_ + 2]) == 0x80) {
        pos_ += 3;
      } else {
        break;
      }
    }
  }

  Value parse_value() {
    skip_ws();
    std::size_t start = pos_;
    char ch = peek();
    Value value;
    value.offset = start;
    if (ch == '{') {
      value.type = Type::Object;
      parse_object(value);
    } else if (ch == '[') {
      value.type = Type::Array;
      parse_array(value);
    } else if (ch == '"') {
      value.type = Type::String;
      value.string = parse_string();
    } else if (ch == 't' || ch == 'f') {
      value.type = Type::Boolean;
      if (consume_literal("true")) value.boolean = true;
      else if (consume_literal("false")) value.boolean = false;
      else fail("invalid boolean literal");
    } else if (ch == 'n') {
      if (!consume_literal("null")) fail("invalid null literal");
      value.type = Type::Null;
    } else if (ch == '-' || (ch >= '0' && ch <= '9')) {
      value.type = Type::Number;
      value.number = parse_number();
    } else {
      fail("unexpected character");
    }
    value.offset = start;
    return value;
  }

  void parse_object(Value& object) {
    consume();
    skip_ws();
    if (peek() == '}') {
      consume();
      return;
    }
    while (true) {
      skip_ws();
      if (peek() != '"') fail("expected object key string");
      std::string key = parse_string();
      skip_ws();
      if (consume() != ':') fail("expected ':' after object key");
      Value member = parse_value();
      object.object.emplace_back(std::move(key), std::move(member));
      skip_ws();
      char separator = consume();
      if (separator == '}') break;
      if (separator != ',') fail("expected ',' or '}' in object");
    }
  }

  void parse_array(Value& array) {
    consume();
    skip_ws();
    if (peek() == ']') {
      consume();
      return;
    }
    while (true) {
      array.array.push_back(parse_value());
      skip_ws();
      char separator = consume();
      if (separator == ']') break;
      if (separator != ',') fail("expected ',' or ']' in array");
    }
  }

  std::string parse_string() {
    consume();
    std::string result;
    while (pos_ < text_.size()) {
      unsigned char ch = static_cast<unsigned char>(text_[pos_++]);
      if (ch == '"') return result;
      if (ch == '\\') {
        if (pos_ >= text_.size()) fail("unterminated escape");
        char escaped = text_[pos_++];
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
            if (pos_ + 4 > text_.size()) fail("invalid unicode escape");
            unsigned code = static_cast<unsigned>(std::stoul(text_.substr(pos_, 4), nullptr, 16));
            pos_ += 4;
            append_utf8(result, code);
            break;
          }
          default: fail("invalid string escape");
        }
      } else {
        result.push_back(static_cast<char>(ch));
      }
    }
    fail("unterminated string");
  }

  static void append_utf8(std::string& result, unsigned code) {
    if (code <= 0x7F) {
      result.push_back(static_cast<char>(code));
    } else if (code <= 0x7FF) {
      result.push_back(static_cast<char>(0xC0 | (code >> 6)));
      result.push_back(static_cast<char>(0x80 | (code & 0x3F)));
    } else if (code <= 0xFFFF) {
      result.push_back(static_cast<char>(0xE0 | (code >> 12)));
      result.push_back(static_cast<char>(0x80 | ((code >> 6) & 0x3F)));
      result.push_back(static_cast<char>(0x80 | (code & 0x3F)));
    } else {
      result.push_back(static_cast<char>(0xF0 | (code >> 18)));
      result.push_back(static_cast<char>(0x80 | ((code >> 12) & 0x3F)));
      result.push_back(static_cast<char>(0x80 | ((code >> 6) & 0x3F)));
      result.push_back(static_cast<char>(0x80 | (code & 0x3F)));
    }
  }

  double parse_number() {
    std::size_t begin = pos_;
    if (peek() == '-') ++pos_;
    while (pos_ < text_.size() && text_[pos_] >= '0' && text_[pos_] <= '9') ++pos_;
    if (peek() == '.') {
      ++pos_;
      while (pos_ < text_.size() && text_[pos_] >= '0' && text_[pos_] <= '9') ++pos_;
    }
    if (peek() == 'e' || peek() == 'E') {
      ++pos_;
      if (peek() == '+' || peek() == '-') ++pos_;
      while (pos_ < text_.size() && text_[pos_] >= '0' && text_[pos_] <= '9') ++pos_;
    }
    return std::stod(text_.substr(begin, pos_ - begin));
  }
};

void dump_value(const Value& value, int level, int indent, std::string& out) {
  auto spaces = [&](int depth) { out.append(static_cast<std::size_t>(indent * depth), ' '); };
  switch (value.type) {
    case Type::Null: out += "null"; break;
    case Type::Boolean: out += value.boolean ? "true" : "false"; break;
    case Type::Number: {
      if (std::isfinite(value.number) && value.number == std::floor(value.number) &&
          std::abs(value.number) < 1e15) {
        out += std::to_string(static_cast<std::int64_t>(value.number));
      } else {
        char buffer[32];
        std::snprintf(buffer, sizeof(buffer), "%.17g", value.number);
        out += buffer;
      }
      break;
    }
    case Type::String: out.push_back('"'); out += escape_string(value.string); out.push_back('"'); break;
    case Type::Array:
      if (value.array.empty()) { out += "[]"; break; }
      out += "[\n";
      for (std::size_t i = 0; i < value.array.size(); ++i) {
        spaces(level + 1);
        dump_value(value.array[i], level + 1, indent, out);
        if (i + 1 != value.array.size()) out.push_back(',');
        out.push_back('\n');
      }
      spaces(level);
      out.push_back(']');
      break;
    case Type::Object:
      if (value.object.empty()) { out += "{}"; break; }
      out += "{\n";
      for (std::size_t i = 0; i < value.object.size(); ++i) {
        spaces(level + 1);
        out.push_back('"');
        out += escape_string(value.object[i].first);
        out += "\": ";
        dump_value(value.object[i].second, level + 1, indent, out);
        if (i + 1 != value.object.size()) out.push_back(',');
        out.push_back('\n');
      }
      spaces(level);
      out.push_back('}');
      break;
  }
}

}  // namespace

Value parse(const std::string& text) { return Parser(text).parse(); }

std::string dump(const Value& value, int indent) {
  std::string result;
  dump_value(value, 0, indent > 0 ? indent : 2, result);
  result.push_back('\n');
  return result;
}

std::string dump_compact(const Value& value) {
  std::string result;
  dump_value(value, 0, 0, result);
  return result;
}

void Writer::write(const Value& value) { write_value(value, 0); }

void Writer::newline(int level) {
  output_.push_back('\n');
  output_.append(static_cast<std::size_t>(indent_ * level), ' ');
}

void Writer::write_value(const Value& value, int level) {
  switch (value.type) {
    case Type::Null: output_ += "null"; break;
    case Type::Boolean: output_ += value.boolean ? "true" : "false"; break;
    case Type::Number: {
      if (std::isfinite(value.number) && value.number == std::floor(value.number) &&
          std::abs(value.number) < 1e15) {
        output_ += std::to_string(static_cast<std::int64_t>(value.number));
      } else {
        char buffer[32];
        std::snprintf(buffer, sizeof(buffer), "%.17g", value.number);
        output_ += buffer;
      }
      break;
    }
    case Type::String:
      output_.push_back('"');
      output_ += escape_string(value.string);
      output_.push_back('"');
      break;
    case Type::Array:
      if (value.array.empty()) { output_ += "[]"; break; }
      output_ += '[';
      for (std::size_t i = 0; i < value.array.size(); ++i) {
        if (i) output_ += ',';
        if (indent_ > 0) newline(level + 1);
        write_value(value.array[i], level + 1);
      }
      if (indent_ > 0) { newline(level); output_ += ']'; }
      else output_ += ']';
      break;
    case Type::Object:
      if (value.object.empty()) { output_ += "{}"; break; }
      output_ += '{';
      for (std::size_t i = 0; i < value.object.size(); ++i) {
        if (i) output_ += ',';
        if (indent_ > 0) newline(level + 1);
        output_.push_back('"');
        output_ += escape_string(value.object[i].first);
        output_ += "\":";
        if (indent_ > 0) output_.push_back(' ');
        write_value(value.object[i].second, level + 1);
      }
      if (indent_ > 0) { newline(level); output_ += '}'; }
      else output_ += '}';
      break;
  }
}

}  // namespace nightpatrol::json
