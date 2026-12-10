#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <utility>
#include <vector>

namespace nightpatrol::json {

enum class Type { Null, Boolean, Number, String, Array, Object };

class Value {
 public:
  Type type = Type::Null;
  bool boolean = false;
  double number = 0.0;
  std::string string;
  std::vector<Value> array;
  std::vector<std::pair<std::string, Value>> object;
  std::size_t offset = 0;

  bool is(Type expected) const { return type == expected; }

  const Value* find(const std::string& key) const;
  Value* find(const std::string& key);

  std::string as_string(const std::string& fallback = "") const;
  double as_number(double fallback = 0.0) const;
  std::int64_t as_integer(std::int64_t fallback = 0) const;
  bool as_boolean(bool fallback = false) const;

  const Value& at(std::size_t index) const;
};

Value parse(const std::string& text);
std::string escape_string(const std::string& value);
std::string dump(const Value& value, int indent = 0);
std::string dump_compact(const Value& value);

class Writer {
 public:
  explicit Writer(std::string& output, int indent = 2)
      : output_(output), indent_(indent) {}

  void write(const Value& value);

 private:
  void write_value(const Value& value, int level);
  void newline(int level);

  std::string& output_;
  int indent_;
};

}  // namespace nightpatrol::json
