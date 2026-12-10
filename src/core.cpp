#include "msmatch/core.hpp"

#include "msmatch/json.hpp"
#include "msmatch/mmap_file.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <set>
#include <sstream>
#include <sys/resource.h>
#include <sys/stat.h>

namespace msmatch {

namespace {

std::vector<std::string> splitTabs(const std::string& line) {
  std::vector<std::string> fields;
  size_t start = 0;
  while (true) {
    size_t tab = line.find('\t', start);
    if (tab == std::string::npos) {
      fields.push_back(line.substr(start));
      break;
    }
    fields.push_back(line.substr(start, tab - start));
    start = tab + 1;
  }
  return fields;
}

std::string trim(const std::string& value) {
  size_t first = 0;
  while (first < value.size() &&
         (value[first] == ' ' || value[first] == '\t' || value[first] == '\r')) {
    ++first;
  }
  size_t last = value.size();
  while (last > first &&
         (value[last - 1] == ' ' || value[last - 1] == '\t' || value[last - 1] == '\r')) {
    --last;
  }
  return value.substr(first, last - first);
}

int parseInt(const std::string& text, int fallback = 0) {
  try {
    return std::stoi(trim(text));
  } catch (...) {
    return fallback;
  }
}

double parseDouble(const std::string& text, double fallback = 0.0) {
  try {
    return std::stod(trim(text));
  } catch (...) {
    return fallback;
  }
}

}  // namespace

std::string joinPath(const std::string& left, const std::string& right) {
  if (left.empty()) return right;
  if (right.empty()) return left;
  if (left.back() == '/') return left + right;
  return left + "/" + right;
}

std::string readFileToString(const std::string& path, std::string& error) {
  std::ifstream input(path, std::ios::binary);
  if (!input) {
    error = "cannot read file: " + path;
    return {};
  }
  std::ostringstream buffer;
  buffer << input.rdbuf();
  return buffer.str();
}

bool writeTextFile(const std::string& path, const std::string& content, std::string& error) {
  std::ofstream output(path, std::ios::binary | std::ios::trunc);
  if (!output) {
    error = "cannot write file: " + path;
    return false;
  }
  output.write(content.data(), static_cast<std::streamsize>(content.size()));
  if (!output) {
    error = "write failed: " + path;
    return false;
  }
  return true;
}

void ensureDirectory(const std::string& path) {
  if (path.empty()) return;
  std::string current;
  for (size_t i = 0; i < path.size(); ++i) {
    current.push_back(path[i]);
    if (path[i] == '/' || i == path.size() - 1) {
      std::string target = current;
      while (target.size() > 1 && target.back() == '/') target.pop_back();
      ::mkdir(target.c_str(), 0755);
    }
  }
}

uint64_t fnv1a64(const std::string& text) {
  uint64_t hash = 1469598103934665603ULL;
  for (unsigned char ch : text) {
    hash ^= static_cast<uint64_t>(ch);
    hash *= 1099511628211ULL;
  }
  return hash;
}

std::string fmtFixed(double value, int digits) {
  char buffer[64];
  std::snprintf(buffer, sizeof(buffer), "%.*f", digits, value);
  return std::string(buffer);
}

int peakRssKib() {
  std::ifstream status("/proc/self/status");
  std::string line;
  while (std::getline(status, line)) {
    if (line.rfind("VmHWM:", 0) == 0) {
      std::istringstream stream(line.substr(6));
      long value = 0;
      stream >> value;
      if (value > 0) return static_cast<int>(value);
    }
  }
  struct rusage usage {};
  if (::getrusage(RUSAGE_SELF, &usage) == 0) return static_cast<int>(usage.ru_maxrss);
  return 0;
}

int classifyDirection(double delta, double deadband) {
  if (delta > deadband) return 1;
  if (delta < -deadband) return -1;
  return 0;
}

std::vector<double> buildKernelTable(int max_distance, double sigma) {
  std::vector<double> table(static_cast<size_t>(max_distance) + 1, 0.0);
  const double denominator = 2.0 * sigma * sigma;
  for (int distance = 0; distance <= max_distance; ++distance) {
    table[distance] = std::exp(-static_cast<double>(distance) * distance / denominator);
  }
  return table;
}

std::string gradeFor(double quality, double margin, double coverage, int peak_count,
                     const GradeThresholds& t) {
  if (peak_count <= 0) return "D";
  if (quality >= t.a_quality && margin >= t.a_margin && coverage >= t.a_coverage) return "A";
  if (quality >= t.b_quality && margin >= t.b_margin && coverage >= t.b_coverage) return "B";
  if (quality >= t.c_quality || coverage >= 0.55) return "C";
  return "D";
}

int Config::tierSlot(int tier_id) const {
  for (int i = 0; i < static_cast<int>(tiers.size()); ++i) {
    if (tiers[i].id == tier_id) return i;
  }
  return -1;
}

const TierConfig& Config::tierBySlot(int slot) const { return tiers[slot]; }

bool Config::load(const std::string& path, Config& out, std::string& error) {
  json::Value root;
  if (!json::parseFile(path, root, error)) return false;
  out.seed = root.at("seed").asInt(out.seed);
  out.sigma = root.at("sigma").asNumber(out.sigma);
  out.low_intensity_threshold =
      root.at("low_intensity_threshold").asNumber(out.low_intensity_threshold);
  out.rounds = root.at("rounds").asInt(out.rounds);

  if (const json::Value* tiers = root.find("tiers"); tiers && tiers->isArray()) {
    out.tiers.clear();
    for (const json::Value& item : tiers->items) {
      TierConfig tier;
      tier.id = item.at("id").asInt(tier.id);
      tier.name = item.at("name").asString(tier.name);
      tier.halfwidth = item.at("halfwidth").asInt(tier.halfwidth);
      out.tiers.push_back(tier);
    }
  }
  if (out.tiers.size() != 3) {
    error = "config must declare exactly three window tiers";
    return false;
  }
  std::sort(out.tiers.begin(), out.tiers.end(),
            [](const TierConfig& a, const TierConfig& b) { return a.id < b.id; });

  const json::Value& grade = root.at("grade_thresholds");
  if (grade.isObject()) {
    out.grade.a_quality = grade.at("a_quality").asNumber(out.grade.a_quality);
    out.grade.a_margin = grade.at("a_margin").asNumber(out.grade.a_margin);
    out.grade.a_coverage = grade.at("a_coverage").asNumber(out.grade.a_coverage);
    out.grade.b_quality = grade.at("b_quality").asNumber(out.grade.b_quality);
    out.grade.b_margin = grade.at("b_margin").asNumber(out.grade.b_margin);
    out.grade.b_coverage = grade.at("b_coverage").asNumber(out.grade.b_coverage);
    out.grade.c_quality = grade.at("c_quality").asNumber(out.grade.c_quality);
  }
  const json::Value& renorm = root.at("renorm");
  if (renorm.isObject()) {
    out.renorm.flag_delta = renorm.at("flag_delta").asNumber(out.renorm.flag_delta);
    out.renorm.min_collision_weight =
        renorm.at("min_collision_weight").asNumber(out.renorm.min_collision_weight);
  }
  const json::Value& drift = root.at("drift");
  if (drift.isObject()) {
    out.drift.min_shift = drift.at("min_shift").asNumber(out.drift.min_shift);
    out.drift.consensus_fraction =
        drift.at("consensus_fraction").asNumber(out.drift.consensus_fraction);
    out.drift.residual_max = drift.at("residual_max").asNumber(out.drift.residual_max);
  }
  return true;
}

bool Panel::load(const std::string& path, Panel& out, std::string& error) {
  std::ifstream input(path, std::ios::binary);
  if (!input) {
    error = "cannot open candidates file: " + path;
    return false;
  }
  std::set<std::string> standard_set;
  std::string line;
  while (std::getline(input, line)) {
    if (line.empty() || line[0] == '#') continue;
    std::vector<std::string> fields = splitTabs(line);
    if (fields.size() < 4) continue;
    if (fields[0] == "cand_id") continue;
    Candidate candidate;
    candidate.id = trim(fields[0]);
    candidate.standard = trim(fields[1]);
    candidate.pos = parseInt(fields[2]);
    candidate.rel_intensity = parseDouble(fields[3], 1.0);
    int index = static_cast<int>(out.candidates.size());
    out.candidates.push_back(std::move(candidate));
    out.by_standard[out.candidates.back().standard].push_back(index);
    standard_set.insert(out.candidates.back().standard);
  }
  out.standards.assign(standard_set.begin(), standard_set.end());
  for (auto& entry : out.by_standard) {
    std::sort(entry.second.begin(), entry.second.end(), [&](int a, int b) {
      return out.candidates[a].pos < out.candidates[b].pos;
    });
  }
  if (out.candidates.empty()) {
    error = "candidate panel is empty: " + path;
    return false;
  }
  return true;
}

const std::vector<int>& Panel::indicesFor(const std::string& standard) const {
  static const std::vector<int> empty;
  auto found = by_standard.find(standard);
  return found == by_standard.end() ? empty : found->second;
}

bool PeakFile::load(const std::string& path, const std::string& batch_id, int round,
                    PeakFile& out, std::string& error) {
  MmapFile mapping = MmapFile::open(path, error);
  if (!mapping.valid()) return false;
  out.path = path;
  out.batch_id = batch_id;
  out.round = round;

  const char* base = mapping.data();
  size_t size = mapping.size();
  size_t line_start = 0;
  int cursor = 0;
  int active_block = -1;

  auto finish_line = [&](const char* line_data, size_t line_length) {
    std::string line(line_data, line_length);
    if (line.empty()) return;
    if (line[0] == '#') return;
    std::vector<std::string> fields = splitTabs(line);
    if (!fields.empty() && fields[0] == "@RECORD") {
      if (fields.size() < 3) {
        error = "malformed @RECORD marker in " + path;
        return;
      }
      SampleBlock block;
      block.sample_id = trim(fields[1]);
      block.count = static_cast<size_t>(parseInt(fields[2]));
      block.row_begin = out.entries.size();
      block.entry_start = cursor;
      out.blocks.push_back(std::move(block));
      active_block = static_cast<int>(out.blocks.size()) - 1;
      if (out.blocks.back().count == 0) {
        out.blocks.back().entry_start = cursor;
      }
      return;
    }
    if (fields.size() < 3) return;
    PeakEntry entry;
    entry.entry_index = parseInt(fields[0], cursor);
    entry.pos = parseInt(fields[1]);
    entry.intensity = parseDouble(fields[2]);
    out.entries.push_back(entry);
    if (active_block >= 0) {
      SampleBlock& block = out.blocks[active_block];
      if (out.entries.size() == block.row_begin + 1) {
        block.entry_start = entry.entry_index;
      }
    }
    ++cursor;
  };

  for (size_t i = 0; i <= size; ++i) {
    if (i == size || base[i] == '\n') {
      size_t length = i - line_start;
      if (length > 0 && base[line_start + length - 1] == '\r') --length;
      finish_line(base + line_start, length);
      line_start = i + 1;
      if (!error.empty()) return false;
    }
  }

  for (SampleBlock& block : out.blocks) {
    if (block.count == 0) {
      block.entry_end = block.entry_start;
    } else {
      block.entry_end = block.entry_start + static_cast<int>(block.count);
    }
  }
  if (out.blocks.empty()) {
    error = "peak file contains no @RECORD blocks: " + path;
    return false;
  }
  return true;
}

const SampleBlock* PeakFile::findBlock(const std::string& sample_id) const {
  for (const SampleBlock& block : blocks) {
    if (block.sample_id == sample_id) return &block;
  }
  return nullptr;
}

CellResult matchCell(const PeakFile& file, const SampleBlock& block, const Panel& panel,
                     const TierConfig& tier, const Config& config,
                     const std::vector<double>& kernel_table) {
  CellResult result;
  result.tier_id = tier.id;
  result.tier = tier.name;
  result.halfwidth = tier.halfwidth;
  result.peak_count = static_cast<int>(block.count);

  if (block.count == 0) {
    result.empty = true;
    result.grade = gradeFor(0.0, 0.0, 0.0, 0, config.grade);
    return result;
  }

  const int width = tier.halfwidth;
  double total_intensity = 0.0;
  for (size_t i = block.row_begin; i < block.row_begin + block.count; ++i) {
    total_intensity += file.entries[i].intensity;
    if (file.entries[i].intensity < config.low_intensity_threshold) ++result.low_intensity_count;
  }
  if (!(total_intensity > 0.0)) total_intensity = 1.0;

  const int standard_count = static_cast<int>(panel.standards.size());
  std::vector<double> standard_score(standard_count, 0.0);

  for (size_t row = block.row_begin; row < block.row_begin + block.count; ++row) {
    const PeakEntry& peak = file.entries[row];
    const double weight = peak.intensity / total_intensity;
    int full_window_candidates = 0;
    for (int g = 0; g < standard_count; ++g) {
      const std::string& standard = panel.standards[g];
      double best = 0.0;
      for (int candidate_index : panel.indicesFor(standard)) {
        const Candidate& candidate = panel.candidates[candidate_index];
        int distance = std::abs(peak.pos - candidate.pos);
        if (distance <= width) {
          ++full_window_candidates;
          double compatibility = kernel_table[static_cast<size_t>(distance)];
          if (compatibility > best) best = compatibility;
        }
      }
      standard_score[g] += weight * best;
    }
    if (full_window_candidates >= 2) ++result.multi_candidate_full;
  }

  int winner = 0;
  double second_best = -1.0;
  for (int g = 0; g < standard_count; ++g) {
    if (standard_score[g] > standard_score[winner]) winner = g;
  }
  for (int g = 0; g < standard_count; ++g) {
    if (g != winner && standard_score[g] > second_best) second_best = standard_score[g];
  }
  if (second_best < 0.0) second_best = 0.0;

  result.attribution = panel.standards[winner];
  result.quality = standard_score[winner];
  result.attribution_margin = result.quality - second_best;

  const std::vector<int>& winner_candidates = panel.indicesFor(result.attribution);
  double pre_renorm_sum = 0.0;
  double collision_weight = 0.0;
  double coverage = 0.0;
  int attributed_multi = 0;

  for (size_t row = block.row_begin; row < block.row_begin + block.count; ++row) {
    const PeakEntry& peak = file.entries[row];
    const double weight = peak.intensity / total_intensity;

    double max_compatibility = 0.0;
    double sum_compatibility = 0.0;
    double sum_squared = 0.0;
    int candidates_in_window = 0;
    const Candidate* best_candidate = nullptr;
    double best_compatibility = -1.0;
    int best_distance = 0;

    for (int candidate_index : winner_candidates) {
      const Candidate& candidate = panel.candidates[candidate_index];
      int distance = std::abs(peak.pos - candidate.pos);
      if (distance > width) continue;
      ++candidates_in_window;
      double compatibility = kernel_table[static_cast<size_t>(distance)];
      sum_compatibility += compatibility;
      sum_squared += compatibility * compatibility;
      if (compatibility > max_compatibility) {
        max_compatibility = compatibility;
      }
      if (compatibility > best_compatibility) {
        best_compatibility = compatibility;
        best_candidate = &candidate;
        best_distance = distance;
      }
    }

    if (candidates_in_window >= 2) {
      ++attributed_multi;
      collision_weight += weight;
    }
    if (max_compatibility > 0.0) coverage += weight;
    double renormalized_expectation =
        sum_compatibility > 0.0 ? sum_squared / sum_compatibility : 0.0;
    pre_renorm_sum += weight * renormalized_expectation;

    if (best_candidate != nullptr && best_compatibility > 0.0 &&
        static_cast<double>(best_distance) <= config.drift.residual_max) {
      double residual = static_cast<double>(peak.pos - best_candidate->pos);
      double drift_weight = peak.intensity;
      result.drift_weight += drift_weight;
      result.drift_sum_we += drift_weight * residual;
      result.drift_sum_we2 += drift_weight * residual * residual;
    }
  }

  result.quality_pre_renorm = pre_renorm_sum;
  result.renorm_delta = result.quality - result.quality_pre_renorm;
  result.collision_weight = collision_weight;
  result.matched_intensity_weight = coverage;
  result.multi_candidate_attributed = attributed_multi;
  result.renorm_flag = result.renorm_delta >= config.renorm.flag_delta &&
                       collision_weight >= config.renorm.min_collision_weight;
  result.grade = gradeFor(result.quality, result.attribution_margin, coverage,
                          result.peak_count, config.grade);
  return result;
}

bool DatasetManifest::load(const std::string& dataset_dir, DatasetManifest& out,
                          std::string& error) {
  json::Value root;
  std::string manifest_path = joinPath(dataset_dir, "dataset.json");
  if (!json::parseFile(manifest_path, root, error)) return false;
  out.name = root.at("name").asString(out.name);
  out.seed = root.at("seed").asInt(out.seed);
  out.config_path = root.at("config").asString(out.config_path);
  out.candidates_path = root.at("candidates").asString(out.candidates_path);
  out.samples_per_batch = root.at("samples_per_batch").asInt(out.samples_per_batch);
  if (const json::Value* batches = root.find("batches"); batches && batches->isArray()) {
    for (const json::Value& item : batches->items) out.batches.push_back(item.asString());
  }
  if (const json::Value* rounds = root.find("rounds"); rounds && rounds->isArray()) {
    for (const json::Value& item : rounds->items) out.rounds.push_back(item.asInt());
  }
  if (const json::Value* files = root.find("peak_files"); files && files->isArray()) {
    for (const json::Value& item : files->items) {
      FileRef ref;
      ref.batch_id = item.at("batch_id").asString();
      ref.round = item.at("round").asInt();
      ref.path = item.at("path").asString();
      ref.records = item.at("records").asInt();
      ref.entries = item.at("entries").asInt();
      out.files.push_back(std::move(ref));
    }
  }
  if (out.batches.empty() || out.rounds.empty() || out.files.empty()) {
    error = "dataset manifest is incomplete: " + manifest_path;
    return false;
  }
  return true;
}

}  // namespace msmatch
