#include "nightpatrol/reconcile.hpp"

#include <algorithm>
#include <map>
#include <set>
#include <stdexcept>
#include <utility>

namespace nightpatrol {

namespace {

json::Value j_string(std::string value) {
  json::Value result;
  result.type = json::Type::String;
  result.string = std::move(value);
  return result;
}

json::Value j_bool(bool value) {
  json::Value result;
  result.type = json::Type::Boolean;
  result.boolean = value;
  return result;
}

json::Value j_number(double value) {
  json::Value result;
  result.type = json::Type::Number;
  result.number = value;
  return result;
}

json::Value j_object(std::vector<std::pair<std::string, json::Value>> members) {
  json::Value result;
  result.type = json::Type::Object;
  result.object = std::move(members);
  return result;
}

json::Value j_array(std::vector<json::Value> items) {
  json::Value result;
  result.type = json::Type::Array;
  result.array = std::move(items);
  return result;
}

bool json_equal(const json::Value& left, const json::Value& right) {
  if (left.type != right.type) {
    if (left.type == json::Type::Number && right.type == json::Type::Number) {
      return left.number == right.number;
    }
    return false;
  }
  switch (left.type) {
    case json::Type::Null: return true;
    case json::Type::Boolean: return left.boolean == right.boolean;
    case json::Type::Number: return left.number == right.number;
    case json::Type::String: return left.string == right.string;
    case json::Type::Array:
      if (left.array.size() != right.array.size()) return false;
      for (std::size_t i = 0; i < left.array.size(); ++i) {
        if (!json_equal(left.array[i], right.array[i])) return false;
      }
      return true;
    case json::Type::Object: {
      if (left.object.size() != right.object.size()) return false;
      for (const auto& member : left.object) {
        const json::Value* other = right.find(member.first);
        if (!other || !json_equal(member.second, *other)) return false;
      }
      return true;
    }
  }
  return false;
}

std::string first_json_difference(const json::Value& left, const json::Value& right,
                                   const std::string& path = "$") {
  if (left.type != right.type) return path + ":type";
  switch (left.type) {
    case json::Type::String:
      if (left.string != right.string) return path + ":string";
      break;
    case json::Type::Number:
      if (left.number != right.number) return path + ":number";
      break;
    case json::Type::Boolean:
      if (left.boolean != right.boolean) return path + ":boolean";
      break;
    case json::Type::Array:
      if (left.array.size() != right.array.size()) return path + ":length";
      for (std::size_t i = 0; i < left.array.size(); ++i) {
        std::string found = first_json_difference(left.array[i], right.array[i],
                                                  path + "[" + std::to_string(i) + "]");
        if (!found.empty()) return found;
      }
      break;
    case json::Type::Object:
      for (const auto& member : left.object) {
        const json::Value* other = right.find(member.first);
        if (!other) return path + "." + member.first;
        std::string found = first_json_difference(member.second, *other,
                                                  path + "." + member.first);
        if (!found.empty()) return found;
      }
      break;
    default: break;
  }
  return "";
}

const json::Value& judgment_container(const json::Value& reference) {
  for (const char* key : {"expected", "judgments", "reference_result", "referenceResult",
                          "result", "reference"}) {
    if (const json::Value* value = reference.find(key)) {
      if (value->type == json::Type::Object) return *value;
    }
  }
  return reference;
}

int boolean_cell(const json::Value& value) {
  if (value.type == json::Type::Boolean) return value.boolean ? 1 : 0;
  if (value.type == json::Type::Number) return value.number != 0.0 ? 1 : 0;
  if (value.type == json::Type::String) return value.string == "true" || value.string == "1";
  return -1;
}

}  // namespace

ReconcileReport build_reconcile_report(const BatchInput& main_batch,
                                       const BatchResult& actual,
                                       const json::Value& main_json,
                                       const json::Value& reference) {
  const std::size_t target_count = main_batch.targets.size();
  const std::size_t view_count = main_batch.views.size();
  const json::Value& expected_root = judgment_container(reference);

  std::vector<std::vector<int>> expected_matrix(target_count,
                                                std::vector<int>(view_count, -1));
  std::vector<std::vector<std::uint32_t>> expected_hits(view_count);
  std::vector<bool> expected_hits_present(view_count, false);

  auto map_view_index = [&](const json::Value& object, const json::Value* view_id_value) -> std::size_t {
    for (const char* key : {"view_index", "entry_index", "position", "index"}) {
      if (const json::Value* value = object.find(key)) {
        if (value->type == json::Type::Number) {
          std::size_t index = static_cast<std::size_t>(value->as_integer(0));
          if (index < view_count) return index;
          if (index >= 1 && index <= view_count) return index - 1;
        }
      }
    }
    if (view_id_value && view_id_value->type == json::Type::String) {
      for (std::size_t i = 0; i < view_count; ++i) {
        if (main_batch.views[i].id == view_id_value->string) return i;
      }
    }
    return static_cast<std::size_t>(-1);
  };

  const json::Value* matrix = expected_root.find("target_results");
  if (!matrix) matrix = expected_root.find("matrix");
  if (matrix && matrix->type == json::Type::Array) {
    bool target_major = matrix->array.size() == target_count;
    if (matrix->array.size() == view_count && matrix->array.size() != target_count) {
      target_major = false;
    }
    if (target_major) {
      for (std::size_t i = 0; i < target_count && i < matrix->array.size(); ++i) {
        const json::Value& row = matrix->array[i];
        if (row.type != json::Type::Array) continue;
        for (std::size_t v = 0; v < view_count && v < row.array.size(); ++v) {
          expected_matrix[i][v] = boolean_cell(row.array[v]);
        }
      }
    } else {
      for (std::size_t v = 0; v < view_count && v < matrix->array.size(); ++v) {
        const json::Value& row = matrix->array[v];
        if (row.type != json::Type::Array) continue;
        for (std::size_t i = 0; i < target_count && i < row.array.size(); ++i) {
          expected_matrix[i][v] = boolean_cell(row.array[i]);
        }
      }
    }
  }

  if (const json::Value* targets = expected_root.find("targets");
      targets && targets->type == json::Type::Array) {
    for (std::size_t i = 0; i < target_count && i < targets->array.size(); ++i) {
      const json::Value& target = targets->array[i];
      const json::Value* results = target.find("results");
      if (!results || results->type != json::Type::Array) continue;
      for (std::size_t v = 0; v < view_count && v < results->array.size(); ++v) {
        expected_matrix[i][v] = boolean_cell(results->array[v]);
      }
    }
  }

  if (const json::Value* views = expected_root.find("views");
      views && views->type == json::Type::Array) {
    for (const json::Value& view_object : views->array) {
      if (view_object.type != json::Type::Object) continue;
      const json::Value* id_value = view_object.find("view_id");
      if (!id_value) id_value = view_object.find("id");
      std::size_t v = map_view_index(view_object, id_value);
      if (v == static_cast<std::size_t>(-1)) continue;
      const json::Value* indices = view_object.find("hit_target_indices");
      if (!indices) indices = view_object.find("hit_indices");
      const json::Value* ids = view_object.find("hit_target_ids");
      expected_hits_present[v] = true;
      if (indices && indices->type == json::Type::Array) {
        for (const json::Value& item : indices->array) {
          if (item.type == json::Type::Number) {
            std::size_t target_index = static_cast<std::size_t>(item.as_integer(0));
            if (target_index < target_count) expected_hits[v].push_back(static_cast<std::uint32_t>(target_index));
          }
        }
      } else if (ids && ids->type == json::Type::Array) {
        for (const json::Value& item : ids->array) {
          if (item.type != json::Type::String) continue;
          for (std::size_t i = 0; i < target_count; ++i) {
            if (main_batch.targets[i].id == item.string) {
              expected_hits[v].push_back(static_cast<std::uint32_t>(i));
              break;
            }
          }
        }
      }
      std::sort(expected_hits[v].begin(), expected_hits[v].end());
      expected_hits[v].erase(std::unique(expected_hits[v].begin(), expected_hits[v].end()),
                             expected_hits[v].end());
      for (std::uint32_t target_index : expected_hits[v]) {
        expected_matrix[target_index][v] = 1;
      }
    }
  }

  if (const json::Value* hits = expected_root.find("hits");
      hits && hits->type == json::Type::Object) {
    for (const auto& member : hits->object) {
      std::size_t v = static_cast<std::size_t>(-1);
      for (std::size_t i = 0; i < view_count; ++i) {
        if (main_batch.views[i].id == member.first) {
          v = i;
          break;
        }
      }
      if (v == static_cast<std::size_t>(-1) || member.second.type != json::Type::Array) continue;
      expected_hits_present[v] = true;
      for (const json::Value& item : member.second.array) {
        std::size_t target_index = static_cast<std::size_t>(-1);
        if (item.type == json::Type::Number) target_index = static_cast<std::size_t>(item.as_integer(0));
        if (item.type == json::Type::String) {
          for (std::size_t i = 0; i < target_count; ++i) {
            if (main_batch.targets[i].id == item.string) target_index = i;
          }
        }
        if (target_index < target_count) {
          expected_hits[v].push_back(static_cast<std::uint32_t>(target_index));
          expected_matrix[target_index][v] = 1;
        }
      }
      std::sort(expected_hits[v].begin(), expected_hits[v].end());
      expected_hits[v].erase(std::unique(expected_hits[v].begin(), expected_hits[v].end()),
                             expected_hits[v].end());
    }
  }

  std::vector<json::Value> differences;
  json::Value first_difference;
  bool has_first = false;
  for (std::size_t i = 0; i < target_count; ++i) {
    for (std::size_t v = 0; v < view_count; ++v) {
      int expected = expected_matrix[i][v];
      bool actual_value = actual.matrix[v * target_count + i] != 0;
      int actual = actual_value ? 1 : 0;
      if (expected < 0 || expected == actual) continue;
      json::Value entry = j_object({
          {"target_index", j_number(static_cast<double>(i))},
          {"target_id", j_string(main_batch.targets[i].id)},
          {"view_index", j_number(static_cast<double>(v))},
          {"view_id", j_string(main_batch.views[v].id)},
          {"actual", j_bool(actual_value)},
          {"expected", j_bool(expected != 0)},
      });
      differences.push_back(entry);
      if (!has_first) {
        first_difference = entry;
        has_first = true;
      }
    }
  }

  std::vector<json::Value> hit_list_differences;
  for (std::size_t v = 0; v < view_count; ++v) {
    std::vector<std::uint32_t> actual_hits = BatchEvaluator().collect_hit_indices(actual, v);
    std::vector<std::uint32_t> expected;
    if (expected_hits_present[v]) {
      expected = expected_hits[v];
    } else {
      for (std::size_t i = 0; i < target_count; ++i) {
        if (expected_matrix[i][v] == 1) expected.push_back(static_cast<std::uint32_t>(i));
      }
    }
    std::vector<std::uint32_t> missing;
    std::vector<std::uint32_t> extra;
    std::set_difference(expected.begin(), expected.end(), actual_hits.begin(), actual_hits.end(),
                        std::back_inserter(missing));
    std::set_difference(actual_hits.begin(), actual_hits.end(), expected.begin(), expected.end(),
                        std::back_inserter(extra));
    if (missing.empty() && extra.empty()) continue;
    std::vector<json::Value> missing_json;
    std::vector<json::Value> extra_json;
    for (auto index : missing) {
      missing_json.push_back(j_object({
          {"target_index", j_number(static_cast<double>(index))},
          {"target_id", j_string(main_batch.targets[index].id)},
      }));
    }
    for (auto index : extra) {
      extra_json.push_back(j_object({
          {"target_index", j_number(static_cast<double>(index))},
          {"target_id", j_string(main_batch.targets[index].id)},
      }));
    }
    hit_list_differences.push_back(j_object({
        {"view_index", j_number(static_cast<double>(v))},
        {"view_id", j_string(main_batch.views[v].id)},
        {"missing_targets", j_array(std::move(missing_json))},
        {"extra_targets", j_array(std::move(extra_json))},
    }));
  }

  bool input_match = true;
  std::string input_difference_path;
  if (const json::Value* semantic = reference.find("semantic_batch")) {
    input_match = json_equal(main_json, *semantic);
    if (!input_match) input_difference_path = first_json_difference(main_json, *semantic);
  } else if (const json::Value* semantic = reference.find("semantic_input")) {
    input_match = json_equal(main_json, *semantic);
    if (!input_match) input_difference_path = first_json_difference(main_json, *semantic);
  }

  bool verdict_mismatch = !differences.empty() || !hit_list_differences.empty();
  std::string status = "match";
  int exit_code = 0;
  if (verdict_mismatch && !input_match) {
    status = "semantic_and_input_mismatch";
    exit_code = 3;
  } else if (verdict_mismatch) {
    status = "evaluation_reference_mismatch";
    exit_code = 3;
  } else if (!input_match) {
    status = "input_data_mismatch";
    exit_code = 4;
  }

  json::Value report = j_object({
      {"schema", j_string("nightpatrol-reconcile-report/v1")},
      {"batch_id", j_string(main_batch.batch_id)},
      {"target_count", j_number(static_cast<double>(target_count))},
      {"view_count", j_number(static_cast<double>(view_count))},
      {"verdict_difference_count", j_number(static_cast<double>(differences.size()))},
      {"hit_list_difference_count", j_number(static_cast<double>(hit_list_differences.size()))},
      {"input_data_match", j_bool(input_match)},
      {"input_difference_path", j_string(input_difference_path)},
      {"first_difference", has_first ? first_difference : json::Value()},
      {"differences", j_array(std::move(differences))},
      {"hit_list_differences", j_array(std::move(hit_list_differences))},
      {"status", j_string(status)},
  });

  return {std::move(report), exit_code};
}

}  // namespace nightpatrol
