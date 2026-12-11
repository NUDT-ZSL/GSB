#include "nightwatch/archive.hpp"

#include <exception>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>

namespace {

struct Options {
  std::string spec;
  std::string input;
  std::string out;
  std::size_t warmup = 2048;
  std::size_t repeats = 3;
  std::size_t chunk_size = 1u << 20;
};

std::size_t parse_size(const std::string& text, const std::string& option) {
  try {
    std::size_t consumed = 0;
    const unsigned long long value = std::stoull(text, &consumed, 10);
    if (consumed != text.size()) throw std::invalid_argument("bad");
    return static_cast<std::size_t>(value);
  } catch (const std::exception&) {
    throw std::runtime_error("invalid value for " + option + ": " + text);
  }
}

Options parse_options(int argc, char** argv) {
  Options options;
  for (int i = 1; i < argc; ++i) {
    const std::string argument = argv[i];
    auto value = [&]() -> std::string {
      if (i + 1 >= argc) throw std::runtime_error("missing value for " + argument);
      return argv[++i];
    };
    if (argument == "--spec") {
      options.spec = value();
    } else if (argument == "--input") {
      options.input = value();
    } else if (argument == "--out") {
      options.out = value();
    } else if (argument == "--warmup") {
      options.warmup = parse_size(value(), argument);
    } else if (argument == "--repeats") {
      options.repeats = parse_size(value(), argument);
    } else if (argument == "--chunk-size") {
      options.chunk_size = parse_size(value(), argument);
    } else if (argument == "--help" || argument == "-h") {
      std::cout << "nightarchive_bench --spec FILE --input FILE [--out FILE]\n"
                   "  [--warmup N] [--repeats N] [--chunk-size N]\n";
      std::exit(0);
    } else {
      throw std::runtime_error("unknown argument: " + argument);
    }
  }
  if (options.spec.empty() || options.input.empty()) {
    throw std::runtime_error("bench requires --spec and --input");
  }
  return options;
}

}  // namespace

int main(int argc, char** argv) {
  try {
    const Options options = parse_options(argc, argv);
    nightwatch::BenchOptions bench;
    bench.spec_path = options.spec;
    bench.input_path = options.input;
    bench.warmup_lines = options.warmup;
    bench.repeats = options.repeats;
    bench.chunk_size = options.chunk_size;
    const nightwatch::BenchReport report = nightwatch::run_bench(bench);
    const nightwatch::FormatSpec spec = nightwatch::load_spec(options.spec);
    const std::string json = nightwatch::bench_report_json(report, spec);
    if (options.out.empty() || options.out == "-") {
      std::cout << json;
    } else {
      std::ofstream output(options.out, std::ios::binary | std::ios::trunc);
      if (!output) throw std::runtime_error("cannot write bench report");
      output << json;
      if (!output) throw std::runtime_error("failed writing bench report");
    }
    return report.median.output_match ? 0 : 3;
  } catch (const std::exception& error) {
    std::cerr << "nightarchive_bench: " << error.what() << '\n';
    return 2;
  }
}
