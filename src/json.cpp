#include "json.hpp"

#include <charconv>
#include <cmath>
#include <cstdlib>
#include <limits>

namespace wxarchive::json {
namespace {

void append_utf8(std::string& out, std::uint32_t codepoint) {
  if (codepoint <= 0x7f) {
    out.push_back(static_cast<char>(codepoint));
  } else if (codepoint <= 0x7ff) {
    out.push_back(static_cast<char>(0xc0U | (codepoint >> 6U)));
    out.push_back(static_cast<char>(0x80U | (codepoint & 0x3fU)));
  } else if (codepoint <= 0xffff) {
    out.push_back(static_cast<char>(0xe0U | (codepoint >> 12U)));
    out.push_back(static_cast<char>(0x80U | ((codepoint >> 6U) & 0x3fU)));
    out.push_back(static_cast<char>(0x80U | (codepoint & 0x3fU)));
  } else {
    out.push_back(static_cast<char>(0xf0U | (codepoint >> 18U)));
    out.push_back(static_cast<char>(0x80U | ((codepoint >> 12U) & 0x3fU)));
    out.push_back(static_cast<char>(0x80U | ((codepoint >> 6U) & 0x3fU)));
    out.push_back(static_cast<char>(0x80U | (codepoint & 0x3fU)));
  }
}

int hex_value(char ch) {
  if (ch >= '0' && ch <= '9') {
    return ch - '0';
  }
  if (ch >= 'a' && ch <= 'f') {
    return ch - 'a' + 10;
  }
  if (ch >= 'A' && ch <= 'F') {
    return ch - 'A' + 10;
  }
  return -1;
}

}  // namespace

const Value* Value::find(std::string_view key) const {
  if (type != Type::object) {
    return nullptr;
  }
  for (const auto& item : object) {
    if (item.first == key) {
      return &item.second;
    }
  }
  return nullptr;
}

std::optional<int64_t> Value::as_int64() const {
  if (type != Type::number) {
    return std::nullopt;
  }
  int64_t value = 0;
  const char* begin = text.data();
  const char* end = begin + text.size();
  const auto parsed = std::from_chars(begin, end, value);
  if (parsed.ec != std::errc() || parsed.ptr != end) {
    return std::nullopt;
  }
  return value;
}

std::optional<uint64_t> Value::as_uint64() const {
  if (type != Type::number) {
    return std::nullopt;
  }
  uint64_t value = 0;
  const char* begin = text.data();
  const char* end = begin + text.size();
  const auto parsed = std::from_chars(begin, end, value);
  if (parsed.ec != std::errc() || parsed.ptr != end) {
    return std::nullopt;
  }
  return value;
}

void Parser::skip_space() {
  while (pos_ < text_.size()) {
    const char ch = text_[pos_];
    if (ch != ' ' && ch != '\t' && ch != '\r' && ch != '\n') {
      break;
    }
    ++pos_;
  }
}

void Parser::fail(std::string* error, std::string message) const {
  if (error != nullptr) {
    *error = std::move(message) + " at byte " + std::to_string(pos_);
  }
}

bool Parser::consume(char expected) {
  if (pos_ < text_.size() && text_[pos_] == expected) {
    ++pos_;
    return true;
  }
  return false;
}

std::optional<Value> Parser::parse(std::string* error) {
  skip_space();
  Value result;
  if (!parse_value(result, error)) {
    return std::nullopt;
  }
  skip_space();
  if (pos_ != text_.size()) {
    fail(error, "trailing data");
    return std::nullopt;
  }
  return result;
}

bool Parser::parse_value(Value& out, std::string* error) {
  skip_space();
  if (pos_ >= text_.size()) {
    fail(error, "unexpected end of input");
    return false;
  }
  const char ch = text_[pos_];
  if (ch == '{') {
    return parse_object(out, error);
  }
  if (ch == '[') {
    return parse_array(out, error);
  }
  if (ch == '"') {
    out.type = Type::string;
    return parse_string(out.text, error);
  }
  if (ch == 't' && text_.substr(pos_, 4) == "true") {
    pos_ += 4;
    out.type = Type::boolean;
    out.boolean = true;
    return true;
  }
  if (ch == 'f' && text_.substr(pos_, 5) == "false") {
    pos_ += 5;
    out.type = Type::boolean;
    out.boolean = false;
    return true;
  }
  if (ch == 'n' && text_.substr(pos_, 4) == "null") {
    pos_ += 4;
    out.type = Type::null;
    return true;
  }
  if (ch == '-' || (ch >= '0' && ch <= '9')) {
    return parse_number(out, error);
  }
  fail(error, "unexpected token");
  return false;
}

bool Parser::parse_string(std::string& out, std::string* error) {
  if (!consume('"')) {
    fail(error, "expected string");
    return false;
  }
  out.clear();
  while (pos_ < text_.size()) {
    const char ch = text_[pos_++];
    if (ch == '"') {
      return true;
    }
    if (static_cast<unsigned char>(ch) < 0x20U) {
      fail(error, "unescaped control character in string");
      return false;
    }
    if (ch != '\\') {
      out.push_back(ch);
      continue;
    }
    if (pos_ >= text_.size()) {
      fail(error, "truncated escape");
      return false;
    }
    const char escaped = text_[pos_++];
    switch (escaped) {
      case '"':
      case '\\':
      case '/':
        out.push_back(escaped);
        break;
      case 'b':
        out.push_back('\b');
        break;
      case 'f':
        out.push_back('\f');
        break;
      case 'n':
        out.push_back('\n');
        break;
      case 'r':
        out.push_back('\r');
        break;
      case 't':
        out.push_back('\t');
        break;
      case 'u': {
        if (pos_ + 4 > text_.size()) {
          fail(error, "truncated unicode escape");
          return false;
        }
        std::uint32_t codepoint = 0;
        for (int i = 0; i < 4; ++i) {
          const int value = hex_value(text_[pos_++]);
          if (value < 0) {
            fail(error, "invalid unicode escape");
            return false;
          }
          codepoint = (codepoint << 4U) | static_cast<std::uint32_t>(value);
        }
        if (codepoint >= 0xd800U && codepoint <= 0xdbffU &&
            pos_ + 6 <= text_.size() && text_[pos_] == '\\' &&
            text_[pos_ + 1] == 'u') {
          pos_ += 2;
          std::uint32_t low = 0;
          for (int i = 0; i < 4; ++i) {
            const int value = hex_value(text_[pos_++]);
            if (value < 0) {
              fail(error, "invalid unicode surrogate");
              return false;
            }
            low = (low << 4U) | static_cast<std::uint32_t>(value);
          }
          if (low < 0xdc00U || low > 0xdfffU) {
            fail(error, "invalid unicode surrogate pair");
            return false;
          }
          codepoint =
              0x10000U + ((codepoint - 0xd800U) << 10U) + (low - 0xdc00U);
        }
        append_utf8(out, codepoint);
        break;
      }
      default:
        fail(error, "invalid escape");
        return false;
    }
  }
  fail(error, "unterminated string");
  return false;
}

bool Parser::parse_number(Value& out, std::string* error) {
  const std::size_t start = pos_;
  if (text_[pos_] == '-') {
    ++pos_;
  }
  if (pos_ >= text_.size()) {
    fail(error, "truncated number");
    return false;
  }
  if (text_[pos_] == '0') {
    ++pos_;
  } else if (text_[pos_] >= '1' && text_[pos_] <= '9') {
    while (pos_ < text_.size() && text_[pos_] >= '0' && text_[pos_] <= '9') {
      ++pos_;
    }
  } else {
    fail(error, "invalid number");
    return false;
  }
  if (pos_ < text_.size() && text_[pos_] == '.') {
    ++pos_;
    if (pos_ >= text_.size() || text_[pos_] < '0' || text_[pos_] > '9') {
      fail(error, "invalid fraction");
      return false;
    }
    while (pos_ < text_.size() && text_[pos_] >= '0' && text_[pos_] <= '9') {
      ++pos_;
    }
  }
  if (pos_ < text_.size() && (text_[pos_] == 'e' || text_[pos_] == 'E')) {
    ++pos_;
    if (pos_ < text_.size() && (text_[pos_] == '+' || text_[pos_] == '-')) {
      ++pos_;
    }
    if (pos_ >= text_.size() || text_[pos_] < '0' || text_[pos_] > '9') {
      fail(error, "invalid exponent");
      return false;
    }
    while (pos_ < text_.size() && text_[pos_] >= '0' && text_[pos_] <= '9') {
      ++pos_;
    }
  }
  out.type = Type::number;
  out.text.assign(text_.substr(start, pos_ - start));
  return true;
}

bool Parser::parse_object(Value& out, std::string* error) {
  if (!consume('{')) {
    fail(error, "expected object");
    return false;
  }
  out.type = Type::object;
  out.object.clear();
  skip_space();
  if (consume('}')) {
    return true;
  }
  while (true) {
    skip_space();
    std::string key;
    if (!parse_string(key, error)) {
      return false;
    }
    skip_space();
    if (!consume(':')) {
      fail(error, "expected ':'");
      return false;
    }
    Value value;
    if (!parse_value(value, error)) {
      return false;
    }
    out.object.emplace_back(std::move(key), std::move(value));
    skip_space();
    if (consume('}')) {
      return true;
    }
    if (!consume(',')) {
      fail(error, "expected ',' or '}'");
      return false;
    }
  }
}

bool Parser::parse_array(Value& out, std::string* error) {
  if (!consume('[')) {
    fail(error, "expected array");
    return false;
  }
  out.type = Type::array;
  out.array.clear();
  skip_space();
  if (consume(']')) {
    return true;
  }
  while (true) {
    Value value;
    if (!parse_value(value, error)) {
      return false;
    }
    out.array.push_back(std::move(value));
    skip_space();
    if (consume(']')) {
      return true;
    }
    if (!consume(',')) {
      fail(error, "expected ',' or ']'");
      return false;
    }
  }
}

std::string escape(std::string_view text) {
  static constexpr char kHex[] = "0123456789abcdef";
  std::string result;
  result.reserve(text.size() + 8);
  for (unsigned char ch : text) {
    switch (ch) {
      case '"':
        result += "\\\"";
        break;
      case '\\':
        result += "\\\\";
        break;
      case '\b':
        result += "\\b";
        break;
      case '\f':
        result += "\\f";
        break;
      case '\n':
        result += "\\n";
        break;
      case '\r':
        result += "\\r";
        break;
      case '\t':
        result += "\\t";
        break;
      default:
        if (ch < 0x20U) {
          result += "\\u00";
          result.push_back(kHex[(ch >> 4U) & 0xfU]);
          result.push_back(kHex[ch & 0xfU]);
        } else {
          result.push_back(static_cast<char>(ch));
        }
        break;
    }
  }
  return result;
}

}  // namespace wxarchive::json
