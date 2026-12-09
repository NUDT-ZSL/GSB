#pragma once

#include "landscape/model.hpp"

#include <cstddef>
#include <cstdint>
#include <string>
#include <unordered_map>
#include <vector>

namespace landscape {

struct KernelBuildOptions {
  // <= 0 selects a density-adaptive cell size.
  double cell_size_m = 0.0;
  double target_points_per_cell = 32.0;
};

// Deterministic candidate-selection kernel.
//
// Ordering is the same total order used by the independent brute-force
// reference:
//   1. squared Euclidean distance ascending,
//   2. point identifier lexicographically ascending,
//   3. input record index ascending (makes duplicate IDs/coordinates total).
class CandidateKernel {
 public:
  explicit CandidateKernel(std::vector<Point> points);
  CandidateKernel(std::vector<Point> points, KernelBuildOptions options);

  size_t size() const noexcept { return records_.size(); }
  size_t category_count() const noexcept { return category_names_.size(); }

  int32_t category_id(const std::string& category) const;
  const std::string& category_name(uint16_t id) const;
  const std::string& point_id(uint32_t index) const;
  const Point& point(uint32_t index) const;

  double cell_size_m() const noexcept { return cell_size_m_; }
  uint32_t grid_cell_count() const noexcept {
    return static_cast<uint32_t>(cell_offsets_.size() > 0 ? cell_offsets_.size() - 1 : 0);
  }

  // Hot path: reuses out.hits capacity across calls. The returned vector is
  // sorted and truncated to Query::limit.
  void query_into(const Query& query, QueryResult& out) const;

  // Convenience wrapper for one-shot design-side calls.
  QueryResult query(const Query& query) const;

  // Returns IDs in kernel order; useful for language/CLI adapters.
  std::vector<std::string> query_ids(const Query& query) const;

 private:
  struct Record {
    double x_m = 0.0;
    double y_m = 0.0;
    double crown_dm = 0.0;
    double height_dm = 0.0;
    uint32_t id_rank = 0;
    uint16_t category_id = 0;
    uint16_t padding = 0;
  };

  int cell_index_x(double x_m) const;
  int cell_index_y(double y_m) const;
  bool matches_filters(const Record& record, const Query& query) const;
  void add_top_hit(QueryResult& result, std::size_t limit, const Hit& hit) const;

  std::vector<Point> source_points_;
  std::vector<std::string> point_ids_;
  std::vector<std::string> category_names_;
  std::unordered_map<std::string, uint16_t> category_index_;
  std::vector<Record> records_;
  std::vector<uint32_t> id_lexicographic_rank_;

  double cell_size_m_ = 32.0;
  double origin_x_m_ = 0.0;
  double origin_y_m_ = 0.0;
  int grid_width_ = 1;
  int grid_height_ = 1;
  std::vector<uint32_t> cell_offsets_;
  std::vector<uint32_t> cell_indices_;
};

// Shared comparator so CLI/reference diagnostics can explain the same order.
bool HitOrderLess(const Hit& left, const Hit& right);

}  // namespace landscape
