#include "landscape/candidate_kernel.hpp"

#include <algorithm>
#include <cmath>
#include <numeric>
#include <stdexcept>
#include <utility>

namespace landscape {
namespace {

constexpr int32_t kUnknownCategoryFilter = 65535;

struct CellMinHeapOrder {
  bool operator()(const CellCandidate& left, const CellCandidate& right) const {
    if (left.minimum_distance_squared_m2 != right.minimum_distance_squared_m2) {
      return left.minimum_distance_squared_m2 > right.minimum_distance_squared_m2;
    }
    return left.cell_index > right.cell_index;
  }
};

}  // namespace

bool HitOrderLess(const Hit& left, const Hit& right) {
  if (left.distance_squared_m2 != right.distance_squared_m2) {
    return left.distance_squared_m2 < right.distance_squared_m2;
  }
  if (left.id_rank != right.id_rank) return left.id_rank < right.id_rank;
  return left.point_index < right.point_index;
}

CandidateKernel::CandidateKernel(std::vector<Point> points)
    : CandidateKernel(std::move(points), KernelBuildOptions{}) {}

CandidateKernel::CandidateKernel(std::vector<Point> points, KernelBuildOptions options)
    : source_points_(std::move(points)) {
  const uint32_t count = static_cast<uint32_t>(source_points_.size());
  point_ids_.reserve(count);
  std::vector<std::string> categories;
  categories.reserve(count);

  double min_x = std::numeric_limits<double>::infinity();
  double max_x = -std::numeric_limits<double>::infinity();
  double min_y = std::numeric_limits<double>::infinity();
  double max_y = -std::numeric_limits<double>::infinity();

  for (uint32_t i = 0; i < count; ++i) {
    const Point& point = source_points_[i];
    point_ids_.push_back(point.id);
    categories.push_back(point.category);
    min_x = std::min(min_x, point.x_m);
    max_x = std::max(max_x, point.x_m);
    min_y = std::min(min_y, point.y_m);
    max_y = std::max(max_y, point.y_m);
  }

  std::sort(categories.begin(), categories.end());
  categories.erase(std::unique(categories.begin(), categories.end()), categories.end());
  category_names_ = std::move(categories);
  category_index_.reserve(category_names_.size() * 2 + 1);
  for (uint16_t id = 0; id < category_names_.size(); ++id) {
    category_index_.emplace(category_names_[id], id);
  }

  std::vector<uint32_t> id_order(count);
  for (uint32_t i = 0; i < count; ++i) id_order[i] = i;
  std::sort(id_order.begin(), id_order.end(), [&](uint32_t left, uint32_t right) {
    const int compare = point_ids_[left].compare(point_ids_[right]);
    if (compare != 0) return compare < 0;
    return left < right;
  });

  id_lexicographic_rank_.resize(count);
  uint32_t next_rank = 0;
  for (uint32_t position = 0; position < count; ++position) {
    const uint32_t index = id_order[position];
    if (position > 0 &&
        point_ids_[index] != point_ids_[id_order[position - 1]]) {
      ++next_rank;
    }
    id_lexicographic_rank_[index] = next_rank;
  }

  records_.resize(count);
  for (uint32_t i = 0; i < count; ++i) {
    const Point& point = source_points_[i];
    Record& record = records_[i];
    record.x_m = point.x_m;
    record.y_m = point.y_m;
    record.crown_dm = point.crown_dm;
    record.height_dm = point.height_dm;
    record.id_rank = id_lexicographic_rank_[i];
    const auto category = category_index_.find(point.category);
    record.category_id = category == category_index_.end()
                             ? std::numeric_limits<uint16_t>::max()
                             : static_cast<uint16_t>(category->second);
  }

  if (count == 0) {
    origin_x_m_ = origin_y_m_ = 0.0;
    cell_size_m_ = 32.0;
    grid_width_ = grid_height_ = 1;
    cell_offsets_ = {0, 0};
    return;
  }

  if (!std::isfinite(min_x) || !std::isfinite(min_y)) {
    throw std::runtime_error("point coordinates must be finite");
  }

  const double span_x = std::max(1.0, max_x - min_x);
  const double span_y = std::max(1.0, max_y - min_y);
  const double area = span_x * span_y;
  const double target_cell_count =
      std::max(1.0, static_cast<double>(count) /
                         std::max(1.0, options.target_points_per_cell));
  const double adaptive_size = std::sqrt(area / target_cell_count);
  double selected_size = options.cell_size_m > 0.0 ? options.cell_size_m : adaptive_size;

  // Keep the grid practical for arbitrary external coordinate ranges.
  selected_size = std::max(selected_size, span_x / 256.0);
  selected_size = std::max(selected_size, span_y / 256.0);
  selected_size = std::max(selected_size, std::sqrt(area / 65536.0));
  cell_size_m_ = std::max(1.0, selected_size);
  origin_x_m_ = min_x;
  origin_y_m_ = min_y;
  grid_width_ = static_cast<int>(
      std::floor((max_x - origin_x_m_) / cell_size_m_)) + 1;
  grid_height_ = static_cast<int>(
      std::floor((max_y - origin_y_m_) / cell_size_m_)) + 1;
  grid_width_ = std::max(1, grid_width_);
  grid_height_ = std::max(1, grid_height_);

  const uint64_t cell_count64 =
      static_cast<uint64_t>(grid_width_) * static_cast<uint64_t>(grid_height_);
  if (cell_count64 > 1'000'000'000ULL) {
    throw std::runtime_error("spatial grid has too many cells");
  }
  const uint32_t cell_count = static_cast<uint32_t>(cell_count64);

  std::vector<uint32_t> counts(cell_count, 0);
  for (uint32_t i = 0; i < count; ++i) {
    const int cx = cell_index_x(records_[i].x_m);
    const int cy = cell_index_y(records_[i].y_m);
    const uint32_t cell = static_cast<uint32_t>(cy * grid_width_ + cx);
    ++counts[cell];
  }

  cell_offsets_.assign(cell_count + 1, 0);
  for (uint32_t cell = 0; cell < cell_count; ++cell) {
    cell_offsets_[cell + 1] = cell_offsets_[cell] + counts[cell];
  }

  std::vector<uint32_t> cursor = cell_offsets_;
  cell_indices_.resize(count);
  for (uint32_t i = 0; i < count; ++i) {
    const int cx = cell_index_x(records_[i].x_m);
    const int cy = cell_index_y(records_[i].y_m);
    const uint32_t cell = static_cast<uint32_t>(cy * grid_width_ + cx);
    cell_indices_[cursor[cell]++] = i;
  }

}

int32_t CandidateKernel::category_id(const std::string& category) const {
  const auto found = category_index_.find(category);
  if (found == category_index_.end()) return -1;
  return static_cast<int32_t>(found->second);
}

const std::string& CandidateKernel::category_name(uint16_t id) const {
  if (id >= category_names_.size()) {
    static const std::string unknown = "__unknown_category__";
    return unknown;
  }
  return category_names_[id];
}

const std::string& CandidateKernel::point_id(uint32_t index) const {
  return point_ids_.at(index);
}

const Point& CandidateKernel::point(uint32_t index) const {
  return source_points_.at(index);
}

int CandidateKernel::cell_index_x(double x_m) const {
  return static_cast<int>(std::floor((x_m - origin_x_m_) / cell_size_m_));
}

int CandidateKernel::cell_index_y(double y_m) const {
  return static_cast<int>(std::floor((y_m - origin_y_m_) / cell_size_m_));
}

bool CandidateKernel::matches_filters(const Record& record, const Query& query) const {
  if (query.category_id != -1 &&
      record.category_id != static_cast<uint16_t>(query.category_id)) {
    return false;
  }
  if (record.crown_dm < query.min_crown_dm ||
      record.crown_dm > query.max_crown_dm) {
    return false;
  }
  if (record.height_dm < query.min_height_dm ||
      record.height_dm > query.max_height_dm) {
    return false;
  }
  return true;
}

void CandidateKernel::add_top_hit(QueryResult& result, std::size_t limit,
                                  const Hit& candidate) const {
  if (result.hits.size() < limit) {
    result.hits.push_back(candidate);
    std::push_heap(result.hits.begin(), result.hits.end(), HitOrderLess);
  } else if (HitOrderLess(candidate, result.hits.front())) {
    std::pop_heap(result.hits.begin(), result.hits.end(), HitOrderLess);
    result.hits.back() = candidate;
    std::push_heap(result.hits.begin(), result.hits.end(), HitOrderLess);
  }
}

void CandidateKernel::query_into(const Query& query, QueryResult& result) const {
  result.hits.clear();
  result.cell_queue.clear();
  result.grid_cells_visited = 0;
  result.grid_points_evaluated = 0;
  result.radius_matches = 0;

  const uint32_t count = static_cast<uint32_t>(records_.size());
  if (count == 0 || query.limit == 0 || query.radius_m < 0.0) return;

  const size_t limit = static_cast<size_t>(query.limit);
  const double radius_squared = query.radius_m * query.radius_m;
  const double coordinate_epsilon =
      1e-10 * std::max({1.0, std::abs(query.x_m), std::abs(query.y_m), cell_size_m_});
  int x0 = cell_index_x(query.x_m - query.radius_m - coordinate_epsilon);
  int x1 = cell_index_x(query.x_m + query.radius_m + coordinate_epsilon);
  int y0 = cell_index_y(query.y_m - query.radius_m - coordinate_epsilon);
  int y1 = cell_index_y(query.y_m + query.radius_m + coordinate_epsilon);
  x0 = std::max(0, x0);
  y0 = std::max(0, y0);
  x1 = std::min(grid_width_ - 1, x1);
  y1 = std::min(grid_height_ - 1, y1);
  if (x0 <= x1 && y0 <= y1) {
    for (int cy = y0; cy <= y1; ++cy) {
      for (int cx = x0; cx <= x1; ++cx) {
        const uint32_t cell = static_cast<uint32_t>(cy * grid_width_ + cx);
        const double rectangle_x0 = origin_x_m_ + static_cast<double>(cx) * cell_size_m_;
        const double rectangle_x1 = rectangle_x0 + cell_size_m_;
        const double rectangle_y0 = origin_y_m_ + static_cast<double>(cy) * cell_size_m_;
        const double rectangle_y1 = rectangle_y0 + cell_size_m_;
        double dx_to_rectangle = 0.0;
        double dy_to_rectangle = 0.0;
        if (query.x_m < rectangle_x0) dx_to_rectangle = rectangle_x0 - query.x_m;
        else if (query.x_m > rectangle_x1) dx_to_rectangle = query.x_m - rectangle_x1;
        if (query.y_m < rectangle_y0) dy_to_rectangle = rectangle_y0 - query.y_m;
        else if (query.y_m > rectangle_y1) dy_to_rectangle = query.y_m - rectangle_y1;
        const double minimum_distance_squared =
            dx_to_rectangle * dx_to_rectangle + dy_to_rectangle * dy_to_rectangle;
        if (minimum_distance_squared <= radius_squared + 1e-9) {
          result.cell_queue.push_back({minimum_distance_squared, cell});
          std::push_heap(result.cell_queue.begin(), result.cell_queue.end(),
                         CellMinHeapOrder{});
        }
      }
    }
  }

  while (!result.cell_queue.empty()) {
    std::pop_heap(result.cell_queue.begin(), result.cell_queue.end(),
                  CellMinHeapOrder{});
    const CellCandidate cell_candidate = result.cell_queue.back();
    result.cell_queue.pop_back();

    const uint32_t cell = cell_candidate.cell_index;
    const uint32_t begin = cell_offsets_[cell];
    const uint32_t end = cell_offsets_[cell + 1];
    if (begin == end) continue;
    ++result.grid_cells_visited;

    for (uint32_t position = begin; position < end; ++position) {
      const uint32_t index = cell_indices_[position];
      const Record& record = records_[index];
      ++result.grid_points_evaluated;
      if (!matches_filters(record, query)) continue;

      const double dx = record.x_m - query.x_m;
      const double dy = record.y_m - query.y_m;
      const double distance_squared = dx * dx + dy * dy;
      if (distance_squared > radius_squared) continue;

      ++result.radius_matches;
      add_top_hit(result, limit, Hit{index, distance_squared, record.id_rank});
    }

    if (result.hits.size() == limit && !result.cell_queue.empty()) {
      const double worst_distance_squared = result.hits.front().distance_squared_m2;
      const double next_minimum_distance =
          result.cell_queue.front().minimum_distance_squared_m2;
      if (next_minimum_distance > worst_distance_squared + 1e-12) break;
    }
  }

  std::sort(result.hits.begin(), result.hits.end(), HitOrderLess);
}

QueryResult CandidateKernel::query(const Query& query) const {
  QueryResult result;
  query_into(query, result);
  return result;
}

std::vector<std::string> CandidateKernel::query_ids(const Query& query) const {
  QueryResult result = this->query(query);
  std::vector<std::string> ids;
  ids.reserve(result.hits.size());
  for (const Hit& hit : result.hits) {
    ids.push_back(point_ids_[hit.point_index]);
  }
  return ids;
}

}  // namespace landscape
