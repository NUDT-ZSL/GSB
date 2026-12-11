#include "gauge_review/core.hpp"

#include <algorithm>
#include <array>
#include <cerrno>
#include <cctype>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <functional>
#include <iomanip>
#include <limits>
#include <map>
#include <numeric>
#include <set>
#include <sstream>
#include <string_view>
#include <thread>
#include <unordered_set>

#if defined(__unix__) || defined(__APPLE__)
#include <sys/resource.h>
#include <unistd.h>
#endif

namespace gauge_review {
namespace {

constexpr double kTiny = 1.0e-15;

std::string trim_copy(const std::string& text) {
    std::size_t begin = 0;
    while (begin < text.size() &&
           std::isspace(static_cast<unsigned char>(text[begin]))) {
        ++begin;
    }
    std::size_t end = text.size();
    while (end > begin &&
           std::isspace(static_cast<unsigned char>(text[end - 1]))) {
        --end;
    }
    return text.substr(begin, end - begin);
}

std::string lower_copy(std::string text) {
    for (char& ch : text) {
        ch = static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));
    }
    return text;
}

std::string normalize_header(std::string text) {
    text = trim_copy(text);
    if (text.size() >= 3 && static_cast<unsigned char>(text[0]) == 0xef &&
        static_cast<unsigned char>(text[1]) == 0xbb &&
        static_cast<unsigned char>(text[2]) == 0xbf) {
        text.erase(0, 3);
    }
    text = lower_copy(text);
    for (char& ch : text) {
        if (ch == ' ' || ch == '-' || ch == '.' || ch == '/' || ch == '(' ||
            ch == ')') {
            ch = '_';
        }
    }
    while (text.find("__") != std::string::npos) {
        text.replace(text.find("__"), 2, "_");
    }
    while (!text.empty() && text.front() == '_') text.erase(text.begin());
    while (!text.empty() && text.back() == '_') text.pop_back();
    return text;
}

std::vector<std::string> split_delimited(const std::string& line, char delimiter) {
    std::vector<std::string> fields;
    std::string current;
    bool quoted = false;
    for (std::size_t i = 0; i < line.size(); ++i) {
        const char ch = line[i];
        if (ch == '"') {
            if (quoted && i + 1 < line.size() && line[i + 1] == '"') {
                current.push_back('"');
                ++i;
            } else {
                quoted = !quoted;
            }
        } else if (ch == delimiter && !quoted) {
            fields.push_back(trim_copy(current));
            current.clear();
        } else {
            current.push_back(ch);
        }
    }
    fields.push_back(trim_copy(current));
    return fields;
}

std::vector<std::string> split_whitespace(const std::string& line) {
    std::istringstream stream(line);
    std::vector<std::string> fields;
    std::string field;
    while (stream >> field) fields.push_back(field);
    return fields;
}

char detect_delimiter(const std::string& line) {
    const char candidates[] = {',', '\t', ';', '|'};
    char best = ',';
    std::size_t best_count = 0;
    for (char candidate : candidates) {
        const std::size_t count =
            static_cast<std::size_t>(std::count(line.begin(), line.end(), candidate));
        if (count > best_count) {
            best = candidate;
            best_count = count;
        }
    }
    return best_count == 0 ? ' ' : best;
}

bool parse_double_strict(const std::string& text, double& out) {
    const std::string trimmed = trim_copy(text);
    if (trimmed.empty()) return false;
    char* end = nullptr;
    errno = 0;
    const double value = std::strtod(trimmed.c_str(), &end);
    if (errno != 0 || end == trimmed.c_str() || *end != '\0' ||
        !std::isfinite(value)) {
        return false;
    }
    out = value;
    return true;
}

bool flag_is_marked(const std::string& raw) {
    const std::string flag = lower_copy(trim_copy(raw));
    if (flag.empty()) return false;
    if (flag == "0" || flag == "0.0" || flag == "false" || flag == "no" ||
        flag == "n" || flag == "normal" || flag == "ok" || flag == "none" ||
        flag == "正常" || flag == "普通" || flag == "否") {
        return false;
    }
    if (flag == "1" || flag == "1.0" || flag == "true" || flag == "yes" ||
        flag == "y" || flag == "是") {
        return true;
    }
    return flag.find("outlier") != std::string::npos ||
           flag.find("extreme") != std::string::npos ||
           flag.find("anomal") != std::string::npos ||
           flag.find("abnormal") != std::string::npos ||
           flag.find("bad") != std::string::npos ||
           flag.find("离群") != std::string::npos ||
           flag.find("极端") != std::string::npos ||
           flag.find("异常") != std::string::npos;
}

std::string canonical_decision(std::string decision) {
    decision = lower_copy(trim_copy(decision));
    if (decision == "pass" || decision == "release" || decision == "accept" ||
        decision == "accepted" || decision == "ok" || decision == "good" ||
        decision == "可放行" || decision == "放行") {
        return "pass";
    }
    if (decision == "retest" || decision == "review" || decision == "reject" ||
        decision == "needs_retest" || decision == "需复测" || decision == "复测") {
        return "retest";
    }
    if (decision == "not_evaluated" || decision == "excluded" ||
        decision == "boundary" || decision == "skip" ||
        decision == "不参与" || decision == "不参与能力判定") {
        return "not_evaluated";
    }
    return decision.empty() ? "not_evaluated" : decision;
}

std::string format_number(double value) {
    if (!std::isfinite(value)) return "0";
    std::ostringstream stream;
    stream << std::setprecision(12) << value;
    return stream.str();
}

std::string json_escape(const std::string& value) {
    std::string out;
    out.reserve(value.size() + 8);
    for (unsigned char ch : value) {
        switch (ch) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (ch < 0x20) {
                    char buffer[8];
                    std::snprintf(buffer, sizeof(buffer), "\\u%04x", ch);
                    out += buffer;
                } else {
                    out.push_back(static_cast<char>(ch));
                }
        }
    }
    return out;
}

std::string quoted(const std::string& value) {
    return "\"" + json_escape(value) + "\"";
}

struct HeaderMap {
    int batch = -1;
    int gauge = -1;
    int operator_id = -1;
    int part = -1;
    int replicate = -1;
    int value = -1;
    int timestamp = -1;
    int anomaly = -1;
    int decision = -1;
    int record = -1;
    int arrival = -1;
    bool has_header = false;
    char delimiter = ',';
};

int find_column(const std::vector<std::string>& headers,
                const std::vector<std::string>& aliases) {
    std::unordered_map<std::string, int> index;
    for (int i = 0; i < static_cast<int>(headers.size()); ++i) {
        index[normalize_header(headers[i])] = i;
    }
    for (const std::string& alias : aliases) {
        const auto it = index.find(normalize_header(alias));
        if (it != index.end()) return it->second;
    }
    return -1;
}

HeaderMap parse_header(const std::vector<std::string>& fields, char delimiter) {
    HeaderMap map;
    map.has_header = true;
    map.delimiter = delimiter;
    map.batch = find_column(fields, {"batch_id", "batch", "lot_id", "lot",
                                     "batch_no", "批次", "批次号"});
    map.gauge = find_column(fields, {"gauge_id", "gage_id", "gauge", "gage",
                                     "instrument_id", "tool_id", "量具编号", "量具"});
    map.operator_id = find_column(fields, {"operator_id", "operator",
                                           "appraiser_id", "appraiser", "op_id",
                                           "操作者", "操作员"});
    map.part = find_column(fields, {"part_id", "part", "workpiece_id",
                                    "workpiece", "sample_id", "工件编号", "工件"});
    map.replicate = find_column(fields, {"replicate_id", "replicate",
                                         "repeat_index", "repeat", "repetition",
                                         "trial", "rep", "重复"});
    map.value = find_column(fields, {"value", "measured_value", "measurement",
                                     "reading", "measure", "读数", "测量值"});
    map.timestamp = find_column(fields, {"timestamp", "measured_at", "time",
                                         "datetime", "measurement_time",
                                         "测量时刻", "时刻"});
    map.anomaly = find_column(fields, {"anomaly_flag", "outlier_flag",
                                       "abnormal_flag", "flag", "status",
                                       "异常标记", "异常读数标记"});
    map.record = find_column(fields, {"record_id", "reading_id", "id", "记录号"});
    map.arrival = find_column(fields, {"arrival_order", "order", "sequence", "seq"});
    return map;
}

bool is_comment_or_blank(const std::string& line) {
    const std::string trimmed = trim_copy(line);
    return trimmed.empty() || trimmed.front() == '#';
}

bool looks_like_header(const std::vector<std::string>& fields) {
    for (const std::string& field : fields) {
        const std::string normalized = normalize_header(field);
        if (normalized == "batch_id" || normalized == "batch" ||
            normalized == "operator_id" || normalized == "operator" ||
            normalized == "value" || normalized == "measured_value") {
            return true;
        }
    }
    return false;
}

struct RawRow {
    Reading reading;
    bool ok = false;
};

struct LedgerLayout {
    HeaderMap header;
    bool valid = false;
    std::string error;
};

bool read_first_data_line(std::ifstream& input, std::string& line) {
    while (std::getline(input, line)) {
        if (!is_comment_or_blank(line)) return true;
    }
    return false;
}

LedgerLayout detect_layout(const std::string& path, std::string& error) {
    LedgerLayout layout;
    std::ifstream input(path);
    if (!input) {
        error = "cannot open ledger: " + path;
        return layout;
    }
    std::string line;
    if (!read_first_data_line(input, line)) {
        error = "ledger is empty: " + path;
        return layout;
    }
    const char delimiter = detect_delimiter(line);
    std::vector<std::string> fields =
        delimiter == ' ' ? split_whitespace(line) : split_delimited(line, delimiter);
    if (looks_like_header(fields)) {
        layout.header = parse_header(fields, delimiter);
        if (layout.header.batch < 0 || layout.header.operator_id < 0 ||
            layout.header.part < 0 || layout.header.value < 0) {
            error = "ledger header is missing required batch/operator/part/value columns";
            return layout;
        }
    } else {
        layout.header.has_header = false;
        layout.header.delimiter = delimiter;
        if (fields.size() >= 10) {
            layout.header.record = 0;
            layout.header.batch = 1;
            layout.header.gauge = 2;
            layout.header.operator_id = 3;
            layout.header.part = 4;
            layout.header.replicate = 5;
            layout.header.value = 6;
            layout.header.timestamp = 7;
            layout.header.anomaly = 8;
            layout.header.arrival = 9;
        } else {
            layout.header.batch = 0;
            layout.header.gauge = 1;
            layout.header.operator_id = 2;
            layout.header.part = 3;
            layout.header.replicate = 4;
            layout.header.value = 5;
            layout.header.timestamp = 6;
            layout.header.anomaly = 7;
        }
    }
    layout.valid = true;
    return layout;
}

std::vector<std::string> split_row(const std::string& line, char delimiter) {
    if (delimiter == ' ') return split_whitespace(line);
    std::vector<std::string> fields = split_delimited(line, delimiter);
    if (fields.size() == 1) {
        const std::vector<std::string> whitespace = split_whitespace(line);
        if (whitespace.size() > 1) return whitespace;
    }
    return fields;
}

