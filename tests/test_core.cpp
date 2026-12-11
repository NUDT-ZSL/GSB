#include "nightwatch/archive.hpp"
#include "nightwatch/sha256.hpp"

#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

#include <unistd.h>

namespace {

void check(bool condition, const std::string& message) {
  if (!condition) throw std::runtime_error(message);
}

std::string cell(std::string value, std::size_t width) {
  if (value.size() > width) throw std::runtime_error("test cell overflow");
  return std::string(width - value.size(), ' ') + value;
}

std::string record(const std::string& view, const std::string& time,
                   const std::string& brightness, const std::string& background,
                   const std::string& detection) {
  return cell(view, 8) + cell(time, 18) + cell(brightness, 18) +
         cell(background, 18) + cell(detection, 10);
}

std::string read_file(const std::filesystem::path& path) {
  std::ifstream input(path, std::ios::binary);
  if (!input) throw std::runtime_error("cannot open " + path.string());
  return std::string((std::istreambuf_iterator<char>(input)),
                     std::istreambuf_iterator<char>());
}

void write_file(const std::filesystem::path& path, const std::string& content) {
  std::ofstream output(path, std::ios::binary | std::ios::trunc);
  if (!output) throw std::runtime_error("cannot write " + path.string());
  output << content;
  if (!output) throw std::runtime_error("failed writing " + path.string());
}

void test_decimal() {
  nightwatch::DecimalValue value;
  std::string error;
  check(nightwatch::parse_decimal("-0.000000e+00", value, error),
        "negative zero should parse");
  check(value.negative && value.zero, "negative zero must retain its sign");
  check(nightwatch::format_decimal(value, nightwatch::DecimalStyle::Preserve, 18) ==
            "-0.000000e+00",
        "preserve must retain negative zero spelling");
  check(nightwatch::format_decimal(value, nightwatch::DecimalStyle::Auto, 18) == "-0",
        "auto negative zero should remain negative");

  check(nightwatch::parse_decimal("001.2300e+02", value, error),
        "exponent decimal should parse");
  check(nightwatch::format_decimal(value, nightwatch::DecimalStyle::Plain, 18) ==
            "123.00",
        "plain rendering lost trailing precision");
  check(nightwatch::format_decimal(value, nightwatch::DecimalStyle::Scientific, 18) ==
            "1.2300e+2",
        "scientific rendering lost coefficient precision");
  check(nightwatch::format_decimal(value, nightwatch::DecimalStyle::Auto, 18) ==
            "123.00",
        "auto should prefer the shorter exact spelling");

  nightwatch::DecimalValue tiny;
  check(nightwatch::parse_decimal("1e-300", tiny, error),
        "tiny exponent should parse");
  check(nightwatch::format_decimal(tiny, nightwatch::DecimalStyle::Scientific, 18) ==
            "1e-300",
        "scientific tiny rendering mismatch");
  check(!nightwatch::parse_decimal("1e", value, error), "bare exponent must fail");
  check(!nightwatch::parse_decimal("1 2", value, error), "embedded space must fail");

  nightwatch::DecimalValue negative;
  nightwatch::DecimalValue positive;
  check(nightwatch::parse_decimal("-2", negative, error), "negative parse");
  check(nightwatch::parse_decimal("1", positive, error), "positive parse");
  check(!nightwatch::decimal_greater_than(negative, positive),
        "signed compare negative vs positive");
  check(nightwatch::decimal_greater_than(positive, negative),
        "signed compare positive vs negative");
  nightwatch::DecimalValue zero;
  check(nightwatch::parse_decimal("0", zero, error), "zero parse");
  check(nightwatch::decimal_greater_than(zero, negative),
        "zero is greater than a negative value");
}

void test_sha256() {
  check(nightwatch::sha256::digest("abc") ==
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
        "sha256 abc vector mismatch");
  check(nightwatch::sha256::digest("") ==
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "sha256 empty vector mismatch");
}

void test_spec_and_roundtrip(const std::filesystem::path& root) {
  const std::string spec_path = std::string(NW_SOURCE_DIR) +
                                "/config/nightwatch.fwspec";
  const nightwatch::FormatSpec spec = nightwatch::load_spec(spec_path);
  check(spec.line_width == 72, "unexpected line width");
  check(spec.fields.size() == 5, "unexpected field count");
  check(spec.field("target_brightness").start == 27, "unexpected brightness start");
  check(spec.field("detection_count").end() == 72, "unexpected last field end");

  const std::string input_text =
      record("1", "20261211000102003", "-0.000000000e+00",
             "-1.234567890e-300", "0000000001") +
      "\n" +
      record("2", "20261211000102004", "-1.234567890e+300",
             "9.9999999999e-301", "9999999999") +
      "\n";
  const std::filesystem::path input = root / "input.txt";
  write_file(input, input_text);

  nightwatch::ProcessOptions fast;
  fast.input_path = input.string();
  fast.spec_path = spec_path;
  fast.output_path = (root / "fast.txt").string();
  fast.summary_path = (root / "fast.json").string();
  fast.chunk_size = 3;
  const nightwatch::ProcessResult fast_result = nightwatch::process_file(fast);
  check(fast_result.lines == 2, "fast line count mismatch");

  nightwatch::ProcessOptions reference = fast;
  reference.engine = "reference";
  reference.chunk_size = 17;
  reference.output_path = (root / "reference.txt").string();
  reference.summary_path = (root / "reference.json").string();
  (void)nightwatch::process_file(reference);
  check(read_file(fast.output_path) == read_file(reference.output_path),
        "fast and reference output differ");

  const nightwatch::ReconcileResult diff = nightwatch::reconcile_files(
      spec, reference.output_path, fast.output_path, (root / "diff.jsonl").string(),
      (root / "diff.json").string(), 5);
  check(diff.differences == 0, "roundtrip reconcile reported differences");

  nightwatch::ProcessOptions alternative = fast;
  alternative.chunk_size = 1u << 20;
  alternative.output_path = (root / "fast-whole.txt").string();
  alternative.summary_path = (root / "fast-whole.json").string();
  (void)nightwatch::process_file(alternative);
  check(read_file(fast.output_path) == read_file(alternative.output_path),
        "chunk size changed archive bytes");
}

}  // namespace

int main() {
  try {
    const std::filesystem::path root =
        std::filesystem::temp_directory_path() /
        ("nightwatch-tests-" + std::to_string(::getpid()));
    std::filesystem::create_directories(root);
    try {
      test_decimal();
      test_sha256();
      test_spec_and_roundtrip(root);
    } catch (...) {
      std::filesystem::remove_all(root);
      throw;
    }
    std::filesystem::remove_all(root);
    std::cout << "nightwatch core tests passed\n";
    return 0;
  } catch (const std::exception& error) {
    std::cerr << "nightwatch tests failed: " << error.what() << '\n';
    return 1;
  }
}
