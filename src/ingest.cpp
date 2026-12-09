#include "ingest.h"

#include <algorithm>
#include <fstream>
#include <sstream>
#include <stdexcept>
#include <tuple>

namespace rbd {

Record parseLine(const std::string& line, std::size_t line_no) {
  std::istringstream iss(line);
  Record rec;
  if (!(iss >> rec.block_id >> rec.band_config >> rec.experiment_id >>
        rec.valid_channels >> rec.rare_channels >> rec.weight)) {
    throw std::invalid_argument(
        "malformed record at line " + std::to_string(line_no) +
        ": expected 6 whitespace-separated fields");
  }
  std::string extra;
  if (iss >> extra) {
    throw std::invalid_argument(
        "malformed record at line " + std::to_string(line_no) +
        ": unexpected extra field '" + extra + "'");
  }
  validateRecord(rec);
  return rec;
}

std::vector<Record> readShardFile(const std::string& path) {
  std::ifstream in(path);
  if (!in) {
    throw std::runtime_error("cannot open shard file: " + path);
  }
  std::vector<Record> out;
  std::string line;
  std::size_t line_no = 0;
  while (std::getline(in, line)) {
    ++line_no;
    std::istringstream probe(line);
    std::string first;
    if (!(probe >> first) || first.rfind('#', 0) == 0) {
      continue;  // blank or comment
    }
    out.push_back(parseLine(line, line_no));
  }
  return out;
}

static bool canonicalLess(const Record& a, const Record& b) {
  return std::tie(a.band_config, a.experiment_id, a.block_id) <
         std::tie(b.band_config, b.experiment_id, b.block_id);
}

std::vector<Record> canonicalizeRecords(std::vector<Record> records) {
  for (const auto& rec : records) {
    validateRecord(rec);
  }
  std::sort(records.begin(), records.end(), canonicalLess);
  std::vector<Record> out;
  out.reserve(records.size());
  for (const auto& rec : records) {
    if (!out.empty() && out.back().band_config == rec.band_config &&
        out.back().experiment_id == rec.experiment_id &&
        out.back().block_id == rec.block_id) {
      throw std::invalid_argument(
          "duplicate block key (band=" + rec.band_config +
          ", experiment=" + rec.experiment_id +
          ", block=" + rec.block_id + ")");
    }
    out.push_back(rec);
  }
  return out;
}

std::vector<Record> readAndCanonicalize(
    const std::vector<std::string>& shard_paths) {
  std::vector<Record> all;
  for (const auto& path : shard_paths) {
    auto part = readShardFile(path);
    all.insert(all.end(), part.begin(), part.end());
  }
  return canonicalizeRecords(std::move(all));
}

std::vector<Record> scaleWeights(const std::vector<Record>& records,
                                 double coefficient) {
  if (!(coefficient > 0.0)) {
    throw std::invalid_argument("scale coefficient must be positive");
  }
  std::vector<Record> out = records;
  for (auto& rec : out) {
    rec.weight *= coefficient;
  }
  return out;
}

}  // namespace rbd