bool parse_row(const std::vector<std::string>& fields, const HeaderMap& header,
               std::uint32_t line_number, Reading& reading, ParseIssue& issue) {
    auto get = [&](int index) -> const std::string* {
        if (index < 0 || index >= static_cast<int>(fields.size())) return nullptr;
        return &fields[static_cast<std::size_t>(index)];
    };
    const std::string* batch = get(header.batch);
    const std::string* op = get(header.operator_id);
    const std::string* part = get(header.part);
    const std::string* value = get(header.value);
    if (batch == nullptr || op == nullptr || part == nullptr || value == nullptr ||
        trim_copy(*batch).empty()) {
        issue = {"missing_fields", line_number, "row is missing a required field"};
        return false;
    }
    double parsed_value = 0.0;
    if (!parse_double_strict(*value, parsed_value)) {
        issue = {"nonfinite_or_invalid_value", line_number,
                 "measurement is not a finite number: " + trim_copy(*value)};
        return false;
    }
    reading.batch_id = trim_copy(*batch);
    reading.operator_id = trim_copy(*op);
    reading.part_id = trim_copy(*part);
    reading.value = parsed_value;
    reading.source_line = line_number;
    if (const std::string* gauge = get(header.gauge)) {
        reading.gauge_id = trim_copy(*gauge);
    }
    if (const std::string* replicate = get(header.replicate)) {
        reading.replicate_id = trim_copy(*replicate);
    }
    if (reading.replicate_id.empty()) {
        reading.replicate_id = std::to_string(line_number);
    }
    if (const std::string* timestamp = get(header.timestamp)) {
        reading.timestamp = trim_copy(*timestamp);
    }
    if (const std::string* flag = get(header.anomaly)) {
        reading.anomaly_flag = trim_copy(*flag);
        reading.marked = flag_is_marked(reading.anomaly_flag);
    }
    return true;
}

std::string_view trim_view(std::string_view text) {
    while (!text.empty() &&
           std::isspace(static_cast<unsigned char>(text.front()))) {
        text.remove_prefix(1);
    }
    while (!text.empty() &&
           std::isspace(static_cast<unsigned char>(text.back()))) {
        text.remove_suffix(1);
    }
    return text;
}

bool parse_row_fast(const std::string& line, const HeaderMap& header,
                    std::uint32_t line_number, Reading& reading,
                    ParseIssue& issue) {
    const int max_index = std::max({header.batch, header.gauge, header.operator_id,
                                    header.part, header.replicate, header.value,
                                    header.timestamp, header.anomaly, header.record,
                                    header.arrival});
    if (max_index < 0 || max_index >= 32) return false;
    std::array<std::string_view, 32> fields{};
    int index = 0;
    std::size_t begin = 0;
    for (std::size_t i = 0; i <= line.size(); ++i) {
        if (i == line.size() || line[i] == header.delimiter) {
            if (index >= static_cast<int>(fields.size())) return false;
            fields[static_cast<std::size_t>(index++)] =
                trim_view(std::string_view(line).substr(begin, i - begin));
            begin = i + 1;
        }
    }
    if (index <= max_index) {
        issue = {"missing_fields", line_number, "row is missing a required field"};
        return false;
    }
    const std::string_view batch = fields[header.batch];
    const std::string_view op = fields[header.operator_id];
    const std::string_view part = fields[header.part];
    const std::string_view value_text = fields[header.value];
    if (batch.empty() || value_text.empty()) {
        issue = {"missing_fields", line_number, "row is missing a required field"};
        return false;
    }
    std::string value_copy(value_text);
    double parsed_value = 0.0;
    if (!parse_double_strict(value_copy, parsed_value)) {
        issue = {"nonfinite_or_invalid_value", line_number,
                 "measurement is not a finite number: " + value_copy};
        return false;
    }
    reading.batch_id.assign(batch.data(), batch.size());
    reading.operator_id.assign(op.data(), op.size());
    reading.part_id.assign(part.data(), part.size());
    reading.value = parsed_value;
    reading.source_line = line_number;
    if (header.gauge >= 0) {
        reading.gauge_id.assign(fields[header.gauge].data(), fields[header.gauge].size());
    }
    if (header.replicate >= 0) {
        reading.replicate_id.assign(fields[header.replicate].data(),
                                    fields[header.replicate].size());
    }
    if (reading.replicate_id.empty()) {
        reading.replicate_id = std::to_string(line_number);
    }
    if (header.timestamp >= 0) {
        reading.timestamp.assign(fields[header.timestamp].data(),
                                 fields[header.timestamp].size());
    }
    if (header.anomaly >= 0) {
        reading.anomaly_flag.assign(fields[header.anomaly].data(),
                                    fields[header.anomaly].size());
        reading.marked = flag_is_marked(reading.anomaly_flag);
    }
    return true;
}

struct BatchData {
    std::string batch_id;
    std::string gauge_id;
    std::vector<Reading> readings;
};

struct WorkingCell {
    std::string operator_id;
    std::string part_id;
    std::vector<Reading> readings;
    std::vector<double> imputed;
    double mean = 0.0;
    double median = 0.0;
};

struct Components {
    double repeatability = 0.0;
    double operator_component = 0.0;
    double interaction = 0.0;
    double reproducibility = 0.0;
    double part = 0.0;
    double grr = 0.0;
    double total = 0.0;
    double sigma_gauge = 0.0;
    double metric = 0.0;
};

struct OutlierWork {
    std::vector<OutlierDiagnostic> outliers;
    std::vector<double> imputed;
};

struct AnovaAccumulator {
    AnovaTable table;
    int reading_count = 0;
    int cell_count = 0;
    int operator_count = 0;
    int part_count = 0;
    double repeat_effective = 0.0;
    double operator_effective = 0.0;
    double part_effective = 0.0;
};

std::vector<WorkingCell> build_cells(const BatchData& batch,
                                     const std::vector<Reading>& readings);
std::vector<std::string> unique_operators(const std::vector<WorkingCell>& cells);
std::vector<std::string> unique_parts(const std::vector<WorkingCell>& cells);
bool all_cells_constant(const std::vector<WorkingCell>& cells);
double robust_scale(const std::vector<WorkingCell>& cells);
OutlierWork diagnose_and_impute(WorkingCell& cell, double scale,
                                const std::string& batch_id, double threshold);
AnovaAccumulator compute_anova(const std::vector<WorkingCell>& cells);
Components components_from_anova(const AnovaTable& table, double repeat_effective,
                                 double operator_effective, double part_effective);
double delta_standard_error(const AnovaTable& table, const Components& components,
                            double repeat_effective, double operator_effective,
                            double part_effective);
std::string cell_combination(const std::string& op, const std::string& part);
void add_boundary(BatchResult& result, const std::string& batch_id,
                  const std::string& op, const std::string& part,
                  const std::string& reason, const std::string& detail, int readings,
                  double value);
void evaluate_bias(BatchResult& result, const std::vector<WorkingCell>& cells,
                   const AnovaTable& table, double repeat_effective,
                   const Config& config);

class LedgerReader {
public:
    LedgerReader(const std::string& path, LedgerLayout layout,
                 std::streampos start = 0,
                 std::streampos end = std::streampos(-1),
                 bool expect_header = true,
                 std::uint32_t start_line = 0)
        : path_(path),
          layout_(std::move(layout)),
          input_(path),
          end_offset_(end),
          header_pending_(expect_header) {
        if (start_line > 0) line_number_ = start_line - 1;
        if (start > 0) input_.seekg(start);
    }

    bool ok() const { return static_cast<bool>(input_); }

    // Returns false at end of file.  On a row-level parse error the issue is
    // emitted and the row skipped; on a stream error `error` is set.
    bool next(Reading& reading, bool& end, ParseIssue& issue, bool& has_issue,
              std::string& error) {
        std::string line;
        while (true) {
            if (end_offset_ >= 0) {
                const std::streampos pos = input_.tellg();
                if (pos >= 0 && pos >= end_offset_) {
                    end = true;
                    return false;
                }
            }
            if (!std::getline(input_, line)) break;
            ++line_number_;
            if (is_comment_or_blank(line)) continue;
            if (header_pending_) {
                header_pending_ = false;
                std::vector<std::string> fields =
                    split_row(line, layout_.header.delimiter);
                if (looks_like_header(fields)) continue;
            }
            has_issue = false;
            if (line.find('"') == std::string::npos) {
                ParseIssue fast_issue;
                if (parse_row_fast(line, layout_.header, line_number_, reading,
                                   fast_issue)) {
                    end = false;
                    return true;
                }
                if (!fast_issue.kind.empty()) {
                    issue = std::move(fast_issue);
                    has_issue = true;
                    return true;
                }
            }
            std::vector<std::string> fields = split_row(line, layout_.header.delimiter);
            if (parse_row(fields, layout_.header, line_number_, reading, issue)) {
                end = false;
                return true;
            }
            has_issue = true;
            return true;
        }
        if (input_.bad()) {
            error = "I/O error while reading ledger";
            return false;
        }
        end = true;
        return false;
    }

private:
    std::string path_;
    LedgerLayout layout_;
    std::ifstream input_;
    std::uint32_t line_number_ = 0;
    std::streampos end_offset_ = std::streampos(-1);
    bool header_pending_ = true;
};

}  // namespace

