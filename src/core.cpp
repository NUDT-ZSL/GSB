#include "sectorledger/core.hpp"

#include "sectorledger/json.hpp"

#include <algorithm>
#include <array>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <limits>
#include <numeric>
#include <sys/resource.h>

namespace sectorledger {

namespace fs = std::filesystem;

const char* verdictName(Verdict verdict) {
  switch (verdict) {
    case Verdict::Boundary: return "boundary";
    case Verdict::Overlap: return "overlap";
    case Verdict::Interior: return "interior";
  }
  return "interior";
}

Verdict verdictFromName(const std::string& name) {
  if (name == "boundary") return Verdict::Boundary;
  if (name == "overlap") return Verdict::Overlap;
  return Verdict::Interior;
}

double wrapDegrees360(double angle) {
  if (!std::isfinite(angle)) return 0.0;
  double wrapped = std::fmod(angle, 360.0);
  if (wrapped < 0.0) wrapped += 360.0;
  if (wrapped == 360.0) wrapped = 0.0;
  return wrapped;
}

double circularDistanceDegrees(double left, double right) {
  double direct = std::fabs(left - right);
  return std::min(direct, 360.0 - direct);
}

std::string fnv1a64Hex(const std::string& text) {
  uint64_t hash = 1469598103934665603ULL;
  for (unsigned char byte : text) {
    hash ^= static_cast<uint64_t>(byte);
    hash *= 1099511628211ULL;
  }
  char buffer[17];
  std::snprintf(buffer, sizeof(buffer), "%016llx", static_cast<unsigned long long>(hash));
  return buffer;
}

void BatchStats::merge(const BatchStats& other) {
  points += other.points;
  boundary_hits += other.boundary_hits;
  overlap_hits += other.overlap_hits;
  interior_points += other.interior_points;
  if (sectors.size() < other.sectors.size()) sectors.resize(other.sectors.size());
  for (size_t index = 0; index < other.sectors.size(); ++index) {
    sectors[index].count += other.sectors[index].count;
    sectors[index].boundary_hits += other.sectors[index].boundary_hits;
    sectors[index].overlap_hits += other.sectors[index].overlap_hits;
  }
}

std::string Definition::canonicalFingerprintInput() const {
  std::string canonical;
  canonical += schema;
  canonical.push_back('\n');
  canonical += definition_id;
  canonical.push_back('\n');
  canonical += label;
  canonical.push_back('\n');
  canonical += angle_unit;
  canonical.push_back('\n');
  canonical += angle_direction;
  canonical.push_back('\n');
  canonical += boundary_owner;
  canonical.push_back('\n');
  canonical += overlap_rule;
  canonical.push_back('\n');
  canonical += band_placement;
  canonical.push_back('\n');
  appendJsonNumber(canonical, center_x_mm);
  canonical.push_back('\n');
  appendJsonNumber(canonical, center_y_mm);
  canonical.push_back('\n');
  appendJsonNumber(canonical, start_angle_deg);
  canonical.push_back('\n');
  appendJsonNumber(canonical, overlap_width_deg);
  canonical.push_back('\n');
  for (double boundary : boundaries_deg) {
    appendJsonNumber(canonical, boundary);
    canonical.push_back(',');
  }
  canonical.push_back('\n');
  for (const std::string& sector_label : sector_labels) {
    canonical += sector_label;
    canonical.push_back(',');
  }
  return canonical;
}

Definition Definition::load(const std::string& path) {
  JsonValue root = parseJsonFile(path);
  if (!root.isObject()) throw std::runtime_error("definition root must be a JSON object: " + path);

  Definition definition;
  definition.source_path = path;
  definition.schema = root.find("schema")->asString(definition.schema);
  definition.definition_id = root.find("definition_id")->asString();
  definition.label = root.find("label")->asString();
  definition.angle_unit = root.find("angle_unit")->asString(definition.angle_unit);
  definition.angle_direction = root.find("angle_direction")->asString(definition.angle_direction);
  definition.boundary_owner = root.find("boundary_owner")->asString(definition.boundary_owner);
  definition.overlap_rule = root.find("overlap_rule")->asString(definition.overlap_rule);
  definition.band_placement = root.find("band_placement")->asString(definition.band_placement);

  if (const JsonValue* center = root.find("center"); center != nullptr && center->isObject()) {
    if (const JsonValue* x = center->find("x_mm"); x != nullptr) definition.center_x_mm = x->asNumber();
    if (const JsonValue* y = center->find("y_mm"); y != nullptr) definition.center_y_mm = y->asNumber();
  }

  definition.start_angle_deg = root.find("start_angle_deg")->asNumber(0.0);
  definition.overlap_width_deg = root.find("overlap_width_deg")->asNumber(0.0);

  const JsonValue* boundaries = root.find("boundaries_deg");
  if (boundaries == nullptr || !boundaries->isArray() || boundaries->asArray().size() < 2) {
    throw std::runtime_error("definition requires at least two angle boundaries: " + path);
  }
  for (const JsonValue& value : boundaries->asArray()) {
    definition.boundaries_deg.push_back(value.asNumber());
  }

  const JsonValue* labels = root.find("sector_labels");
  if (labels != nullptr && labels->isArray()) {
    for (const JsonValue& value : labels->asArray()) {
      definition.sector_labels.push_back(value.asString());
    }
  }

  const int boundary_count = static_cast<int>(definition.boundaries_deg.size());
  if (definition.sector_labels.empty()) {
    for (int index = 1; index < boundary_count; ++index) {
      char buffer[16];
      std::snprintf(buffer, sizeof(buffer), "S%04d", index);
      definition.sector_labels.emplace_back(buffer);
    }
  }

  if (definition.sector_labels.size() != static_cast<size_t>(boundary_count - 1)) {
    throw std::runtime_error("sector_labels count must equal boundaries_deg count minus one: " + path);
  }

  if (root.find("start_angle_deg") == nullptr) {
    definition.start_angle_deg = definition.boundaries_deg.front();
  }

  definition.cuts_deg.reserve(definition.sector_labels.size());
  for (int index = 0; index < definition.sectorCount(); ++index) {
    definition.cuts_deg.push_back(wrapDegrees360(
        definition.boundaries_deg[static_cast<size_t>(index)] - definition.start_angle_deg));
  }

  bool sorted = std::is_sorted(definition.cuts_deg.begin(), definition.cuts_deg.end());
  if (!sorted) {
    throw std::runtime_error("normalized sector boundaries must be cyclic and ordered: " + path);
  }
  if (definition.cuts_deg.front() != 0.0) {
    throw std::runtime_error("first boundary must equal start_angle_deg after normalization: " + path);
  }

  definition.fingerprint = fnv1a64Hex(definition.canonicalFingerprintInput());
  return definition;
}

Decision Definition::decide(double angle_deg) const {
  const int sector_count = this->sectorCount();
  if (sector_count <= 0) throw std::runtime_error("definition has no sectors");

  const double phi = wrapDegrees360(angle_deg - start_angle_deg);
  auto first_greater = std::upper_bound(cuts_deg.begin(), cuts_deg.end(), phi);
  int left_index = static_cast<int>(first_greater - cuts_deg.begin()) - 1;
  if (left_index < 0) left_index = 0;
  if (left_index >= sector_count) left_index = sector_count - 1;

  int sector = left_index + 1;
  if (sector > sector_count) sector = sector_count;

  const bool exact_left = first_greater != cuts_deg.begin() && cuts_deg[static_cast<size_t>(left_index)] == phi;

  struct Candidate {
    double distance;
    int boundary_index;
    double boundary_angle;
  };

  Candidate left{
      circularDistanceDegrees(phi, cuts_deg[static_cast<size_t>(left_index)]),
      left_index,
      boundaries_deg[static_cast<size_t>(left_index)],
  };

  Candidate right;
  if (first_greater == cuts_deg.end()) {
    right = {circularDistanceDegrees(phi, 360.0), 0, boundaries_deg.front()};
  } else {
    int right_index = static_cast<int>(first_greater - cuts_deg.begin());
    right = {
        circularDistanceDegrees(phi, cuts_deg[static_cast<size_t>(right_index)]),
        right_index,
        boundaries_deg[static_cast<size_t>(right_index)],
    };
  }

  Candidate selected = right.distance < left.distance ? right : left;
  if (exact_left) selected = left;

  Decision decision;
  decision.sector = sector;
  decision.boundary_index = selected.boundary_index;
  decision.boundary_angle_deg = selected.boundary_angle;
  decision.distance_to_boundary_deg = selected.distance;

  if (exact_left || selected.distance == 0.0) {
    decision.verdict = Verdict::Boundary;
  } else if (overlap_width_deg > 0.0 &&
             selected.distance <= overlap_width_deg * 0.5) {
    decision.verdict = Verdict::Overlap;
  } else {
    decision.verdict = Verdict::Interior;
  }
  return decision;
}

ThreadPool::ThreadPool(size_t worker_count) {
  if (worker_count == 0) worker_count = 1;
  workers_.reserve(worker_count);
  for (size_t index = 0; index < worker_count; ++index) {
    workers_.emplace_back([this]() {
      while (true) {
        std::function<void()> task;
        {
          std::unique_lock<std::mutex> lock(mutex_);
          condition_.wait(lock, [this]() { return stopping_ || !tasks_.empty(); });
          if (stopping_ && tasks_.empty()) return;
          task = std::move(tasks_.front());
          tasks_.pop();
        }
        task();
      }
    });
  }
}

ThreadPool::~ThreadPool() {
  {
    std::lock_guard<std::mutex> lock(mutex_);
    stopping_ = true;
  }
  condition_.notify_all();
  for (std::thread& worker : workers_) {
    if (worker.joinable()) worker.join();
  }
}

void ThreadPool::enqueue(std::function<void()> task) {
  {
    std::lock_guard<std::mutex> lock(mutex_);
    tasks_.push(std::move(task));
  }
  condition_.notify_one();
}

ReviewEngine::ReviewEngine(const Definition& definition, unsigned thread_count)
    : definition_(definition), thread_count_(thread_count == 0 ? 1 : thread_count) {
  if (thread_count_ > 1) pool_ = std::make_unique<ThreadPool>(thread_count_);
}

uint64_t readLittleEndianU64(const unsigned char* bytes) {
  uint64_t value = 0;
  for (int index = 0; index < 8; ++index) {
    value |= static_cast<uint64_t>(bytes[index]) << (8 * index);
  }
  return value;
}

uint32_t readLittleEndianU32(const unsigned char* bytes) {
  uint32_t value = 0;
  for (int index = 0; index < 4; ++index) {
    value |= static_cast<uint32_t>(bytes[index]) << (8 * index);
  }
  return value;
}

bool readSptRecord(const unsigned char* bytes, RawPoint& point) {
  std::memcpy(&point.id, bytes, sizeof(uint64_t));
  std::memcpy(&point.angle_deg, bytes + 8, sizeof(double));
  std::memcpy(&point.radius_mm, bytes + 16, sizeof(double));
  return std::isfinite(point.angle_deg) && std::isfinite(point.radius_mm);
}

std::string readFileBytes(const std::string& path) {
  std::ifstream input(path, std::ios::binary);
  if (!input) throw std::runtime_error("cannot open file: " + path);
  std::ostringstream buffer;
  buffer << input.rdbuf();
  return buffer.str();
}

void writeFileBytes(const std::string& path, const std::string& bytes) {
  ensureParentDirectory(path);
  std::ofstream output(path, std::ios::binary | std::ios::trunc);
  if (!output) throw std::runtime_error("cannot write file: " + path);
  output.write(bytes.data(), static_cast<std::streamsize>(bytes.size()));
  if (!output) throw std::runtime_error("failed writing file: " + path);
}

void appendFileBytes(const std::string& path, const std::string& bytes) {
  ensureParentDirectory(path);
  std::ofstream output(path, std::ios::binary | std::ios::app);
  if (!output) throw std::runtime_error("cannot append file: " + path);
  output.write(bytes.data(), static_cast<std::streamsize>(bytes.size()));
  if (!output) throw std::runtime_error("failed appending file: " + path);
}

void ensureParentDirectory(const std::string& path) {
  fs::path parent = fs::path(path).parent_path();
  if (!parent.empty()) fs::create_directories(parent);
}

std::string absolutePath(const std::string& path) {
  std::error_code error;
  fs::path absolute = fs::absolute(path, error);
  return error ? path : absolute.string();
}

uint64_t currentPeakRssKib() {
  rusage usage{};
  if (getrusage(RUSAGE_SELF, &usage) == 0) {
    return static_cast<uint64_t>(usage.ru_maxrss);
  }
  return 0;
}

double percentileLinear(std::vector<double> samples, double percentile) {
  if (samples.empty()) return 0.0;
  std::sort(samples.begin(), samples.end());
  if (samples.size() == 1) return samples.front();
  double position = (percentile / 100.0) * static_cast<double>(samples.size() - 1);
  size_t lower = static_cast<size_t>(std::floor(position));
  size_t upper = std::min(lower + 1, samples.size() - 1);
  double fraction = position - static_cast<double>(lower);
  return samples[lower] * (1.0 - fraction) + samples[upper] * fraction;
}

}  // namespace sectorledger
