#include "nightpatrol/model.hpp"

#include <algorithm>
#include <fstream>
#include <iterator>
#include <sstream>
#include <stdexcept>

#include "nightpatrol/json.hpp"

namespace nightpatrol {

std::string read_file_text(const std::string& path) {
  std::ifstream input(path, std::ios::binary);
  if (!input) throw std::runtime_error("cannot open input file: " + path);
  std::ostringstream buffer;
  buffer << input.rdbuf();
  if (!input.good() && !input.eof()) throw std::runtime_error("failed reading input file: " + path);
  return buffer.str();
}

std::pair<std::size_t, std::size_t> line_column(const std::string& text, std::size_t offset) {
  offset = std::min(offset, text.size());
  std::size_t line = 1;
  std::size_t line_start = 0;
  for (std::size_t i = 0; i < offset; ++i) {
    if (text[i] == '\n') {
      ++line;
      line_start = i + 1;
    }
  }
  return {line, offset - line_start + 1};
}

double parse_clock_minutes(const std::string& value) {
  std::string text;
  text.reserve(value.size());
  for (char ch : value) {
    if (ch != ' ' && ch != '\t' && ch != '\r' && ch != '\n') text.push_back(ch);
  }
  std::size_t colon = text.find(':');
  if (colon == std::string::npos) {
    try {
      return std::stod(text) * 60.0;
    } catch (...) {
      throw std::runtime_error("invalid clock value: " + value);
    }
  }
  int hour = std::stoi(text.substr(0, colon));
  std::size_t second_colon = text.find(':', colon + 1);
  int minute = 0;
  int second = 0;
  if (second_colon == std::string::npos) {
    minute = std::stoi(text.substr(colon + 1));
  } else {
    minute = std::stoi(text.substr(colon + 1, second_colon - colon - 1));
    second = std::stoi(text.substr(second_colon + 1));
  }
  return static_cast<double>(hour) * 60.0 + static_cast<double>(minute) + second / 60.0;
}

namespace {

const json::Value* first_field(const json::Value& object, std::initializer_list<const char*> keys) {
  for (const char* key : keys) {
    if (const json::Value* value = object.find(key)) return value;
  }
  return nullptr;
}

std::string id_or_default(const json::Value& object, std::initializer_list<const char*> keys,
                          const std::string& fallback) {
  const json::Value* value = first_field(object, keys);
  if (value && value->type == json::Type::String && !value->string.empty()) return value->string;
  if (value && value->type == json::Type::Number) return std::to_string(static_cast<std::int64_t>(value->number));
  return fallback;
}

double numeric_field(const json::Value& object, std::initializer_list<const char*> keys,
                     double fallback = 0.0) {
  const json::Value* value = first_field(object, keys);
  return value ? value->as_number(fallback) : fallback;
}

double time_field(const json::Value& object) {
  const json::Value* value = first_field(
      object, {"time_minute", "timeMinutes", "time_value", "time", "time_of_day",
               "timeOfDay", "period", "slot", "hour", "时段", "时间"});
  if (!value) return 0.0;
  if (value->type == json::Type::String) return parse_clock_minutes(value->string);
  return value->as_number(0.0);
}

std::uint32_t marker_field(const json::Value& object) {
  const json::Value* value = first_field(
      object, {"marker", "marker_bits", "mark_bits", "mark_bit", "markers", "flags",
               "flag", "markerMask", "marker_mask", "标记位", "标记"});
  if (!value) return 0;
  if (value->type == json::Type::Boolean) return value->boolean ? 1u : 0u;
  if (value->type == json::Type::Number) {
    return static_cast<std::uint32_t>(value->as_integer(0) & 0xffffffffLL);
  }
  if (value->type == json::Type::String) {
    try {
      return static_cast<std::uint32_t>(std::stoul(value->string, nullptr, 0));
    } catch (...) {
      return 0;
    }
  }
  if (value->type == json::Type::Array) {
    std::uint32_t mask = 0;
    for (const json::Value& item : value->array) {
      if (item.type == json::Type::Number) {
        unsigned bit = static_cast<unsigned>(item.as_integer(0)) & 31u;
        mask |= 1u << bit;
      } else if (item.type == json::Type::String) {
        try {
          unsigned bit = static_cast<unsigned>(std::stoul(item.string)) & 31u;
          mask |= 1u << bit;
        } catch (...) {
          // Named marker bits are not part of the numeric bitmask protocol.
        }
      } else if (item.type == json::Type::Boolean && item.boolean) {
        mask |= 1u;
      }
    }
    return mask;
  }
  return 0;
}

const json::Value* array_field(const json::Value& object, std::initializer_list<const char*> keys) {
  const json::Value* value = first_field(object, keys);
  return value && value->type == json::Type::Array ? value : nullptr;
}

}  // namespace

BatchInput parse_batch_json(const std::string& text, const std::string& source_path) {
  json::Value root = json::parse(text);
  if (root.type != json::Type::Object) {
    throw std::runtime_error("batch input root must be a JSON object: " + source_path);
  }

  BatchInput batch;
  batch.source_path = source_path;
  if (const json::Value* schema = root.find("schema")) {
    if (schema->type == json::Type::String) batch.schema = schema->string;
  }
  batch.batch_id = id_or_default(root, {"batch_id", "batchId", "id", "batch"}, "BATCH");

  const json::Value* target_array = array_field(
      root, {"targets", "records", "observations", "target_records", "objects", "目标记录"});
  if (!target_array) throw std::runtime_error("missing targets array in batch: " + source_path);

  batch.targets.reserve(target_array->array.size());
  for (std::size_t i = 0; i < target_array->array.size(); ++i) {
    const json::Value& item = target_array->array[i];
    if (item.type != json::Type::Object) {
      throw std::runtime_error("target entry " + std::to_string(i) + " must be an object");
    }
    TargetRecord target;
    target.id = id_or_default(item, {"id", "target_id", "targetId", "object_id", "name", "target", "目标标识"},
                               "T-" + std::to_string(i));
    target.brightness = numeric_field(item, {"brightness", "brightness_value", "brightness_mag",
                                             "luminance", "magnitude", "亮度", "亮度阈值值"});
    target.azimuth = numeric_field(item, {"azimuth", "az", "azimuth_deg", "bearing", "direction", "方位", "方位角"});
    target.altitude = numeric_field(item, {"altitude", "alt", "elevation", "height", "altitude_m",
                                           "高度", "海拔", "仰角"});
    target.time_minute = time_field(item);
    target.marker = marker_field(item);
    batch.targets.push_back(std::move(target));
  }

  const json::Value* view_array = array_field(
      root, {"views", "view_fields", "fields", "look_fields", "sectors", "视场", "视场列表"});
  if (!view_array) throw std::runtime_error("missing views array in batch: " + source_path);

  batch.views.reserve(view_array->array.size());
  for (std::size_t i = 0; i < view_array->array.size(); ++i) {
    const json::Value& item = view_array->array[i];
    if (item.type != json::Type::Object) {
      throw std::runtime_error("view entry " + std::to_string(i) + " must be an object");
    }
    const json::Value* expression = first_field(
        item, {"expression", "expr", "formula", "boolean_expression", "predicate",
               "condition", "query", "表达式", "布尔表达式", "条件"});
    if (!expression || expression->type != json::Type::String || expression->string.empty()) {
      throw std::runtime_error("view " + std::to_string(i) + " has no expression string");
    }
    ViewSpec view;
    view.entry_index = i;
    view.id = id_or_default(item, {"id", "view_id", "viewId", "field_id", "fieldId", "name", "视场标识"},
                            "V-" + std::to_string(i));
    view.expression = expression->string;
    view.expression_offset = expression->offset;
    auto location = line_column(text, view.expression_offset);
    view.expression_line = location.first;
    view.expression_column = location.second;
    batch.views.push_back(std::move(view));
  }

  return batch;
}

BatchInput load_batch_json(const std::string& path) {
  return parse_batch_json(read_file_text(path), path);
}

}  // namespace nightpatrol