namespace {

void render_string_array(std::ostream& out,
                         const std::vector<std::string>& values) {
    out << "[";
    for (std::size_t i = 0; i < values.size(); ++i) {
        if (i != 0) out << ", ";
        out << quoted(values[i]);
    }
    out << "]";
}

void render_boundary_entry(std::ostream& out, const BoundaryEntry& entry,
                           int indent) {
    const std::string pad(static_cast<std::size_t>(indent), ' ');
    out << pad << "{\n";
    out << pad << "  \"batch_id\": " << quoted(entry.batch_id) << ",\n";
    out << pad << "  \"operator_id\": " << quoted(entry.operator_id) << ",\n";
    out << pad << "  \"part_id\": " << quoted(entry.part_id) << ",\n";
    out << pad << "  \"combination\": " << quoted(entry.combination) << ",\n";
    out << pad << "  \"reason\": " << quoted(entry.reason) << ",\n";
    out << pad << "  \"detail\": " << quoted(entry.detail) << ",\n";
    out << pad << "  \"readings\": " << entry.readings << ",\n";
    out << pad << "  \"value\": " << format_number(entry.value) << "\n";
    out << pad << "}";
}

void render_outlier(std::ostream& out, const OutlierDiagnostic& item,
                    int indent) {
    const std::string pad(static_cast<std::size_t>(indent), ' ');
    out << pad << "{\n";
    out << pad << "  \"batch_id\": " << quoted(item.batch_id) << ",\n";
    out << pad << "  \"operator_id\": " << quoted(item.operator_id) << ",\n";
    out << pad << "  \"part_id\": " << quoted(item.part_id) << ",\n";
    out << pad << "  \"replicate_id\": " << quoted(item.replicate_id) << ",\n";
    out << pad << "  \"timestamp\": " << quoted(item.timestamp) << ",\n";
    out << pad << "  \"value\": " << format_number(item.value) << ",\n";
    out << pad << "  \"zscore\": " << format_number(item.zscore) << ",\n";
    out << pad << "  \"replacement\": " << format_number(item.replacement) << ",\n";
    out << pad << "  \"line\": " << item.line << ",\n";
    out << pad << "  \"marked\": " << (item.marked ? "true" : "false") << ",\n";
    out << pad << "  \"excluded\": " << (item.excluded ? "true" : "false") << ",\n";
    out << pad << "  \"imputed\": " << (item.imputed ? "true" : "false") << ",\n";
    out << pad << "  \"reason\": " << quoted(item.reason) << "\n";
    out << pad << "}";
}

void render_bias(std::ostream& out, const BiasDiagnostic& bias, int indent) {
    const std::string pad(static_cast<std::size_t>(indent), ' ');
    out << "{\n";
    out << pad << "  \"detected\": " << (bias.detected ? "true" : "false") << ",\n";
    out << pad << "  \"operator_id\": " << quoted(bias.operator_id) << ",\n";
    out << pad << "  \"offset\": " << format_number(bias.offset) << ",\n";
    out << pad << "  \"effect_size\": " << format_number(bias.effect_size) << ",\n";
    out << pad << "  \"zscore\": " << format_number(bias.zscore) << ",\n";
    out << pad << "  \"direction\": " << quoted(bias.direction) << ",\n";
    out << pad << "  \"reason\": " << quoted(bias.reason) << ",\n";
    out << pad << "  \"operators\": [";
    for (std::size_t i = 0; i < bias.operators.size(); ++i) {
        const OperatorDiagnostic& item = bias.operators[i];
        if (i != 0) out << ",";
        out << "\n" << pad << "    {\n";
        out << pad << "      \"operator_id\": " << quoted(item.operator_id) << ",\n";
        out << pad << "      \"mean\": " << format_number(item.mean) << ",\n";
        out << pad << "      \"effect\": " << format_number(item.effect) << ",\n";
        out << pad << "      \"standard_error\": " << format_number(item.standard_error) << ",\n";
        out << pad << "      \"zscore\": " << format_number(item.zscore) << ",\n";
        out << pad << "      \"readings\": " << item.readings << ",\n";
        out << pad << "      \"flagged\": " << (item.flagged ? "true" : "false") << "\n";
        out << pad << "    }";
    }
    if (!bias.operators.empty()) out << "\n" << pad << "  ";
    out << "],\n";
    out << pad << "  \"affected_combinations\": [";
    for (std::size_t i = 0; i < bias.affected_combinations.size(); ++i) {
        const OffsetCellDiagnostic& item = bias.affected_combinations[i];
        if (i != 0) out << ",";
        out << "\n" << pad << "    {\n";
        out << pad << "      \"operator_id\": " << quoted(item.operator_id) << ",\n";
        out << pad << "      \"part_id\": " << quoted(item.part_id) << ",\n";
        out << pad << "      \"operator_mean\": " << format_number(item.operator_mean) << ",\n";
        out << pad << "      \"peer_mean\": " << format_number(item.peer_mean) << ",\n";
        out << pad << "      \"offset\": " << format_number(item.offset) << ",\n";
        out << pad << "      \"direction_sign\": " << item.direction_sign << ",\n";
        out << pad << "      \"standard_error\": " << format_number(item.standard_error) << ",\n";
        out << pad << "      \"zscore\": " << format_number(item.zscore) << ",\n";
        out << pad << "      \"reason\": " << quoted(item.reason) << "\n";
        out << pad << "    }";
    }
    if (!bias.affected_combinations.empty()) out << "\n" << pad << "  ";
    out << "]\n";
    out << pad << "}";
}

void render_batch(std::ostream& out, const BatchResult& batch) {
    out << "    {\n";
    out << "      \"batch_id\": " << quoted(batch.batch_id) << ",\n";
    out << "      \"gauge_id\": " << quoted(batch.gauge_id) << ",\n";
    out << "      \"eligible\": " << (batch.eligible ? "true" : "false") << ",\n";
    out << "      \"available\": " << (batch.available ? "true" : "false") << ",\n";
    out << "      \"decision\": " << quoted(batch.decision) << ",\n";
    out << "      \"decision_reasons\": ";
    render_string_array(out, batch.decision_reasons);
    out << ",\n";
    out << "      \"n_operators\": " << batch.n_operators << ",\n";
    out << "      \"n_parts\": " << batch.n_parts << ",\n";
    out << "      \"n_cells\": " << batch.n_cells << ",\n";
    out << "      \"n_readings\": " << batch.n_readings << ",\n";
    out << "      \"n_analyzed_readings\": " << batch.n_analyzed_readings << ",\n";
    out << "      \"n_retained_readings\": " << batch.n_retained_readings << ",\n";
    out << "      \"tolerance_available\": "
        << (batch.tolerance_available ? "true" : "false") << ",\n";
    out << "      \"tolerance\": " << format_number(batch.tolerance) << ",\n";
    out << "      \"repeatability_variance\": "
        << format_number(batch.repeatability_variance) << ",\n";
    out << "      \"reproducibility_variance\": "
        << format_number(batch.reproducibility_variance) << ",\n";
    out << "      \"combined_metric\": " << format_number(batch.combined_metric) << ",\n";
    out << "      \"percent_grr\": " << format_number(batch.percent_grr) << ",\n";
    out << "      \"ci95_low\": " << format_number(batch.ci95_low) << ",\n";
    out << "      \"ci95_high\": " << format_number(batch.ci95_high) << ",\n";

    const VarianceComponents& vc = batch.variance_components;
    out << "      \"variance_components\": {\n";
    out << "        \"repeatability\": " << format_number(vc.repeatability) << ",\n";
    out << "        \"operator\": " << format_number(vc.operator_component) << ",\n";
    out << "        \"interaction\": " << format_number(vc.interaction) << ",\n";
    out << "        \"reproducibility\": " << format_number(vc.reproducibility) << ",\n";
    out << "        \"part\": " << format_number(vc.part) << ",\n";
    out << "        \"grr\": " << format_number(vc.grr) << ",\n";
    out << "        \"total\": " << format_number(vc.total) << ",\n";
    out << "        \"repeatability_sd\": " << format_number(vc.repeatability_sd) << ",\n";
    out << "        \"reproducibility_sd\": " << format_number(vc.reproducibility_sd) << ",\n";
    out << "        \"grr_sd\": " << format_number(vc.grr_sd) << ",\n";
    out << "        \"total_sd\": " << format_number(vc.total_sd) << "\n";
    out << "      },\n";

    const AnovaTable& a = batch.anova;
    out << "      \"anova\": {\n";
    out << "        \"ss_operator\": " << format_number(a.ss_operator) << ",\n";
    out << "        \"ss_part\": " << format_number(a.ss_part) << ",\n";
    out << "        \"ss_interaction\": " << format_number(a.ss_interaction) << ",\n";
    out << "        \"ss_repeatability\": " << format_number(a.ss_repeatability) << ",\n";
    out << "        \"ms_operator\": " << format_number(a.ms_operator) << ",\n";
    out << "        \"ms_part\": " << format_number(a.ms_part) << ",\n";
    out << "        \"ms_interaction\": " << format_number(a.ms_interaction) << ",\n";
    out << "        \"ms_repeatability\": " << format_number(a.ms_repeatability) << ",\n";
    out << "        \"df_operator\": " << a.df_operator << ",\n";
    out << "        \"df_part\": " << a.df_part << ",\n";
    out << "        \"df_interaction\": " << a.df_interaction << ",\n";
    out << "        \"df_repeatability\": " << a.df_repeatability << ",\n";
    out << "        \"repeat_effective\": " << a.repeat_effective << ",\n";
    out << "        \"operator_effective\": " << a.operator_effective << ",\n";
    out << "        \"part_effective\": " << a.part_effective << "\n";
    out << "      },\n";

    const MetricSummary& metric = batch.metric;
    out << "      \"metric\": {\n";
    out << "        \"defined\": " << (metric.defined ? "true" : "false") << ",\n";
    out << "        \"primary\": " << quoted(metric.primary) << ",\n";
    out << "        \"percent_grr\": " << format_number(metric.percent_grr) << ",\n";
    out << "        \"combined_metric\": " << format_number(metric.combined_metric) << ",\n";
    out << "        \"study_percent_grr\": " << format_number(metric.study_percent_grr) << ",\n";
    out << "        \"tolerance_percent_grr\": " << format_number(metric.tolerance_percent_grr) << ",\n";
    out << "        \"tolerance_available\": "
        << (metric.tolerance_available ? "true" : "false") << ",\n";
    out << "        \"tolerance\": " << format_number(metric.tolerance) << ",\n";
    out << "        \"capability_index\": " << format_number(metric.capability_index) << ",\n";
    out << "        \"standard_error\": " << format_number(metric.standard_error) << ",\n";
    out << "        \"ci95_low\": " << format_number(metric.ci95_low) << ",\n";
    out << "        \"ci95_high\": " << format_number(metric.ci95_high) << ",\n";
    out << "        \"ci95_width\": " << format_number(metric.ci95_width) << ",\n";
    out << "        \"nominal_coverage\": " << format_number(metric.nominal_coverage) << ",\n";
    out << "        \"z_used\": " << format_number(metric.z_used) << ",\n";
    out << "        \"interval_method\": " << quoted(metric.interval_method) << ",\n";
    out << "        \"ci95\": {\n";
    out << "          \"low\": " << format_number(metric.ci95_low) << ",\n";
    out << "          \"high\": " << format_number(metric.ci95_high) << ",\n";
    out << "          \"width\": " << format_number(metric.ci95_width) << ",\n";
    out << "          \"nominal_coverage\": " << format_number(metric.nominal_coverage) << ",\n";
    out << "          \"method\": " << quoted(metric.interval_method) << "\n";
    out << "        }\n";
    out << "      },\n";

    out << "      \"bias\": ";
    render_bias(out, batch.bias, 6);
    out << ",\n";

    out << "      \"outliers\": [";
    for (std::size_t i = 0; i < batch.outliers.size(); ++i) {
        if (i != 0) out << ",";
        out << "\n";
        render_outlier(out, batch.outliers[i], 8);
    }
    if (!batch.outliers.empty()) out << "\n      ";
    out << "],\n";

    out << "      \"boundary_exclusions\": [";
    for (std::size_t i = 0; i < batch.boundary_exclusions.size(); ++i) {
        if (i != 0) out << ",";
        out << "\n";
        render_boundary_entry(out, batch.boundary_exclusions[i], 8);
    }
    if (!batch.boundary_exclusions.empty()) out << "\n      ";
    out << "],\n";

    out << "      \"missing_cells\": ";
    render_string_array(out, batch.missing_cells);
    out << ",\n";

    const ReferenceComparison& ref = batch.reference;
    out << "      \"reference\": {\n";
    out << "        \"found\": " << (ref.found ? "true" : "false") << ",\n";
    out << "        \"has_metric\": " << (ref.has_metric ? "true" : "false") << ",\n";
    out << "        \"has_decision\": " << (ref.has_decision ? "true" : "false") << ",\n";
    out << "        \"decision_match\": " << (ref.decision_match ? "true" : "false") << ",\n";
    out << "        \"covers\": " << (ref.covers ? "true" : "false") << ",\n";
    out << "        \"metric_abs_diff\": " << format_number(ref.metric_abs_diff) << ",\n";
    out << "        \"metric_rel_diff\": " << format_number(ref.metric_rel_diff) << ",\n";
    out << "        \"reference_decision\": " << quoted(ref.reference_decision) << "\n";
    out << "      }\n";
    out << "    }";
}

}  // namespace

