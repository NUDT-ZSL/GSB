#pragma once

#include <cmath>
#include <iomanip>
#include <map>
#include <sstream>
#include <string>
#include <vector>

namespace acoustic {

class Json {
 public:
  enum class Type { Null, Boolean, Integer, Number, String, Array, Object };

  Json() : type_(Type::Null), boolean_(false), integer_(0), number_(0.0) {}
  Json(std::nullptr_t) : Json() {}
  Json(bool value) : type_(Type::Boolean), boolean_(value), integer_(0), number_(0.0) {}
  Json(int value) : type_(Type::Integer), boolean_(false), integer_(value), number_(0.0) {}
  Json(long long value)
      : type_(Type::Integer), boolean_(false), integer_(value), number_(0.0) {}
  Json(unsigned long long value)
      : type_(Type::Integer),
        boolean_(false),
        integer_(static_cast<long long>(value)),
        number_(0.0) {}
  Json(double value) : type_(Type::Number), boolean_(false), integer_(0), number_(value) {}
  Json(const char* value) : type_(Type::String), boolean_(false), integer_(0), number_(0.0), string_(value) {}
  Json(const std::string& value)
      : type_(Type::String), boolean_(false), integer_(0), number_(0.0), string_(value) {}

  static Json object() { return Json(Type::Object); }
  static Json array() { return Json(Type::Array); }

  Type type() const { return type_; }
  bool isObject() const { return type_ == Type::Object; }
  bool isArray() const { return type_ == Type::Array; }
  bool isNull() const { return type_ == Type::Null; }

  Json& operator[](const std::string& key) {
    if (type_ != Type::Object) {
      type_ = Type::Object;
      object_.clear();
    }
    return object_[key];
  }

  void push(const Json& value) {
    if (type_ != Type::Array) {
      type_ = Type::Array;
      array_.clear();
    }
    array_.push_back(value);
  }

  void push(Json&& value) {
    if (type_ != Type::Array) {
      type_ = Type::Array;
      array_.clear();
    }
    array_.push_back(std::move(value));
  }

  const std::map<std::string, Json>& objectMap() const { return object_; }
  const std::vector<Json>& arrayList() const { return array_; }
  const std::string& asString() const { return string_; }
  double asNumber() const {
    if (type_ == Type::Integer) return static_cast<double>(integer_);
    if (type_ == Type::Number) return number_;
    return 0.0;
  }
  long long asInteger() const {
    if (type_ == Type::Integer) return integer_;
    if (type_ == Type::Number) return static_cast<long long>(number_);
    return 0;
  }
  bool asBoolean() const { return boolean_; }

  std::string dump(int indent = 2) const {
    std::ostringstream out;
    writeValue(out, 0, indent);
    out << '\n';
    return out.str();
  }

  static std::string escapeString(const std::string& value) {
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
            char buffer[8];
            std::snprintf(buffer, sizeof(buffer), "\\u%04x", ch);
            result += buffer;
          } else {
            result += static_cast<char>(ch);
          }
          break;
      }
    }
    return result;
  }

 private:
  explicit Json(Type type) : type_(type), boolean_(false), integer_(0), number_(0.0) {}

  void writeIndent(std::ostream& out, int level, int indent) const {
    out << std::string(static_cast<size_t>(level * indent), ' ');
  }

  void writeNumber(std::ostream& out) const {
    if (type_ == Type::Integer) {
      out << integer_;
      return;
    }
    if (std::isfinite(number_)) {
      std::ostringstream number;
      number << std::setprecision(15) << number_;
      out << number.str();
    } else {
      out << "null";
    }
  }

  void writeValue(std::ostream& out, int level, int indent) const {
    switch (type_) {
      case Type::Null: out << "null"; break;
      case Type::Boolean: out << (boolean_ ? "true" : "false"); break;
      case Type::Integer:
      case Type::Number: writeNumber(out); break;
      case Type::String: out << '"' << escapeString(string_) << '"'; break;
      case Type::Array: {
        if (array_.empty()) {
          out << "[]";
          break;
        }
        out << "[\n";
        for (size_t i = 0; i < array_.size(); ++i) {
          writeIndent(out, level + 1, indent);
          array_[i].writeValue(out, level + 1, indent);
          if (i + 1 < array_.size()) out << ',';
          out << '\n';
        }
        writeIndent(out, level, indent);
        out << ']';
        break;
      }
      case Type::Object: {
        if (object_.empty()) {
          out << "{}";
          break;
        }
        out << "{\n";
        size_t index = 0;
        for (const auto& [key, value] : object_) {
          writeIndent(out, level + 1, indent);
          out << '"' << escapeString(key) << "\": ";
          value.writeValue(out, level + 1, indent);
          if (++index != object_.size()) out << ',';
          out << '\n';
        }
        writeIndent(out, level, indent);
        out << '}';
        break;
      }
    }
  }

  Type type_;
  bool boolean_;
  long long integer_;
  double number_;
  std::string string_;
  std::vector<Json> array_;
  std::map<std::string, Json> object_;
};

}  // namespace acoustic
