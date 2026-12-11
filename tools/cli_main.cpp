#include "nightwatch/archive.hpp"

#include <cstdlib>
#include <exception>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>

namespace {

struct Options {
  std::string command;
  std::string input;
  std::string spec;
  std::string output;
  std::string summary_out;
  std::string diff_out;
  std::string expected;
  std::string actual;
  std::string engine = "fast";
  std::size_t chunk_size = 1u << 20;
  bool quiet = false;
};

std::size_t parse_size(const std::string& text, const std::string& option) {
  try {
    std::size_t consumed = 0;
    const unsigned long long value = std::stoull(text, &consumed, 10);
    if (consumed != text.size() || value == 0) throw std::invalid_argument("bad");
    return static_cast<std::size_t>(value);
  } catch (const std::exception&) {
    throw std::runtime_error("invalid value for " + option + ": " + text);
  }
}

Options parse_options(int argc, char** argv) {
  if (argc < 2) throw std::runtime_error("missing command");
  Options options;
  options.command = argv[1];
  for (int i = 2; i < argc; ++i) {
    const std::string argument = argv[i];
    auto value = [&]() -> std::string {
      if (i + 1 >= argc) {
        throw std::runtime_error("missing value for " + argument);
      }
      return argv[++i];
    };
    if (argument == "--input" || argument == "-i") {
      options.input = value();
    } else if (argument == "--spec" || argument == "-s") {
      options.spec = value();
    } else if (argument == "--output" || argument == "-o") {
      options.output = value();
    } else if (argument == "--summary-out") {
      options.summary_out = value();
    } else if (argument == "--diff-out") {
      options.diff_out = value();
    } else if (argument == "--expected") {
      options.expected = value();
    } else if (argument == "--actual") {
      options.actual = value();
    } else if (argument == "--engine") {
      options.engine = value();
    } else if (argument == "--chunk-size") {
      options.chunk_size = parse_size(value(), argument);
    } else if (argument == "--quiet" || argument == "-q") {
      options.quiet = true;
    } else if (argument == "--help" || argument == "-h") {
      options.command = "help";
    } else {
      throw std::runtime_error("unknown argument: " + argument);
    }
  }
  return options;
}

void print_help() {
  std::cout
      << "nightarchive - deterministic fixed-width decimal archive rewriter\n\n"
      << "Usage:\n"
      << "  nightarchive process --spec FILE --input FILE --output FILE\n"
      << "      [--summary-out FILE] [--engine fast|reference] [--chunk-size N]\n"
      << "  nightarchive reference --spec FILE --input FILE --output FILE\n"
      << "  nightarchive reconcile --spec FILE --expected FILE --actual FILE\n"
      << "      --diff-out FILE [--summary-out FILE] [--chunk-size N]\n"
      << "  nightarchive validate-spec --spec FILE\n"
      << "  nightarchive version\n\n"
      << "Exit codes:\n"
      << "  0 success / byte-identical reconcile\n"
      << "  2 usage, spec, input or output error\n"
      << "  3 reconcile found field differences\n";
}

int run_process(Options options) {
  if (options.command == "reference") options.engine = "reference";
  nightwatch::ProcessOptions process;
  process.input_path = options.input;
  process.spec_path = options.spec;
  process.output_path = options.output;
  process.summary_path = options.summary_out;
  process.engine = options.engine;
  process.chunk_size = options.chunk_size;
  const nightwatch::ProcessResult result = nightwatch::process_file(process);
  if (!options.quiet) {
    std::cout << "processed lines=" << result.lines << " views=" << result.views
              << " fields=" << result.fields << " input_sha256="
              << result.input_sha256 << " output_sha256=" << result.output_sha256
              << " elapsed_ns=" << result.elapsed_ns
              << " peak_rss_kib=" << result.peak_rss_kib << '\n';
  }
  return 0;
}

int run_reconcile(const Options& options) {
  if (options.diff_out.empty()) {
    throw std::runtime_error("reconcile requires --diff-out");
  }
  const nightwatch::FormatSpec spec = nightwatch::load_spec(options.spec);
  const nightwatch::ReconcileResult result = nightwatch::reconcile_files(
      spec, options.expected, options.actual, options.diff_out,
      options.summary_out, options.chunk_size);
  if (!options.quiet) {
    std::cout << "reconciled lines=" << result.lines
              << " compared_fields=" << result.compared_fields
              << " differences=" << result.differences << '\n';
  }
  return result.differences == 0 ? 0 : 3;
}

int run_validate_spec(const Options& options) {
  const nightwatch::FormatSpec spec = nightwatch::load_spec(options.spec);
  std::cout << "valid spec_id=" << spec.spec_id
            << " platform_version=\"" << spec.platform_version
            << "\" line_width=" << spec.line_width
            << " fields=" << spec.fields.size()
            << " grades=" << spec.grades.size()
            << " spec_sha256=" << spec.source_sha256 << '\n';
  return 0;
}

}  // namespace

int main(int argc, char** argv) {
  try {
    Options options = parse_options(argc, argv);
    if (options.command == "help" || options.command == "--help" ||
        options.command == "-h") {
      print_help();
      return 0;
    }
    if (options.command == "version") {
      std::cout << nightwatch::kEngineVersion << " reader="
                << nightwatch::kReaderVersion << '\n';
      return 0;
    }
    if (options.command == "process" || options.command == "reference") {
      return run_process(std::move(options));
    }
    if (options.command == "reconcile") return run_reconcile(options);
    if (options.command == "validate-spec") return run_validate_spec(options);
    throw std::runtime_error("unknown command: " + options.command);
  } catch (const std::exception& error) {
    std::cerr << "nightarchive: " << error.what() << '\n';
    return 2;
  }
}