void write_json(std::ostream& out, const ReviewReport& report,
                bool include_timing) {
    out << "{\n";
    out << "  \"schema\": " << quoted(report.schema) << ",\n";
    out << "  \"kernel\": " << quoted(report.kernel) << ",\n";
    out << "  \"methodology\": {\n";
    out << "    \"design\": \"crossed_random_gage_rr\",\n";
    out << "    \"estimator\": \"method_of_moments_anova\",\n";
    out << "    \"interval\": \"satterthwaite_delta_conservative\",\n";
    out << "    \"outlier_policy\": \"list_then_median_impute_single_reading\",\n";
    out << "    \"boundary_policy\": \"explicit_list_and_exclude_combination\",\n";
    out << "    \"pass_threshold\": " << format_number(report.config.pass_threshold) << ",\n";
    out << "    \"nominal_coverage\": " << format_number(report.config.confidence) << ",\n";
    out << "    \"interval_z\": " << format_number(report.config.interval_z) << ",\n";
    out << "    \"group_order\": " << quoted(report.config.group_order) << ",\n";
    out << "    \"interval_config\": " << quoted(report.config.interval_config) << "\n";
    out << "  },\n";
    out << "  \"batches\": [";
    for (std::size_t i = 0; i < report.batches.size(); ++i) {
        if (i != 0) out << ",";
        out << "\n";
        render_batch(out, report.batches[i]);
    }
    if (!report.batches.empty()) out << "\n  ";
    out << "],\n";

    const Summary& s = report.summary;
    out << "  \"summary\": {\n";
    out << "    \"batch_count\": " << s.batch_count << ",\n";
    out << "    \"total_readings\": " << s.total_readings << ",\n";
    out << "    \"evaluated_batches\": " << s.evaluated_batches << ",\n";
    out << "    \"boundary_batches\": " << s.boundary_batches << ",\n";
    out << "    \"pass_batches\": " << s.pass_batches << ",\n";
    out << "    \"retest_batches\": " << s.retest_batches << ",\n";
    out << "    \"not_evaluated_batches\": " << s.not_evaluated_batches << ",\n";
    out << "    \"reference_batches\": " << s.reference_batches << ",\n";
    out << "    \"reference_decisions\": " << s.reference_decisions << ",\n";
    out << "    \"decision_mismatches\": " << s.decision_mismatches << ",\n";
    out << "    \"coverage_n\": " << s.coverage_n << ",\n";
    out << "    \"coverage_covered\": " << s.coverage_covered << ",\n";
    out << "    \"coverage_ratio\": " << format_number(s.coverage_ratio) << ",\n";
    out << "    \"maximum_metric_abs_error\": " << format_number(s.maximum_metric_abs_error) << ",\n";
    out << "    \"mean_metric_abs_error\": " << format_number(s.mean_metric_abs_error) << ",\n";
    out << "    \"outlier_count\": " << s.outlier_count << ",\n";
    out << "    \"outlier_batches\": " << s.outlier_batches << ",\n";
    out << "    \"bias_batches\": " << s.bias_batches << ",\n";
    out << "    \"bias_combinations\": " << s.bias_combinations << ",\n";
    out << "    \"boundary_combinations\": " << s.boundary_combinations << ",\n";
    out << "    \"malformed_rows\": " << s.malformed_rows << ",\n";
    out << "    \"nonfinite_values\": " << s.nonfinite_values << ",\n";
    out << "    \"missing_fields\": " << s.missing_fields << ",\n";
    out << "    \"silent_boundary_drops\": " << s.silent_boundary_drops << ",\n";
    out << "    \"pass_threshold\": " << format_number(s.pass_threshold) << ",\n";
    out << "    \"group_order\": " << quoted(s.group_order) << ",\n";
    out << "    \"interval_config\": " << quoted(s.interval_config) << "\n";
    out << "  },\n";

    out << "  \"boundary_list\": [";
    for (std::size_t i = 0; i < report.boundary_list.size(); ++i) {
        if (i != 0) out << ",";
        out << "\n";
        render_boundary_entry(out, report.boundary_list[i], 4);
    }
    if (!report.boundary_list.empty()) out << "\n  ";
    out << "],\n";

    out << "  \"outlier_list\": [";
    for (std::size_t i = 0; i < report.outlier_list.size(); ++i) {
        if (i != 0) out << ",";
        out << "\n";
        render_outlier(out, report.outlier_list[i], 4);
    }
    if (!report.outlier_list.empty()) out << "\n  ";
    out << "],\n";

    out << "  \"bias_list\": [";
    for (std::size_t i = 0; i < report.bias_list.size(); ++i) {
        if (i != 0) out << ",";
        out << "\n";
        render_bias(out, report.bias_list[i], 4);
    }
    if (!report.bias_list.empty()) out << "\n  ";
    out << "],\n";

    out << "  \"parse_issues\": [";
    for (std::size_t i = 0; i < report.parse_issues.size(); ++i) {
        if (i != 0) out << ",";
        out << "\n    {\n";
        out << "      \"kind\": " << quoted(report.parse_issues[i].kind) << ",\n";
        out << "      \"line\": " << report.parse_issues[i].line << ",\n";
        out << "      \"detail\": " << quoted(report.parse_issues[i].detail) << "\n";
        out << "    }";
    }
    if (!report.parse_issues.empty()) out << "\n  ";
    out << "]";
    if (include_timing) {
        out << ",\n  \"timing\": {\n";
        out << "    \"parse_ns\": " << report.parse_ns << ",\n";
        out << "    \"analyze_ns\": " << report.analyze_ns << ",\n";
        out << "    \"elapsed_ns\": " << report.elapsed_ns << ",\n";
        out << "    \"peak_rss_mib\": " << format_number(report.peak_rss_mib) << "\n";
        out << "  }";
    }
    out << "\n}\n";
}

std::string render_json(const ReviewReport& report, bool include_timing) {
    std::ostringstream out;
    write_json(out, report, include_timing);
    return out.str();
}

std::string render_csv(const ReviewReport& report) {
    std::ostringstream out;
    out << "batch_id,gauge_id,decision,available,n_operators,n_parts,n_readings,"
           "repeatability_variance,reproducibility_variance,grr_variance,"
           "study_percent_grr,percent_grr,ci95_low,ci95_high,outliers,"
           "bias_operator,bias_combinations,boundary_exclusions,"
           "reference_decision,decision_match,metric_abs_diff,coverage\n";
    for (const BatchResult& batch : report.batches) {
        out << "\"" << json_escape(batch.batch_id) << "\","
            << "\"" << json_escape(batch.gauge_id) << "\","
            << batch.decision << ","
            << (batch.available ? 1 : 0) << ","
            << batch.n_operators << ","
            << batch.n_parts << ","
            << batch.n_readings << ","
            << format_number(batch.repeatability_variance) << ","
            << format_number(batch.reproducibility_variance) << ","
            << format_number(batch.variance_components.grr) << ","
            << format_number(batch.combined_metric) << ","
            << format_number(batch.percent_grr) << ","
            << format_number(batch.ci95_low) << ","
            << format_number(batch.ci95_high) << ","
            << batch.outliers.size() << ","
            << "\"" << json_escape(batch.bias.operator_id) << "\","
            << batch.bias.affected_combinations.size() << ","
            << batch.boundary_exclusions.size() << ","
            << "\"" << json_escape(batch.reference.reference_decision) << "\","
            << (batch.reference.decision_match ? 1 : 0) << ","
            << format_number(batch.reference.metric_abs_diff) << ","
            << (batch.reference.covers ? 1 : 0) << "\n";
    }
    return out.str();
}

