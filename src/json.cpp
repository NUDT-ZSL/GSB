#include "msmatch/json.hpp"

#include <cmath>
#include <cstdlib>
#include <fstream>
#include <sstream>

namespace msmatch::json {

bool parseText(const std::string& text, Value& out, std::string& error) {
  Parser parser(text);
  if (!parser.parse(out, error)) return false;
  return true;
}

bool parseFile(const std::string& path, Value& out, std::string& error) {
  std::ifstream input(path, std::ios::binary);
  if (!input) {
    error = "cannot open JSON file: " + path;
    return false;
  }
  std::ostringstream buffer;
  buffer << input.rdbuf();
  return parseText(buffer.str(), out, error);
}

std::string escapeString(const std::string& value) {
  std::string result;
  result.reserve(value.size() + 8);
  for (char ch : value) {
    switch (ch) {
      case '"': result += "\\\""; break;
      case '\\': result += "\\\\"; break;
      case '\b': result += "\\b"; break;
      case '\f': result += "\\f"; break;
      case '\n': result += "\\n"; break;
      case '\r': result += "\\r"; break;
      case '\t': result += "\\t"; break;
      default:
        if (static_cast<unsigned char>(ch) < 0x20) {
          char buffer[8];
          std::snprintf(buffer, sizeof(buffer), "\\u%04x",
                        static_cast<unsigned char>(ch));
          result += buffer;
        } else {
          result.push_back(ch);
        }
    }
  }
  return result;
}

std::string formatNumber(double value) {
  if (!std::isfinite(value)) return "null";
  char buffer[32];
  std::snprintf(buffer, sizeof(buffer), "%.17g", value);
  return buffer;
}

static void dumpValue(const Value& value, std::string& out, int indent,
                      bool pretty);

static std::string indentString(int indent) { return std::string(indent * 2, ' '); }

static void dumpValue(const Value& value, std::string& out, int indent,
                      bool pretty) {
  switch (value.type) {
    case Type::Null: out += "null"; break;
    case Type::Bool: out += value.boolean ? "true" : "false"; break;
    case Type::Number: out += formatNumber(value.number); break;
    case Type::String:
      out.push_back('"');
      out += escapeString(value.text);
      out.push_back('"');
      break;
    case Type::Array: {
      if (value.items.empty()) {
        out += "[]";
        break;
      }
      out.push_back('[');
      for (size_t i = 0; i < value.items.size(); ++i) {
        if (i) out.push_back(',');
        if (pretty) {
          out.push_back('\n');
          out += indentString(indent + 1);
        }
        dumpValue(value.items[i], out, indent + 1, pretty);
      }
      if (pretty) {
        out.push_back('\n');
        out += indentString(indent);
      }
      out.push_back(']');
      break;
    }
    case Type::Object: {
      if (value.members.empty()) {
        out += "{}";
        break;
      }
      out.push_back('{');
      for (size_t i = 0; i < value.members.size(); ++i) {
        if (i) out.push_back(',');
        if (pretty) {
          out.push_back('\n');
          out += indentString(indent + 1);
        }
        out.push_back('"');
        out += escapeString(value.members[i].first);
        out += "\":";
        if (pretty) out.push_back(' ');
        dumpValue(value.members[i].second, out, indent + 1, pretty);
      }
      if (pretty) {
        out.push_back('\n');
        out += indentString(indent);
      }
      out.push_back('}');
      break;
    }
  }
}

std::string dumpCompact(const Value& value) {
  std::string out;
  dumpValue(value, out, 0, false);
  return out;
}

std::string dumpPretty(const Value& value, int indent) {
  std::string out;
  dumpValue(value, out, indent, true);
  out.push_back('\n');
  return out;
}

Value makeObject() { Value result; result.type = Type::Object; return result; }
Value makeArray() { Value result; result.type = Type::Array; return result; }
Value makeString(std::string value) {
  Value result;
  result.type = Type::String;
  result.text = std::move(value);
  return result;
}
Value makeNumber(double value) {
  Value result;
  result.type = Type::Number;
  result.number = value;
  return result;
}
Value makeBool(bool value) {
  Value result;
  result.type = Type::Bool;
  result.boolean = value;
  return result;
}
Value makeNull() { Value result; result.type = Type::Null; return result; }

void setMember(Value& object, const std::string& key, Value value) {
  if (object.type != Type::Object) object.type = Type::Object;
  for (auto& member : object.members) {
    if (member.first == key) {
      member.second = std::move(value);
      return;
    }
  }
  object.members.emplace_back(key, std::move(value));
}

void Parser::skipWhitespace() {
  while (pos_ < src_.size()) {
    char ch = src_[pos_];
    if (ch == ' ' || ch == '\t' || ch == '\n' || ch == '\r') {
      ++pos_;
    } else {
      break;
    }
  }
}

std::string Parser::errorAt(const std::string& message) const {
  return message + " at byte " + std::to_string(pos_);
}

bool Parser::parseLiteral(const char* literal, bool expected) {
  size_t length = 0;
  while (literal[length] != '\0') ++length;
  if (src_.compare(pos_, length, literal) != 0) return false;
  pos_ += length;
  (void)expected;
  return true;
}

bool Parser::parseString(std::string& out) {
  skipWhitespace();
  if (pos_ >= src_.size() || src_[pos_] != '"') return false;
  ++pos_;
  while (pos_ < src_.size()) {
    char ch = src_[pos_++];
    if (ch == '"') return true;
    if (ch == '\\') {
      if (pos_ >= src_.size()) return false;
      char escaped = src_[pos_++];
      switch (escaped) {
        case '"': out.push_back('"'); break;
        case '\\': out.push_back('\\'); break;
        case '/': out.push_back('/'); break;
        case 'b': out.push_back('\b'); break;
        case 'f': out.push_back('\f'); break;
        case 'n': out.push_back('\n'); break;
        case 'r': out.push_back('\r'); break;
        case 't': out.push_back('\t'); break;
        case 'u': {
          if (pos_ + 4 > src_.size()) return false;
          unsigned code = 0;
          for (int i = 0; i < 4; ++i) {
            char hex = src_[pos_++];
            code <<= 4;
            if (hex >= '0' && hex <= '9') code |= static_cast<unsigned>(hex - '0');
            else if (hex >= 'a' && hex <= 'f') code |= static_cast<unsigned>(hex - 'a' + 10);
            else if (hex >= 'A' && hex <= 'F') code |= static_cast<unsigned>(hex - 'A' + 10);
            else return false;
          }
          if (code < 0x80) {
            out.push_back(static_cast<char>(code));
          } else if (code < 0x800) {
            out.push_back(static_cast<char>(0xC0 | (code >> 6)));
            out.push_back(static_cast<char>(0x80 | (code & 0x3F)));
          } else {
            out.push_back(static_cast<char>(0xE0 | (code >> 12)));
            out.push_back(static_cast<char>(0x80 | ((code >> 6) & 0x3F)));
            out.push_back(static_cast<char>(0x80 | (code & 0x3F)));
          }
          break;
        }
        default: return false;
      }
    } else {
      out.push_back(ch);
    }
  }
  return false;
}

bool Parser::parseNumber(double& out) {
  size_t start = pos_;
  if (pos_ < src_.size() && (src_[pos_] == '-' || src_[pos_] == '+')) ++pos_;
  bool digit = false;
  while (pos_ < src_.size() && src_[pos_] >= '0' && src_[pos_] <= '9') {
    digit = true;
    ++pos_;
  }
  if (pos_ < src_.size() && src_[pos_] == '.') {
    ++pos_;
    while (pos_ < src_.size() && src_[pos_] >= '0' && src_[pos_] <= '9') {
      digit = true;
      ++pos_;
    }
  }
  if (pos_ < src_.size() && (src_[pos_] == 'e' || src_[pos_] == 'E')) {
    ++pos_;
    if (pos_ < src_.size() && (src_[pos_] == '+' || src_[pos_] == '-')) ++pos_;
    while (pos_ < src_.size() && src_[pos_] >= '0' && src_[pos_] <= '9') ++pos_;
  }
  if (!digit) {
    pos_ = start;
    return false;
  }
  out = std::strtod(src_.c_str() + start, nullptr);
  return true;
}

bool Parser::parseValue(Value& out) {
  skipWhitespace();
  if (pos_ >= src_.size()) return false;
  char ch = src_[pos_];
  if (ch == '{') return parseObject(out);
  if (ch == '[') return parseArray(out);
  if (ch == '"') {
    out.type = Type::String;
    return parseString(out.text);
  }
  if (ch == 't' || ch == 'f') {
    if (parseLiteral("true", true)) {
      out.type = Type::Bool;
      out.boolean = true;
      return true;
    }
    if (parseLiteral("false", false)) {
      out.type = Type::Bool;
      out.boolean = false;
      return true;
    }
    return false;
  }
  if (ch == 'n') {
    if (!parseLiteral("null", true)) return false;
    out.type = Type::Null;
    return true;
  }
  if (ch == '-' || (ch >= '0' && ch <= '9')) {
    out.type = Type::Number;
    return parseNumber(out.number);
  }
  return false;
}

bool Parser::parseObject(Value& out) {
  out.type = Type::Object;
  skipWhitespace();
  if (pos_ >= src_.size() || src_[pos_] != '{') return false;
  ++pos_;
  skipWhitespace();
  if (pos_ < src_.size() && src_[pos_] == '}') {
    ++pos_;
    return true;
  }
  while (true) {
    skipWhitespace();
    std::string key;
    if (!parseString(key)) return false;
    skipWhitespace();
    if (pos_ >= src_.size() || src_[pos_] != ':') return false;
    ++pos_;
    Value member;
    if (!parseValue(member)) return false;
    out.members.emplace_back(std::move(key), std::move(member));
    skipWhitespace();
    if (pos_ >= src_.size()) return false;
    if (src_[pos_] == ',') {
      ++pos_;
      continue;
    }
    if (src_[pos_] == '}') {
      ++pos_;
      return true;
    }
    return false;
  }
}

bool Parser::parseArray(Value& out) {
  out.type = Type::Array;
  skipWhitespace();
  if (pos_ >= src_.size() || src_[pos_] != '[') return false;
  ++pos_;
  skipWhitespace();
  if (pos_ < src_.size() && src_[pos_] == ']') {
    ++pos_;
    return true;
  }
  while (true) {
    Value item;
    if (!parseValue(item)) return false;
    out.items.push_back(std::move(item));
    skipWhitespace();
    if (pos_ >= src_.size()) return false;
    if (src_[pos_] == ',') {
      ++pos_;
      continue;
    }
    if (src_[pos_] == ']') {
      ++pos_;
      return true;
    }
    return false;
  }
}

bool Parser::parse(Value& out, std::string& error) {
  if (!parseValue(out)) {
    error = errorAt("invalid JSON");
    return false;
  }
  skipWhitespace();
  if (pos_ != src_.size()) {
    error = errorAt("trailing characters");
    return false;
  }
  return true;
}

}  // namespace msmatch::json
