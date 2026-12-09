#include "landscape/model.hpp"

#include <algorithm>
#include <cctype>
#include <fstream>
#include <iomanip>
#include <map>
#include <sstream>
#include <stdexcept>

namespace landscape {
namespace {

std::vector<std::string> split_tab(const std::string& line) {
  std::vector<std::string> fields;
  std::size_t start = 0;
  while (true) {
    const std::size_t tab = line.find('\t', start);
    if (tab == std::string::npos) {
      fields.push_back(line.substr(start));
      break;
    }
    fields.push_back(line.substr(start, tab - start));
    start = tab + 1;
  }
  return fields;
}

std::string trim_copy(const std::string& value) {
  std::size_t begin = 0;
  while (begin < value.size() &&
         std::isspace(static_cast<unsigned char>(value[begin]))) {
    ++begin;
  }
  std::size_t end = value.size();
  while (end > begin &&
         std::isspace(static_cast<unsigned char>(value[end - 1]))) {
    --end;
  }
  return value.substr(begin, end - begin);
}

int64_t parse_i64(const std::string& value, int64_t fallback = 0) {
  const std::string trimmed = trim_copy(value);
  if (trimmed.empty()) return fallback;
  std::size_t consumed = 0;
  const long long parsed = std::stoll(trimmed, &consumed, 10);
  if (consumed != trimmed.size()) {
    throw std::runtime_error("invalid integer field: " + trimmed);
  }
  return static_cast<int64_t>(parsed);
}

std::map<std::string, std::size_t> header_index(const std::vector<std::string>& header) {
  std::map<std::string, std::size_t> index;
  for (std::size_t i = 0; i < header.size(); ++i) {
    index[trim_copy(header[i])] = i;
  }
  return index;
}

const std::string& field(const std::vector<std::string>& row,
                         const std::map<std::string, std::size_t>& header,
                         const std::string& name) {
  const auto found = header.find(name);
  if (found == header.end() || found->second >= row.size()) {
    static const std::string empty;
    return empty;
  }
  return row[found->second];
}

std::ifstream open_input(const std::string& path) {
  std::ifstream input(path);
  if (!input.good()) {
    throw std::runtime_error("cannot open input file: " + path);
  }
  return input;
}

}  // namespace

std::vector<PointFileRow> read_points_tsv(const std::string& path) {
  std::ifstream input = open_input(path);
  std::string line;
  std::map<std::string, std::size_t> header;
  std::vector<PointFileRow> rows;

  while (std::getline(input, line)) {
    if (!line.empty() && line.back() == '\r') line.pop_back();
    const std::string trimmed = trim_copy(line);
    if (trimmed.empty() || trimmed.front() == '#') continue;

    const std::vector<std::string> fields = split_tab(line);
    if (header.empty()) {
      header = header_index(fields);
      if (header.find("id") == header.end() || header.find("x_m") == header.end()) {
        throw std::runtime_error("points TSV missing id/x_m header: " + path);
      }
      continue;
    }

    PointFileRow row;
    row.id = trim_copy(field(fields, header, "id"));
    row.category = trim_copy(field(fields, header, "category"));
    row.x_m = parse_i64(field(fields, header, "x_m"));
    row.y_m = parse_i64(field(fields, header, "y_m"));
    row.crown_dm = parse_i64(field(fields, header, "crown_dm"));
    row.height_dm = parse_i64(field(fields, header, "height_dm"));
    row.provenance = trim_copy(field(fields, header, "provenance"));
    if (row.id.empty()) throw std::runtime_error("point row has empty id in " + path);
    rows.push_back(std::move(row));
  }
  return rows;
}

std::vector<QueryFileRow> read_queries_tsv(const std::string& path) {
  std::ifstream input = open_input(path);
  std::string line;
  std::map<std::string, std::size_t> header;
  std::vector<QueryFileRow> rows;

  while (std::getline(input, line)) {
    if (!line.empty() && line.back() == '\r') line.pop_back();
    const std::string trimmed = trim_copy(line);
    if (trimmed.empty() || trimmed.front() == '#') continue;

    const std::vector<std::string> fields = split_tab(line);
    if (header.empty()) {
      header = header_index(fields);
      if (header.find("query_id") == header.end() ||
          header.find("radius_m") == header.end()) {
        throw std::runtime_error("queries TSV missing query_id/radius_m header: " + path);
      }
      continue;
    }

    QueryFileRow row;
    row.query_id = trim_copy(field(fields, header, "query_id"));
    row.group = trim_copy(field(fields, header, "group"));
    row.combo_id = trim_copy(field(fields, header, "combo_id"));
    row.order = parse_i64(field(fields, header, "order"), static_cast<int64_t>(rows.size()));
    row.repeat_of = trim_copy(field(fields, header, "repeat_of"));
    row.x_m = parse_i64(field(fields, header, "x_m"));
    row.y_m = parse_i64(field(fields, header, "y_m"));
    row.radius_m = parse_i64(field(fields, header, "radius_m"), 1);
    row.limit = static_cast<uint32_t>(parse_i64(field(fields, header, "limit"), 32));
    row.category = trim_copy(field(fields, header, "category"));

    const std::string min_crown = field(fields, header, "min_crown_dm");
    const std::string max_crown = field(fields, header, "max_crown_dm");
    const std::string min_height = field(fields, header, "min_height_dm");
    const std::string max_height = field(fields, header, "max_height_dm");
    row.has_min_crown = !trim_copy(min_crown).empty();
    row.has_max_crown = !trim_copy(max_crown).empty();
    row.has_min_height = !trim_copy(min_height).empty();
    row.has_max_height = !trim_copy(max_height).empty();
    row.min_crown_dm = parse_i64(min_crown);
    row.max_crown_dm = parse_i64(max_crown);
    row.min_height_dm = parse_i64(min_height);
    row.max_height_dm = parse_i64(max_height);

    if (row.query_id.empty()) throw std::runtime_error("query row has empty query_id in " + path);
    rows.push_back(std::move(row));
  }
  return rows;
}

std::vector<ResultRow> read_result_tsv(const std::string& path) {
  std::ifstream input = open_input(path);
  std::string line;
  std::map<std::string, std::size_t> header;
  std::vector<ResultRow> rows;

  while (std::getline(input, line)) {
    if (!line.empty() && line.back() == '\r') line.pop_back();
    const std::string trimmed = trim_copy(line);
    if (trimmed.empty() || trimmed.front() == '#') continue;

    const std::vector<std::string> fields = split_tab(line);
    if (header.empty()) {
      header = header_index(fields);
      continue;
    }

    ResultRow row;
    row.query_id = trim_copy(field(fields, header, "query_id"));
    row.rank = static_cast<uint32_t>(parse_i64(field(fields, header, "rank")));
    row.point_index =
        static_cast<uint32_t>(parse_i64(field(fields, header, "point_index")));
    row.point_id = trim_copy(field(fields, header, "point_id"));
    row.distance_squared = std::stod(trim_copy(field(fields, header, "distance_squared")));
    rows.push_back(std::move(row));
  }
  return rows;
}

void write_points_tsv(const std::string& path, const std::vector<PointFileRow>& points) {
  std::ofstream out(path, std::ios::trunc);
  if (!out.good()) throw std::runtime_error("cannot write points file: " + path);
  out << "# landscape-points-v1\n";
  out << "id\tcategory\tx_m\ty_m\tcrown_dm\theight_dm\tprovenance\n";
  for (const PointFileRow& point : points) {
    out << point.id << '\t' << point.category << '\t' << point.x_m << '\t'
        << point.y_m << '\t' << point.crown_dm << '\t' << point.height_dm << '\t'
        << point.provenance << '\n';
  }
}

void write_queries_tsv(const std::string& path, const std::vector<QueryFileRow>& queries) {
  std::ofstream out(path, std::ios::trunc);
  if (!out.good()) throw std::runtime_error("cannot write queries file: " + path);
  out << "# landscape-queries-v1\n";
  out << "query_id\tgroup\tcombo_id\torder\trepeat_of\tx_m\ty_m\tradius_m\tlimit\t"
         "category\tmin_crown_dm\tmax_crown_dm\tmin_height_dm\tmax_height_dm\n";
  for (const QueryFileRow& query : queries) {
    out << query.query_id << '\t' << query.group << '\t' << query.combo_id << '\t'
        << query.order << '\t' << query.repeat_of << '\t' << query.x_m << '\t'
        << query.y_m << '\t' << query.radius_m << '\t' << query.limit << '\t'
        << query.category << '\t';
    if (query.has_min_crown) out << query.min_crown_dm;
    out << '\t';
    if (query.has_max_crown) out << query.max_crown_dm;
    out << '\t';
    if (query.has_min_height) out << query.min_height_dm;
    out << '\t';
    if (query.has_max_height) out << query.max_height_dm;
    out << '\n';
  }
}

void write_result_tsv(const std::string& path, const std::vector<ResultRow>& rows) {
  std::ofstream out(path, std::ios::trunc);
  if (!out.good()) throw std::runtime_error("cannot write result file: " + path);
  out << "# landscape-result-v1\n";
  out << "query_id\trank\tpoint_index\tpoint_id\tdistance_squared\n";
  out << std::setprecision(17);
  for (const ResultRow& row : rows) {
    out << row.query_id << '\t' << row.rank << '\t' << row.point_index << '\t'
        << row.point_id << '\t' << row.distance_squared << '\n';
  }
}

Query query_from_file_row(const QueryFileRow& row, int32_t category_id) {
  Query query;
  query.x_m = static_cast<double>(row.x_m);
  query.y_m = static_cast<double>(row.y_m);
  query.radius_m = static_cast<double>(row.radius_m);
  query.limit = row.limit;
  query.category_id = category_id;
  if (row.has_min_crown) query.min_crown_dm = static_cast<double>(row.min_crown_dm);
  if (row.has_max_crown) query.max_crown_dm = static_cast<double>(row.max_crown_dm);
  if (row.has_min_height) query.min_height_dm = static_cast<double>(row.min_height_dm);
  if (row.has_max_height) query.max_height_dm = static_cast<double>(row.max_height_dm);
  return query;
}

}  // namespace landscape
