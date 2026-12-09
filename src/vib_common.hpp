#pragma once

#include <algorithm>
#include <cctype>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <map>
#include <numeric>
#include <sstream>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <vector>

#include <sys/resource.h>

namespace vib {

using i64 = std::int64_t;
using u64 = std::uint64_t;
using u32 = std::uint32_t;
using u16 = std::uint16_t;
using f64 = double;

constexpr f64 LIMIT_P50 = 0.02;
constexpr f64 LIMIT_P90 = 0.05;
constexpr f64 LIMIT_P99 = 0.10;
constexpr f64 SHARE_MAE_LIMIT = 0.05;
constexpr f64 SHARE_MAX_LIMIT = 0.12;
constexpr f64 SHARE_MAX_INTERCHANGE_LIMIT = 0.15;
constexpr f64 CAPACITY_LOW_RATIO = 0.999;
constexpr f64 CAPACITY_HIGH_RATIO = 1.001;

inline f64 nowMs() {
    using clock = std::chrono::steady_clock;
    return std::chrono::duration<f64, std::milli>(clock::now().time_since_epoch()).count();
}

inline u64 peakRssKiB() {
    struct rusage usage {};
    if (getrusage(RUSAGE_SELF, &usage) != 0) return 0;
    return static_cast<u64>(usage.ru_maxrss);
}

inline u64 fileSizeBytes(const std::string& path) {
    std::error_code ec;
    auto size = std::filesystem::file_size(path, ec);
    if (ec) return 0;
    return static_cast<u64>(size);
}

inline void ensureParentDir(const std::string& path) {
    std::filesystem::path p(path);
    if (p.has_parent_path()) {
        std::error_code ec;
        std::filesystem::create_directories(p.parent_path(), ec);
        if (ec) throw std::runtime_error("cannot create directory for " + path + ": " + ec.message());
    }
}

inline void ensureDir(const std::string& path) {
    std::error_code ec;
    std::filesystem::create_directories(path, ec);
    if (ec) throw std::runtime_error("cannot create directory " + path + ": " + ec.message());
}

inline std::string trim(const std::string& value) {
    size_t begin = 0;
    while (begin < value.size() && std::isspace(static_cast<unsigned char>(value[begin]))) ++begin;
    size_t end = value.size();
    while (end > begin && std::isspace(static_cast<unsigned char>(value[end - 1]))) --end;
    return value.substr(begin, end - begin);
}

inline std::vector<std::string> splitWhitespace(const std::string& line) {
    std::vector<std::string> tokens;
    std::istringstream input(line);
    std::string token;
    while (input >> token) tokens.push_back(token);
    return tokens;
}

inline std::map<std::string, std::string> parseAttrs(const std::string& line) {
    std::map<std::string, std::string> attrs;
    auto tokens = splitWhitespace(line);
    for (size_t i = 1; i < tokens.size(); ++i) {
        const auto eq = tokens[i].find('=');
        if (eq != std::string::npos && eq > 0) {
            attrs[tokens[i].substr(0, eq)] = tokens[i].substr(eq + 1);
        }
    }
    return attrs;
}

inline std::string attr(const std::map<std::string, std::string>& attrs,
                        const std::string& key, const std::string& fallback = "") {
    auto it = attrs.find(key);
    return it == attrs.end() ? fallback : it->second;
}

inline i64 attrI64(const std::map<std::string, std::string>& attrs,
                   const std::string& key, i64 fallback = 0) {
    auto it = attrs.find(key);
    if (it == attrs.end() || it->second.empty()) return fallback;
    return std::stoll(it->second);
}

inline f64 attrF64(const std::map<std::string, std::string>& attrs,
                   const std::string& key, f64 fallback = 0.0) {
    auto it = attrs.find(key);
    if (it == attrs.end() || it->second.empty()) return fallback;
    return std::stod(it->second);
}

inline std::string leftPad3(i64 value) {
    std::ostringstream out;
    out << std::setw(3) << std::setfill('0') << value;
    return out.str();
}

inline std::string f17(f64 value) {
    std::ostringstream out;
    out << std::setprecision(17) << value;
    return out.str();
}

inline std::string csvField(const std::string& value) {
    if (value.find_first_of(",\"\n\r") == std::string::npos) return value;
    std::string result = "\"";
    for (char ch : value) {
        if (ch == '"') result += "\"\"";
        else result.push_back(ch);
    }
    result.push_back('"');
    return result;
}

inline std::string jsonString(const std::string& value) {
    std::string result = "\"";
    for (char ch : value) {
        switch (ch) {
            case '"': result += "\\\""; break;
            case '\\': result += "\\\\"; break;
            case '\n': result += "\\n"; break;
            case '\r': result += "\\r"; break;
            case '\t': result += "\\t"; break;
            default:
                if (static_cast<unsigned char>(ch) < 0x20) {
                    std::ostringstream out;
                    out << "\\u" << std::hex << std::setw(4) << std::setfill('0')
                        << static_cast<int>(static_cast<unsigned char>(ch));
                    result += out.str();
                } else {
                    result.push_back(ch);
                }
        }
    }
    result += "\"";
    return result;
}

inline std::string jsonNumber(f64 value) {
    if (!std::isfinite(value)) return "null";
    return f17(value);
}

inline u64 fnv1a64Bytes(const void* data, size_t size, u64 hash = 1469598103934665603ULL) {
    const auto* bytes = static_cast<const unsigned char*>(data);
    for (size_t i = 0; i < size; ++i) {
        hash ^= static_cast<u64>(bytes[i]);
        hash *= 1099511628211ULL;
    }
    return hash;
}

inline u64 fnv1aString(const std::string& value, u64 hash = 1469598103934665603ULL) {
    return fnv1a64Bytes(value.data(), value.size(), hash);
}

inline std::string hex16(u64 value) {
    std::ostringstream out;
    out << std::hex << std::setw(16) << std::setfill('0') << value;
    return out.str();
}

inline u64 hashI64Vector(const std::vector<i64>& values) {
    u64 hash = 1469598103934665603ULL;
    for (i64 value : values) hash = fnv1a64Bytes(&value, sizeof(value), hash);
    return hash;
}

struct QuantileSet {
    f64 p50 = std::numeric_limits<f64>::quiet_NaN();
    f64 p90 = std::numeric_limits<f64>::quiet_NaN();
    f64 p99 = std::numeric_limits<f64>::quiet_NaN();
};

inline f64 quantileLinearSorted(const std::vector<f64>& sorted, f64 probability) {
    if (sorted.empty()) return std::numeric_limits<f64>::quiet_NaN();
    if (sorted.size() == 1) return sorted.front();
    const f64 position = probability * static_cast<f64>(sorted.size() - 1);
    const size_t low = static_cast<size_t>(std::floor(position));
    const size_t high = static_cast<size_t>(std::ceil(position));
    if (low >= sorted.size() - 1) return sorted.back();
    const f64 fraction = position - static_cast<f64>(low);
    return sorted[low] * (1.0 - fraction) + sorted[high] * fraction;
}

inline QuantileSet quantilesFromSorted(const std::vector<f64>& sorted) {
    return {
        quantileLinearSorted(sorted, 0.50),
        quantileLinearSorted(sorted, 0.90),
        quantileLinearSorted(sorted, 0.99)
    };
}

inline std::vector<f64> sortedCopy(const std::vector<f64>& values) {
    std::vector<f64> result = values;
    std::sort(result.begin(), result.end());
    return result;
}

inline f64 relativeDeviation(f64 estimate, f64 truth) {
    if (!std::isfinite(estimate) || !std::isfinite(truth)) return std::numeric_limits<f64>::infinity();
    if (truth == 0.0) return estimate == 0.0 ? 0.0 : 1.0;
    return std::abs(estimate - truth) / std::abs(truth);
}

inline std::vector<size_t> largestRemainderQuotas(const std::vector<i64>& weights, size_t total) {
    size_t strata = weights.size();
    std::vector<size_t> quotas(strata, 0);
    if (total == 0 || strata == 0) return quotas;
    i64 weightSum = 0;
    for (i64 weight : weights) {
        if (weight < 0) throw std::runtime_error("negative segment weight");
        weightSum += weight;
    }
    if (weightSum == 0) return quotas;

    std::vector<std::pair<f64, size_t>> fractions;
    fractions.reserve(strata);
    size_t assigned = 0;
    for (size_t s = 0; s < strata; ++s) {
        const f64 raw = static_cast<f64>(total) * static_cast<f64>(weights[s]) /
                        static_cast<f64>(weightSum);
        const size_t floorValue = static_cast<size_t>(std::floor(raw + 1e-12));
        quotas[s] = floorValue;
        assigned += floorValue;
        fractions.emplace_back(raw - static_cast<f64>(floorValue), s);
    }
    std::sort(fractions.begin(), fractions.end(),
              [](const auto& a, const auto& b) {
                  if (std::abs(a.first - b.first) > 1e-12) return a.first > b.first;
                  return a.second < b.second;
              });
    size_t remaining = total - assigned;
    for (size_t i = 0; i < remaining && i < fractions.size(); ++i) {
        ++quotas[fractions[i].second];
    }
    size_t sum = 0;
    for (size_t quota : quotas) sum += quota;
    if (sum != total) {
        throw std::runtime_error("largest-remainder allocation does not sum to capacity");
    }
    return quotas;
}

inline std::vector<i64> largestRemainderCounts(const std::vector<i64>& weights, i64 total) {
    auto quotas = largestRemainderQuotas(weights, static_cast<size_t>(total));
    std::vector<i64> result;
    result.reserve(quotas.size());
    for (size_t quota : quotas) result.push_back(static_cast<i64>(quota));
    return result;
}

struct CsvTable {
    std::vector<std::string> header;
    std::vector<std::vector<std::string>> rows;
    std::map<std::string, size_t> column;