namespace {

BatchResult evaluate_batch_data(const BatchData& batch,
                                const ReferenceRow* reference,
                                const Config& config);
void evaluate_bias(BatchResult& result, const std::vector<WorkingCell>& cells,
                   const AnovaTable& table, double repeat_effective,
                   const Config& config);

bool file_looks_like_json(const std::string& text) {
    for (char ch : text) {
        if (std::isspace(static_cast<unsigned char>(ch))) continue;
        return ch == '{' || ch == '[';
    }
    return false;
}

std::string extract_json_string(const std::string& object, const std::string& key) {
    const std::string needle = "\"" + key + "\"";
    std::size_t pos = object.find(needle);
    if (pos == std::string::npos) return "";
    pos = object.find(':', pos + needle.size());
    if (pos == std::string::npos) return "";
    pos = object.find('"', pos + 1);
    if (pos == std::string::npos) return "";
    std::string out;
    bool escaped = false;
    for (++pos; pos < object.size(); ++pos) {
        const char ch = object[pos];
        if (escaped) {
            out.push_back(ch);
            escaped = false;
        } else if (ch == '\\') {
            escaped = true;
        } else if (ch == '"') {
            break;
        } else {
            out.push_back(ch);
        }
    }
    return out;
}

bool extract_json_number(const std::string& object, const std::string& key,
                         double& out) {
    const std::string needle = "\"" + key + "\"";
    std::size_t pos = object.find(needle);
    if (pos == std::string::npos) return false;
    pos = object.find(':', pos + needle.size());
    if (pos == std::string::npos) return false;
    ++pos;
    while (pos < object.size() &&
           std::isspace(static_cast<unsigned char>(object[pos]))) {
        ++pos;
    }
    char* end = nullptr;
    errno = 0;
    const double value = std::strtod(object.c_str() + pos, &end);
    if (errno != 0 || end == object.c_str() + pos || !std::isfinite(value)) {
        return false;
    }
    out = value;
    return true;
}

std::vector<std::string> json_objects(const std::string& text) {
    std::vector<std::string> objects;
    bool in_string = false;
    bool escaped = false;
    std::vector<std::size_t> starts;
    for (std::size_t i = 0; i < text.size(); ++i) {
        const char ch = text[i];
        if (in_string) {
            if (escaped) {
                escaped = false;
            } else if (ch == '\\') {
                escaped = true;
            } else if (ch == '"') {
                in_string = false;
            }
            continue;
        }
        if (ch == '"') {
            in_string = true;
        } else if (ch == '{') {
            starts.push_back(i);
        } else if (ch == '}') {
            if (!starts.empty()) {
                const std::size_t begin = starts.back();
                starts.pop_back();
                objects.push_back(text.substr(begin, i - begin + 1));
            }
        }
    }
    return objects;
}

std::unordered_map<std::string, ReferenceRow> parse_reference_json(
    const std::string& text) {
    std::unordered_map<std::string, ReferenceRow> rows;
    for (const std::string& object : json_objects(text)) {
        if (object.find("\"batches\"") != std::string::npos) continue;
        const std::string batch = extract_json_string(object, "batch_id");
        if (batch.empty()) continue;
        ReferenceRow row;
        row.batch_id = batch;
        const std::string decision = extract_json_string(object, "decision");
        if (!decision.empty()) {
            row.decision = canonical_decision(decision);
            row.has_decision = true;
        }
        double metric = 0.0;
        if (extract_json_number(object, "combined_metric", metric) ||
            extract_json_number(object, "percent_grr", metric) ||
            extract_json_number(object, "study_percent_grr", metric)) {
            row.metric = metric;
            row.has_metric = true;
        }
        rows[batch] = row;
    }
    return rows;
}

std::unordered_map<std::string, ReferenceRow> parse_reference_csv(
    const std::string& text, const std::string& path) {
    std::unordered_map<std::string, ReferenceRow> rows;
    std::istringstream stream(text);
    std::string line;
    std::uint32_t line_number = 0;
    HeaderMap header;
    int decision_index = -1;
    int metric_index = -1;
    bool have_header = false;
    while (std::getline(stream, line)) {
        ++line_number;
        if (is_comment_or_blank(line)) continue;
        const char delimiter = detect_delimiter(line);
        std::vector<std::string> fields = split_row(line, delimiter);
        if (!have_header) {
            have_header = true;
            if (looks_like_header(fields)) {
                header = parse_header(fields, delimiter);
                decision_index =
                    find_column(fields, {"decision", "status", "result",
                                         "verdict", "结论", "判定"});
                metric_index =
                    find_column(fields, {"combined_metric", "percent_grr",
                                         "study_percent_grr", "metric",
                                         "指标"});
                continue;
            }
            header.has_header = false;
            header.batch = 0;
        }
        auto value_at = [&](int index) -> std::string {
            if (index < 0 || index >= static_cast<int>(fields.size())) return "";
            return trim_copy(fields[static_cast<std::size_t>(index)]);
        };
        std::string batch = value_at(header.batch);
        std::string decision;
        double metric = 0.0;
        bool has_metric = false;
        if (header.has_header) {
            decision = value_at(decision_index);
            if (metric_index >= 0) {
                has_metric = parse_double_strict(value_at(metric_index), metric);
            }
        } else {
            if (fields.size() > 1) decision = value_at(1);
            if (fields.size() > 2) {
                has_metric = parse_double_strict(value_at(2), metric);
            }
        }
        if (batch.empty()) continue;
        ReferenceRow row;
        row.batch_id = batch;
        if (!decision.empty()) {
            row.decision = canonical_decision(decision);
            row.has_decision = true;
        }
        row.metric = metric;
        row.has_metric = has_metric;
        rows[batch] = row;
    }
    (void)path;
    (void)line_number;
    return rows;
}

void accumulate_orphan_reading(BatchData& batch, const Reading& reading) {
    if (batch.batch_id.empty()) batch.batch_id = reading.batch_id;
    if (batch.gauge_id.empty()) batch.gauge_id = reading.gauge_id;
    batch.readings.push_back(reading);
}

struct BatchRange {
    std::streampos start = 0;
    std::streampos end = 0;
    std::uint32_t start_line = 0;
};

bool scan_batch_ranges(const std::string& path, const LedgerLayout& layout,
                       std::vector<BatchRange>& ranges, std::string& error) {
    std::ifstream input(path);
    if (!input) {
        error = "cannot open ledger: " + path;
        return false;
    }
    std::unordered_set<std::string> seen;
    std::string current;
    std::streampos current_start = 0;
    std::uint32_t current_line = 0;
    bool header_pending = layout.header.has_header;
    std::string line;
    std::uint32_t line_number = 0;
    while (true) {
        const std::streampos line_start = input.tellg();
        if (!std::getline(input, line)) break;
        ++line_number;
        if (is_comment_or_blank(line)) continue;
        if (header_pending) {
            header_pending = false;
            continue;
        }
        std::string batch;
        if (layout.header.batch == 0) {
            const std::size_t delimiter = line.find(layout.header.delimiter);
            batch = trim_copy(line.substr(0, delimiter));
        } else {
            std::vector<std::string> fields = split_row(line, layout.header.delimiter);
            if (layout.header.batch >= 0 &&
                layout.header.batch < static_cast<int>(fields.size())) {
                batch = trim_copy(fields[static_cast<std::size_t>(layout.header.batch)]);
            }
        }
        if (batch.empty()) continue;
        if (batch != current) {
            if (!current.empty()) {
                ranges.push_back({current_start, line_start, current_line});
                seen.insert(current);
            }
            if (seen.count(batch) != 0) {
                error = "ledger batches are not contiguous";
                return false;
            }
            current = batch;
            current_start = line_start;
            current_line = line_number;
        }
    }
    if (!current.empty()) {
        ranges.push_back({current_start, std::streampos(-1), current_line});
    }
    return true;
}

void evaluate_range_group(
    const std::string& path, const LedgerLayout& layout,
    const std::unordered_map<std::string, ReferenceRow>& references,
    const Config& config, const std::vector<BatchRange>& ranges,
    std::size_t begin, std::size_t end, std::vector<BatchResult>& results,
    std::vector<ParseIssue>& issues) {
    for (std::size_t i = begin; i < end; ++i) {
        LedgerReader reader(path, layout, ranges[i].start, ranges[i].end, false,
                            ranges[i].start_line);
        if (!reader.ok()) return;
        Reading reading;
        bool at_end = false;
        ParseIssue issue;
        bool has_issue = false;
        std::string error;
        BatchData current;
        while (reader.next(reading, at_end, issue, has_issue, error)) {
            if (has_issue) {
                issues.push_back(issue);
                continue;
            }
            if (!current.batch_id.empty() && reading.batch_id != current.batch_id) {
                const auto it = references.find(current.batch_id);
                const ReferenceRow* reference =
                    it == references.end() ? nullptr : &it->second;
                results.push_back(evaluate_batch_data(current, reference, config));
                current = BatchData{};
            }
            accumulate_orphan_reading(current, reading);
        }
        if (!current.batch_id.empty()) {
            const auto it = references.find(current.batch_id);
            const ReferenceRow* reference =
                it == references.end() ? nullptr : &it->second;
            results.push_back(evaluate_batch_data(current, reference, config));
        }
    }
}

void append_result(ReviewReport& report, std::vector<BatchResult>& results,
                   BatchData& batch,
                   const std::unordered_map<std::string, ReferenceRow>& references) {
    const auto it = references.find(batch.batch_id);
    const ReferenceRow* reference =
        it == references.end() ? nullptr : &it->second;
    results.push_back(evaluate_batch_data(batch, reference, report.config));
    batch.readings.clear();
    batch.gauge_id.clear();
    batch.batch_id.clear();
}

void finalize_report(ReviewReport& report, std::vector<BatchResult>&& results) {
    std::sort(results.begin(), results.end(),
              [](const BatchResult& a, const BatchResult& b) {
                  return a.batch_id < b.batch_id;
              });
    report.batches = std::move(results);

    Summary& summary = report.summary;
    summary.batch_count = static_cast<int>(report.batches.size());
    summary.total_readings = 0;
    summary.pass_threshold = report.config.pass_threshold;
    summary.group_order = report.config.group_order;
    summary.interval_config = report.config.interval_config;
    double metric_error_sum = 0.0;
    int metric_error_count = 0;
    for (BatchResult& batch : report.batches) {
        summary.total_readings += batch.n_readings;
        if (batch.eligible) ++summary.evaluated_batches;
        else ++summary.boundary_batches;
        if (batch.decision == "pass") {
            ++summary.pass_batches;
        } else if (batch.decision == "retest") {
            ++summary.retest_batches;
        } else {
            ++summary.not_evaluated_batches;
        }
        if (batch.reference.found) ++summary.reference_batches;
        if (batch.reference.has_decision) ++summary.reference_decisions;
        if (batch.reference.has_decision && !batch.reference.decision_match) {
            ++summary.decision_mismatches;
        }
        if (batch.reference.has_metric) {
            ++summary.coverage_n;
            if (batch.reference.covers) ++summary.coverage_covered;
            metric_error_sum += batch.reference.metric_abs_diff;
            ++metric_error_count;
            summary.maximum_metric_abs_error =
                std::max(summary.maximum_metric_abs_error,
                         batch.reference.metric_abs_diff);
        }
        for (const OutlierDiagnostic& outlier : batch.outliers) {
            report.outlier_list.push_back(outlier);
            ++summary.outlier_count;
        }
        if (!batch.outliers.empty()) ++summary.outlier_batches;
        for (const BoundaryEntry& entry : batch.boundary_exclusions) {
            report.boundary_list.push_back(entry);
        }
        if (batch.bias.detected) {
            report.bias_list.push_back(batch.bias);
            ++summary.bias_batches;
            summary.bias_combinations +=
                static_cast<int>(batch.bias.affected_combinations.size());
        }
    }
    summary.coverage_ratio =
        summary.coverage_n > 0
            ? static_cast<double>(summary.coverage_covered) / summary.coverage_n
            : 0.0;
    summary.mean_metric_abs_error =
        metric_error_count > 0 ? metric_error_sum / metric_error_count : 0.0;
    summary.boundary_combinations = static_cast<int>(report.boundary_list.size());
    for (const ParseIssue& issue : report.parse_issues) {
        if (issue.kind == "missing_fields") ++summary.missing_fields;
        if (issue.kind == "nonfinite_or_invalid_value") ++summary.nonfinite_values;
        ++summary.malformed_rows;
    }
    std::sort(report.outlier_list.begin(), report.outlier_list.end(),
              [](const OutlierDiagnostic& a, const OutlierDiagnostic& b) {
                  if (a.batch_id != b.batch_id) return a.batch_id < b.batch_id;
                  if (a.operator_id != b.operator_id) return a.operator_id < b.operator_id;
                  if (a.part_id != b.part_id) return a.part_id < b.part_id;
                  if (a.replicate_id != b.replicate_id) return a.replicate_id < b.replicate_id;
                  return a.line < b.line;
              });
    std::sort(report.boundary_list.begin(), report.boundary_list.end(),
              [](const BoundaryEntry& a, const BoundaryEntry& b) {
                  if (a.batch_id != b.batch_id) return a.batch_id < b.batch_id;
                  if (a.operator_id != b.operator_id) return a.operator_id < b.operator_id;
                  if (a.part_id != b.part_id) return a.part_id < b.part_id;
                  return a.reason < b.reason;
              });
    std::sort(report.bias_list.begin(), report.bias_list.end(),
              [](const BiasDiagnostic& a, const BiasDiagnostic& b) {
                  return a.operator_id < b.operator_id;
              });
}

}  // namespace

std::unordered_map<std::string, ReferenceRow> parse_reference(
    const std::string& path, std::string& error) {
    std::ifstream input(path);
    if (!input) {
        error = "cannot open reference: " + path;
        return {};
    }
    std::ostringstream buffer;
    buffer << input.rdbuf();
    const std::string text = buffer.str();
    if (file_looks_like_json(text)) return parse_reference_json(text);
    return parse_reference_csv(text, path);
}

ReviewReport review_ledger(
    const std::string& ledger_path,
    const std::unordered_map<std::string, ReferenceRow>& references,
    const Config& config,
    std::string& error) {
    const long long start = now_ns();
    ReviewReport report;
    report.config = config;

    LedgerLayout layout = detect_layout(ledger_path, error);
    if (!layout.valid) return report;

    // The ledger preamble is part of the business contract and can carry the
    // pass threshold used by an independent reference file.
    if (report.config.pass_threshold == 10.0) {
        std::ifstream preamble(ledger_path);
        std::string line;
        while (std::getline(preamble, line) && is_comment_or_blank(line)) {
            const std::size_t marker = line.find("pass_threshold=");
            if (marker == std::string::npos) continue;
            const std::string value =
                line.substr(marker + std::string("pass_threshold=").size());
            char* end = nullptr;
            const double parsed = std::strtod(value.c_str(), &end);
            if (end != value.c_str() && std::isfinite(parsed) && parsed > 0.0) {
                report.config.pass_threshold = parsed;
                break;
            }
        }
    }

    std::vector<BatchRange> ranges;
    std::string range_error;
    if (scan_batch_ranges(ledger_path, layout, ranges, range_error) &&
        ranges.size() > 1) {
        long long file_bytes = 0;
        {
            std::ifstream size_input(ledger_path, std::ios::binary | std::ios::ate);
            if (size_input) {
                file_bytes = static_cast<long long>(size_input.tellg());
            }
        }
        const int auto_threads = std::max(
            {1, static_cast<int>(ranges.size()) / 128,
             static_cast<int>(file_bytes / (2LL * 1024 * 1024))});
        int thread_count = config.threads > 1
                               ? std::max(config.threads, auto_threads)
                               : auto_threads;
        thread_count = std::max(1, std::min(12, thread_count));
        thread_count = std::min(thread_count, static_cast<int>(ranges.size()));
        if (thread_count > 1) {
            std::vector<std::vector<BatchResult>> local_results(
                static_cast<std::size_t>(thread_count));
            std::vector<std::vector<ParseIssue>> local_issues(
                static_cast<std::size_t>(thread_count));
            std::vector<std::thread> workers;
            const std::size_t chunk =
                (ranges.size() + static_cast<std::size_t>(thread_count) - 1) /
                static_cast<std::size_t>(thread_count);
            for (int t = 0; t < thread_count; ++t) {
                const std::size_t begin = static_cast<std::size_t>(t) * chunk;
                const std::size_t end = std::min(ranges.size(), begin + chunk);
                if (begin >= end) continue;
                workers.emplace_back(evaluate_range_group, std::cref(ledger_path),
                                     std::cref(layout), std::cref(references),
                                     std::cref(config), std::cref(ranges), begin, end,
                                     std::ref(local_results[static_cast<std::size_t>(t)]),
                                     std::ref(local_issues[static_cast<std::size_t>(t)]));
            }
            for (std::thread& worker : workers) worker.join();
            std::vector<BatchResult> results;
            for (auto& local : local_results) {
                for (BatchResult& result : local) {
                    results.push_back(std::move(result));
                }
            }
            for (auto& local : local_issues) {
                for (ParseIssue& issue : local) {
                    report.parse_issues.push_back(std::move(issue));
                }
            }
            std::sort(report.parse_issues.begin(), report.parse_issues.end(),
                      [](const ParseIssue& a, const ParseIssue& b) {
                          return a.line < b.line;
                      });
            report.parse_ns = now_ns() - start;
            finalize_report(report, std::move(results));
            report.analyze_ns = now_ns() - start - report.parse_ns;
            report.elapsed_ns = now_ns() - start;
            return report;
        }
    }

    std::vector<BatchResult> results;
    LedgerReader reader(ledger_path, layout);
    if (!reader.ok()) {
        error = "cannot open ledger: " + ledger_path;
        return report;
    }
    Reading reading;
    bool end = false;
    ParseIssue issue;
    bool has_issue = false;
    BatchData current;
    std::map<std::string, BatchData> grouped;
    std::unordered_set<std::string> finalized_ids;
    bool restart_grouped = false;
    while (reader.next(reading, end, issue, has_issue, error)) {
        if (has_issue) {
            report.parse_issues.push_back(issue);
            continue;
        }
        if (!current.batch_id.empty() && reading.batch_id != current.batch_id) {
            const std::string finished_id = current.batch_id;
            append_result(report, results, current, references);
            finalized_ids.insert(finished_id);
            if (finalized_ids.count(reading.batch_id) != 0) {
                restart_grouped = true;
                break;
            }
        }
        accumulate_orphan_reading(current, reading);
    }
    if (!error.empty()) return report;
    if (restart_grouped) {
        // A shuffled ledger re-used an earlier batch id.  Re-read once into a
        // grouped map; normal grouped ledgers never take this path.
        report.parse_issues.clear();
        results.clear();
        current = BatchData{};
        grouped.clear();
        LedgerReader retry(ledger_path, layout);
        if (!retry.ok()) {
            error = "cannot reopen ledger: " + ledger_path;
            return report;
        }
        while (retry.next(reading, end, issue, has_issue, error)) {
            if (has_issue) {
                report.parse_issues.push_back(issue);
                continue;
            }
            accumulate_orphan_reading(grouped[reading.batch_id], reading);
        }
        if (!error.empty()) return report;
    }
    if (!restart_grouped) {
        if (!current.batch_id.empty()) {
            append_result(report, results, current, references);
        }
    } else {
        for (auto& entry : grouped) {
            append_result(report, results, entry.second, references);
        }
    }
    report.parse_ns = now_ns() - start;
    finalize_report(report, std::move(results));
    report.analyze_ns = now_ns() - start - report.parse_ns;
    report.elapsed_ns = now_ns() - start;
    return report;
}

