#include <chrono>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

#include "nightpatrol/evaluator.hpp"
#include "nightpatrol/json.hpp"
#include "nightpatrol/model.hpp"
#include "nightpatrol/query.hpp"
#include "nightpatrol/reconcile.hpp"
#include "nightpatrol/runtime.hpp"

namespace {

using nightpatrol::json::Value;

Value j_string(std::string value) {
  Value result;
  result.type = nightpatrol::json::Type::String;
  result.string = std::move(value);
  return result;
}

Value j_bool(bool value) {
  Value result;
  result.type = nightpatrol::json::Type::Boolean;
  result.boolean = value;
  return result;
}

Value j_number(double value) {
  Value result;
  result.type = nightpatrol::json::Type::Number;
  result.number = value;
  return result;
}

Value j_object(std::vector<std::pair<std::string, Value>> members) {
  Value result;
  result.type = nightpatrol::json::Type::Object;
  result.object = std::move(members);
  return result;
}

Value j_array(std::vector<Value> items) {
  Value result;
  result.type = nightpatrol::json::Type::Array;
  result.array = std::move(items);
  return result;
}

struct Options {
  std::string input;
  std::string output;
  std::string summary_out;
  std::string main_path;
  std::string reference;
  std::string diff_out;
  std::string view;
  std::string target;
  bool all_targets = false;
};

Options parse_options(int argc, char** argv) {
  Options options;
  for (int i = 2; i < argc; ++i) {
    std::string argument = argv[i];
    auto need_value = [&]() -> std::string {
      if (i + 1 >= argc) throw std::runtime_error("missing value for " + argument);
      return argv[++i];
    };
    if (argument == "--input") options.input = need_value();
    else if (argument == "--output") options.output = need_value();
    else if (argument == "--summary-out") options.summary_out = need_value();
    else if (argument == "--main") options.main_path = need_value();
    else if (argument == "--reference") options.reference = need_value();
    else if (argument == "--diff-out" || argument == "--report-out") options.diff_out = need_value();
    else if (argument == "--view") options.view = need_value();
    else if (argument == "--target") options.target = need_value();
    else if (argument == "--all-targets") options.all_targets = true;
    else if (argument == "--help" || argument == "-h") {
      std::cout <<
          "Usage:\n"
          "  nightpatrol evaluate --input batch.json [--output result.json] [--summary-out summary.json]\n"
          "  nightpatrol query-view --input batch.json --view <id|index> [--target <id|index>] [--all-targets] [--output query.json]\n"
          "  nightpatrol query-target --input batch.json --target <id|index> [--view <id|index>] [--output query.json]\n"
          "  nightpatrol reconcile --main batch.json --reference reference.json --diff-out diff.json\n";
      std::exit(0);
    } else {
      throw std::runtime_error("unknown argument: " + argument);
    }
  }
  return options;
}

void write_output(const std::string& path, const Value& value) {
  std::string text = nightpatrol::json::dump(value, 2);
  if (path.empty() || path == "-") {
    std::cout << text;
    return;
  }
  std::ofstream output(path, std::ios::binary | std::ios::trunc);
  if (!output) throw std::runtime_error("cannot write output file: " + path);
  output << text;
  if (!output) throw std::runtime_error("failed writing output file: " + path);
}

void write_result_json(const std::string& path, const nightpatrol::BatchInput& batch,
                       const nightpatrol::BatchResult& result, std::uint64_t elapsed_ns) {
  std::ofstream file;
  std::ostream* output = &std::cout;
  if (!path.empty() && path != "-") {
    file.open(path, std::ios::binary | std::ios::trunc);
    if (!file) throw std::runtime_error("cannot write output file: " + path);
    output = &file;
  }
  std::ostream& os = *output;
  using nightpatrol::json::escape_string;

  os << "{\n"
     << "  \"schema\": \"nightpatrol-result/v1\",\n"
     << "  \"batch_id\": \"" << escape_string(batch.batch_id) << "\",\n"
     << "  \"source_path\": \"" << escape_string(batch.source_path) << "\",\n"
     << "  \"target_count\": " << batch.targets.size() << ",\n"
     << "  \"view_count\": " << batch.views.size() << ",\n";

  os << "  \"targets\": [\n";
  for (std::size_t target_index = 0; target_index < batch.targets.size(); ++target_index) {
    os << "    {\"target_index\": " << target_index
       << ", \"target_id\": \"" << escape_string(batch.targets[target_index].id)
       << "\", \"results\": [";
    for (std::size_t view_index = 0; view_index < batch.views.size(); ++view_index) {
      if (view_index) os << ", ";
      os << (result.matrix[view_index * batch.targets.size() + target_index] ? "true" : "false");
    }
    os << "]}";
    if (target_index + 1 != batch.targets.size()) os << ',';
    os << '\n';
  }
  os << "  ],\n  \"views\": [\n";

  nightpatrol::BatchEvaluator collector;
  std::uint64_t hit_cells = 0;
  for (std::size_t view_index = 0; view_index < batch.views.size(); ++view_index) {
    const nightpatrol::ViewSpec& view = batch.views[view_index];
    std::vector<std::uint32_t> hits = collector.collect_hit_indices(result, view_index);
    hit_cells += static_cast<std::uint64_t>(hits.size());
    os << "    {\"view_index\": " << view_index
       << ", \"entry_position\": " << view_index + 1
       << ", \"view_id\": \"" << escape_string(view.id) << "\""
       << ", \"expression\": \"" << escape_string(view.expression) << "\""
       << ", \"entry\": {\"entry_index\": " << view.entry_index
       << ", \"entry_position\": " << view.entry_index + 1
       << ", \"byte_offset\": " << view.expression_offset
       << ", \"line\": " << view.expression_line
       << ", \"column\": " << view.expression_column << "}"
       << ", \"hit_count\": " << hits.size()
       << ", \"hit_target_indices\": [";
    for (std::size_t i = 0; i < hits.size(); ++i) {
      if (i) os << ", ";
      os << hits[i];
    }
    os << "], \"hit_target_ids\": [";
    for (std::size_t i = 0; i < hits.size(); ++i) {
      if (i) os << ", ";
      os << '"' << escape_string(batch.targets[hits[i]].id) << '"';
    }
    os << "]}";
    if (view_index + 1 != batch.views.size()) os << ',';
    os << '\n';
  }
  os << "  ],\n"
     << "  \"elapsed_ns\": " << elapsed_ns << ",\n"
     << "  \"elapsed_ms\": " << static_cast<double>(elapsed_ns) / 1'000'000.0 << ",\n"
     << "  \"peak_rss_kib\": " << nightpatrol::read_peak_rss_kib() << ",\n"
     << "  \"cell_evaluations\": " << result.cell_evaluations << ",\n"
     << "  \"atom_condition_evaluations\": " << result.atom_condition_evaluations << ",\n"
     << "  \"hit_cells\": " << hit_cells << "\n"
     << "}\n";
  if (file.is_open()) file.close();
  if (!os) throw std::runtime_error("failed writing result JSON: " + path);
}

Value location_json(const nightpatrol::ViewSpec& view) {
  return j_object({
      {"entry_index", j_number(static_cast<double>(view.entry_index))},
      {"entry_position", j_number(static_cast<double>(view.entry_index + 1))},
      {"byte_offset", j_number(static_cast<double>(view.expression_offset))},
      {"line", j_number(static_cast<double>(view.expression_line))},
      {"column", j_number(static_cast<double>(view.expression_column))},
  });
}

[[maybe_unused]] Value result_to_json(const nightpatrol::BatchInput& batch,
                                      const nightpatrol::BatchResult& result,
                                      std::uint64_t elapsed_ns) {
  std::vector<Value> target_values;
  target_values.reserve(batch.targets.size());
  for (std::size_t i = 0; i < batch.targets.size(); ++i) {
    std::vector<Value> results;
    results.reserve(batch.views.size());
    for (std::size_t v = 0; v < batch.views.size(); ++v) {
      results.push_back(j_bool(result.matrix[v * batch.targets.size() + i] != 0));
    }
    target_values.push_back(j_object({
        {"target_index", j_number(static_cast<double>(i))},
        {"target_id", j_string(batch.targets[i].id)},
        {"results", j_array(std::move(results))},
    }));
  }

  nightpatrol::BatchEvaluator evaluator;
  std::vector<Value> view_values;
  view_values.reserve(batch.views.size());
  std::uint64_t hit_cells = 0;
  for (std::size_t v = 0; v < batch.views.size(); ++v) {
    std::vector<std::uint32_t> hits = evaluator.collect_hit_indices(result, v);
    hit_cells += static_cast<std::uint64_t>(hits.size());
    std::vector<Value> indices;
    std::vector<Value> ids;
    indices.reserve(hits.size());
    ids.reserve(hits.size());
    for (std::uint32_t index : hits) {
      indices.push_back(j_number(static_cast<double>(index)));
      ids.push_back(j_string(batch.targets[index].id));
    }
    const nightpatrol::ViewSpec& view = batch.views[v];
    view_values.push_back(j_object({
        {"view_index", j_number(static_cast<double>(v))},
        {"entry_position", j_number(static_cast<double>(v + 1))},
        {"view_id", j_string(view.id)},
        {"expression", j_string(view.expression)},
        {"entry", location_json(view)},
        {"hit_count", j_number(static_cast<double>(hits.size()))},
        {"hit_target_indices", j_array(std::move(indices))},
        {"hit_target_ids", j_array(std::move(ids))},
    }));
  }

  return j_object({
      {"schema", j_string("nightpatrol-result/v1")},
      {"batch_id", j_string(batch.batch_id)},
      {"source_path", j_string(batch.source_path)},
      {"target_count", j_number(static_cast<double>(batch.targets.size()))},
      {"view_count", j_number(static_cast<double>(batch.views.size()))},
      {"elapsed_ns", j_number(static_cast<double>(elapsed_ns))},
      {"elapsed_ms", j_number(static_cast<double>(elapsed_ns) / 1'000'000.0)},
      {"peak_rss_kib", j_number(static_cast<double>(nightpatrol::read_peak_rss_kib()))},
      {"cell_evaluations", j_number(static_cast<double>(result.cell_evaluations))},
      {"atom_condition_evaluations", j_number(static_cast<double>(result.atom_condition_evaluations))},
      {"hit_cells", j_number(static_cast<double>(hit_cells))},
      {"targets", j_array(std::move(target_values))},
      {"views", j_array(std::move(view_values))},
  });
}

int run_evaluate(const Options& options) {
  if (options.input.empty()) throw std::runtime_error("evaluate requires --input");
  nightpatrol::BatchInput batch = nightpatrol::load_batch_json(options.input);
  nightpatrol::BatchEvaluator evaluator;
  nightpatrol::BatchResult result;
  auto started = std::chrono::steady_clock::now();
  evaluator.evaluate(batch, result);
  auto finished = std::chrono::steady_clock::now();
  std::uint64_t elapsed_ns =
      static_cast<std::uint64_t>(std::chrono::duration_cast<std::chrono::nanoseconds>(finished - started).count());

  write_result_json(options.output, batch, result, elapsed_ns);

  if (!options.summary_out.empty()) {
    Value summary = j_object({
        {"schema", j_string("nightpatrol-batch-summary/v1")},
        {"batch_id", j_string(batch.batch_id)},
        {"target_count", j_number(static_cast<double>(batch.targets.size()))},
        {"view_count", j_number(static_cast<double>(batch.views.size()))},
        {"elapsed_ns", j_number(static_cast<double>(elapsed_ns))},
        {"elapsed_ms", j_number(static_cast<double>(elapsed_ns) / 1'000'000.0)},
        {"peak_rss_kib", j_number(static_cast<double>(nightpatrol::read_peak_rss_kib()))},
        {"cell_evaluations", j_number(static_cast<double>(result.cell_evaluations))},
        {"atom_condition_evaluations", j_number(static_cast<double>(result.atom_condition_evaluations))},
    });
    write_output(options.summary_out, summary);
  }
  return 0;
}

int run_query_view(const Options& options) {
  if (options.input.empty() || options.view.empty()) {
    throw std::runtime_error("query-view requires --input and --view");
  }
  nightpatrol::BatchInput batch = nightpatrol::load_batch_json(options.input);
  nightpatrol::BatchEvaluator evaluator;
  nightpatrol::BatchResult result;
  evaluator.evaluate(batch, result);
  std::size_t view_index = nightpatrol::find_view_selector(batch, options.view);
  Value query = nightpatrol::build_view_query(batch, result, view_index, options.target,
                                              options.all_targets);
  write_output(options.output, query);
  return 0;
}

int run_query_target(const Options& options) {
  if (options.input.empty() || options.target.empty()) {
    throw std::runtime_error("query-target requires --input and --target");
  }
  nightpatrol::BatchInput batch = nightpatrol::load_batch_json(options.input);
  nightpatrol::BatchEvaluator evaluator;
  nightpatrol::BatchResult result;
  evaluator.evaluate(batch, result);
  std::size_t target_index = nightpatrol::find_target_selector(batch, options.target);
  Value query = nightpatrol::build_target_query(batch, result, target_index, options.view);
  write_output(options.output, query);
  return 0;
}

int run_reconcile(const Options& options) {
  if (options.main_path.empty() || options.reference.empty() || options.diff_out.empty()) {
    throw std::runtime_error("reconcile requires --main, --reference and --diff-out");
  }
  nightpatrol::BatchInput main_batch = nightpatrol::load_batch_json(options.main_path);
  Value main_json = nightpatrol::json::parse(nightpatrol::read_file_text(options.main_path));
  Value reference = nightpatrol::json::parse(nightpatrol::read_file_text(options.reference));
  nightpatrol::BatchEvaluator evaluator;
  nightpatrol::BatchResult actual;
  evaluator.evaluate(main_batch, actual);
  nightpatrol::ReconcileReport report =
      nightpatrol::build_reconcile_report(main_batch, actual, main_json, reference);
  write_output(options.diff_out, report.value);
  if (report.exit_code == 0) {
    std::cout << "reconcile: zero verdict differences\n";
  } else {
    std::cerr << "reconcile: status=" << report.value.find("status")->string
              << " differences=" << report.value.find("verdict_difference_count")->number << '\n';
  }
  return report.exit_code;
}

}  // namespace

int main(int argc, char** argv) {
  try {
    if (argc < 2) {
      std::cerr << "usage: nightpatrol <evaluate|query-view|query-target|reconcile> [options]\n";
      return 2;
    }
    std::string command = argv[1];
    Options options = parse_options(argc, argv);
    if (command == "evaluate") return run_evaluate(options);
    if (command == "query-view") return run_query_view(options);
    if (command == "query-target") return run_query_target(options);
    if (command == "reconcile") return run_reconcile(options);
    throw std::runtime_error("unknown command: " + command);
  } catch (const std::exception& error) {
    std::cerr << "nightpatrol error: " << error.what() << '\n';
    return 2;
  }
}
