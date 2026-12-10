#include "nightpatrol/query.hpp"

#include <algorithm>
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

json::Value location_value(const ViewSpec& view) {
  return j_object({
      {"entry_index", j_number(static_cast<double>(view.entry_index))},
      {"entry_position", j_number(static_cast<double>(view.entry_index + 1))},
      {"byte_offset", j_number(static_cast<double>(view.expression_offset))},
      {"line", j_number(static_cast<double>(view.expression_line))},
      {"column", j_number(static_cast<double>(view.expression_column))},
  });
}

double atom_actual(const Atom& atom, const TargetRecord& target) {
  switch (atom.field) {
    case FieldKind::Brightness: return target.brightness;
    case FieldKind::Azimuth: return target.azimuth;
    case FieldKind::Altitude: return target.altitude;
    case FieldKind::Time: return target.time_minute;
    case FieldKind::Marker:
      return atom.mask != 0 ? static_cast<double>(target.marker & atom.mask)
                            : static_cast<double>(target.marker);
  }
  return 0.0;
}

json::Value evidence_for_target(const Expression& expression, const TargetRecord& target) {
  std::vector<json::Value> evidence;
  evidence.reserve(expression.atoms.size());
  for (std::size_t i = 0; i < expression.atoms.size(); ++i) {
    const Atom& atom = expression.atoms[i];
    std::vector<std::pair<std::string, json::Value>> members = {
        {"atom_index", j_number(static_cast<double>(i))},
        {"source", j_string(atom.source)},
        {"field", j_string(field_name(atom.field))},
        {"matched", j_bool(evaluate_atom(atom, target))},
        {"actual", j_number(atom_actual(atom, target))},
    };
    if (atom.kind == AtomKind::Comparison) {
      members.emplace_back("operator", j_string(compare_operator_symbol(atom.op)));
      members.emplace_back("expected", j_number(atom.value));
      if (atom.mask != 0) members.emplace_back("marker_mask", j_number(static_cast<double>(atom.mask)));
    } else if (atom.kind == AtomKind::Interval) {
      members.emplace_back("low", j_number(atom.low));
      members.emplace_back("high", j_number(atom.high));
      members.emplace_back("circular", j_bool(atom.circular));
    } else if (atom.kind == AtomKind::BitTest) {
      members.emplace_back("marker_mask", j_number(static_cast<double>(atom.mask)));
    }
    evidence.push_back(j_object(std::move(members)));
  }
  return j_array(std::move(evidence));
}

json::Value target_brief(const BatchInput& batch, std::size_t target_index, bool decision) {
  const TargetRecord& target = batch.targets[target_index];
  return j_object({
      {"target_index", j_number(static_cast<double>(target_index))},
      {"target_id", j_string(target.id)},
      {"decision", j_bool(decision)},
  });
}

json::Value target_with_evidence(const BatchInput& batch, const Expression& expression,
                                std::size_t target_index, bool decision) {
  const TargetRecord& target = batch.targets[target_index];
  return j_object({
      {"target_index", j_number(static_cast<double>(target_index))},
      {"target_id", j_string(target.id)},
      {"decision", j_bool(decision)},
      {"evidence", evidence_for_target(expression, target)},
  });
}

}  // namespace

std::size_t find_view_selector(const BatchInput& batch, const std::string& selector) {
  for (std::size_t i = 0; i < batch.views.size(); ++i) {
    if (batch.views[i].id == selector) return i;
  }
  if (!selector.empty() && std::all_of(selector.begin(), selector.end(),
                                      [](char ch) { return ch >= '0' && ch <= '9'; })) {
    std::size_t index = static_cast<std::size_t>(std::stoull(selector));
    if (index < batch.views.size()) return index;
  }
  throw std::runtime_error("unknown view selector: " + selector);
}

std::size_t find_target_selector(const BatchInput& batch, const std::string& selector) {
  for (std::size_t i = 0; i < batch.targets.size(); ++i) {
    if (batch.targets[i].id == selector) return i;
  }
  if (!selector.empty() && std::all_of(selector.begin(), selector.end(),
                                      [](char ch) { return ch >= '0' && ch <= '9'; })) {
    std::size_t index = static_cast<std::size_t>(std::stoull(selector));
    if (index < batch.targets.size()) return index;
  }
  throw std::runtime_error("unknown target selector: " + selector);
}

