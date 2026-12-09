#pragma once

#include <cstddef>
#include <cstdint>
#include <limits>
#include <string>
#include <vector>

namespace landscape {

inline constexpr uint32_t kUnlimitedCapacity = 0;

struct Point {
  std::string id;
  std::string category;
  double x_m = 0.0;
  double y_m = 0.0;
  double crown_dm = 0.0;
  double height_dm = 0.0;
};

struct Query {
  double x_m = 0.0;
  double y_m = 0.0;
  double radius_m = 1.0;
  uint32_t limit = 32;

  // -1 means no category restriction. Use CandidateKernel::category_id().
  int32_t category_id = -1;

  double min_crown_dm = -std::numeric_limits<double>::infinity();
  double max_crown_dm = std::numeric_limits<double>::infinity();
  double min_height_dm = -std::numeric_limits<double>::infinity();
  double max_height_dm = std::numeric_limits<double>::infinity();
};

struct Hit {
  uint32_t point_index = 0;
  double distance_squared_m2 = 0.0;
  uint32_t id_rank = 0;
};

struct CellCandidate {
  double minimum_distance_squared_m2 = 0.0;
  uint32_t cell_index = 0;
};

struct QueryResult {
  std::vector<Hit> hits;
  std::vector<CellCandidate> cell_queue;
  uint64_t grid_cells_visited = 0;
  uint64_t grid_points_evaluated = 0;
  uint64_t radius_matches = 0;
};

struct PointFileRow {
  std::string id;
  std::string category;
  int64_t x_m = 0;
  int64_t y_m = 0;
  int64_t crown_dm = 0;
  int64_t height_dm = 0;
  std::string provenance;

  bool operator==(const PointFileRow& other) const {
    return id == other.id && category == other.category && x_m == other.x_m &&
           y_m == other.y_m && crown_dm == other.crown_dm &&
           height_dm == other.height_dm && provenance == other.provenance;
  }
};

struct QueryFileRow {
  std::string query_id;
  std::string group;
  std::string combo_id;
  int64_t order = 0;
  std::string repeat_of;
  int64_t x_m = 0;
  int64_t y_m = 0;
  int64_t radius_m = 1;
  uint32_t limit = 32;
  std::string category;
  bool has_min_crown = false;
  bool has_max_crown = false;
  int64_t min_crown_dm = 0;
  int64_t max_crown_dm = 0;
  bool has_min_height = false;
  bool has_max_height = false;
  int64_t min_height_dm = 0;
  int64_t max_height_dm = 0;

  bool operator==(const QueryFileRow& other) const {
    return query_id == other.query_id && group == other.group &&
           combo_id == other.combo_id && order == other.order &&
           repeat_of == other.repeat_of && x_m == other.x_m &&
           y_m == other.y_m && radius_m == other.radius_m && limit == other.limit &&
           category == other.category && has_min_crown == other.has_min_crown &&
           has_max_crown == other.has_max_crown && min_crown_dm == other.min_crown_dm &&
           max_crown_dm == other.max_crown_dm && has_min_height == other.has_min_height &&
           has_max_height == other.has_max_height &&
           min_height_dm == other.min_height_dm &&
           max_height_dm == other.max_height_dm;
  }
};

struct ResultRow {
  std::string query_id;
  uint32_t rank = 0;
  uint32_t point_index = 0;
  std::string point_id;
  double distance_squared = 0.0;
};

std::vector<PointFileRow> read_points_tsv(const std::string& path);
std::vector<QueryFileRow> read_queries_tsv(const std::string& path);
std::vector<ResultRow> read_result_tsv(const std::string& path);

void write_points_tsv(const std::string& path, const std::vector<PointFileRow>& points);
void write_queries_tsv(const std::string& path, const std::vector<QueryFileRow>& queries);
void write_result_tsv(const std::string& path, const std::vector<ResultRow>& rows);

Query query_from_file_row(const QueryFileRow& row, int32_t category_id);

}  // namespace landscape
