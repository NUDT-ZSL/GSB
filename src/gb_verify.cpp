#include <filesystem>
#include <fstream>
#include <cstdlib>
#include <iostream>
#include <string>
#include <string_view>
#include <vector>

namespace {

struct Options {
  std::string expected;
  std::string actual;
  bool quiet = false;
};

void printUsage(std::FILE* stream) {
  std::fprintf(stream,
               "Usage: gb_verify --expected DIR --actual DIR [--quiet]\n"
               "Compares the five reference tables byte-for-byte and reports\n"
               "the number of differing rows in each table.\n");
}

bool parseOptions(int argc, char** argv, Options& options, std::string& error) {
  bool expected_used = false;
  bool actual_used = false;
  for (int i = 1; i < argc; ++i) {
    const std::string_view arg(argv[i]);
    if (arg == "--help" || arg == "-h") {
      printUsage(stdout);
      std::exit(0);
    }
    if (arg == "--quiet" || arg == "-q") {
      options.quiet = true;
      continue;
    }
    if (arg == "--expected" || arg == "-e") {
      if (++i >= argc) {
        error = "missing value after --expected";
        return false;
      }
      options.expected = argv[i];
      expected_used = true;
      continue;
    }
    if (arg == "--actual" || arg == "-a") {
      if (++i >= argc) {
        error = "missing value after --actual";
        return false;
      }
      options.actual = argv[i];
      actual_used = true;
      continue;
    }
    if (!arg.empty() && arg.front() == '-') {
      error = "unknown option: " + std::string(arg);
      return false;
    }
    if (!expected_used) {
      options.expected = arg;
      expected_used = true;
    } else if (!actual_used) {
      options.actual = arg;
      actual_used = true;
    } else {
      error = "too many positional arguments";
      return false;
    }
  }
  if (options.expected.empty() || options.actual.empty()) {
    error = "both --expected and --actual directories are required";
    return false;
  }
  return true;
}

std::uint64_t compareFile(const std::filesystem::path& expected_path,
                          const std::filesystem::path& actual_path,
                          bool& open_error) {
  std::ifstream expected(expected_path, std::ios::binary);
  std::ifstream actual(actual_path, std::ios::binary);
  if (!expected || !actual) {
    open_error = true;
    return 0;
  }
  std::string expected_line;
  std::string actual_line;
  std::uint64_t differences = 0;
  for (;;) {
    const bool has_expected =
        static_cast<bool>(std::getline(expected, expected_line));
    const bool has_actual =
        static_cast<bool>(std::getline(actual, actual_line));
    if (!has_expected && !has_actual) {
      break;
    }
    if (!has_expected || !has_actual || expected_line != actual_line) {
      ++differences;
    }
  }
  return differences;
}

}  // namespace

int main(int argc, char** argv) {
  Options options;
  std::string error;
  if (!parseOptions(argc, argv, options, error)) {
    std::fprintf(stderr, "gb_verify: %s\n", error.c_str());
    printUsage(stderr);
    return 2;
  }

  const std::vector<std::string> table_names = {
      "values.tsv", "failures.tsv", "frames.tsv", "batches.tsv",
      "origins.tsv"};
  std::uint64_t total = 0;
  bool any_open_error = false;
  for (const auto& name : table_names) {
    const auto expected_path =
        std::filesystem::path(options.expected) / name;
    const auto actual_path = std::filesystem::path(options.actual) / name;
    bool open_error = false;
    const std::uint64_t differences =
        compareFile(expected_path, actual_path, open_error);
    if (open_error) {
      std::fprintf(stderr, "gb_verify: cannot open %s or %s\n",
                   expected_path.string().c_str(),
                   actual_path.string().c_str());
      any_open_error = true;
    }
    total += differences;
    if (!options.quiet) {
      std::printf("%s_diff=%llu\n", name.c_str(),
                  static_cast<unsigned long long>(differences));
    }
  }
  if (!options.quiet) {
    std::printf("total_diff=%llu\n",
                static_cast<unsigned long long>(total));
  }
  if (any_open_error || total != 0) {
    return 1;
  }
  return 0;
}
