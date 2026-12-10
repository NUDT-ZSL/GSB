#pragma once

#include <cstdint>
#include <optional>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace wxarchive::json {

enum class Type { null, boolean, number, string, object, array };

struct Value {
  Type type = Type::null;
  bool boolean = false;
  std::string text;
  std::vector<std::pair<std::string, Value>> object;
  std::vector<Value> array;

  bool is_null() const { return type == Type::null; }
  bool is_string() const { return type == Type::string; }
  bool is_number() const { return type == Type::number; }
  bool is_bool() const { return type == Type::boolean; }
  bool is_object() const { return type == Type::object; }
  bool is_array() const { return type == Type::array; }

  const Value* find(std::string_view key) const;
  std::optional<int64_t> as_int64() const;
  std::optional<uint64_t> as_uint64() const;
};

class Parser {
 public:
  explicit Parser(std::string_view text) : text_(text) {}

  std::optional<Value> parse(std::string* error = nullptr);

 private:
  std::string_view text_;
  std::size_t pos_ = 0;

  void skip_space();
  bool parse_value(Value& out, std::string* error);
  bool parse_string(std::string& out, std::string* error);
  bool parse_number(Value& out, std::string* error);
  bool parse_object(Value& out, std::string* error);
  bool parse_array(Value& out, std::string* error);
  bool consume(char expected);
  void fail(std::string* error, std::string message) const;
};

std::string escape(std::string_view text);

}  // namespace wxarchive::json
