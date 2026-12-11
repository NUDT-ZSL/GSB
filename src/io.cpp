#include "io.hpp"

#include <algorithm>
#include <charconv>
#include <cctype>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <limits>
#include <optional>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <type_traits>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

namespace gsb::network::io {

namespace {

enum class PointColumn { id, coordinate, type, valid };
enum class EdgeColumn { from, to, band, observation, weight, voided };

struct HeaderMap {
    std::unordered_map<PointColumn, std::size_t> point;
    std::unordered_map<EdgeColumn, std::size_t> edge;
    bool point_header = false;
    bool edge_header = false;
};

std::string_view trim(std::string_view value) {
    while (!value.empty() &&
           std::isspace(static_cast<unsigned char>(value.front())) != 0) {
        value.remove_prefix(1);
    }
    while (!value.empty() &&
           std::isspace(static_cast<unsigned char>(value.back())) != 0) {
        value.remove_suffix(1);
    }
    return value;
}

std::string normalize_name(std::string_view value) {
    value = trim(value);
    std::string out;
    out.reserve(value.size());
    for (const unsigned char ch : value) {
        if (ch == '_' || ch == '-' || ch == '.' || ch == ':' || ch == '/' ||
            ch == '(' || ch == ')' || ch == '[' || ch == ']' ||
            std::isspace(ch) != 0) {
            continue;
        }
        out.push_back(static_cast<char>(std::tolower(ch)));
    }
    return out;
}

bool in_set(const std::string& value,
            std::initializer_list<std::string_view> choices) {
    for (const std::string_view choice : choices) {
        if (value == choice) {
            return true;
        }
    }
    return false;
}

std::optional<PointColumn> point_column(const std::string& name) {
    if (in_set(name, {"pointid", "point", "id", "pid", "code", "name",
                      "controlpoint", "点号", "控制点号", "编号", "点名"})) {
        return PointColumn::id;
    }
    if (in_set(name, {"coordinate", "coord", "x", "z", "height",
                      "approxcoordinate", "approximatecoordinate", "value",
                      "近似坐标", "近似坐标整数缩比值", "坐标", "坐标缩比",
                      "整数量化值"})) {
        return PointColumn::coordinate;
    }
    if (in_set(name, {"type", "pointtype", "kind", "category", "点类型",
                      "类型", "控制点类型"})) {
        return PointColumn::type;
    }
    if (in_set(name, {"valid", "validflag", "enabled", "active", "有效标志",
                      "有效", "是否有效"})) {
        return PointColumn::valid;
    }
    return std::nullopt;
}

std::optional<EdgeColumn> edge_column(const std::string& name) {
    if (in_set(name, {"from", "start", "source", "src", "u", "frompoint",
                      "startpoint", "起点", "起点点号", "始点"})) {
        return EdgeColumn::from;
    }
    if (in_set(name, {"to", "end", "target", "dst", "v", "topoint",
                      "endpoint", "终点点号", "终点", "止点"})) {
        return EdgeColumn::to;
    }
    if (in_set(name, {"band", "bandid", "channel", "observationband",
                      "波段", "波段标识", "观测波段"})) {
        return EdgeColumn::band;
    }
    if (in_set(name, {"observation", "obs", "measurement", "vector", "delta",
                      "d", "value", "观测", "观测向量", "观测向量整数量化值",
                      "整数量化值"})) {
        return EdgeColumn::observation;
    }
    if (in_set(name, {"weight", "w", "precision", "p", "边权", "权重",
                      "观测权"})) {
        return EdgeColumn::weight;
    }
    if (in_set(name, {"void", "voided", "disabled", "invalid", "deleted",
                      "canceled", "cancelled", "作废", "作废标记", "废弃"})) {
        return EdgeColumn::voided;
    }
    return std::nullopt;
}

char detect_delimiter(std::string_view line) {
    if (line.find('\t') != std::string_view::npos) {
        return '\t';
    }
    if (line.find(',') != std::string_view::npos) {
        return ',';
    }
    if (line.find(';') != std::string_view::npos) {
        return ';';
    }
    if (line.find('|') != std::string_view::npos) {
        return '|';
    }
    return '\t';
}

std::vector<std::string> split_line(std::string_view line, char delimiter) {
    std::vector<std::string> fields;
    if (delimiter == '\t' && line.find('\t') == std::string_view::npos) {
        std::size_t index = 0;
        while (index < line.size()) {
            while (index < line.size() &&
                   std::isspace(static_cast<unsigned char>(line[index])) != 0) {
                ++index;
            }
            const std::size_t begin = index;
            while (index < line.size() &&
                   std::isspace(static_cast<unsigned char>(line[index])) == 0) {
                ++index;
            }
            if (begin < index) {
                fields.emplace_back(line.substr(begin, index - begin));
            }
        }
        return fields;
    }
    std::size_t begin = 0;
    while (begin <= line.size()) {
        const std::size_t end = line.find(delimiter, begin);
        const std::size_t finish =
            end == std::string_view::npos ? line.size() : end;
        fields.emplace_back(trim(line.substr(begin, finish - begin)));
        if (end == std::string_view::npos) {
            break;
        }
        begin = end + 1;
    }
    return fields;
}

bool header_line(const std::vector<std::string>& fields, bool point_file) {
    for (const std::string& field : fields) {
        const std::string name = normalize_name(field);
        if (point_file ? point_column(name).has_value()
                       : edge_column(name).has_value()) {
            return true;
        }
    }
    return false;
}

HeaderMap parse_header(const std::vector<std::string>& fields, bool point_file) {
    HeaderMap map;
    for (std::size_t index = 0; index < fields.size(); ++index) {
        const std::string name = normalize_name(fields[index]);
        if (point_file) {
            if (const auto column = point_column(name); column.has_value()) {
                map.point.emplace(*column, index);
            }
        } else {
            if (const auto column = edge_column(name); column.has_value()) {
                map.edge.emplace(*column, index);
            }
        }
    }
    map.point_header = point_file;
    map.edge_header = !point_file;
    return map;
}

std::string field_at(const std::vector<std::string>& fields, std::size_t index,
                     std::string fallback = {}) {
    if (index < fields.size()) {
        return fields[index];
    }
    return fallback;
}

std::int64_t parse_i64(std::string_view value, std::int64_t fallback = 0) {
    value = trim(value);
    if (value.empty()) {
        return fallback;
    }
    std::int64_t result = 0;
    const auto parsed =
        std::from_chars(value.data(), value.data() + value.size(), result);
    if (parsed.ec == std::errc{} && parsed.ptr == value.data() + value.size()) {
        return result;
    }
    char* end = nullptr;
    const long double numeric = std::strtold(std::string(value).c_str(), &end);
    if (end != nullptr && *end == '\0' && std::isfinite(numeric)) {
        return static_cast<std::int64_t>(std::llround(numeric));
    }
    return fallback;
}

double parse_double(std::string_view value, double fallback = 0.0) {
    value = trim(value);
    if (value.empty()) {
        return fallback;
    }
    double result = 0.0;
    const auto parsed =
        std::from_chars(value.data(), value.data() + value.size(), result);
    if (parsed.ec == std::errc{} && parsed.ptr == value.data() + value.size()) {
        return result;
    }
    char* end = nullptr;
    const double numeric = std::strtod(std::string(value).c_str(), &end);
    if (end != nullptr && *end == '\0' && std::isfinite(numeric)) {
        return numeric;
    }
    return fallback;
}

bool parse_false_flag(std::string_view value, bool fallback) {
    const std::string normalized = normalize_name(value);
    if (normalized.empty()) {
        return fallback;
    }
    if (in_set(normalized, {"0", "false", "no", "n", "off", "invalid",
                            "disabled", "void", "voided", "无效", "否",
                            "作废", "关闭"})) {
        return false;
    }
    if (in_set(normalized, {"1", "true", "yes", "y", "on", "valid",
                            "enabled", "有效", "是", "正常"})) {
        return true;
    }
    return fallback;
}

bool parse_true_flag(std::string_view value, bool fallback) {
    const std::string normalized = normalize_name(value);
    if (normalized.empty()) {
        return fallback;
    }
    if (in_set(normalized, {"1", "true", "yes", "y", "on", "invalid",
                            "disabled", "void", "voided", "作废", "是",
                            "关闭"})) {
        return true;
    }
    if (in_set(normalized, {"0", "false", "no", "n", "off", "valid",
                            "enabled", "有效", "否", "正常"})) {
        return false;
    }
    return fallback;
}

template <typename Record, typename Loader>
void stream_records(const std::filesystem::path& path, std::size_t batch_size,
                    bool point_file, Loader&& loader) {
    std::ifstream input(path);
    if (!input) {
        throw std::runtime_error("cannot open input file: " + path.string());
    }
    std::string line;
    std::string first;
    while (std::getline(input, first)) {
        if (!first.empty() && first.back() == '\r') {
            first.pop_back();
        }
        if (!trim(first).empty()) {
            break;
        }
    }
    if (!first.empty() && first[0] == '\xEF' && first.size() >= 3 &&
        first[1] == '\xBB' && first[2] == '\xBF') {
        first.erase(0, 3);
    }

    const char delimiter = detect_delimiter(first);
    std::vector<std::string> first_fields = split_line(first, delimiter);
    const bool has_header = header_line(first_fields, point_file);
    const HeaderMap header =
        has_header ? parse_header(first_fields, point_file) : HeaderMap{};

    if (batch_size == 0) {
        batch_size = 1;
    }
    std::vector<Record> batch;
    batch.reserve(batch_size);
    const auto flush = [&]() {
        if (!batch.empty()) {
            loader(batch);
            batch.clear();
        }
    };

    const auto consume = [&](const std::string& raw) {
        if (trim(raw).empty() || raw.front() == '#') {
            return;
        }
        std::vector<std::string> fields = split_line(raw, delimiter);
        if constexpr (std::is_same_v<Record, PointInput>) {
            auto get = [&](PointColumn column, std::size_t fallback_index)
                -> std::string {
                if (has_header) {
                    const auto found = header.point.find(column);
                    return found == header.point.end()
                               ? std::string{}
                               : field_at(fields, found->second);
                }
                return field_at(fields, fallback_index);
            };
            PointInput point;
            point.id = get(PointColumn::id, 0);
            if (point.id.empty()) {
                return;
            }
            point.coordinate =
                parse_i64(get(PointColumn::coordinate, 1), 0);
            point.type = get(PointColumn::type, 2);
            point.valid =
                parse_false_flag(get(PointColumn::valid, 3), true);
            batch.push_back(std::move(point));
        } else {
            auto get = [&](EdgeColumn column, std::size_t fallback_index)
                -> std::string {
                if (has_header) {
                    const auto found = header.edge.find(column);
                    return found == header.edge.end()
                               ? std::string{}
                               : field_at(fields, found->second);
                }
                return field_at(fields, fallback_index);
            };
            EdgeInput edge;
            edge.from = get(EdgeColumn::from, 0);
            edge.to = get(EdgeColumn::to, 1);
            if (edge.from.empty() || edge.to.empty()) {
                return;
            }
            edge.band = get(EdgeColumn::band, 2);
            if (edge.band.empty()) {
                edge.band = "0";
            }
            edge.observation =
                parse_i64(get(EdgeColumn::observation, 3), 0);
            edge.weight =
                parse_double(get(EdgeColumn::weight, 4), 1.0);
            edge.voided =
                parse_true_flag(get(EdgeColumn::voided, 5), false);
            batch.push_back(std::move(edge));
        }
        if (batch.size() >= batch_size) {
            flush();
        }
    };

    if (!has_header) {
        consume(first);
    }
    while (std::getline(input, line)) {
        if (!line.empty() && line.back() == '\r') {
            line.pop_back();
        }
        consume(line);
    }
    flush();
}

std::string json_escape(std::string_view value) {
    std::string out;
    out.reserve(value.size() + 8);
    for (const char ch : value) {
        switch (ch) {
            case '"':
                out += "\\\"";
                break;
            case '\\':
                out += "\\\\";
                break;
            case '\b':
                out += "\\b";
                break;
            case '\f':
                out += "\\f";
                break;
            case '\n':
                out += "\\n";
                break;
            case '\r':
                out += "\\r";
                break;
            case '\t':
                out += "\\t";
                break;
            default:
                if (static_cast<unsigned char>(ch) < 0x20) {
                    std::ostringstream escaped;
                    escaped << "\\u" << std::hex << std::setw(4)
                            << std::setfill('0')
                            << static_cast<unsigned>(static_cast<unsigned char>(ch));
                    out += escaped.str();
                } else {
                    out.push_back(ch);
                }
                break;
        }
    }
    return out;
}

std::string number(double value) {
    if (value == 0.0) {
        return "0";
    }
    std::ostringstream out;
    out << std::setprecision(17) << value;
    return out.str();
}

void write_point_bands(const Result& result,
                       const std::filesystem::path& path) {
    std::ofstream out(path, std::ios::binary);
    out << "point_id\tband\tcorrection\tnumerator\tnormal_diag\tnormal_rhs\n";
    const auto& points = result.points();
    const auto& bands = result.bands();
    for (std::size_t point = 0; point < points.size(); ++point) {
        for (std::size_t band = 0; band < bands.size(); ++band) {
            const BandAccount& account = result.account(point, band);
            out << points[point].id << '\t' << bands[band] << '\t'
                << number(account.correction) << '\t'
                << number(account.numerator) << '\t'
                << number(account.normal_diag) << '\t'
                << number(account.normal_rhs) << '\n';
        }
    }
}

void write_normal_components(const Result& result,
                             const std::filesystem::path& path,
                             bool rhs) {
    std::ofstream out(path, std::ios::binary);
    out << "point_id\tband\tvalue\n";
    const auto& points = result.points();
    const auto& bands = result.bands();
    for (std::size_t point = 0; point < points.size(); ++point) {
        for (std::size_t band = 0; band < bands.size(); ++band) {
            const BandAccount& account = result.account(point, band);
            out << points[point].id << '\t' << bands[band] << '\t'
                << number(rhs ? account.normal_rhs : account.normal_diag)
                << '\n';
        }
    }
}

void write_normal_entries(const Result& result,
                          const std::filesystem::path& path,
                          const std::filesystem::path* csr_path) {
    std::ofstream out(path, std::ios::binary);
    std::ofstream csr;
    if (csr_path != nullptr) {
        csr.open(*csr_path, std::ios::binary);
    }
    out << "band\trow_index\trow_point\tcol_index\tcol_point\tkind\tvalue\n";
    if (csr) {
        csr << "entry_index\trow_index\trow_point\tcol_index\tcol_point\tband\tvalue\n";
    }
    const auto& points = result.points();
    const auto& bands = result.bands();
    const auto& entries = result.entries();
    const auto& offsets = result.band_offsets();
    const std::size_t stride = bands.size() + 1;
    std::uint64_t entry_index = 0;
    for (std::size_t row = 0; row < points.size(); ++row) {
        for (std::size_t band = 0; band < bands.size(); ++band) {
            const std::uint64_t begin = offsets[row * stride + band];
            const std::uint64_t end = offsets[row * stride + band + 1];
            for (std::uint64_t index = begin; index < end; ++index) {
                const CsrEntry& entry = entries[index];
                out << bands[band] << '\t' << row << '\t' << points[row].id
                    << '\t' << entry.col << '\t' << points[entry.col].id
                    << '\t' << (entry.col == row ? "diagonal" : "offdiagonal")
                    << '\t' << number(entry.value) << '\n';
                if (csr) {
                    csr << entry_index << '\t' << row << '\t' << points[row].id
                        << '\t' << entry.col << '\t' << points[entry.col].id
                        << '\t' << bands[band] << '\t' << number(entry.value)
                        << '\n';
                }
                ++entry_index;
            }
        }
    }
}

void write_row_offsets(const Result& result,
                       const std::filesystem::path& path) {
    std::ofstream out(path, std::ios::binary);
    out << "row_index\tpoint_id\trow_start\trow_end\tnnz";
    for (const std::string& band : result.bands()) {
        out << "\tnnz_band_" << band;
    }
    out << '\n';
    const auto& points = result.points();
    const auto& offsets = result.row_offsets();
    const auto& band_offsets = result.band_offsets();
    const std::size_t stride = result.bands().size() + 1;
    for (std::size_t row = 0; row < points.size(); ++row) {
        const std::uint64_t begin = offsets[row];
        const std::uint64_t end = offsets[row + 1];
        out << row << '\t' << points[row].id << '\t' << begin << '\t' << end
            << '\t' << (end - begin);
        for (std::size_t band = 0; band < result.bands().size(); ++band) {
            const std::uint64_t band_begin =
                band_offsets[row * stride + band];
            const std::uint64_t band_end =
                band_offsets[row * stride + band + 1];
            out << '\t' << (band_end - band_begin);
        }
        out << '\n';
    }
}

void write_row_intervals(const Result& result,
                         const std::filesystem::path& path) {
    std::ofstream out(path, std::ios::binary);
    out << "row_index\tpoint_id\tband\tband_start\tband_end\tnnz\t"
           "row_start\trow_end\tcontained\n";
    const auto& points = result.points();
    const auto& row_offsets = result.row_offsets();
    const auto& offsets = result.band_offsets();
    const std::size_t stride = result.bands().size() + 1;
    for (std::size_t row = 0; row < points.size(); ++row) {
        const std::uint64_t row_begin = row_offsets[row];
        const std::uint64_t row_end = row_offsets[row + 1];
        for (std::size_t band = 0; band < result.bands().size(); ++band) {
            const std::uint64_t begin = offsets[row * stride + band];
            const std::uint64_t end = offsets[row * stride + band + 1];
            const bool contained = begin >= row_begin && end <= row_end &&
                                   begin <= end;
            out << row << '\t' << points[row].id << '\t'
                << result.bands()[band] << '\t' << begin << '\t' << end
                << '\t' << (end - begin) << '\t' << row_begin << '\t'
                << row_end << '\t' << (contained ? 1 : 0) << '\n';
        }
    }
}

void write_point_verdicts(const Result& result,
                          const std::filesystem::path& path) {
    std::ofstream out(path, std::ios::binary);
    out << "point_id\tcoordinate\tpoint_type\tsource_valid\tdecision\ttrusted\t"
           "reason\tcorrection_total\taccepted_degree\tvoid_edges\t"
           "self_loops\tduplicate_edges\n";
    for (const PointOutcome& point : result.points()) {
        out << point.id << '\t' << point.coordinate << '\t' << point.type
            << '\t' << (point.source_valid ? 1 : 0) << '\t'
            << (point.accepted ? "accepted" : "rejected") << '\t'
            << (point.accepted ? "trusted" : "untrusted") << '\t'
            << point_reason_name(point.reason) << '\t'
            << number(point.correction_total) << '\t'
            << point.accepted_incident_edges << '\t'
            << point.void_incident_edges << '\t'
            << point.self_loop_incident_edges << '\t'
            << point.duplicate_incident_edges << '\n';
    }
}

void write_point_lists(const Result& result,
                       const std::filesystem::path& accepted_path,
                       const std::filesystem::path& rejected_path) {
    std::ofstream accepted(accepted_path, std::ios::binary);
    std::ofstream rejected(rejected_path, std::ios::binary);
    accepted << "point_id\tcoordinate\tpoint_type\treason\ttrusted\n";
    rejected << "point_id\tcoordinate\tpoint_type\treason\ttrusted\n";
    for (const PointOutcome& point : result.points()) {
        std::ofstream& target = point.accepted ? accepted : rejected;
        target << point.id << '\t' << point.coordinate << '\t' << point.type
               << '\t' << point_reason_name(point.reason) << '\t'
               << (point.accepted ? "trusted" : "untrusted") << '\n';
    }
}

void write_retest_edges(const Result& result,
                        const std::filesystem::path& path) {
    std::ofstream out(path, std::ios::binary);
    out << "issue_index\tfrom_point\tto_point\tband\tobservation\tweight\t"
           "voided\treasons\toccurrence_rank\tgroup_occurrences\n";
    std::uint64_t index = 0;
    for (const EdgeIssue& edge : result.retest_edges()) {
        out << index++ << '\t' << edge.from << '\t' << edge.to << '\t'
            << edge.band << '\t' << edge.observation << '\t'
            << number(edge.weight) << '\t' << (edge.voided ? 1 : 0) << '\t'
            << edge_issue_reasons(edge.reasons) << '\t'
            << edge.occurrence_rank << '\t' << edge.group_occurrences << '\n';
    }
}

}  // namespace

void load_points_file(const std::filesystem::path& path,
                      NetworkKernel& kernel,
                      std::size_t batch_size) {
    stream_records<PointInput>(
        path, batch_size, true,
        [&kernel](const std::vector<PointInput>& records) {
            kernel.add_points(records);
        });
}

void load_edges_file(const std::filesystem::path& path,
                     NetworkKernel& kernel,
                     std::size_t batch_size) {
    stream_records<EdgeInput>(
        path, batch_size, false,
        [&kernel](const std::vector<EdgeInput>& records) {
            kernel.add_edges(records);
        });
}

void write_result(const Result& result,
                  const std::filesystem::path& output_directory,
                  bool write_csr_entries) {
    std::filesystem::create_directories(output_directory);
    write_point_bands(result, output_directory / "point_bands.tsv");
    write_normal_components(result, output_directory / "normal_diag.tsv", false);
    write_normal_components(result, output_directory / "normal_rhs.tsv", true);
    const std::filesystem::path csr_path =
        output_directory / "csr_entries.tsv";
    write_normal_entries(result, output_directory / "normal_entries.tsv",
                         write_csr_entries ? &csr_path : nullptr);
    write_row_offsets(result, output_directory / "row_offsets.tsv");
    write_row_intervals(result,
                        output_directory / "row_nonzero_intervals.tsv");
    write_point_verdicts(result, output_directory / "point_verdicts.tsv");
    write_point_lists(result, output_directory / "accepted_points.tsv",
                      output_directory / "rejected_points.tsv");
    write_retest_edges(result, output_directory / "retest_edges.tsv");
    write_summary_json(result, output_directory / "report.json");
}

void write_summary_json(const Result& result,
                        const std::filesystem::path& path,
                        double extra_compute_ms) {
    std::ofstream out(path, std::ios::binary);
    const Stats& stats = result.stats();
    out << "{\n";
    out << "  \"format\": \"gsb-normal-equation-v1\",\n";
    out << "  \"schema\": \"csr-point-bands-with-row-ledger\",\n";
    out << "  \"bands\": [";
    for (std::size_t index = 0; index < result.bands().size(); ++index) {
        if (index != 0) {
            out << ", ";
        }
        out << '"' << json_escape(result.bands()[index]) << '"';
    }
    out << "],\n";
    out << "  \"correction_limit\": "
        << number(result.options().correction_limit) << ",\n";
    out << "  \"long_chain_threshold\": "
        << result.options().long_chain_threshold << ",\n";
    out << "  \"stats\": {\n";
    const auto field = [&out](const char* name, std::uint64_t value,
                              bool comma) {
        out << "    \"" << name << "\": " << value << (comma ? "," : "")
            << '\n';
    };
    field("input_point_rows", stats.input_point_rows, true);
    field("unique_points", stats.unique_points, true);
    field("duplicate_point_rows", stats.duplicate_point_rows, true);
    field("input_edges", stats.input_edges, true);
    field("accepted_edges", stats.accepted_edges, true);
    field("duplicate_edge_records", stats.duplicate_edge_records, true);
    field("voided_edge_records", stats.voided_edge_records, true);
    field("self_loop_edges", stats.self_loop_edges, true);
    field("invalid_endpoint_edges", stats.invalid_endpoint_edges, true);
    field("unknown_endpoint_edges", stats.unknown_endpoint_edges, true);
    field("retest_edges", stats.retest_edges, true);
    field("csr_nonzeros", stats.csr_nonzeros, true);
    field("band_count", stats.band_count, true);
    field("accepted_points", stats.accepted_points, true);
    field("rejected_points", stats.rejected_points, true);
    field("isolated_points", stats.isolated_points, true);
    field("self_loop_only_points", stats.self_loop_only_points, true);
    field("all_void_points", stats.all_void_points, true);
    field("correction_out_of_range_points",
          stats.correction_out_of_range_points, false);
    out << "  },\n";
    out << "  \"compute_ms\": ";
    if (extra_compute_ms >= 0.0) {
        out << number(extra_compute_ms);
    } else {
        out << number(result.elapsed_compute_ms());
    }
    out << "\n}\n";
}

}  // namespace gsb::network::io
