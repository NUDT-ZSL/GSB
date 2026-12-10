#pragma once

#include <cstddef>
#include <map>
#include <stdexcept>
#include <string>
#include <vector>

namespace ad {

class Json {
public:
    enum class Type { Null, Bool, Number, String, Array, Object };

    Json() = default;
    static Json parse(const std::string& text);
    static Json parse_file(const std::string& path);

    Type type() const { return type_; }
    bool is_null() const { return type_ == Type::Null; }
    bool is_number() const { return type_ == Type::Number; }
    bool is_string() const { return type_ == Type::String; }
    bool is_array() const { return type_ == Type::Array; }
    bool is_object() const { return type_ == Type::Object; }

    double number(double fallback = 0.0) const;
    long long integer(long long fallback = 0) const;
    bool boolean(bool fallback = false) const;
    const std::string& string() const;

    const std::vector<Json>& array() const;
    const std::map<std::string, Json>& object() const;
    const Json* find(const std::string& key) const;
    bool contains(const std::string& key) const;
    const Json& at(const std::string& key) const;

    std::string dump() const;

private:
    Type type_ = Type::Null;
    bool bool_ = false;
    double number_ = 0.0;
    std::string string_;
    std::vector<Json> array_;
    std::map<std::string, Json> object_;

    friend class JsonParser;
};

std::string json_escape(const std::string& value);
std::string format_double(double value, int precision = 12);

}  // namespace ad
