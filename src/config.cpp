#include "embroidery/model.hpp"
#include "embroidery/util.hpp"

#include <algorithm>
#include <cctype>
#include <cerrno>
#include <cstdlib>
#include <limits>
#include <set>
#include <sstream>

namespace embroidery {
namespace {

bool ParseIntegerToken(const std::string& token, int64_t& value) {
    std::string text = Trim(token);
    if (text.empty()) return false;
    size_t index = 0;
    if (text[0] == '+' || text[0] == '-') index = 1;
    if (index == text.size() || !std::isdigit(static_cast<unsigned char>(text[index]))) return false;
    errno = 0;
    char* end = nullptr;
    long long parsed = std::strtoll(text.c_str(), &end, 10);
    if (errno == ERANGE || end == text.c_str() || *end != '\0') {
        return false;
    }
    value = static_cast<int64_t>(parsed);
    return true;
}

int64_t FirstInteger(const std::string& line) {
    size_t index = 0;
    while (index < line.size()) {
        size_t start = index;
        if (line[index] == '-' || line[index] == '+') {
            ++index;
        }
        if (index < line.size() && std::isdigit(static_cast<unsigned char>(line[index]))) {
            while (index < line.size() && std::isdigit(static_cast<unsigned char>(line[index]))) ++index;
            int64_t value = 0;
            if (ParseIntegerToken(line.substr(start, index - start), value)) return value;
        }
        ++index;
    }
    return 0;
}

std::vector<int64_t> AllIntegers(const std::string& text) {
    std::vector<int64_t> values;
    size_t index = 0;
    while (index < text.size()) {
        size_t start = index;
        if (text[index] == '-' || text[index] == '+') {
            ++index;
        }
        if (index < text.size() && std::isdigit(static_cast<unsigned char>(text[index]))) {
            while (index < text.size() && std::isdigit(static_cast<unsigned char>(text[index]))) ++index;
            int64_t value = 0;
            if (ParseIntegerToken(text.substr(start, index - start), value)) values.push_back(value);
        } else {
            ++index;
        }
    }
    return values;
}

std::vector<int32_t> LoadStationList(const std::string& path) {
    std::string text = ReadFileToString(path);
    std::set<int32_t> unique_ids;
    std::string trimmed = Trim(text);
    if (!trimmed.empty() && (trimmed[0] == '[' || trimmed[0] == '{')) {
        for (int64_t value : AllIntegers(text)) {
            if (value < std::numeric_limits<int32_t>::min() ||
                value > std::numeric_limits<int32_t>::max()) {
                throw ReviewError("INVALID_STATION_ID", path + " contains out-of-range station id");
            }
            unique_ids.insert(static_cast<int32_t>(value));
        }
    } else {
        for (const std::string& raw_line : SplitLines(text)) {
            std::string line = Trim(raw_line);
            if (line.empty() || StartsWith(line, "#") || StartsWith(line, "//")) continue;
            int64_t value = FirstInteger(line);
            if (value < std::numeric_limits<int32_t>::min() ||
                value > std::numeric_limits<int32_t>::max()) {
                throw ReviewError("INVALID_STATION_ID",
                                  path + " contains out-of-range station id: " + line);
            }
            unique_ids.insert(static_cast<int32_t>(value));
        }
    }
    if (unique_ids.empty()) throw ReviewError("EMPTY_STATION_LIST", path + " has no station ids");
    return std::vector<int32_t>(unique_ids.begin(), unique_ids.end());
}

std::vector<uint32_t> LoadColorList(const std::string& path) {
    std::string text = ReadFileToString(path);
    std::set<uint32_t> unique_ids;
    std::string trimmed = Trim(text);
    if (!trimmed.empty() && (trimmed[0] == '[' || trimmed[0] == '{')) {
        for (int64_t value : AllIntegers(text)) {
            if (value < 0 || value > static_cast<int64_t>(std::numeric_limits<uint32_t>::max())) {
                throw ReviewError("INVALID_COLOR_ID", path + " contains out-of-range color id");
            }
            unique_ids.insert(static_cast<uint32_t>(value));
        }
    } else {
        for (const std::string& raw_line : SplitLines(text)) {
            std::string line = Trim(raw_line);
            if (line.empty() || StartsWith(line, "#") || StartsWith(line, "//")) continue;
            int64_t value = FirstInteger(line);
            if (value < 0 || value > static_cast<int64_t>(std::numeric_limits<uint32_t>::max())) {
                throw ReviewError("INVALID_COLOR_ID",
                                  path + " contains out-of-range color id: " + line);
            }
            unique_ids.insert(static_cast<uint32_t>(value));
        }
    }
    if (unique_ids.empty()) throw ReviewError("EMPTY_COLOR_LIST", path + " has no color ids");
    return std::vector<uint32_t>(unique_ids.begin(), unique_ids.end());
}

void ApplyBoundaryField(Boundary& boundary, const std::string& key, int64_t value) {
    if (key == "x_min") boundary.x_min = value;
    else if (key == "x_max") boundary.x_max = value;
    else if (key == "y_min") boundary.y_min = value;
    else if (key == "y_max") boundary.y_max = value;
    else throw ReviewError("INVALID_BOUNDARY_KEY", "unknown boundary field: " + key);
}

BoundarySet LoadBoundarySet(const std::string& path) {
    BoundarySet result;
    for (const std::string& raw_line : SplitLines(ReadFileToString(path))) {
        std::string line = Trim(raw_line);
        if (line.empty() || StartsWith(line, "#") || StartsWith(line, "//") || line[0] == '[') continue;
        size_t equals = line.find('=');
        if (equals == std::string::npos) {
            throw ReviewError("INVALID_BOUNDARY_FORMAT", "expected key=value in " + path + ": " + line);
        }
        std::string key = ToLowerAscii(Trim(line.substr(0, equals)));
        std::string value_text = Trim(line.substr(equals + 1));
        int64_t value = 0;
        if (!ParseIntegerToken(value_text, value)) {
            throw ReviewError("INVALID_BOUNDARY_VALUE", "boundary value must be an integer raw tick: " + line);
        }
        if (StartsWith(key, "station.")) {
            std::string remainder = key.substr(8);
            size_t dot = remainder.find('.');
            if (dot == std::string::npos) {
                throw ReviewError("INVALID_BOUNDARY_KEY", "expected station.<id>.<field>: " + key);
            }
            int64_t station_id = 0;
            if (!ParseIntegerToken(remainder.substr(0, dot), station_id) ||
                station_id < std::numeric_limits<int32_t>::min() ||
                station_id > std::numeric_limits<int32_t>::max()) {
                throw ReviewError("INVALID_BOUNDARY_STATION", key);
            }
            std::string field = remainder.substr(dot + 1);
            ApplyBoundaryField(result.by_station[static_cast<int32_t>(station_id)], field, value);
        } else if (StartsWith(key, "boundary.")) {
            ApplyBoundaryField(result.global, key.substr(9), value);
        } else {
            ApplyBoundaryField(result.global, key, value);
        }
    }
    if (result.global.x_min > result.global.x_max || result.global.y_min > result.global.y_max) {
        throw ReviewError("INVALID_BOUNDARY_RANGE", "global boundary min is greater than max");
    }
    for (const auto& [station_id, boundary] : result.by_station) {
        if (boundary.x_min > boundary.x_max || boundary.y_min > boundary.y_max) {
            throw ReviewError("INVALID_BOUNDARY_RANGE",
                              "boundary for station " + std::to_string(station_id) + " is reversed");
        }
    }
    return result;
}

std::unordered_map<uint16_t, long double> LoadScales(const std::string& path,
                                                     long double& default_factor) {
    std::unordered_map<uint16_t, long double> scales;
    for (const std::string& raw_line : SplitLines(ReadFileToString(path))) {
        std::string line = Trim(raw_line);
        if (line.empty() || StartsWith(line, "#") || StartsWith(line, "//") || line[0] == '[') continue;
        size_t equals = line.find('=');
        if (equals == std::string::npos) {
            std::istringstream token_stream(line);
            std::string code_text;
            std::string factor_text;
            if ((token_stream >> code_text >> factor_text) &&
                token_stream.eof()) {
                int64_t code = 0;
                if (!ParseIntegerToken(code_text, code) || code < 0 || code > 65535) {
                    throw ReviewError("INVALID_SCALE_CODE", line);
                }
                try {
                    scales[static_cast<uint16_t>(code)] = std::stold(factor_text);
                } catch (const std::exception&) {
                    throw ReviewError("INVALID_SCALE_VALUE", "scale factor must be numeric: " + line);
                }
                continue;
            }
            throw ReviewError("INVALID_SCALE_FORMAT", "expected scale.<code>=factor in " + path + ": " + line);
        }
        std::string key = ToLowerAscii(Trim(line.substr(0, equals)));
        std::string value_text = Trim(line.substr(equals + 1));
        long double factor = 0.0L;
        try {
            factor = std::stold(value_text);
        } catch (const std::exception&) {
            throw ReviewError("INVALID_SCALE_VALUE", "scale factor must be numeric: " + line);
        }
        if (key == "default_mm_per_tick" || key == "default") {
            default_factor = factor;
        } else if (StartsWith(key, "scale.")) {
            int64_t code = 0;
            if (!ParseIntegerToken(key.substr(6), code) || code < 0 || code > 65535) {
                throw ReviewError("INVALID_SCALE_CODE", key);
            }
            scales[static_cast<uint16_t>(code)] = factor;
        } else {
            int64_t code = 0;
            if (!ParseIntegerToken(key, code) || code < 0 || code > 65535) {
                throw ReviewError("INVALID_SCALE_KEY", key);
            }
            scales[static_cast<uint16_t>(code)] = factor;
        }
    }
    if (default_factor <= 0.0L) {
        throw ReviewError("INVALID_SCALE_DEFINITION", "default_mm_per_tick must be positive");
    }
    for (const auto& [code, factor] : scales) {
        if (factor <= 0.0L) {
            throw ReviewError("INVALID_SCALE_DEFINITION", "scale " + std::to_string(code) + " must be positive");
        }
    }
    return scales;
}

}  // namespace

ReviewConfig LoadReviewConfig(const AnalyzeOptions& options) {
    if (options.stations_path.empty() || options.colors_path.empty() ||
        options.boundary_path.empty() || options.scales_path.empty()) {
        throw ReviewError("MISSING_CONFIG",
                          "--stations, --colors, --boundary and --scales are required");
    }
    ReviewConfig config;
    config.stations = LoadStationList(options.stations_path);
    config.colors = LoadColorList(options.colors_path);
    config.boundary = LoadBoundarySet(options.boundary_path);
    config.scale_mm_per_tick = LoadScales(options.scales_path, config.default_mm_per_tick);
    return config;
}

}  // namespace embroidery