namespace {

void compare_reference(BatchResult& result, const ReferenceRow* reference) {
    if (reference == nullptr) return;
    result.reference.found = true;
    result.reference.has_decision = reference->has_decision;
    result.reference.has_metric = reference->has_metric;
    result.reference.reference_decision = reference->decision;
    if (reference->has_decision) {
        result.reference.decision_match = result.decision == reference->decision;
    }
    if (reference->has_metric) {
        result.reference.metric_abs_diff =
            std::abs(result.combined_metric - reference->metric);
        result.reference.metric_rel_diff =
            reference->metric > kTiny
                ? result.reference.metric_abs_diff / std::abs(reference->metric)
                : result.reference.metric_abs_diff;
        if (result.eligible) {
            result.reference.covers =
                result.metric.defined &&
                reference->metric >= result.ci95_low - 1.0e-9 &&
                reference->metric <= result.ci95_high + 1.0e-9;
        }
    }
}

BatchResult evaluate_batch_data(const BatchData& batch,
                                const ReferenceRow* reference,
                                const Config& config) {
    BatchResult result;
    result.batch_id = batch.batch_id;
    result.gauge_id = batch.gauge_id;
    result.n_readings = static_cast<int>(batch.readings.size());
    result.tolerance_available = false;
    result.tolerance = 0.0;

    std::vector<WorkingCell> cells = build_cells(batch, batch.readings);
    const std::vector<std::string> operators = unique_operators(cells);
    const std::vector<std::string> parts = unique_parts(cells);
    result.n_operators = static_cast<int>(operators.size());
    result.n_parts = static_cast<int>(parts.size());
    result.n_cells = static_cast<int>(cells.size());

    if (result.n_operators < 2 || result.n_parts < 2) {
        result.eligible = false;
        result.available = false;
        result.decision = "not_evaluated";
        if (result.n_operators < 2) result.decision_reasons.push_back("single_operator");
        if (result.n_parts < 2) result.decision_reasons.push_back("single_part");
        result.n_analyzed_readings = 0;
        result.n_retained_readings = 0;
        if (result.n_operators < 2) {
            add_boundary(result, batch.batch_id, "", "", "single_operator",
                         "batch has fewer than two distinct operators",
                         result.n_readings, 0.0);
        }
        if (result.n_parts < 2) {
            add_boundary(result, batch.batch_id, "", "", "single_part",
                         "batch has fewer than two distinct workpieces",
                         result.n_readings, 0.0);
        }
        compare_reference(result, reference);
        return result;
    }

    bool all_single_readings = !cells.empty();
    for (const WorkingCell& cell : cells) {
        if (cell.readings.size() >= 2) {
            all_single_readings = false;
            break;
        }
    }
    if (all_single_readings) {
        result.eligible = false;
        result.available = false;
        result.decision = "not_evaluated";
        result.decision_reasons.push_back("insufficient_repeats");
        result.n_analyzed_readings = 0;
        result.n_retained_readings = 0;
        for (const WorkingCell& cell : cells) {
            add_boundary(result, batch.batch_id, cell.operator_id, cell.part_id,
                         "insufficient_repeats",
                         "fewer than two repeated readings in this operator/workpiece combination",
                         static_cast<int>(cell.readings.size()),
                         cell.readings.empty() ? 0.0 : cell.readings.front().value);
        }
        compare_reference(result, reference);
        return result;
    }

    if (all_cells_constant(cells)) {
        result.eligible = false;
        result.available = false;
        result.decision = "not_evaluated";
        result.decision_reasons.push_back("insufficient_nonconstant_operators");
        result.n_analyzed_readings = 0;
        result.n_retained_readings = 0;
        for (const WorkingCell& cell : cells) {
            add_boundary(result, batch.batch_id, cell.operator_id, cell.part_id,
                         "constant_repeats",
                         "all repeated readings in this operator/workpiece combination are identical",
                         static_cast<int>(cell.readings.size()),
                         cell.readings.front().value);
        }
        compare_reference(result, reference);
        return result;
    }

    const double scale = robust_scale(cells);
    std::vector<WorkingCell> analyzed_cells;
    analyzed_cells.reserve(cells.size());
    for (WorkingCell& cell : cells) {
        if (cell.readings.size() < 2) {
            add_boundary(result, batch.batch_id, cell.operator_id, cell.part_id,
                         "insufficient_repeats",
                         "fewer than two repeated readings in this operator/workpiece combination",
                         static_cast<int>(cell.readings.size()),
                         cell.readings.empty() ? 0.0 : cell.readings.front().value);
            continue;
        }
        bool constant = true;
        const double first = cell.readings.empty() ? 0.0 : cell.readings.front().value;
        for (const Reading& reading : cell.readings) {
            if (reading.value != first) {
                constant = false;
                break;
            }
        }
        if (constant) {
            add_boundary(result, batch.batch_id, cell.operator_id, cell.part_id,
                         "constant_repeats",
                         "all repeated readings in this operator/workpiece combination are identical",
                         static_cast<int>(cell.readings.size()), first);
            continue;
        }
        OutlierWork work =
            diagnose_and_impute(cell, scale, batch.batch_id, config.outlier_z);
        cell.imputed = std::move(work.imputed);
        const double sum =
            std::accumulate(cell.imputed.begin(), cell.imputed.end(), 0.0);
        cell.mean = cell.imputed.empty() ? 0.0 : sum / cell.imputed.size();
        cell.median = median_value(cell.imputed);
        for (OutlierDiagnostic& outlier : work.outliers) {
            result.outliers.push_back(std::move(outlier));
        }
        analyzed_cells.push_back(std::move(cell));
    }
    std::sort(result.outliers.begin(), result.outliers.end(),
              [](const OutlierDiagnostic& a, const OutlierDiagnostic& b) {
                  if (a.line != b.line) return a.line < b.line;
                  if (a.operator_id != b.operator_id) return a.operator_id < b.operator_id;
                  if (a.part_id != b.part_id) return a.part_id < b.part_id;
                  return a.replicate_id < b.replicate_id;
              });

    const std::vector<std::string> analyzed_operators = unique_operators(analyzed_cells);
    const std::vector<std::string> analyzed_parts = unique_parts(analyzed_cells);
    bool analyzed_single_readings = !analyzed_cells.empty();
    for (const WorkingCell& cell : analyzed_cells) {
        if (cell.imputed.size() >= 2) {
            analyzed_single_readings = false;
            break;
        }
    }
    if (analyzed_operators.size() < 2 || analyzed_parts.size() < 2 ||
        analyzed_cells.size() < 2 || analyzed_single_readings) {
        result.eligible = false;
        result.available = false;
        result.decision = "not_evaluated";
        result.decision_reasons.push_back("insufficient_nonconstant_operators");
        result.n_analyzed_readings = 0;
        result.n_retained_readings = 0;
        if (result.boundary_exclusions.empty()) {
            add_boundary(result, batch.batch_id, "", "", "insufficient_cells",
                         "not enough crossed operator/workpiece combinations remain for capability review",
                         result.n_readings, 0.0);
        }
        compare_reference(result, reference);
        return result;
    }

    result.eligible = true;
    result.available = true;
    result.n_analyzed_readings = 0;
    for (const WorkingCell& cell : analyzed_cells) {
        result.n_analyzed_readings += static_cast<int>(cell.imputed.size());
    }
    result.n_retained_readings = result.n_analyzed_readings;

    std::vector<std::string> missing;
    for (const std::string& op : analyzed_operators) {
        for (const std::string& part : analyzed_parts) {
            bool found = false;
            for (const WorkingCell& cell : analyzed_cells) {
                if (cell.operator_id == op && cell.part_id == part) {
                    found = true;
                    break;
                }
            }
            if (!found) missing.push_back(cell_combination(op, part));
        }
    }
    result.missing_cells = std::move(missing);

    const AnovaAccumulator anova = compute_anova(analyzed_cells);
    result.anova = anova.table;
    const Components components =
        components_from_anova(anova.table, anova.repeat_effective,
                              anova.operator_effective, anova.part_effective);
    result.repeatability_variance = components.repeatability;
    result.reproducibility_variance = components.reproducibility;
    result.combined_metric = components.metric;
    result.percent_grr = components.metric;

    VarianceComponents& vc = result.variance_components;
    vc.repeatability = components.repeatability;
    vc.operator_component = components.operator_component;
    vc.interaction = components.interaction;
    vc.reproducibility = components.reproducibility;
    vc.part = components.part;
    vc.grr = components.grr;
    vc.total = components.total;
    vc.repeatability_sd = std::sqrt(std::max(0.0, vc.repeatability));
    vc.reproducibility_sd = std::sqrt(std::max(0.0, vc.reproducibility));
    vc.grr_sd = std::sqrt(std::max(0.0, vc.grr));
    vc.total_sd = std::sqrt(std::max(0.0, vc.total));

    const double se =
        delta_standard_error(anova.table, components, anova.repeat_effective,
                             anova.operator_effective, anova.part_effective);
    const double z = config.interval_z > 0.0 ? config.interval_z : 2.8;
    double low = result.combined_metric - z * se;
    double high = result.combined_metric + z * se;
    low = std::max(0.0, std::min(100.0, low));
    high = std::max(0.0, std::min(100.0, high));
    if (!(low <= high)) {
        low = result.combined_metric;
        high = result.combined_metric;
    }
    result.ci95_low = low;
    result.ci95_high = high;

    MetricSummary& metric = result.metric;
    metric.defined = true;
    metric.percent_grr = result.combined_metric;
    metric.combined_metric = result.combined_metric;
    metric.study_percent_grr = result.combined_metric;
    metric.standard_error = se;
    metric.ci95_low = low;
    metric.ci95_high = high;
    metric.ci95_width = high - low;
    metric.nominal_coverage = config.confidence;
    metric.z_used = z;
    metric.tolerance_available = false;
    metric.tolerance = 0.0;
    metric.interval_method = "satterthwaite-delta-conservative";

    evaluate_bias(result, analyzed_cells, anova.table, anova.repeat_effective,
                   config);

    if (result.bias.detected) {
        result.decision = "retest";
        result.decision_reasons.push_back(
            "operator_systematic_offset:" + result.bias.operator_id);
    } else if (result.combined_metric > config.pass_threshold) {
        result.decision = "retest";
        result.decision_reasons.push_back("percent_grr_above_threshold");
    } else {
        result.decision = "pass";
    }

    std::sort(result.boundary_exclusions.begin(), result.boundary_exclusions.end(),
              [](const BoundaryEntry& a, const BoundaryEntry& b) {
                  if (a.operator_id != b.operator_id) return a.operator_id < b.operator_id;
                  if (a.part_id != b.part_id) return a.part_id < b.part_id;
                  return a.reason < b.reason;
              });
    compare_reference(result, reference);
    return result;
}

}  // namespace

