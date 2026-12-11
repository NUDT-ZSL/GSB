#pragma once

#include <atomic>
#include <algorithm>
#include <condition_variable>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <memory>
#include <mutex>
#include <queue>
#include <string>
#include <thread>
#include <vector>

namespace sectorledger {

enum class Verdict { Interior, Boundary, Overlap };

const char* verdictName(Verdict verdict);
Verdict verdictFromName(const std::string& name);

struct Point {
  std::string id;
  double angle_deg = 0.0;
  double radius_mm = 0.0;
  uint64_t source_index = 0;
};

struct RawPoint {
  uint64_t id = 0;
  double angle_deg = 0.0;
  double radius_mm = 0.0;
};

struct Decision {
  int sector = 0;
  int boundary_index = -1;
  Verdict verdict = Verdict::Interior;
  double boundary_angle_deg = 0.0;
  double distance_to_boundary_deg = 0.0;
};

struct SectorCount {
  uint64_t count = 0;
  uint64_t boundary_hits = 0;
  uint64_t overlap_hits = 0;
};

struct BatchStats {
  uint64_t points = 0;
  uint64_t boundary_hits = 0;
  uint64_t overlap_hits = 0;
  uint64_t interior_points = 0;
  std::vector<SectorCount> sectors;

  explicit BatchStats(int sector_count = 0) : sectors(static_cast<size_t>(sector_count)) {}

  void merge(const BatchStats& other);
};

struct RunLabels {
  std::string batch_label;
  std::string split_label;
  std::string submission_order;
};

double wrapDegrees360(double angle);
double circularDistanceDegrees(double left, double right);
std::string fnv1a64Hex(const std::string& text);

class Definition {
public:
  std::string schema;
  std::string definition_id;
  std::string label;
  std::string angle_unit = "degree";
  std::string angle_direction = "ccw";
  std::string boundary_owner = "start_sector";
  std::string overlap_rule = "canonical_bin";
  std::string band_placement = "centered";
  double center_x_mm = 0.0;
  double center_y_mm = 0.0;
  double start_angle_deg = 0.0;
  double overlap_width_deg = 0.0;
  std::vector<double> boundaries_deg;
  std::vector<std::string> sector_labels;
  std::vector<double> cuts_deg;
  std::string fingerprint;
  std::string source_path;

  static Definition load(const std::string& path);
  int sectorCount() const { return static_cast<int>(sector_labels.size()); }
  Decision decide(double angle_deg) const;
  std::string canonicalFingerprintInput() const;
};

class ThreadPool {
public:
  explicit ThreadPool(size_t worker_count);
  ~ThreadPool();
  ThreadPool(const ThreadPool&) = delete;
  ThreadPool& operator=(const ThreadPool&) = delete;

  template <class Function>
  void runParallel(size_t block_count, Function&& function) {
    if (block_count == 0) return;
    if (workers_.empty() || block_count == 1) {
      for (size_t index = 0; index < block_count; ++index) function(index);
      return;
    }

    std::atomic<size_t> remaining{block_count};
    std::mutex completion_mutex;
    std::condition_variable completion_cv;

    for (size_t block = 0; block < block_count; ++block) {
      enqueue([&, block]() {
        function(block);
        if (remaining.fetch_sub(1, std::memory_order_acq_rel) == 1) {
          std::lock_guard<std::mutex> lock(completion_mutex);
          completion_cv.notify_all();
        }
      });
    }

    std::unique_lock<std::mutex> lock(completion_mutex);
    completion_cv.wait(lock, [&]() { return remaining.load(std::memory_order_acquire) == 0; });
  }

private:
  void enqueue(std::function<void()> task);

  std::vector<std::thread> workers_;
  std::queue<std::function<void()>> tasks_;
  std::mutex mutex_;
  std::condition_variable condition_;
  bool stopping_ = false;
};

class ReviewEngine {
public:
  ReviewEngine(const Definition& definition, unsigned thread_count);

  const Definition& definition() const { return definition_; }
  unsigned threadCount() const { return thread_count_; }

  template <class PointType>
  BatchStats review(const std::vector<PointType>& points,
                    std::vector<Decision>* decisions = nullptr) const {
    BatchStats result(definition_.sectorCount());
    if (decisions != nullptr) decisions->assign(points.size(), Decision{});

    if (points.empty()) return result;

    const size_t block_target = std::max<size_t>(1, static_cast<size_t>(thread_count_) * 4);
    const size_t block_count = std::min(points.size(), block_target);
    const size_t block_size = (points.size() + block_count - 1) / block_count;
    std::vector<BatchStats> partial;
    partial.reserve(block_count);
    for (size_t block = 0; block < block_count; ++block) {
      partial.emplace_back(definition_.sectorCount());
    }

    auto process_block = [&](size_t block) {
      size_t begin = block * block_size;
      size_t end = std::min(points.size(), begin + block_size);
      BatchStats& stats = partial[block];
      for (size_t index = begin; index < end; ++index) {
        Decision decision = definition_.decide(points[index].angle_deg);
        if (decisions != nullptr) (*decisions)[index] = decision;
        ++stats.points;
        stats.sectors[static_cast<size_t>(decision.sector - 1)].count++;
        if (decision.verdict == Verdict::Boundary) {
          ++stats.boundary_hits;
          stats.sectors[static_cast<size_t>(decision.sector - 1)].boundary_hits++;
        } else if (decision.verdict == Verdict::Overlap) {
          ++stats.overlap_hits;
          stats.sectors[static_cast<size_t>(decision.sector - 1)].overlap_hits++;
        } else {
          ++stats.interior_points;
        }
      }
    };

    if (pool_) {
      pool_->runParallel(block_count, process_block);
    } else {
      for (size_t block = 0; block < block_count; ++block) process_block(block);
    }

    for (const BatchStats& part : partial) result.merge(part);
    return result;
  }

private:
  const Definition& definition_;
  unsigned thread_count_;
  std::unique_ptr<ThreadPool> pool_;
};

bool readJsonlPointLine(const std::string& line, Point& point, std::string* error = nullptr);
bool readSptRecord(const unsigned char* bytes, RawPoint& point);
uint64_t readLittleEndianU64(const unsigned char* bytes);
uint32_t readLittleEndianU32(const unsigned char* bytes);

std::string readFileBytes(const std::string& path);
void writeFileBytes(const std::string& path, const std::string& bytes);
void appendFileBytes(const std::string& path, const std::string& bytes);
void ensureParentDirectory(const std::string& path);
std::string absolutePath(const std::string& path);
uint64_t currentPeakRssKib();
double percentileLinear(std::vector<double> samples, double percentile);

}  // namespace sectorledger
