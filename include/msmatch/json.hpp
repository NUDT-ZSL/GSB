// Minimal deterministic JSON value model, recursive-descent parser and writer.
// The kernel only needs to READ the small generated config/dataset manifests and
// to WRITE its own JSON reports; no third-party dependency is allowed.
#pragma once

#include <cstdint>
#include <cstdio>
#include <map>
#include <string>
#include <vector>

namespace msmatch::json {

enum class Type { Null, Bool, Number, String, Array, Object };

struct Value {
  Type type = Type::Null;
  bool boolean = false;
  double number = 0.0;
  std::string text;
  std::vector<Value> items;
  std::vector<std::pair<std::string, Value>> members;

  bool isObject() const { return type == Type::Object; }
  bool isArray() const { return type == Type::Array; }
  bool isString() const { return type == Type::String; }
  bool isNumber() const { return type == Type::Number; }

  const Value* find(const std::string& key) const {
    if (type != Type::Object) return nullptr;
    for (const auto& member : members) {
      if (member.first == key) return &member.second;
    }
    return nullptr;
  }

  const Value& at(const std::string& key) const {
    static const Value null_value;
    const Value* found = find(key);
    return found ? *found : null_value;
  }

  std::string asString(const std::string& fallback = "") const {
    return type == Type::String ? text : fallback;
  }

  double asNumber(double fallback = 0.0) const {
    return type == Type::Number ? number : fallback;
  }

  int asInt(int fallback = 0) const {
    return type == Type::Number ? static_cast<int>(number) : fallback;
  }

  bool asBool(bool fallback = false) const {
    return type == Type::Bool ? boolean : fallback;
  }

  const std::vector<Value>* asArray() const {
    return type == Type::Array ? &items : nullptr;
  }
};

class Parser {
 public:
  Parser(const std::string& source) : src_(source) {}
  bool parse(Value& out, std::string& error);

 private:
  const std::string& src_;
  size_t pos_ = 0;
  void skipWhitespace();
  bool parseValue(Value& out);
  bool parseObject(Value& out);
  bool parseArray(Value& out);
  bool parseString(std::string& out);
  bool parseNumber(double& out);
  bool parseLiteral(const char* literal, bool expected);
  std::string errorAt(const std::string& message) const;
};

bool parseText(const std::string& text, Value& out, std::string& error);
bool parseFile(const std::string& path, Value& out, std::string& error);

std::string escapeString(const std::string& value);
std::string formatNumber(double value);
std::string dumpCompact(const Value& value);
std::string dumpPretty(const Value& value, int indent = 0);

// Small helpers for building report objects.
Value makeObject();
Value makeArray();
Value makeString(std::string value);
Value makeNumber(double value);
Value makeBool(bool value);
Value makeNull();
void setMember(Value& object, const std::string& key, Value value);

}  // namespace msmatch::json