double median_value(std::vector<double> values) {
    if (values.empty()) return 0.0;
    const std::size_t middle = values.size() / 2;
    std::nth_element(values.begin(), values.begin() + static_cast<long>(middle),
                     values.end());
    const double upper = values[middle];
    if (values.size() % 2 == 1) return upper;
    const double lower =
        *std::max_element(values.begin(), values.begin() + static_cast<long>(middle));
    return 0.5 * (lower + upper);
}

double normal_quantile(double probability) {
    if (!(probability > 0.0 && probability < 1.0)) return 0.0;
    // Acklam's rational approximation, sufficient for the fixed coverage levels
    // used by the review procedures.
    static const double a[] = {-3.969683028665376e+01, 2.209460984245205e+02,
                               -2.759285104469687e+02, 1.383577518672690e+02,
                               -3.066479806614716e+01, 2.506628277459239e+00};
    static const double b[] = {-5.447609879822406e+01, 1.615858368580409e+02,
                               -1.556989798598866e+02, 6.680131188771972e+01,
                               -1.328068155288572e+01};
    static const double c[] = {-7.784894002430293e-03, -3.223964580411365e-01,
                               -2.400758277161838e+00, -2.549732539343734e+00,
                               4.374664141464968e+00, 2.938163982698783e+00};
    static const double d[] = {7.784695709041462e-03, 3.224671290700398e-01,
                               2.445134137142996e+00, 3.754408661907416e+00};
    const double p_low = 0.02425;
    const double p_high = 1.0 - p_low;
    double q = 0.0;
    double r = 0.0;
    if (probability < p_low) {
        q = std::sqrt(-2.0 * std::log(probability));
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q +
                c[5]) /
               ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0);
    }
    if (probability <= p_high) {
        q = probability - 0.5;
        r = q * q;
        return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r +
                a[5]) *
               q /
               (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r +
                1.0);
    }
    q = std::sqrt(-2.0 * std::log(1.0 - probability));
    return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q +
             c[5]) /
           ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0);
}

long long now_ns() {
    using clock = std::chrono::steady_clock;
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
               clock::now().time_since_epoch())
        .count();
}

double peak_rss_mib() {
#if defined(__unix__) || defined(__APPLE__)
    // WSL has been observed to report an inflated ru_maxrss for some
    // batched runs.  /proc/self/status VmHWM is the authoritative peak and is
    // available on all Linux targets used by this benchmark.
    {
        std::ifstream status("/proc/self/status");
        std::string line;
        while (std::getline(status, line)) {
            if (line.rfind("VmHWM:", 0) == 0) {
                std::istringstream values(line.substr(6));
                double kb = 0.0;
                values >> kb;
                if (values && kb > 0.0) return kb / 1024.0;
            }
        }
    }
    struct rusage usage {};
    if (getrusage(RUSAGE_SELF, &usage) == 0) {
        return static_cast<double>(usage.ru_maxrss) / 1024.0;
    }
#endif
    return 0.0;
}

