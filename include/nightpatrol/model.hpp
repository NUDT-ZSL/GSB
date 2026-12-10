#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace nightpatrol {

struct TargetRecord {
  std::string id;
  double brightness = 0.0;
  double azimuth = 0.0;
  double altitude = 0.0;
  double time_minute = 0.0;
  std::uint32_t marker = 0;
};

struct ViewSpec {
  std::string id;
  std::size_t entry_index = 0;
  std::size_t expression_offset = 0;
  std::size_t expression_line = 1;
  std::size_t expression_column = 1;
  std::string expression;
};

struct BatchInput {
  std::string schema = "nightpatrol-batch/v1";
  std::string batch_id;
  std::string source_path;
  std::vector<TargetRecord> targets;
  std::vector<ViewSpec> views;
};

std::string read_file_text(const std::string& path);
BatchInput parse_batch_json(const std::string& text, const std::string& source_path = "");
BatchInput load_batch_json(const std::string& path);

std::pair<std::size_t, std::size_t> line_column(const std::string& text, std::size_t offset);
double parse_clock_minutes(const std::string& value);

}  // namespace nightpatrol
