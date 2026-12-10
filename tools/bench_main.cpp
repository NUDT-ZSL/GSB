#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <numeric>
#include <random>
#include <sstream>
#include <string>
#include <vector>

#include "nightpatrol/evaluator.hpp"
#include "nightpatrol/json.hpp"
#include "nightpatrol/model.hpp"
#include "nightpatrol/runtime.hpp"

namespace {

using nightpatrol::json::Value;

Value j_string(std::string value) {
  Value result;
  result.type = nightpatrol::json::Type::String;
  result.string = std::move(value);
  return result;
}

Value j_number(double value) {
  Value result;
  result.type = nightpatrol::json::Type::Number;
  result.number = value;
  return result;
}

Value j_bool(bool value) {
  Value result;
  result.type = nightpatrol::json::Type::Boolean;
  result.boolean = value;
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

std::string clock_minutes(double minute_value) {
  int minutes = static_cast<int>(std::lround(minute_value)) % 1440;
  int hour = minutes / 60;
  int minute = minutes % 60;
  std::ostringstream output;
  output << (hour < 10 ? "0" : "") << hour << ':' << (minute < 10 ? "0" : "") << minute;
  return output.str();
}

void append_atom(std::string& expression, std::mt19937_64& rng, int category) {
  std::uniform_int_distribution<int> integer(0, 1000000);
  switch (category % 5) {
    case 0:
      expression += "brightness >= ";
      expression += std::to_string(60 + integer(rng) % 100);
      break;
    case 1: {
      int start = integer(rng) % 360;
      int length = 60 + integer(rng) % 240;
      int end = (start + length) % 360;
      expression += "azimuth BETWEEN ";
      expression += std::to_string(start);
      expression += " AND ";
      expression += std::to_string(end);
      break;
    }
    case 2: {
      int low = integer(rng) % 60;
      int high = low + 20 + integer(rng) % 80;
      expression += "altitude BETWEEN ";
      expression += std::to_string(low);
      expression += " AND ";
      expression += std::to_string(high);
      break;
    }
    case 3: {
      int start = integer(rng) % 1440;
      int length = 30 + integer(rng) % 300;
      int end = (start + length) % 1440;
      expression += "time BETWEEN \"";
      expression += clock_minutes(start);
      expression += "\" AND \"";
      expression += clock_minutes(end);
      expression += "\"";
      break;
    }
    default: {
      unsigned mask = 1u << (integer(rng) % 4);
      expression += "(marker & ";
      expression += std::to_string(mask);
      expression += ") != 0";
      break;
    }
  }
}

void append_random_expression(std::string& expression, std::mt19937_64& rng, int depth) {
  std::uniform_int_distribution<int> choice(0, 9);
  int kind = choice(rng);
  if (depth <= 0 || kind < 4) {
    append_atom(expression, rng, choice(rng));
    return;
  }
  if (kind < 6) {
    expression += "(NOT ";
    append_random_expression(expression, rng, depth - 1);
    expression.push_back(')');
    return;
  }
  int operator_style = choice(rng) % 3;
  bool conjunction = (kind % 2 == 0);
  const char* operator_text;
  if (operator_style == 0) operator_text = conjunction ? " AND " : " OR ";
  else if (operator_style == 1) operator_text = conjunction ? " && " : " || ";
  else operator_text = conjunction ? " 与 " : " 或 ";
  expression.push_back('(');
  append_random_expression(expression, rng, depth - 1);
  expression += operator_text;
  append_random_expression(expression, rng, depth - 1);
  expression.push_back(')');
}

void append_dense_expression(std::string& expression, std::mt19937_64& rng) {
  std::uniform_int_distribution<int> angle(0, 359);
  std::uniform_int_distribution<int> length(330, 350);
  int start = angle(rng);
  int span = length(rng);
  int end = (start + span) % 360;
  std::string first = "((brightness >= 70) AND (altitude BETWEEN 0 AND 120)) AND "
                      "(time BETWEEN \"20:00\" AND \"05:00\")";
  std::string with_marker = "((" + first + ") AND (marker & 1))";
  expression += "((" + with_marker + ") AND (azimuth BETWEEN ";
  expression += std::to_string(start);
  expression += " AND ";
  expression += std::to_string(end);
  expression += "))";
}

void generate_batch(nightpatrol::BatchInput& batch, std::size_t target_count,
                    std::size_t view_count, std::uint64_t seed, bool dense, int depth) {
  std::mt19937_64 rng(seed);
  std::uniform_real_distribution<double> unit(0.0, 1.0);
  std::uniform_int_distribution<int> integer(0, 1000000);
  batch.targets.resize(target_count);
  for (std::size_t i = 0; i < target_count; ++i) {
    auto& target = batch.targets[i];
    if (dense) {
      target.brightness = 100.0 + static_cast<double>(integer(rng) % 51);
      target.azimuth = unit(rng) * 360.0;
      target.altitude = 10.0 + static_cast<double>(integer(rng) % 101);
      if (integer(rng) % 2 == 0) target.time_minute = 1200.0 + integer(rng) % 240;
      else target.time_minute = static_cast<double>(integer(rng) % 301);
      target.marker = 1u | static_cast<std::uint32_t>(integer(rng) & 14);
    } else {
      target.brightness = unit(rng) * 200.0;
      target.azimuth = unit(rng) * 360.0;
      target.altitude = unit(rng) * 120.0;
      target.time_minute = unit(rng) * 1440.0;
      target.marker = static_cast<std::uint32_t>(integer(rng) & 15);
    }
  }

  batch.views.resize(view_count);
  for (std::size_t v = 0; v < view_count; ++v) {
    auto& view = batch.views[v];
    view.entry_index = v;
    if (view.id.empty()) view.id = "V-" + std::to_string(v);
    view.expression.clear();
    if (dense) append_dense_expression(view.expression, rng);
    else append_random_expression(view.expression, rng, depth);
  }
}

struct BenchConfig {
  std::string mode = "generated";
  std::string input;
  std::string output;
  std::string profile = "perf";
  std::size_t batches = 4000;
  std::size_t warmup = 64;
  std::size_t targets = 2048;
  std::size_t views = 64;
  int depth = 5;
  std::uint64_t seed = 20261211;
  bool dense = false;
};

BenchConfig parse_config(int argc, char** argv) {
  BenchConfig config;
  for (int i = 1; i < argc; ++i) {
    std::string argument = argv[i];
    auto value = [&]() -> std::string {
      if (i + 1 >= argc) throw std::runtime_error("missing value for " + argument);
      return argv[++i];
    };
    if (argument == "--mode") config.mode = value();
    else if (argument == "--input") config.input = value();
    else if (argument == "--out") config.output = value();
    else if (argument == "--profile") config.profile = value();
    else if (argument == "--batches") config.batches = static_cast<std::size_t>(std::stoull(value()));
    else if (argument == "--warmup") config.warmup = static_cast<std::size_t>(std::stoull(value()));
    else if (argument == "--targets") config.targets = static_cast<std::size_t>(std::stoull(value()));
    else if (argument == "--views") config.views = static_cast<std::size_t>(std::stoull(value()));
    else if (argument == "--depth") config.depth = std::stoi(value());
    else if (argument == "--seed") config.seed = std::stoull(value());
    else if (argument == "--dense") config.dense = true;
    else if (argument == "--help" || argument == "-h") {
      std::cout << "nightpatrol_bench [--mode generated|file] [--batches N] [--warmup N] "
                   "[--targets N] [--views N] [--profile perf|dense|scale4x] [--out report.json]\n";
      std::exit(0);
    } else {
      throw std::runtime_error("unknown bench argument: " + argument);
    }
  }
  if (config.profile == "dense") {
    config.targets = 2048;
    config.views = 24;
    config.dense = true;
  } else if (config.profile == "scale4x") {
    config.targets = 4096;
    config.views = 64;
    config.dense = false;
  }
  return config;
}

}  // namespace

int main(int argc, char** argv) {
  try {
    BenchConfig config = parse_config(argc, argv);
    nightpatrol::BatchInput batch;
    if (config.mode == "file") {
      if (config.input.empty()) throw std::runtime_error("file bench requires --input");
      batch = nightpatrol::load_batch_json(config.input);
      config.targets = batch.targets.size();
      config.views = batch.views.size();
    }

    nightpatrol::BatchEvaluator evaluator;
    nightpatrol::BatchResult result;
    std::vector<double> samples_ms;
    samples_ms.reserve(config.batches);
    std::uint64_t total_ns = 0;
    std::uint64_t total_cells = 0;
    std::uint64_t total_atom_conditions = 0;
    std::uint64_t total_hits = 0;
    std::uint64_t checksum = 0;

    auto run_once = [&](bool timed) {
      if (config.mode == "generated") {
        std::uint64_t batch_seed = config.seed + static_cast<std::uint64_t>(samples_ms.size());
        generate_batch(batch, config.targets, config.views, batch_seed, config.dense, config.depth);
      }
      auto started = std::chrono::steady_clock::now();
      evaluator.evaluate(batch, result);
      auto finished = std::chrono::steady_clock::now();
      std::uint64_t elapsed_ns = static_cast<std::uint64_t>(
          std::chrono::duration_cast<std::chrono::nanoseconds>(finished - started).count());
      if (timed) {
        samples_ms.push_back(static_cast<double>(elapsed_ns) / 1'000'000.0);
        total_ns += elapsed_ns;
        total_cells += result.cell_evaluations;
        total_atom_conditions += result.atom_condition_evaluations;
        for (std::size_t count : result.hit_counts) total_hits += count;
        for (std::uint8_t value : result.matrix) {
          checksum = checksum * 1000003ULL + value + 17ULL;
        }
      }
    };

    for (std::size_t i = 0; i < config.warmup; ++i) run_once(false);
    for (std::size_t i = 0; i < config.batches; ++i) run_once(true);

    std::vector<double> sorted = samples_ms;
    std::sort(sorted.begin(), sorted.end());
    auto percentile_value = [&](double percentile) {
      std::size_t index = nightpatrol::percentile_nearest_rank(samples_ms, percentile);
      return samples_ms.empty() ? 0.0 : samples_ms[index];
    };
    double minimum = sorted.empty() ? 0.0 : sorted.front();
    double maximum = sorted.empty() ? 0.0 : sorted.back();
    double median = nightpatrol::median_value(samples_ms);
    double mean = samples_ms.empty() ? 0.0
                                      : std::accumulate(samples_ms.begin(), samples_ms.end(), 0.0) /
                                            static_cast<double>(samples_ms.size());
    double p99 = percentile_value(0.99);
    double seconds = static_cast<double>(total_ns) / 1'000'000'000.0;
    double cell_throughput = seconds > 0 ? static_cast<double>(total_cells) / seconds : 0.0;
    double condition_throughput =
        seconds > 0 ? static_cast<double>(total_atom_conditions) / seconds : 0.0;
    double max_median_ratio = median > 0 ? maximum / median : 0.0;
    double hit_ratio = total_cells ? static_cast<double>(total_hits) / static_cast<double>(total_cells) : 0.0;
    std::uint64_t peak_rss_kib = nightpatrol::read_peak_rss_kib();

    std::vector<Value> sample_values;
    sample_values.reserve(samples_ms.size());
    for (double sample : samples_ms) sample_values.push_back(j_number(sample));

    Value report = j_object({
        {"schema", j_string("nightpatrol-bench-report/v1")},
        {"profile", j_string(config.profile)},
        {"mode", j_string(config.mode)},
        {"batches", j_number(static_cast<double>(config.batches))},
        {"warmup", j_number(static_cast<double>(config.warmup))},
        {"targets_per_batch", j_number(static_cast<double>(config.targets))},
        {"views_per_batch", j_number(static_cast<double>(config.views))},
        {"dense", j_bool(config.dense)},
        {"samples_ms", j_array(std::move(sample_values))},
        {"latency_ms", j_object({
                            {"min", j_number(minimum)},
                            {"mean", j_number(mean)},
                            {"median", j_number(median)},
                            {"p99", j_number(p99)},
                            {"max", j_number(maximum)},
                            {"max_over_median", j_number(max_median_ratio)},
                        })},
        {"counts", j_object({
                       {"target_view_cells", j_number(static_cast<double>(total_cells))},
                       {"atom_condition_evaluations", j_number(static_cast<double>(total_atom_conditions))},
                       {"hit_cells", j_number(static_cast<double>(total_hits))},
                       {"hit_ratio", j_number(hit_ratio)},
                       {"evaluation_seconds", j_number(seconds)},
                   })},
        {"throughput_per_second", j_object({
                                       {"target_view_cells", j_number(cell_throughput)},
                                       {"atom_conditions", j_number(condition_throughput)},
                                   })},
        {"peak_rss_kib", j_number(static_cast<double>(peak_rss_kib))},
        {"peak_rss_mib", j_number(static_cast<double>(peak_rss_kib) / 1024.0)},
        {"checksum", j_number(static_cast<double>(checksum))},
    });

    std::string text = nightpatrol::json::dump(report, 2);
    if (config.output.empty()) std::cout << text;
    else {
      std::ofstream output(config.output, std::ios::binary | std::ios::trunc);
      if (!output) throw std::runtime_error("cannot write bench report: " + config.output);
      output << text;
    }
    std::cout << "bench profile=" << config.profile << " batches=" << config.batches
              << " T=" << config.targets << " V=" << config.views
              << " mean_ms=" << mean << " p99_ms=" << p99 << " max_ms=" << maximum
              << " max/median=" << max_median_ratio
              << " cell/s=" << cell_throughput << " atom_cond/s=" << condition_throughput
              << " rss_mib=" << peak_rss_kib / 1024.0 << " hit_ratio=" << hit_ratio << '\n';
    return 0;
  } catch (const std::exception& error) {
    std::cerr << "nightpatrol_bench error: " << error.what() << '\n';
    return 2;
  }
}