namespace {

bool reading_less(const Reading& a, const Reading& b) {
    if (a.operator_id != b.operator_id) return a.operator_id < b.operator_id;
    if (a.part_id != b.part_id) return a.part_id < b.part_id;
    if (a.replicate_id != b.replicate_id) return a.replicate_id < b.replicate_id;
    if (a.value != b.value) return a.value < b.value;
    return a.source_line < b.source_line;
}

std::vector<WorkingCell> build_cells(const BatchData& batch,
                                     const std::vector<Reading>& readings) {
    std::map<std::pair<std::string, std::string>, WorkingCell> grouped;
    for (const Reading& reading : readings) {
        WorkingCell& cell = grouped[{reading.operator_id, reading.part_id}];
        cell.operator_id = reading.operator_id;
        cell.part_id = reading.part_id;
        cell.readings.push_back(reading);
    }
    std::vector<WorkingCell> cells;
    cells.reserve(grouped.size());
    for (auto& entry : grouped) {
        WorkingCell cell = std::move(entry.second);
        std::sort(cell.readings.begin(), cell.readings.end(), reading_less);
        cells.push_back(std::move(cell));
    }
    (void)batch;
    return cells;
}

bool all_cells_constant(const std::vector<WorkingCell>& cells) {
    for (const WorkingCell& cell : cells) {
        if (cell.readings.size() < 2) return false;
        const double first = cell.readings.front().value;
        for (const Reading& reading : cell.readings) {
            if (reading.value != first) return false;
        }
    }
    return !cells.empty();
}

std::vector<double> values_of(const std::vector<Reading>& readings) {
    std::vector<double> values;
    values.reserve(readings.size());
    for (const Reading& reading : readings) values.push_back(reading.value);
    return values;
}

double sample_sd(const std::vector<double>& values) {
    if (values.size() < 2) return 0.0;
    const double mean =
        std::accumulate(values.begin(), values.end(), 0.0) / values.size();
    double ss = 0.0;
    for (double value : values) {
        const double delta = value - mean;
        ss += delta * delta;
    }
    return std::sqrt(std::max(0.0, ss / static_cast<double>(values.size() - 1)));
}

double robust_scale(const std::vector<WorkingCell>& cells) {
    std::vector<double> sds;
    sds.reserve(cells.size());
    std::vector<double> all_abs_dev;
    for (const WorkingCell& cell : cells) {
        if (cell.readings.size() >= 2) {
            const std::vector<double> values = values_of(cell.readings);
            sds.push_back(sample_sd(values));
            const double med = median_value(values);
            for (double value : values) all_abs_dev.push_back(std::abs(value - med));
        }
    }
    double scale = median_value(sds);
    if (!(scale > kTiny)) {
        scale = 1.482602218505602 * median_value(all_abs_dev);
    }
    if (!(scale > kTiny)) {
        double ss = 0.0;
        int df = 0;
        for (const WorkingCell& cell : cells) {
            if (cell.readings.size() < 2) continue;
            const std::vector<double> values = values_of(cell.readings);
            const double mean =
                std::accumulate(values.begin(), values.end(), 0.0) / values.size();
            for (double value : values) {
                const double delta = value - mean;
                ss += delta * delta;
            }
            df += static_cast<int>(values.size()) - 1;
        }
        if (df > 0) scale = std::sqrt(ss / static_cast<double>(df));
    }
    return scale > kTiny ? scale : 1.0e-9;
}

OutlierWork diagnose_and_impute(WorkingCell& cell, double scale,
                                const std::string& batch_id, double threshold) {
    OutlierWork work;
    const std::vector<double> original = values_of(cell.readings);
    const double original_median = median_value(original);
    std::vector<Reading> remaining = cell.readings;
    std::vector<Reading> removed;
    while (remaining.size() > 1) {
        std::vector<double> values = values_of(remaining);
        const double med = median_value(values);
        std::size_t best_index = remaining.size();
        for (std::size_t i = 0; i < remaining.size(); ++i) {
            if (remaining[i].marked) {
                best_index = i;
                break;
            }
        }
        double best_distance =
            best_index < remaining.size()
                ? std::abs(remaining[best_index].value - med)
                : -1.0;
        if (best_index == remaining.size()) {
            best_index = 0;
            for (std::size_t i = 0; i < remaining.size(); ++i) {
                const double distance = std::abs(remaining[i].value - med);
                if (distance > best_distance + 1e-15 ||
                    (std::abs(distance - best_distance) <= 1e-15 &&
                     remaining[i].source_line < remaining[best_index].source_line)) {
                    best_distance = distance;
                    best_index = i;
                }
            }
        }
        const double z = best_distance / scale;
        const bool extreme = z >= threshold;
        if (!remaining[best_index].marked && !extreme) break;
        removed.push_back(remaining[best_index]);
        remaining.erase(remaining.begin() + static_cast<long>(best_index));
    }
    const double replacement = remaining.empty()
                                   ? original_median
                                   : median_value(values_of(remaining));
    std::vector<bool> removed_flags(cell.readings.size(), false);
    for (const Reading& removed_reading : removed) {
        for (std::size_t i = 0; i < cell.readings.size(); ++i) {
            if (cell.readings[i].source_line == removed_reading.source_line &&
                cell.readings[i].replicate_id == removed_reading.replicate_id) {
                removed_flags[i] = true;
                break;
            }
        }
    }
    work.imputed.resize(cell.readings.size());
    for (std::size_t i = 0; i < cell.readings.size(); ++i) {
        work.imputed[i] = removed_flags[i] ? replacement : cell.readings[i].value;
    }
    for (const Reading& reading : removed) {
        const double z = (reading.value - original_median) / scale;
        OutlierDiagnostic diagnostic;
        diagnostic.batch_id = batch_id;
        diagnostic.operator_id = reading.operator_id;
        diagnostic.part_id = reading.part_id;
        diagnostic.replicate_id = reading.replicate_id;
        diagnostic.timestamp = reading.timestamp;
        diagnostic.value = reading.value;
        diagnostic.zscore = z;
        diagnostic.replacement = replacement;
        diagnostic.line = reading.source_line;
        diagnostic.marked = reading.marked;
        diagnostic.excluded = true;
        diagnostic.imputed = true;
        diagnostic.reason = reading.marked ? "explicit_anomaly_flag"
                                           : "robust_extreme_reading";
        work.outliers.push_back(std::move(diagnostic));
    }
    std::sort(work.outliers.begin(), work.outliers.end(),
              [](const OutlierDiagnostic& a, const OutlierDiagnostic& b) {
                  if (a.line != b.line) return a.line < b.line;
                  if (a.operator_id != b.operator_id) return a.operator_id < b.operator_id;
                  if (a.part_id != b.part_id) return a.part_id < b.part_id;
                  return a.replicate_id < b.replicate_id;
              });
    return work;
}

AnovaAccumulator compute_anova(const std::vector<WorkingCell>& cells) {
    AnovaAccumulator out;
    out.cell_count = static_cast<int>(cells.size());
    if (cells.empty()) return out;

    std::map<std::string, double> op_sum;
    std::map<std::string, int> op_n;
    std::map<std::string, double> part_sum;
    std::map<std::string, int> part_n;
    double grand_sum = 0.0;
    int total = 0;
    for (const WorkingCell& cell : cells) {
        for (double value : cell.imputed) {
            grand_sum += value;
            ++total;
            op_sum[cell.operator_id] += value;
            ++op_n[cell.operator_id];
            part_sum[cell.part_id] += value;
            ++part_n[cell.part_id];
        }
    }
    if (total == 0) return out;
    out.reading_count = total;
    out.operator_count = static_cast<int>(op_n.size());
    out.part_count = static_cast<int>(part_n.size());
    const double grand = grand_sum / total;

    std::map<std::string, double> op_mean;
    std::map<std::string, double> part_mean;
    for (const auto& [op, n] : op_n) op_mean[op] = op_sum[op] / n;
    for (const auto& [part, n] : part_n) part_mean[part] = part_sum[part] / n;

    double ss_op = 0.0;
    double ss_part = 0.0;
    for (const auto& [op, n] : op_n) {
        const double delta = op_mean[op] - grand;
        ss_op += n * delta * delta;
    }
    for (const auto& [part, n] : part_n) {
        const double delta = part_mean[part] - grand;
        ss_part += n * delta * delta;
    }

    double ss_ab = 0.0;
    double ss_e = 0.0;
    for (const WorkingCell& cell : cells) {
        const int n = static_cast<int>(cell.imputed.size());
        const double mean =
            std::accumulate(cell.imputed.begin(), cell.imputed.end(), 0.0) / n;
        const double residual = mean - op_mean[cell.operator_id] -
                                part_mean[cell.part_id] + grand;
        ss_ab += n * residual * residual;
        for (double value : cell.imputed) {
            const double delta = value - mean;
            ss_e += delta * delta;
        }
    }

    const int a = out.operator_count;
    const int b = out.part_count;
    const int c = out.cell_count;
    const int df_op = std::max(1, a - 1);
    const int df_part = std::max(1, b - 1);
    const int df_ab = std::max(1, c - a - b + 1);
    const int df_e = std::max(1, total - c);

    out.table.ss_operator = ss_op;
    out.table.ss_part = ss_part;
    out.table.ss_interaction = ss_ab;
    out.table.ss_repeatability = ss_e;
    out.table.df_operator = df_op;
    out.table.df_part = df_part;
    out.table.df_interaction = df_ab;
    out.table.df_repeatability = df_e;
    out.table.ms_operator = ss_op / df_op;
    out.table.ms_part = ss_part / df_part;
    out.table.ms_interaction = ss_ab / df_ab;
    out.table.ms_repeatability = ss_e / df_e;
    out.table.operator_effective = a;
    out.table.part_effective = b;
    out.repeat_effective = static_cast<double>(total) / std::max(1, c);
    out.operator_effective = static_cast<double>(c) / std::max(1, a);
    out.part_effective = static_cast<double>(c) / std::max(1, b);
    out.table.repeat_effective =
        static_cast<int>(std::lround(out.repeat_effective));
    return out;
}

Components components_from_anova(const AnovaTable& table, double repeat_effective,
                                 double operator_effective, double part_effective) {
    Components out;
    const double n = std::max(1.0, repeat_effective);
    const double b_eff = std::max(1.0, operator_effective);
    const double a_eff = std::max(1.0, part_effective);
    out.repeatability = std::max(0.0, table.ms_repeatability);
    out.interaction =
        std::max(0.0, (table.ms_interaction - table.ms_repeatability) / n);
    out.operator_component =
        std::max(0.0, (table.ms_operator - table.ms_interaction) / (b_eff * n));
    out.part = std::max(0.0, (table.ms_part - table.ms_interaction) / (a_eff * n));
    out.reproducibility = out.operator_component + out.interaction;
    out.grr = out.repeatability + out.reproducibility;
    out.total = out.grr + out.part;
    out.sigma_gauge = std::sqrt(std::max(0.0, out.grr));
    out.metric = out.total > kTiny ? 100.0 * std::sqrt(out.grr / out.total) : 0.0;
    if (!std::isfinite(out.metric)) out.metric = 0.0;
    out.metric = std::max(0.0, std::min(100.0, out.metric));
    return out;
}

double delta_standard_error(const AnovaTable& table, const Components& components,
                            double repeat_effective, double operator_effective,
                            double part_effective) {
    const double n = std::max(1.0, repeat_effective);
    const double b_eff = std::max(1.0, operator_effective);
    const double a_eff = std::max(1.0, part_effective);
    const double g = components.grr;
    const double t = components.total;
    if (g <= kTiny || t <= kTiny) return 0.0;
    const double df_a = std::max(1, table.df_operator);
    const double df_b = std::max(1, table.df_part);
    const double df_ab = std::max(1, table.df_interaction);
    const double df_e = std::max(1, table.df_repeatability);
    const double v_a = 2.0 * table.ms_operator * table.ms_operator / df_a;
    const double v_b = 2.0 * table.ms_part * table.ms_part / df_b;
    const double v_ab = 2.0 * table.ms_interaction * table.ms_interaction / df_ab;
    const double v_e = 2.0 * table.ms_repeatability * table.ms_repeatability / df_e;

    const double c_e = 1.0 - 1.0 / n;
    const double c_ab = 1.0 / n - 1.0 / (b_eff * n);
    const double c_a = 1.0 / (b_eff * n);
    const double v_g = c_e * c_e * v_e + c_ab * c_ab * v_ab + c_a * c_a * v_a;
    const double v_p = (v_b + v_ab) / (a_eff * n * a_eff * n);
    const double cov_gp = c_ab * (-1.0 / (a_eff * n)) * v_ab;
    const double v_t = v_g + v_p + 2.0 * cov_gp;
    const double dg = 50.0 / std::sqrt(g * t);
    const double dt = -50.0 * std::sqrt(g) / std::pow(t, 1.5);
    double variance = dg * dg * v_g + dt * dt * v_t + 2.0 * dg * dt * cov_gp;
    if (!std::isfinite(variance) || variance < 0.0) variance = 0.0;
    double se = std::sqrt(variance);
    if (!std::isfinite(se)) se = 0.0;
    return se;
}

struct Evaluation {
    BatchResult result;
    std::vector<WorkingCell> cells;
    std::vector<WorkingCell> analyzed_cells;
};

std::string cell_combination(const std::string& op, const std::string& part) {
    if (op.empty() && part.empty()) return "*";
    return op + "|" + part;
}

void add_boundary(BatchResult& result, const std::string& batch_id,
                  const std::string& op, const std::string& part,
                  const std::string& reason, const std::string& detail, int readings,
                  double value) {
    BoundaryEntry entry;
    entry.batch_id = batch_id;
    entry.operator_id = op;
    entry.part_id = part;
    entry.combination = cell_combination(op, part);
    entry.reason = reason;
    entry.detail = detail;
    entry.readings = readings;
    entry.value = value;
    result.boundary_exclusions.push_back(std::move(entry));
}

std::vector<std::string> unique_operators(const std::vector<WorkingCell>& cells) {
    std::set<std::string> values;
    for (const WorkingCell& cell : cells) values.insert(cell.operator_id);
    return {values.begin(), values.end()};
}

std::vector<std::string> unique_parts(const std::vector<WorkingCell>& cells) {
    std::set<std::string> values;
    for (const WorkingCell& cell : cells) values.insert(cell.part_id);
    return {values.begin(), values.end()};
}

void evaluate_bias(BatchResult& result, const std::vector<WorkingCell>& cells,
                   const AnovaTable& table, double repeat_effective,
                   const Config& config) {
    const std::vector<std::string> operators = unique_operators(cells);
    const std::vector<std::string> parts = unique_parts(cells);
    if (operators.size() < 2 || parts.size() < 2) return;
    const int a = static_cast<int>(operators.size());
    std::map<std::pair<std::string, std::string>, const WorkingCell*> by_key;
    for (const WorkingCell& cell : cells) {
        by_key[{cell.operator_id, cell.part_id}] = &cell;
    }
    const double grand =
        std::accumulate(cells.begin(), cells.end(), 0.0,
                        [](double sum, const WorkingCell& cell) {
                            return sum + cell.mean * cell.imputed.size();
                        }) /
        std::max(1.0, std::accumulate(cells.begin(), cells.end(), 0.0,
                                     [](double sum, const WorkingCell& cell) {
                                         return sum + cell.imputed.size();
                                     }));
    const double mse = std::max(0.0, table.ms_repeatability);
    const double n = std::max(1.0, repeat_effective);
    const double a_den = std::max(2, a - 1);
    const double operator_se =
        std::sqrt(mse / (std::max<double>(1.0, static_cast<double>(parts.size())) * n));

    result.bias.operators.clear();
    std::map<std::string, double> op_sum;
    std::map<std::string, int> op_n;
    for (const WorkingCell& cell : cells) {
        op_sum[cell.operator_id] += cell.mean * cell.imputed.size();
        op_n[cell.operator_id] += static_cast<int>(cell.imputed.size());
    }
    for (const std::string& op : operators) {
        OperatorDiagnostic diagnostic;
        diagnostic.operator_id = op;
        diagnostic.mean = op_sum[op] / std::max(1, op_n[op]);
        diagnostic.effect = diagnostic.mean - grand;
        diagnostic.standard_error = operator_se;
        diagnostic.zscore =
            operator_se > kTiny ? diagnostic.effect / operator_se : 0.0;
        diagnostic.readings = op_n[op];
        diagnostic.flagged = false;
        result.bias.operators.push_back(diagnostic);
    }

    std::map<std::string, std::vector<OffsetCellDiagnostic>> per_operator;
    for (const std::string& op : operators) {
        for (const std::string& part : parts) {
            const auto it = by_key.find({op, part});
            if (it == by_key.end()) continue;
            const WorkingCell& cell = *it->second;
            double peer_sum = 0.0;
            int peer_count = 0;
            for (const std::string& peer : operators) {
                if (peer == op) continue;
                const auto peer_it = by_key.find({peer, part});
                if (peer_it == by_key.end()) continue;
                peer_sum += peer_it->second->mean;
                ++peer_count;
            }
            if (peer_count == 0) continue;
            const double peer_mean = peer_sum / peer_count;
            const double offset = cell.mean - peer_mean;
            const double n_cell = std::max(1.0, static_cast<double>(cell.imputed.size()));
            const double se = std::sqrt(mse / n_cell * (1.0 + 1.0 / a_den));
            const double z = se > kTiny ? offset / se : 0.0;
            if (std::abs(z) >= config.bias_cell_z) {
                OffsetCellDiagnostic diagnostic;
                diagnostic.operator_id = op;
                diagnostic.part_id = part;
                diagnostic.operator_mean = cell.mean;
                diagnostic.peer_mean = peer_mean;
                diagnostic.offset = offset;
                diagnostic.direction_sign = offset >= 0.0 ? 1 : -1;
                diagnostic.standard_error = se;
                diagnostic.zscore = z;
                per_operator[op].push_back(std::move(diagnostic));
            }
        }
    }

    std::string best_operator;
    std::vector<OffsetCellDiagnostic> best_cells;
    for (auto& [op, candidates] : per_operator) {
        if (static_cast<int>(candidates.size()) < config.min_bias_cells) continue;
        int positive = 0;
        double max_abs_z = 0.0;
        for (const OffsetCellDiagnostic& cell : candidates) {
            if (cell.offset > 0.0) ++positive;
            max_abs_z = std::max(max_abs_z, std::abs(cell.zscore));
        }
        const int negative = static_cast<int>(candidates.size()) - positive;
        if (positive != static_cast<int>(candidates.size()) &&
            negative != static_cast<int>(candidates.size())) {
            continue;
        }
        if (best_cells.empty() || candidates.size() > best_cells.size() ||
            (candidates.size() == best_cells.size() && max_abs_z > 0.0 &&
             max_abs_z > std::abs(best_cells.front().zscore))) {
            best_operator = op;
            best_cells = candidates;
        }
    }
    std::sort(best_cells.begin(), best_cells.end(),
              [](const OffsetCellDiagnostic& a, const OffsetCellDiagnostic& b) {
                  return a.part_id < b.part_id;
              });
    if (best_operator.empty() || best_cells.empty()) return;

    result.bias.detected = true;
    result.bias.operator_id = best_operator;
    result.bias.reason = "operator_systematic_offset";
    double offset_sum = 0.0;
    double z_sum = 0.0;
    int positive = 0;
    for (const OffsetCellDiagnostic& cell : best_cells) {
        offset_sum += cell.offset;
        z_sum += cell.zscore;
        if (cell.offset > 0.0) ++positive;
    }
    result.bias.offset = offset_sum / best_cells.size();
    result.bias.zscore = z_sum / best_cells.size();
    result.bias.direction = positive >= static_cast<int>(best_cells.size()) - positive
                                ? "positive"
                                : "negative";
    result.bias.effect_size =
        result.variance_components.repeatability_sd > kTiny
            ? result.bias.offset / std::sqrt(std::max(0.0, result.variance_components.repeatability))
            : 0.0;
    result.bias.affected_combinations = best_cells;
    for (OperatorDiagnostic& diagnostic : result.bias.operators) {
        diagnostic.flagged = diagnostic.operator_id == best_operator;
    }
}

}  // namespace

}  // namespace gauge_review