json::Value build_view_query(const BatchInput& batch, const BatchResult& result,
                             std::size_t view_index, const std::string& target_selector,
                             bool include_all_targets) {
  const ViewSpec& view = batch.views[view_index];
  Expression expression = compile_expression(view.expression);
  if (!expression.valid) throw std::runtime_error("invalid view expression: " + expression.error);

  bool single_target = !target_selector.empty();
  std::size_t target_index = 0;
  if (single_target) target_index = find_target_selector(batch, target_selector);
  bool decision = false;
  if (single_target && batch.targets.size() > 0) {
    decision = result.matrix[view_index * batch.targets.size() + target_index] != 0;
  }

  std::vector<json::Value> hit_indices;
  std::vector<json::Value> hit_ids;
  std::vector<json::Value> hits;
  std::vector<json::Value> misses;
  std::vector<json::Value> all_targets;
  for (std::size_t i = 0; i < batch.targets.size(); ++i) {
    bool matched = result.matrix[view_index * batch.targets.size() + i] != 0;
    if (matched) {
      hit_indices.push_back(j_number(static_cast<double>(i)));
      hit_ids.push_back(j_string(batch.targets[i].id));
      hits.push_back(target_with_evidence(batch, expression, i, true));
    } else {
      misses.push_back(target_brief(batch, i, false));
      if (include_all_targets) all_targets.push_back(target_with_evidence(batch, expression, i, false));
    }
    if (matched && include_all_targets) {
      all_targets.push_back(target_with_evidence(batch, expression, i, true));
    }
  }

  std::vector<std::pair<std::string, json::Value>> members = {
      {"schema", j_string("nightpatrol-view-query/v1")},
      {"query_type", j_string(single_target ? "view-target" : "view")},
      {"batch_id", j_string(batch.batch_id)},
      {"view", j_object({
                   {"id", j_string(view.id)},
                   {"expression", j_string(view.expression)},
                   {"entry", location_value(view)},
                   {"atom_count", j_number(static_cast<double>(expression.atoms.size()))},
               })},
      {"hit_count", j_number(static_cast<double>(result.hit_counts[view_index]))},
      {"hit_target_indices", j_array(std::move(hit_indices))},
      {"hit_target_ids", j_array(std::move(hit_ids))},
      {"hits", j_array(std::move(hits))},
      {"miss_count", j_number(static_cast<double>(misses.size()))},
      {"misses", j_array(std::move(misses))},
      {"attribution_basis",
       j_string("The view decision is the compiled Boolean root over the listed leaf predicates; "
                "each hit entry contains the per-target leaf values and matched flags.")},
  };
  if (single_target) {
    members.emplace_back("target", target_with_evidence(batch, expression, target_index, decision));
  }
  if (include_all_targets) {
    members.emplace_back("targets", j_array(std::move(all_targets)));
  }
  return j_object(std::move(members));
}

json::Value build_target_query(const BatchInput& batch, const BatchResult& result,
                               std::size_t target_index, const std::string& view_selector) {
  const TargetRecord& target = batch.targets[target_index];
  std::vector<json::Value> results;
  std::vector<json::Value> attributed_views;
  std::vector<json::Value> view_values;

  std::size_t only_view = batch.views.size();
  if (!view_selector.empty()) only_view = find_view_selector(batch, view_selector);

  for (std::size_t v = 0; v < batch.views.size(); ++v) {
    bool decision = result.matrix[v * batch.targets.size() + target_index] != 0;
    results.push_back(j_bool(decision));
    if (decision) {
      attributed_views.push_back(j_object({
          {"view_index", j_number(static_cast<double>(v))},
          {"view_id", j_string(batch.views[v].id)},
      }));
    }
    if (only_view != batch.views.size() && v != only_view) continue;

    const ViewSpec& view = batch.views[v];
    Expression expression = compile_expression(view.expression);
    if (!expression.valid) throw std::runtime_error("invalid view expression: " + expression.error);
    view_values.push_back(j_object({
        {"view_index", j_number(static_cast<double>(v))},
        {"view_id", j_string(view.id)},
        {"expression", j_string(view.expression)},
        {"entry", location_value(view)},
        {"decision", j_bool(decision)},
        {"evidence", evidence_for_target(expression, target)},
    }));
  }

  return j_object({
      {"schema", j_string("nightpatrol-target-query/v1")},
      {"query_type", j_string("target")},
      {"batch_id", j_string(batch.batch_id)},
      {"target", j_object({
          {"target_index", j_number(static_cast<double>(target_index))},
          {"target_id", j_string(target.id)},
          {"brightness", j_number(target.brightness)},
          {"azimuth", j_number(target.azimuth)},
          {"altitude", j_number(target.altitude)},
          {"time_minute", j_number(target.time_minute)},
          {"marker", j_number(static_cast<double>(target.marker))},
      })},
      {"result_vector", j_array(std::move(results))},
      {"attributed_views", j_array(std::move(attributed_views))},
      {"views", j_array(std::move(view_values))},
  });
}

}  // namespace nightpatrol