    bool has(const std::string& name) const { return column.find(name) != column.end(); }
    const std::string& cell(const std::vector<std::string>& row, const std::string& name) const {
        auto it = column.find(name);
        if (it == column.end() || it->second >= row.size()) {
            static const std::string empty;
            return empty;
        }
        return row[it->second];
    }

    std::string get(const std::vector<std::string>& row, const std::string& name) const {
        return cell(row, name);
    }

    f64 getNumber(const std::vector<std::string>& row, const std::string& name, f64 fallback = 0.0) const {
        const std::string& value = cell(row, name);
        if (value.empty()) return fallback;
        try { return std::stod(value); } catch (...) { return fallback; }
    }

    i64 getI64(const std::vector<std::string>& row, const std::string& name, i64 fallback = 0) const {
        const std::string& value = cell(row, name);
        if (value.empty()) return fallback;
        try { return std::stoll(value); } catch (...) { return fallback; }
    }

    bool getBool(const std::vector<std::string>& row, const std::string& name, bool fallback = false) const {
        const std::string& value = cell(row, name);
        if (value == "1" || value == "true" || value == "PASS") return true;
        if (value == "0" || value == "false" || value == "FAIL") return false;
        return fallback;
    }
};

inline std::vector<std::string> splitCsvLine(const std::string& line) {
    std::vector<std::string> fields;
    std::string field;
    bool quoted = false;
    for (size_t i = 0; i < line.size(); ++i) {
        char ch = line[i];
        if (quoted) {
            if (ch == '"') {
                if (i + 1 < line.size() && line[i + 1] == '"') {
                    field.push_back('"');
                    ++i;
                } else {
                    quoted = false;
                }
            } else {
                field.push_back(ch);
            }
        } else if (ch == '"') {
            quoted = true;
        } else if (ch == ',') {
            fields.push_back(field);
            field.clear();
        } else {
            field.push_back(ch);
        }
    }
    fields.push_back(field);
    return fields;
}

inline CsvTable readCsv(const std::string& path) {
    std::ifstream input(path);
    if (!input) throw std::runtime_error("cannot open CSV: " + path);
    CsvTable table;
    std::string line;
    if (!std::getline(input, line)) throw std::runtime_error("empty CSV: " + path);
    table.header = splitCsvLine(trim(line));
    for (size_t i = 0; i < table.header.size(); ++i) table.column[table.header[i]] = i;
    while (std::getline(input, line)) {
        if (trim(line).empty()) continue;
        table.rows.push_back(splitCsvLine(line));
    }
    return table;
}

inline void writeTextFile(const std::string& path, const std::string& content) {
    ensureParentDir(path);
    std::ofstream output(path, std::ios::binary | std::ios::trunc);
    if (!output) throw std::runtime_error("cannot write file: " + path);
    output << content;
    if (!output) throw std::runtime_error("write failed: " + path);
}

inline std::string readTextFile(const std::string& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) throw std::runtime_error("cannot read file: " + path);
    std::ostringstream buffer;
    buffer << input.rdbuf();
    return buffer.str();
}

inline std::string currentUtcTimestamp() {
    const std::time_t now = std::time(nullptr);
    std::tm utc {};
    gmtime_r(&now, &utc);
    char buffer[64];
    if (std::strftime(buffer, sizeof(buffer), "%Y-%m-%dT%H:%M:%SZ", &utc) == 0) {
        return "unknown-time";
    }
    return std::string(buffer);
}

} // namespace vib
