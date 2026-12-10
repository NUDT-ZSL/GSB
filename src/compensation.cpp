#include "gsb/compensation.hpp"

#include <algorithm>
#include <array>
#include <cerrno>
#include <charconv>
#include <chrono>
#include <cctype>
#include <cmath>
#include <cstdint>
#include <ctime>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <numeric>
#include <map>
#include <optional>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

namespace gsb {
namespace {

constexpr double kEps = 1e-10;

std::string trim(const std::string& value) {
    const auto first = value.find_first_not_of(" \t\r\n");
    if (first == std::string::npos) {
        return {};
    }
    const auto last = value.find_last_not_of(" \t\r\n");
    return value.substr(first, last - first + 1);
}

std::string lower(std::string value) {
    std::transform(value.begin(), value.end(), value.begin(), [](char c) {
        return static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    });
    return value;
}

std::vector<std::string> splitCsv(const std::string& line) {
    std::vector<std::string> fields;
    fields.reserve(16);
    std::string field;
    field.reserve(line.size() < 64 ? line.size() : 64);
    bool quoted = false;
    auto push_field = [&]() {
        if (!field.empty() && field.front() != ' ' && field.front() != '\t'
            && field.back() != ' ' && field.back() != '\t') {
            fields.push_back(std::move(field));
        } else {
            fields.push_back(trim(field));
        }
        field.clear();
    };
    for (std::size_t i = 0; i < line.size(); ++i) {
        const char c = line[i];
        if (quoted) {
            if (c == '"' && i + 1 < line.size() && line[i + 1] == '"') {
                field.push_back('"');
                ++i;
            } else if (c == '"') {
                quoted = false;
            } else {
                field.push_back(c);
            }
        } else if (c == '"') {
            quoted = true;
        } else if (c == ',') {
            push_field();
        } else {
            field.push_back(c);
        }
    }
    push_field();
    return fields;
}

std::vector<std::string> splitList(const std::string& value) {
    std::vector<std::string> out;
    std::size_t begin = 0;
    while (begin <= value.size()) {
        const auto comma = value.find(',', begin);
        const auto part = trim(value.substr(begin,
            comma == std::string::npos ? std::string::npos : comma - begin));
        if (!part.empty()) {
            out.push_back(part);
        }
        if (comma == std::string::npos) {
            break;
        }
        begin = comma + 1;
    }
    return out;
}

std::vector<double> parseDoubleList(const std::string& text, std::string& error) {
    std::vector<double> values;
    for (const auto& token : splitList(text)) {
        try {
            std::size_t used = 0;
            const double value = std::stod(token, &used);
            if (used != token.size() || !std::isfinite(value)) {
                throw std::invalid_argument("non-finite");
            }
            values.push_back(value);
        } catch (const std::exception&) {
            error = "invalid numeric list value: " + token;
            return {};
        }
    }
    return values;
}

bool parseDouble(const std::string& text, double& out) {
    try {
        std::size_t used = 0;
        out = std::stod(text, &used);
        return used == text.size() && std::isfinite(out);
    } catch (const std::exception&) {
        return false;
    }
}

bool parseInt64(const std::string& text, std::int64_t& out) {
    try {
        std::size_t used = 0;
        out = std::stoll(text, &used);
        return used == text.size();
    } catch (const std::exception&) {
        return false;
    }
}

bool parseBool(const std::string& text, bool& out) {
    const auto value = lower(trim(text));
    if (value == "1" || value == "true" || value == "yes") {
        out = true;
        return true;
    }
    if (value == "0" || value == "false" || value == "no") {
        out = false;
        return true;
    }
    return false;
}

std::uint64_t splitmix64(std::uint64_t x) {
    x += 0x9e3779b97f4a7c15ULL;
    x = (x ^ (x >> 30U)) * 0xbf58476d1ce4e5b9ULL;
    x = (x ^ (x >> 27U)) * 0x94d049bb133111ebULL;
    return x ^ (x >> 31U);
}

std::uint64_t hashText(std::uint64_t seed, const std::string& text) {
    std::uint64_t hash = seed;
    for (const char c : text) {
        hash ^= static_cast<std::uint64_t>(static_cast<unsigned char>(c));
        hash *= 1099511628211ULL;
    }
    return splitmix64(hash);
}

std::uint64_t intervalKey(const std::string& copy_id, const std::string& interval_id) {
    std::uint64_t hash = hashText(1469598103934665603ULL, copy_id);
    hash = hashText(hash ^ 0x1fULL, interval_id);
    return hash;
}

std::int64_t exposureKey(double exposure_s) {
    return static_cast<std::int64_t>(std::llround(exposure_s * 1e9));
}

std::string formatNumber(double value, int precision = 12) {
    if (!std::isfinite(value)) {
        return "0";
    }
    if (std::abs(value) < 0.5 * std::pow(10.0, -precision)) {
        value = 0.0;
    }
    char buffer[128] = {};
    const auto result = std::to_chars(
        buffer, buffer + sizeof(buffer) - 1, value,
        std::chars_format::general, precision);
    if (result.ec != std::errc{}) {
        return "0";
    }
    return std::string(buffer, result.ptr);
}

void resetEdges(std::vector<std::string>& values) {
    std::sort(values.begin(), values.end());
    values.erase(std::unique(values.begin(), values.end()), values.end());
}

void addSample(std::vector<std::string>& samples, const std::string& id,
               std::size_t limit = 20) {
    if (samples.size() < limit) {
        samples.push_back(id);
    }
}

class JsonWriter {
public:
    explicit JsonWriter(std::ostream& out) : out_(out) {}

    void objectBegin() {
        valuePrefix();
        out_ << '{';
        stack_.push_back(true);
    }

    void objectEnd() {
        out_ << '}';
        if (!stack_.empty()) {
            stack_.pop_back();
        }
    }

    void arrayBegin() {
        valuePrefix();
        out_ << '[';
        stack_.push_back(true);
    }

    void arrayEnd() {
        out_ << ']';
        if (!stack_.empty()) {
            stack_.pop_back();
        }
    }

    void key(const std::string& name) {
        if (!stack_.empty()) {
            if (!stack_.back()) {
                out_ << ',';
            }
            stack_.back() = false;
        }
        out_ << '"' << name << "\":";
        after_key_ = true;
    }

    void string(const std::string& value) {
        valuePrefix();
        stringRaw(value);
    }

    void number(double value) {
        valuePrefix();
        if (!std::isfinite(value)) {
            out_ << '0';
            return;
        }
        if (std::abs(value) < 5e-13) {
            value = 0.0;
        }
        char buffer[128] = {};
        const auto result = std::to_chars(
            buffer, buffer + sizeof(buffer) - 1, value,
            std::chars_format::general, 12);
        if (result.ec != std::errc{}) {
            out_ << '0';
        } else {
            out_.write(buffer, static_cast<std::streamsize>(result.ptr - buffer));
        }
    }

    void integer(std::int64_t value) {
        valuePrefix();
        out_ << value;
    }

    void boolean(bool value) {
        valuePrefix();
        out_ << (value ? "true" : "false");
    }

    void null() {
        valuePrefix();
        out_ << "null";
    }

    template <typename T>
    void field(const std::string& name, const T& value) {
        key(name);
        write(value);
    }

    void fieldString(const std::string& name, const std::string& value) {
        key(name);
        string(value);
    }

    void fieldDouble(const std::string& name, double value) {
        key(name);
        number(value);
    }

    void fieldInt(const std::string& name, std::int64_t value) {
        key(name);
        integer(value);
    }

    void fieldBool(const std::string& name, bool value) {
        key(name);
        boolean(value);
    }

private:
    void stringRaw(const std::string& value) {
        out_ << '"';
        bool plain = true;
        for (const char c : value) {
            switch (c) {
                case '"':
                case '\\':
                case '\n':
                case '\r':
                case '\t':
                    plain = false;
                    break;
                default:
                    if (static_cast<unsigned char>(c) < 0x20U) {
                        plain = false;
                    }
            }
            if (!plain) {
                break;
            }
        }
        if (plain) {
            out_.write(value.data(), static_cast<std::streamsize>(value.size()));
            out_ << '"';
            return;
        }
        for (const char c : value) {
            switch (c) {
                case '"': out_ << "\\\""; break;
                case '\\': out_ << "\\\\"; break;
                case '\n': out_ << "\\n"; break;
                case '\r': out_ << "\\r"; break;
                case '\t': out_ << "\\t"; break;
                default:
                    if (static_cast<unsigned char>(c) < 0x20U) {
                        out_ << "\\u" << std::hex << std::setw(4)
                             << std::setfill('0')
                             << static_cast<int>(static_cast<unsigned char>(c))
                             << std::dec << std::setfill(' ');
                    } else {
                        out_ << c;
                    }
            }
        }
        out_ << '"';
    }

    void valuePrefix() {
        if (after_key_) {
            after_key_ = false;
            return;
        }
        if (!stack_.empty()) {
            if (!stack_.back()) {
                out_ << ',';
            }
            stack_.back() = false;
        }
    }

    void write(const std::string& value) { string(value); }
    void write(const char* value) { string(value); }
    void write(bool value) { boolean(value); }
    void write(double value) { number(value); }
    void write(std::int64_t value) { integer(value); }
    void write(std::uint64_t value) {
        integer(static_cast<std::int64_t>(value));
    }

    std::ostream& out_;
    std::vector<bool> stack_;
    bool after_key_ = false;
};

std::string nowUtc() {
    const std::time_t now = std::time(nullptr);
    std::tm tm{};
    gmtime_r(&now, &tm);
    char buffer[32] = {};
    std::strftime(buffer, sizeof(buffer), "%Y-%m-%dT%H:%M:%SZ", &tm);
    return buffer;
}

std::uint64_t readPeakRssBytes() {
    std::ifstream status("/proc/self/status");
    std::string line;
    while (std::getline(status, line)) {
        if (line.rfind("VmHWM:", 0) == 0) {
            std::istringstream in(line.substr(6));
            std::uint64_t kb = 0;
            if (in >> kb) {
                return kb * 1024ULL;
            }
        }
    }
    return 0;
}

std::uint64_t fileSize(const std::string& path) {
    std::error_code ec;
    const auto size = std::filesystem::file_size(path, ec);
    return ec ? 0ULL : static_cast<std::uint64_t>(size);
}

}  // namespace

double poissonPmf(int k, double mean) {
    if (k < 0 || !(mean > 0.0) || !std::isfinite(mean)) {
        return 0.0;
    }
    const double log_pmf = -mean + static_cast<double>(k) * std::log(mean)
        - std::lgamma(static_cast<double>(k) + 1.0);
    return std::exp(log_pmf);
}

namespace {

double regularizedGammaP(double a, double x) {
    if (!(x > 0.0)) {
        return 0.0;
    }
    if (!(a > 0.0)) {
        return 1.0;
    }
    constexpr int max_iterations = 10000;
    constexpr double eps = 3e-14;
    constexpr double fp_min = 1e-300;
    const double gln = std::lgamma(a);
    if (x < a + 1.0) {
        double ap = a;
        double sum = 1.0 / a;
        double del = sum;
        for (int n = 0; n < max_iterations; ++n) {
            ++ap;
            del *= x / ap;
            sum += del;
            if (std::abs(del) < std::abs(sum) * eps) {
                break;
            }
        }
        return sum * std::exp(-x + a * std::log(x) - gln);
    }

    double b = x + 1.0 - a;
    double c = 1.0 / fp_min;
    double d = 1.0 / b;
    double h = d;
    for (int i = 1; i <= max_iterations; ++i) {
        const double an = -static_cast<double>(i) * (static_cast<double>(i) - a);
        b += 2.0;
        d = an * d + b;
        if (std::abs(d) < fp_min) {
            d = fp_min;
        }
        c = b + an / c;
        if (std::abs(c) < fp_min) {
            c = fp_min;
        }
        d = 1.0 / d;
        const double delta = d * c;
        h *= delta;
        if (std::abs(delta - 1.0) < eps) {
            break;
        }
    }
    const double q = std::exp(-x + a * std::log(x) - gln) * h;
    return std::max(0.0, std::min(1.0, 1.0 - q));
}

}  // namespace

double poissonSurvival(int cap, double mean) {
    if (cap <= 0) {
        return 1.0;
    }
    if (!(mean > 0.0) || !std::isfinite(mean)) {
        return 0.0;
    }
    return std::max(0.0, std::min(1.0,
        regularizedGammaP(static_cast<double>(cap), mean)));
}

double poissonConditionalMean(int cap, double mean) {
    if (cap <= 0) {
        return std::max(0.0, mean);
    }
    const double survival = poissonSurvival(cap, mean);
    if (survival <= 0.0) {
        return static_cast<double>(cap);
    }
    const double lower_survival = poissonSurvival(cap - 1, mean);
    return mean * lower_survival / survival;
}

double poissonConditionalQuantile(int cap, double mean, double probability) {
    const int c = std::max(0, cap);
    double p = std::max(0.0, std::min(1.0, probability));
    if (p <= 0.0) {
        return static_cast<double>(c);
    }
    if (p >= 1.0) {
        p = std::nextafter(1.0, 0.0);
    }
    const double survival = poissonSurvival(c, mean);
    if (survival <= 0.0 || !std::isfinite(survival)) {
        return static_cast<double>(c);
    }

    double conditional_pmf = poissonPmf(c, mean);
    double conditional_cdf = conditional_pmf / survival;
    double x = static_cast<double>(c);
    for (int i = 0; i < 10000 && conditional_cdf < p; ++i) {
        const double next = x + 1.0;
        conditional_pmf *= mean / next;
        conditional_cdf += conditional_pmf / survival;
        x = next;
        if (!std::isfinite(conditional_pmf) || conditional_pmf <= 0.0) {
            break;
        }
    }
    return x;
}

double empiricalQuantile(const std::vector<double>& sorted_values, double probability) {
    if (sorted_values.empty()) {
        return 0.0;
    }
    if (sorted_values.size() == 1) {
        return sorted_values.front();
    }
    const double p = std::max(0.0, std::min(1.0, probability));
    const double position = p * static_cast<double>(sorted_values.size() - 1);
    const std::size_t lower_index = static_cast<std::size_t>(std::floor(position));
    const std::size_t upper_index = std::min(lower_index + 1, sorted_values.size() - 1);
    const double fraction = position - static_cast<double>(lower_index);
    return sorted_values[lower_index]
        + fraction * (sorted_values[upper_index] - sorted_values[lower_index]);
}

double relativeDeviation(double measured, double reference, double scale_floor) {
    if (!std::isfinite(measured) || !std::isfinite(reference)) {
        return 0.0;
    }
    return std::abs(measured - reference) / std::max(std::abs(reference), scale_floor);
}

namespace {

struct CopyAccumulator {
    CopySpec spec;
    std::size_t order = 0;
    std::uint64_t rows_seen = 0;
    std::uint64_t exact_duplicates = 0;
    std::uint64_t conflicting_duplicates = 0;
    std::uint64_t trusted_intervals = 0;
    std::uint64_t untrusted_intervals = 0;
    double trusted_exposure_s = 0.0;
    double observed_count = 0.0;
    double uncensored_exposure_s = 0.0;
    double uncensored_count = 0.0;
    std::uint64_t uncensored_intervals = 0;
    std::uint64_t saturated_intervals = 0;
    bool rate_available = false;
    double rate = 0.0;
    std::string rate_status;
    std::map<std::string, std::uint64_t> diagnostic_counts;
    std::map<std::string, std::vector<std::string>> diagnostic_samples;
};

struct SaturationGroup {
    int cap = 0;
    double exposure_s = 0.0;
    std::int64_t exposure_key = 0;
    std::uint64_t intervals = 0;
    double expected_total = 0.0;
    double sample_scale = 1.0;
};

struct SatKeyLess {
    bool operator()(const std::pair<int, std::int64_t>& lhs,
                    const std::pair<int, std::int64_t>& rhs) const {
        if (lhs.first != rhs.first) {
            return lhs.first < rhs.first;
        }
        return lhs.second < rhs.second;
    }
};

struct CopyRuntime {
    CopyAccumulator accumulator;
    std::map<std::pair<int, std::int64_t>, SaturationGroup, SatKeyLess> saturation;
};

struct SegmentRuntime {
    std::string copy_id;
    std::string segment_id;
    double start_s = 0.0;
    double end_s = 0.0;
    double exposure_s = 0.0;
    double observed_count = 0.0;
    double compensated_count = 0.0;
    double tail_excess = 0.0;
    std::uint64_t interval_count = 0;
    std::uint64_t saturated_interval_count = 0;
    std::uint64_t split_interval_count = 0;
    std::uint64_t excluded_interval_count = 0;
    std::vector<std::string> reasons;
    std::vector<std::string> samples;
    std::vector<double> compensated_values;
    std::map<std::pair<int, std::int64_t>, double, SatKeyLess> reference_weights;
    std::map<std::pair<int, std::int64_t>, std::uint64_t, SatKeyLess>
        saturation_group_counts;
    std::map<std::pair<int, std::int64_t>, std::uint64_t, SatKeyLess>
        saturation_group_seen;
};

struct ReferenceGroup {
    int cap = -1;
    double exposure_s = 0.0;
    std::int64_t exposure_key = 0;
    std::vector<double> counts;
};

struct ReferenceStore {
    std::map<std::pair<int, std::int64_t>, ReferenceGroup, SatKeyLess> groups;
    std::uint64_t rows = 0;
};

struct GlobalDiagnostics {
    std::map<std::string, std::uint64_t> counts;
    std::map<std::string, std::vector<std::string>> samples;
};

struct Observation {
    std::string copy_id;
    std::string interval_id;
    double start_s = 0.0;
    double end_s = 0.0;
    double exposure_s = 0.0;
    std::int64_t count = 0;
    int saturation_cap = -1;
    bool saturated = false;
    std::int64_t delivery_sequence = 0;
};

struct CsvFile {
    std::ifstream in;
    std::vector<std::string> header;
    std::map<std::string, std::size_t> columns;
    std::size_t line_number = 0;
    std::string path;

    bool open(const std::string& file, std::string& error) {
        path = file;
        in.open(file);
        if (!in) {
            error = "cannot open CSV: " + file;
            return false;
        }
        std::string line;
        if (!std::getline(in, line)) {
            error = "empty CSV: " + file;
            return false;
        }
        header = splitCsv(line);
        for (std::size_t i = 0; i < header.size(); ++i) {
            columns[header[i]] = i;
        }
        return true;
    }

    bool has(const std::string& name) const {
        return columns.find(name) != columns.end();
    }

    bool next(std::vector<std::string>& fields, std::string& error) {
        std::string line;
        while (std::getline(in, line)) {
            ++line_number;
            if (trim(line).empty()) {
                continue;
            }
            fields = splitCsv(line);
            if (fields.size() < header.size()) {
                fields.resize(header.size());
            }
            if (fields.size() > header.size()) {
                error = "CSV row has too many fields at line "
                    + std::to_string(line_number) + " in " + path;
                return false;
            }
            return true;
        }
        return false;
    }

    std::string get(const std::vector<std::string>& fields,
                    const std::string& name) const {
        const auto it = columns.find(name);
        if (it == columns.end() || it->second >= fields.size()) {
            return {};
        }
        return fields[it->second];
    }
};

bool observationFromRow(const CsvFile& csv, const std::vector<std::string>& fields,
                        Observation& row) {
    row.copy_id = csv.get(fields, "copy_id");
    row.interval_id = csv.get(fields, "interval_id");
    if (row.copy_id.empty() || row.interval_id.empty()) {
        return false;
    }
    if (!parseDouble(csv.get(fields, "start_s"), row.start_s) ||
        !parseDouble(csv.get(fields, "end_s"), row.end_s) ||
        !parseDouble(csv.get(fields, "exposure_s"), row.exposure_s) ||
        !parseInt64(csv.get(fields, "event_count"), row.count)) {
        return false;
    }
    std::int64_t cap = -1;
    if (csv.has("saturation_cap") && !csv.get(fields, "saturation_cap").empty()) {
        if (!parseInt64(csv.get(fields, "saturation_cap"), cap) || cap < 0) {
            return false;
        }
        row.saturation_cap = static_cast<int>(cap);
    }
    if (!parseBool(csv.get(fields, "saturated"), row.saturated)) {
        return false;
    }
    if (csv.has("delivery_sequence") && !csv.get(fields, "delivery_sequence").empty()) {
        if (!parseInt64(csv.get(fields, "delivery_sequence"), row.delivery_sequence)) {
            return false;
        }
    }
    return std::isfinite(row.start_s) && std::isfinite(row.end_s)
        && std::isfinite(row.exposure_s);
}

std::uint64_t observationFingerprint(const Observation& row) {
    std::uint64_t hash = 0x9e3779b97f4a7c15ULL;
    auto mix = [&hash](std::int64_t value) {
        hash ^= static_cast<std::uint64_t>(value) + 0x9e3779b97f4a7c15ULL
            + (hash << 6U) + (hash >> 2U);
        hash = splitmix64(hash);
    };
    mix(row.count);
    mix(exposureKey(row.exposure_s));
    mix(exposureKey(row.start_s));
    mix(exposureKey(row.end_s));
    mix(row.saturation_cap);
    mix(row.saturated ? 1 : 0);
    return hash;
}

struct Validation {
    bool trusted = false;
    std::string reason;
};

Validation validateBasic(const Observation& row,
                         const std::vector<double>& boundaries,
                         std::vector<std::pair<std::size_t, double>>& overlaps) {
    overlaps.clear();
    if (row.count < 0) {
        return {false, "negative_event_count"};
    }
    if (!(row.exposure_s > 0.0)) {
        return {false, "zero_or_negative_exposure"};
    }
    if (!(row.end_s > row.start_s + kEps)) {
        return {false, "empty_or_negative_interval_span"};
    }
    if (row.exposure_s > (row.end_s - row.start_s) + 1e-7) {
        return {false, "exposure_exceeds_interval_span"};
    }
    if (row.saturated) {
        if (row.saturation_cap < 0) {
            return {false, "missing_saturation_cap"};
        }
        if (row.count != row.saturation_cap) {
            return {false, "saturated_count_does_not_equal_cap"};
        }
    } else if (row.saturation_cap >= 0 && row.count > row.saturation_cap) {
        return {false, "count_exceeds_cap_without_saturation"};
    }
    if (boundaries.size() < 2) {
        return {false, "invalid_segment_boundaries"};
    }
    const double duration = row.end_s - row.start_s;
    for (std::size_t i = 0; i + 1 < boundaries.size(); ++i) {
        const double left = std::max(row.start_s, boundaries[i]);
        const double right = std::min(row.end_s, boundaries[i + 1]);
        if (right > left + 1e-9) {
            overlaps.emplace_back(i, (right - left) / duration);
        }
    }
    const double covered = std::accumulate(overlaps.begin(), overlaps.end(), 0.0,
        [](double sum, const auto& item) { return sum + item.second; });
    if (covered < 1.0 - 1e-7) {
        return {false, "interval_outside_segment_boundaries"};
    }
    if (row.saturated && overlaps.size() > 1) {
        return {false, "boundary_split_saturated"};
    }
    return {true, "trusted"};
}

}  // namespace

ConfigLoadResult loadConfig(const std::string& path) {
    ConfigLoadResult result;
    std::ifstream in(path);
    if (!in) {
        result.error = "cannot open config: " + path;
        return result;
    }

    std::map<std::string, std::map<std::string, std::string>> sections;
    std::string section = "global";
    std::size_t line_number = 0;
    std::string line;
    while (std::getline(in, line)) {
        ++line_number;
        const auto comment = line.find('#');
        if (comment != std::string::npos) {
            line = line.substr(0, comment);
        }
        line = trim(line);
        if (line.empty()) {
            continue;
        }
        if (line.front() == '[' && line.back() == ']') {
            section = trim(line.substr(1, line.size() - 2));
            continue;
        }
        const auto equal = line.find('=');
        if (equal == std::string::npos) {
            result.error = "invalid config line " + std::to_string(line_number);
            return result;
        }
        sections[section][trim(line.substr(0, equal))] = trim(line.substr(equal + 1));
    }

    CampaignConfig config;
    config.source_path = path;
    const auto base = std::filesystem::path(path).parent_path();
    auto resolve = [&base](const std::string& value) {
        if (value.empty()) {
            return std::string{};
        }
        const auto candidate = std::filesystem::path(value);
        if (candidate.is_absolute()) {
            return candidate.string();
        }
        return (base / candidate).string();
    };

    const auto input_it = sections.find("input");
    if (input_it == sections.end()) {
        result.error = "missing [input] section";
        return result;
    }
    if (input_it->second.find("observations") == input_it->second.end()) {
        result.error = "missing input.observations";
        return result;
    }
    config.observations_path = resolve(input_it->second.at("observations"));
    if (input_it->second.find("reference") != input_it->second.end()) {
        config.reference_path = resolve(input_it->second.at("reference"));
    }

    const auto output_it = sections.find("output");
    if (output_it != sections.end()) {
        if (output_it->second.find("json") != output_it->second.end()) {
            config.output_path = resolve(output_it->second.at("json"));
        }
        if (output_it->second.find("ledger_csv") != output_it->second.end()) {
            config.ledger_csv_path = resolve(output_it->second.at("ledger_csv"));
        }
    }

    const auto campaign_it = sections.find("campaign");
    if (campaign_it != sections.end()) {
        for (const auto& [name, value] : campaign_it->second) {
            double* criteria = nullptr;
            if (name == "max_drift_relative") criteria = &config.criteria.max_drift_relative;
            else if (name == "max_quantile_relative") criteria = &config.criteria.max_quantile_relative;
            else if (name == "max_tail_relative") criteria = &config.criteria.max_tail_relative;
            else if (name == "max_time_ratio") criteria = &config.criteria.max_time_ratio;
            else if (name == "max_memory_ratio") criteria = &config.criteria.max_memory_ratio;
            else if (name == "hard_max_time_ratio") criteria = &config.criteria.hard_max_time_ratio;
            else if (name == "hard_max_memory_ratio") criteria = &config.criteria.hard_max_memory_ratio;
            else if (name == "time_swap_step") criteria = &config.criteria.time_swap_step;
            else if (name == "memory_swap_step") criteria = &config.criteria.memory_swap_step;
            else if (name == "min_tail_correction_fraction") {
                criteria = &config.criteria.min_tail_correction_fraction;
            }
            if (criteria != nullptr && !parseDouble(value, *criteria)) {
                result.error = "invalid numeric config value: " + name;
                return result;
            }
            if (name == "quantiles") {
                std::string error;
                auto probabilities = parseDoubleList(value, error);
                if (!error.empty() || probabilities.empty()) {
                    result.error = error.empty() ? "empty quantiles" : error;
                    return result;
                }
                config.criteria.quantile_probabilities = std::move(probabilities);
            } else if (name == "require_performance_evidence") {
                if (!parseBool(value, config.criteria.require_performance_evidence)) {
                    result.error = "invalid boolean: " + name;
                    return result;
                }
            }
        }
    }

    for (const auto& [name, values] : sections) {
        if (name.rfind("copy.", 0) != 0) {
            continue;
        }
        CopySpec copy;
        copy.id = name.substr(5);
        if (copy.id.empty()) {
            result.error = "empty copy id in section " + name;
            return result;
        }
        std::string lengths_text;
        if (values.find("exposure_lengths_s") != values.end()) {
            lengths_text = values.at("exposure_lengths_s");
        } else if (values.find("exposure_length_s") != values.end()) {
            lengths_text = values.at("exposure_length_s");
        }
        std::string boundaries_text;
        if (values.find("boundaries_s") != values.end()) {
            boundaries_text = values.at("boundaries_s");
        }
        std::string error;
        copy.exposure_lengths_s = parseDoubleList(lengths_text, error);
        if (!error.empty()) {
            result.error = "copy " + copy.id + ": " + error;
            return result;
        }
        copy.boundaries_s = parseDoubleList(boundaries_text, error);
        if (!error.empty()) {
            result.error = "copy " + copy.id + ": " + error;
            return result;
        }
        if (copy.exposure_lengths_s.empty() || copy.boundaries_s.size() < 2) {
            result.error = "copy " + copy.id
                + " requires exposure_lengths_s and at least two boundaries_s";
            return result;
        }
        if (!std::is_sorted(copy.boundaries_s.begin(), copy.boundaries_s.end()) ||
            !(copy.boundaries_s.front() < copy.boundaries_s.back())) {
            result.error = "copy " + copy.id + " has non-increasing boundaries";
            return result;
        }
        config.copies.push_back(std::move(copy));
    }

    if (config.copies.empty()) {
        result.error = "at least one [copy.<id>] section is required";
        return result;
    }
    if (config.criteria.quantile_probabilities.empty()) {
        result.error = "at least one quantile probability is required";
        return result;
    }
    for (const double probability : config.criteria.quantile_probabilities) {
        if (!(probability > 0.0) || !(probability < 1.0)) {
            result.error = "quantile probabilities must be in (0, 1)";
            return result;
        }
    }
    result.ok = true;
    result.config = std::move(config);
    return result;
}

namespace {

bool loadReference(const std::string& path, ReferenceStore& store, std::string& error) {
    if (path.empty()) {
        return true;
    }
    CsvFile csv;
    if (!csv.open(path, error)) {
        return false;
    }
    if (!csv.has("exposure_s") || !csv.has("event_count")) {
        error = "reference CSV requires exposure_s and event_count";
        return false;
    }
    std::vector<std::string> fields;
    while (csv.next(fields, error)) {
        double exposure = 0.0;
        std::int64_t count = 0;
        if (!parseDouble(csv.get(fields, "exposure_s"), exposure) ||
            !parseInt64(csv.get(fields, "event_count"), count)) {
            ++store.rows;
            continue;
        }
        if (!(exposure > 0.0) || count < 0) {
            ++store.rows;
            continue;
        }
        std::int64_t cap_value = -1;
        if (csv.has("saturation_cap") && !csv.get(fields, "saturation_cap").empty()) {
            if (!parseInt64(csv.get(fields, "saturation_cap"), cap_value)) {
                ++store.rows;
                continue;
            }
        }
        const int cap = cap_value >= 0 ? static_cast<int>(cap_value) : -1;
        const auto key = std::make_pair(cap, exposureKey(exposure));
        auto& group = store.groups[key];
        group.cap = cap;
        group.exposure_s = exposure;
        group.exposure_key = exposureKey(exposure);
        group.counts.push_back(static_cast<double>(count));
        ++store.rows;
    }
    if (!error.empty()) {
        return false;
    }
    for (auto& item : store.groups) {
        std::sort(item.second.counts.begin(), item.second.counts.end());
    }
    return true;
}

const ReferenceGroup* findReferenceGroup(const ReferenceStore& store, int cap,
                                          double exposure_s) {
    const auto exact = store.groups.find(std::make_pair(cap, exposureKey(exposure_s)));
    if (exact != store.groups.end()) {
        return &exact->second;
    }
    const ReferenceGroup* best = nullptr;
    double best_distance = std::numeric_limits<double>::infinity();
    for (const auto& item : store.groups) {
        if (item.second.cap != cap) {
            continue;
        }
        const double distance = std::abs(std::log(item.second.exposure_s / exposure_s));
        if (distance < best_distance) {
            best_distance = distance;
            best = &item.second;
        }
    }
    return best;
}

void recordDiagnostic(CopyAccumulator& copy, const std::string& reason,
                      const std::string& interval_id) {
    ++copy.diagnostic_counts[reason];
    addSample(copy.diagnostic_samples[reason], interval_id);
}

void recordGlobalDiagnostic(GlobalDiagnostics& diagnostics, const std::string& reason,
                            const std::string& interval_id) {
    ++diagnostics.counts[reason];
    addSample(diagnostics.samples[reason], interval_id);
}

std::vector<CopyRuntime> readAndAggregateObservations(
    const CampaignConfig& config,
    std::map<std::pair<std::size_t, std::size_t>, SegmentRuntime>& segments,
    GlobalDiagnostics& global, std::string& error) {
    std::vector<CopyRuntime> runtimes;
    runtimes.reserve(config.copies.size());
    std::unordered_map<std::string, std::size_t> copy_index;
    for (std::size_t i = 0; i < config.copies.size(); ++i) {
        CopyRuntime runtime;
        runtime.accumulator.spec = config.copies[i];
        runtime.accumulator.order = i;
        runtime.accumulator.rate_status = "pending";
        if (copy_index.find(config.copies[i].id) != copy_index.end()) {
            error = "duplicate copy id in config: " + config.copies[i].id;
            return {};
        }
        copy_index[config.copies[i].id] = i;
        runtimes.push_back(std::move(runtime));
    }

    CsvFile csv;
    if (!csv.open(config.observations_path, error)) {
        return {};
    }
    for (const auto& required : {
             std::string("copy_id"), std::string("interval_id"), std::string("start_s"),
             std::string("end_s"), std::string("event_count"), std::string("exposure_s"),
             std::string("saturated")}) {
        if (!csv.has(required)) {
            error = "observations CSV missing required column: " + required;
            return {};
        }
    }

    std::unordered_map<std::uint64_t, std::uint64_t> seen;
    std::vector<std::string> fields;
    while (csv.next(fields, error)) {
        Observation row;
        if (!observationFromRow(csv, fields, row)) {
            recordGlobalDiagnostic(global, "malformed_row",
                "line:" + std::to_string(csv.line_number));
            continue;
        }
        const auto copy_it = copy_index.find(row.copy_id);
        if (copy_it == copy_index.end()) {
            recordGlobalDiagnostic(global, "unknown_copy_id", row.interval_id);
            continue;
        }
        auto& copy = runtimes[copy_it->second].accumulator;
        ++copy.rows_seen;

        const std::uint64_t key = intervalKey(row.copy_id, row.interval_id);
        const std::uint64_t fingerprint = observationFingerprint(row);
        const auto prior = seen.find(key);
        if (prior != seen.end()) {
            if (prior->second == fingerprint) {
                ++copy.exact_duplicates;
                recordDiagnostic(copy, "duplicate_delivery_deduped", row.interval_id);
            } else {
                ++copy.conflicting_duplicates;
                recordDiagnostic(copy, "duplicate_conflict_rejected", row.interval_id);
            }
            ++copy.untrusted_intervals;
            continue;
        }
        seen[key] = fingerprint;

        std::vector<std::pair<std::size_t, double>> overlaps;
        const Validation validation =
            validateBasic(row, copy.spec.boundaries_s, overlaps);
        if (!validation.trusted) {
            ++copy.untrusted_intervals;
            recordDiagnostic(copy, validation.reason, row.interval_id);
            continue;
        }

        ++copy.trusted_intervals;
        copy.trusted_exposure_s += row.exposure_s;
        copy.observed_count += static_cast<double>(row.count);
        if (row.saturated) {
            ++copy.saturated_intervals;
            const auto group_key = std::make_pair(row.saturation_cap,
                                                  exposureKey(row.exposure_s));
            auto& group = runtimes[copy_it->second].saturation[group_key];
            group.cap = row.saturation_cap;
            group.exposure_s = row.exposure_s;
            group.exposure_key = exposureKey(row.exposure_s);
            ++group.intervals;
            if (overlaps.size() == 1) {
                auto& segment = segments[
                    std::make_pair(copy_it->second, overlaps.front().first)];
                ++segment.saturation_group_counts[group_key];
            }
        } else {
            ++copy.uncensored_intervals;
            copy.uncensored_count += static_cast<double>(row.count);
            copy.uncensored_exposure_s += row.exposure_s;
        }
    }
    if (!error.empty()) {
        return {};
    }
    return runtimes;
}

double censoredPoissonScore(const CopyAccumulator& copy,
                            const std::map<std::pair<int, std::int64_t>, SaturationGroup,
                                           SatKeyLess>& saturation,
                            double rate) {
    if (!(rate > 0.0)) {
        return std::numeric_limits<double>::infinity();
    }
    double score = copy.uncensored_count / rate - copy.uncensored_exposure_s;
    for (const auto& item : saturation) {
        const auto& group = item.second;
        const double mean = rate * group.exposure_s;
        const double survival = poissonSurvival(group.cap, mean);
        if (survival <= 0.0) {
            continue;
        }
        const double log_pmf = -mean
            + static_cast<double>(group.cap - 1) * std::log(mean)
            - std::lgamma(static_cast<double>(group.cap));
        const double log_ratio = log_pmf - std::log(survival);
        const double ratio = log_ratio < -745.0 ? 0.0 : std::exp(log_ratio);
        score += static_cast<double>(group.intervals) * group.exposure_s * ratio;
    }
    return score;
}

bool estimateCompensatedRate(CopyRuntime& runtime) {
    auto& copy = runtime.accumulator;
    if (copy.trusted_intervals == 0 || !(copy.trusted_exposure_s > 0.0)) {
        copy.rate_available = false;
        copy.rate_status = "no_trusted_intervals";
        return false;
    }
    if (copy.uncensored_intervals == 0) {
        copy.rate_available = false;
        copy.rate_status = "all_intervals_saturated_no_uncensored_anchor";
        return false;
    }
    if (!(copy.uncensored_count > 0.0)) {
        copy.rate_available = false;
        copy.rate_status = "no_uncensored_events_rate_unidentifiable";
        return false;
    }

    const double uncensored_rate = copy.uncensored_count / copy.uncensored_exposure_s;
    if (runtime.saturation.empty()) {
        copy.rate = uncensored_rate;
        copy.rate_available = std::isfinite(copy.rate);
        copy.rate_status = "uncensored_mle_exact";
        return copy.rate_available;
    }

    double low = std::max(uncensored_rate * 1e-8, 1e-12);
    double high = std::max(uncensored_rate * 2.0, 1e-9);
    const double score_low = censoredPoissonScore(copy, runtime.saturation, low);
    double score_high = censoredPoissonScore(copy, runtime.saturation, high);
    int expansions = 0;
    while (score_high > 0.0 && expansions < 80) {
        high *= 2.0;
        score_high = censoredPoissonScore(copy, runtime.saturation, high);
        ++expansions;
    }
    if (!(score_low > 0.0) || !(score_high < 0.0)) {
        copy.rate_available = false;
        copy.rate_status = "censored_likelihood_has_no_finite_root";
        return false;
    }
    for (int iteration = 0; iteration < 160; ++iteration) {
        const double middle = 0.5 * (low + high);
        const double score = censoredPoissonScore(copy, runtime.saturation, middle);
        if (!std::isfinite(score) || score > 0.0) {
            low = middle;
        } else {
            high = middle;
        }
        if (high - low <= 1e-12 * std::max(1.0, middle)) {
            break;
        }
    }
    copy.rate = 0.5 * (low + high);
    copy.rate_available = std::isfinite(copy.rate) && copy.rate > 0.0;
    copy.rate_status = copy.rate_available ? "censored_poisson_mle" : "rate_not_finite";
    return copy.rate_available;
}

void prepareSaturationSamples(CopyRuntime& runtime) {
    if (!runtime.accumulator.rate_available) {
        return;
    }
    for (auto& item : runtime.saturation) {
        auto& group = item.second;
        const double mean = runtime.accumulator.rate * group.exposure_s;
        const double conditional_mean = poissonConditionalMean(group.cap, mean);
        group.expected_total = static_cast<double>(group.intervals) * conditional_mean;
        double sampled_sum = 0.0;
        if (group.intervals == 0) {
            group.sample_scale = 1.0;
            continue;
        }
        for (std::uint64_t k = 0; k < group.intervals; ++k) {
            const double u = (static_cast<double>(k) + 0.5)
                / static_cast<double>(group.intervals);
            sampled_sum += poissonConditionalQuantile(group.cap, mean, u);
        }
        if (sampled_sum > static_cast<double>(group.cap)
                * static_cast<double>(group.intervals)
            && std::isfinite(sampled_sum)) {
            group.sample_scale = group.expected_total / sampled_sum;
        } else {
            group.sample_scale = 1.0;
        }
        if (!std::isfinite(group.sample_scale) || group.sample_scale <= 0.0) {
            group.sample_scale = 1.0;
        }
    }
}

struct CopyLedgerState {
    std::unordered_map<std::uint64_t, std::uint64_t> seen;
};

struct UntrustedIntervalSummary {
    std::string copy_id;
    std::string interval_id;
    std::string status;
    std::string reason;
};

struct LedgerContext {
    const ReferenceStore* references = nullptr;
    JsonWriter* json = nullptr;
    std::ostream* csv = nullptr;
    bool first_interval = true;
    std::map<std::pair<std::size_t, std::size_t>, SegmentRuntime>* segments = nullptr;
    std::vector<CopyLedgerState>* copy_states = nullptr;
    std::map<std::string, std::size_t> copy_index;
    std::map<std::string, std::vector<std::size_t>> copy_segments;
};

std::string segmentId(const CopySpec& spec, std::size_t index) {
    return spec.id + ":S" + std::to_string(index + 1);
}

std::vector<std::size_t> makeSegments(const std::vector<CopySpec>& specs,
                                     std::map<std::pair<std::size_t, std::size_t>,
                                              SegmentRuntime>& segments,
                                     std::map<std::string, std::vector<std::size_t>>& by_copy) {
    std::vector<std::size_t> all;
    for (std::size_t copy_index = 0; copy_index < specs.size(); ++copy_index) {
        const auto& spec = specs[copy_index];
        for (std::size_t index = 0; index + 1 < spec.boundaries_s.size(); ++index) {
            SegmentRuntime segment;
            segment.copy_id = spec.id;
            segment.segment_id = segmentId(spec, index);
            segment.start_s = spec.boundaries_s[index];
            segment.end_s = spec.boundaries_s[index + 1];
            const std::size_t segment_index = by_copy[spec.id].size();
            by_copy[spec.id].push_back(segment_index);
            segments[std::make_pair(copy_index, segment_index)] = std::move(segment);
            all.push_back(segment_index);
        }
    }
    return all;
}

std::vector<std::pair<std::size_t, double>> segmentOverlaps(
    const Observation& row, const CopySpec& spec) {
    std::vector<std::pair<std::size_t, double>> overlaps;
    const double duration = row.end_s - row.start_s;
    for (std::size_t i = 0; i + 1 < spec.boundaries_s.size(); ++i) {
        const double left = std::max(row.start_s, spec.boundaries_s[i]);
        const double right = std::min(row.end_s, spec.boundaries_s[i + 1]);
        if (right > left + 1e-9) {
            overlaps.emplace_back(i, (right - left) / duration);
        }
    }
    return overlaps;
}

double sampleCompensatedCount(const Observation& row, const CopyRuntime& runtime,
                              SegmentRuntime& segment) {
    if (!row.saturated) {
        return static_cast<double>(row.count);
    }
    const auto key = std::make_pair(row.saturation_cap, exposureKey(row.exposure_s));
    const auto group_it = runtime.saturation.find(key);
    if (group_it == runtime.saturation.end()) {
        return static_cast<double>(row.count);
    }
    const auto& group = group_it->second;
    auto& seen = segment.saturation_group_seen[key];
    const std::uint64_t segment_intervals =
        segment.saturation_group_counts.count(key) != 0
        ? segment.saturation_group_counts.at(key)
        : group.intervals;
    const double u = (static_cast<double>(seen) + 0.5)
        / std::max(1.0, static_cast<double>(segment_intervals));
    const double mean = runtime.accumulator.rate * row.exposure_s;
    const double sampled = poissonConditionalQuantile(row.saturation_cap, mean, u);
    const double compensated = static_cast<double>(row.saturation_cap)
        + group.sample_scale * (sampled - static_cast<double>(row.saturation_cap));
    ++seen;
    return std::max(static_cast<double>(row.count), compensated);
}

void writeJsonStringArray(JsonWriter& json, const std::vector<std::string>& values) {
    json.arrayBegin();
    for (const auto& value : values) {
        json.string(value);
    }
    json.arrayEnd();
}

void writeLedgerCsvHeader(std::ostream& out) {
    out << "copy_id,interval_id,start_s,end_s,count_before,count_after,exposure_s,"
           "saturation_cap,saturated,tail_contribution_ratio,drift_source,status,"
           "reason,delivery_sequence,segment_ids\n";
}

void writeLedgerCsvRow(std::ostream& out, const Observation& row,
                       double compensated, double tail_ratio, const std::string& source,
                       const std::string& status, const std::string& reason,
                       const std::vector<std::string>& segment_ids) {
    out << row.copy_id << ',' << row.interval_id << ','
        << formatNumber(row.start_s) << ',' << formatNumber(row.end_s) << ','
        << row.count << ',' << formatNumber(compensated) << ','
        << formatNumber(row.exposure_s) << ',' << row.saturation_cap << ','
        << (row.saturated ? 1 : 0) << ',' << formatNumber(tail_ratio) << ','
        << source << ',' << status << ',' << reason << ','
        << row.delivery_sequence << ',';
    for (std::size_t i = 0; i < segment_ids.size(); ++i) {
        if (i != 0) {
            out << '|';
        }
        out << segment_ids[i];
    }
    out << '\n';
}

std::uint64_t processIntervals(const CampaignConfig& config,
                               const std::vector<CopyRuntime>& runtimes,
                               std::map<std::pair<std::size_t, std::size_t>,
                                        SegmentRuntime>& segments,
                               const std::map<std::string,
                                              std::vector<std::size_t>>& copy_segments,
                               JsonWriter& json,
                               std::ostream* ledger_csv,
                               std::vector<CopyReport>& copy_reports,
                               std::vector<UntrustedIntervalSummary>& untrusted,
                               std::string& error) {
    std::vector<CopyLedgerState> states(runtimes.size());
    std::map<std::string, std::size_t> copy_index;
    for (std::size_t i = 0; i < runtimes.size(); ++i) {
        copy_index[runtimes[i].accumulator.spec.id] = i;
    }

    if (ledger_csv != nullptr) {
        writeLedgerCsvHeader(*ledger_csv);
    }
    CsvFile csv;
    if (!csv.open(config.observations_path, error)) {
        return 0;
    }
    std::uint64_t emitted = 0;
    std::vector<std::string> fields;
    while (csv.next(fields, error)) {
        Observation row;
        if (!observationFromRow(csv, fields, row)) {
            continue;
        }
        const auto copy_it = copy_index.find(row.copy_id);
        if (copy_it == copy_index.end()) {
            continue;
        }
        const std::size_t copy_index_value = copy_it->second;
        const auto& runtime = runtimes[copy_index_value];
        auto& state = states[copy_index_value];
        auto& copy_report = copy_reports[copy_index_value];
        const std::uint64_t key = intervalKey(row.copy_id, row.interval_id);
        const std::uint64_t fingerprint = observationFingerprint(row);

        std::string status = "trusted";
        std::string reason = "trusted";
        bool trusted = true;
        const auto prior = state.seen.find(key);
        if (prior != state.seen.end()) {
            trusted = false;
            status = prior->second == fingerprint ? "deduplicated" : "untrusted";
            reason = prior->second == fingerprint
                ? "duplicate_delivery_deduped"
                : "duplicate_conflict_rejected";
        } else {
            state.seen[key] = fingerprint;
        }

        std::vector<std::pair<std::size_t, double>> overlaps =
            segmentOverlaps(row, runtime.accumulator.spec);
        if (trusted) {
            const Validation validation =
                validateBasic(row, runtime.accumulator.spec.boundaries_s, overlaps);
            if (!validation.trusted) {
                trusted = false;
                status = "untrusted";
                reason = validation.reason;
            } else if (!runtime.accumulator.rate_available) {
                trusted = false;
                status = "untrusted";
                reason = "copy_rate_unavailable:" + runtime.accumulator.rate_status;
            }
        }

        double compensated = 0.0;
        double tail_ratio = 0.0;
        std::string source = "excluded";
        if (trusted) {
            if (row.saturated && overlaps.size() == 1) {
                auto& target_segment =
                    segments[std::make_pair(copy_index_value, overlaps.front().first)];
                compensated = sampleCompensatedCount(row, runtime, target_segment);
            } else {
                compensated = static_cast<double>(row.count);
            }
            if (!std::isfinite(compensated)) {
                compensated = static_cast<double>(row.count);
                trusted = false;
                status = "untrusted";
                reason = "non_finite_compensation";
            } else if (row.saturated) {
                source = "truncated_tail";
                tail_ratio = compensated > 0.0
                    ? std::max(0.0, 1.0 - static_cast<double>(row.count) / compensated)
                    : 0.0;
            } else {
                source = "middle_uncensored";
            }
        }

        std::vector<std::string> segment_ids;
        segment_ids.reserve(overlaps.size());
        const auto list_it = copy_segments.find(row.copy_id);
        const auto& segment_list = list_it == copy_segments.end()
            ? std::vector<std::size_t>{} : list_it->second;
        for (const auto& overlap : overlaps) {
            if (overlap.first < segment_list.size()) {
                segment_ids.push_back(segmentId(runtime.accumulator.spec, overlap.first));
            }
        }

        if (trusted) {
            copy_report.compensated_count += compensated;
            if (row.saturated) {
                copy_report.truncated_tail_correction +=
                    compensated - static_cast<double>(row.count);
            } else {
                copy_report.middle_correction +=
                    compensated - static_cast<double>(row.count);
            }
        }

        for (const auto& overlap : overlaps) {
            if (overlap.first >= segment_list.size()) {
                continue;
            }
            auto& segment = segments[std::make_pair(copy_index_value, overlap.first)];
            if (trusted) {
                const double fraction = overlap.second;
                segment.exposure_s += row.exposure_s * fraction;
                segment.observed_count += static_cast<double>(row.count) * fraction;
                segment.compensated_count += compensated * fraction;
                segment.tail_excess +=
                    (compensated - static_cast<double>(row.count)) * fraction;
                ++segment.interval_count;
                if (row.saturated) {
                    ++segment.saturated_interval_count;
                    addSample(segment.reasons, "saturated_tail_compensated");
                }
                if (overlaps.size() > 1) {
                    ++segment.split_interval_count;
                    addSample(segment.reasons, "boundary_split_uncensored");
                }
                addSample(segment.samples, row.interval_id);
                if (overlaps.size() == 1) {
                    segment.compensated_values.push_back(compensated);
                    const int cap = row.saturation_cap >= 0 ? row.saturation_cap : -1;
                    segment.reference_weights[
                        std::make_pair(cap, exposureKey(row.exposure_s))] += 1.0;
                }
            } else {
                ++segment.excluded_interval_count;
                addSample(segment.reasons, "excluded:" + reason);
                addSample(segment.samples, row.interval_id);
            }
        }

        json.objectBegin();
        json.fieldString("copy_id", row.copy_id);
        json.fieldString("interval_id", row.interval_id);
        json.fieldDouble("start_s", row.start_s);
        json.fieldDouble("end_s", row.end_s);
        json.fieldInt("count_before", row.count);
        json.fieldDouble("count_after", compensated);
        json.fieldDouble("exposure_s", row.exposure_s);
        json.fieldInt("saturation_cap", row.saturation_cap);
        json.fieldBool("saturated", row.saturated);
        json.fieldDouble("tail_contribution_ratio", tail_ratio);
        json.fieldString("drift_source", source);
        json.fieldString("status", status);
        json.fieldString("reason", reason);
        json.fieldInt("delivery_sequence", row.delivery_sequence);
        json.key("segment_ids");
        writeJsonStringArray(json, segment_ids);
        json.objectEnd();

        if (ledger_csv != nullptr) {
            writeLedgerCsvRow(*ledger_csv, row, compensated, tail_ratio, source,
                              status, reason, segment_ids);
        }
        if (!trusted) {
            untrusted.push_back({row.copy_id, row.interval_id, status, reason});
        }
        ++emitted;
    }
    if (!error.empty()) {
        return emitted;
    }
    return emitted;
}

void finalizeCopyReports(const std::vector<CopyRuntime>& runtimes,
                         std::vector<CopyReport>& reports) {
    for (std::size_t i = 0; i < runtimes.size(); ++i) {
        const auto& accumulator = runtimes[i].accumulator;
        auto& report = reports[i];
        report.id = accumulator.spec.id;
        report.order = accumulator.order;
        report.exposure_lengths_s = accumulator.spec.exposure_lengths_s;
        report.boundaries_s = accumulator.spec.boundaries_s;
        report.rows_seen = accumulator.rows_seen;
        report.trusted_intervals = accumulator.trusted_intervals;
        report.untrusted_intervals = accumulator.untrusted_intervals;
        report.trusted_exposure_s = accumulator.trusted_exposure_s;
        report.observed_count = accumulator.observed_count;
        report.rate_available = accumulator.rate_available;
        report.rate_status = accumulator.rate_status;
        report.observed_rate = report.trusted_exposure_s > 0.0
            ? report.observed_count / report.trusted_exposure_s : 0.0;
        report.compensated_rate = report.trusted_exposure_s > 0.0
            ? report.compensated_count / report.trusted_exposure_s : 0.0;
        if (std::abs(report.truncated_tail_correction)
            >= std::abs(report.middle_correction)) {
            report.drift_source = "truncated_tail";
        } else {
            report.drift_source = "middle_uncensored";
        }
        if (!report.rate_available) {
            report.drift_source = "unavailable:" + report.rate_status;
        }
    }
}

void finalizeSegmentReports(
    const std::vector<CopyRuntime>& runtimes,
    const std::map<std::pair<std::size_t, std::size_t>, SegmentRuntime>& segments,
    std::map<std::string, std::vector<std::size_t>>& copy_segments,
    std::vector<SegmentReport>& reports) {
    for (std::size_t copy_index = 0; copy_index < runtimes.size(); ++copy_index) {
        const auto& spec = runtimes[copy_index].accumulator.spec;
        for (std::size_t segment_index = 0;
             segment_index + 1 < spec.boundaries_s.size(); ++segment_index) {
            auto& runtime = segments.at(std::make_pair(copy_index, segment_index));
            SegmentReport report;
            report.copy_id = runtime.copy_id;
            report.segment_id = runtime.segment_id;
            report.start_s = runtime.start_s;
            report.end_s = runtime.end_s;
            report.exposure_s = runtime.exposure_s;
            report.observed_count = runtime.observed_count;
            report.compensated_count = runtime.compensated_count;
            report.observed_rate = runtime.exposure_s > 0.0
                ? runtime.observed_count / runtime.exposure_s : 0.0;
            report.compensated_rate = runtime.exposure_s > 0.0
                ? runtime.compensated_count / runtime.exposure_s : 0.0;
            report.tail_contribution_ratio = runtime.compensated_count > 0.0
                ? std::max(0.0, runtime.tail_excess / runtime.compensated_count) : 0.0;
            report.interval_count = runtime.interval_count;
            report.saturated_interval_count = runtime.saturated_interval_count;
            report.split_interval_count = runtime.split_interval_count;
            report.excluded_interval_count = runtime.excluded_interval_count;
            report.reasons = runtime.reasons;
            if (runtime.interval_count > 0 &&
                runtime.saturated_interval_count == runtime.interval_count) {
                addSample(report.reasons, "segment_all_intervals_saturated");
            }
            resetEdges(report.reasons);
            report.sample_interval_ids = runtime.samples;
            reports.push_back(std::move(report));
            copy_segments[spec.id].push_back(segment_index);
        }
    }
}

void computeQuantileComparisons(
    const std::vector<CopyRuntime>& runtimes,
    const std::map<std::pair<std::size_t, std::size_t>, SegmentRuntime>& segments,
    const ReferenceStore& references,
    const Criteria& criteria,
    std::vector<QuantileComparison>& comparisons,
    double& maximum,
    bool& complete) {
    maximum = 0.0;
    complete = true;
    for (std::size_t copy_index = 0; copy_index < runtimes.size(); ++copy_index) {
        const auto& spec = runtimes[copy_index].accumulator.spec;
        for (std::size_t segment_index = 0;
             segment_index + 1 < spec.boundaries_s.size(); ++segment_index) {
            const auto& runtime = segments.at(std::make_pair(copy_index, segment_index));
            if (runtime.compensated_values.empty()) {
                complete = false;
                continue;
            }
            std::vector<double> compensated = runtime.compensated_values;
            std::sort(compensated.begin(), compensated.end());

            std::vector<double> reference_values;
            bool missing_reference = false;
            for (const auto& weight : runtime.reference_weights) {
                const int cap = weight.first.first;
                const double exposure =
                    static_cast<double>(weight.first.second) / 1e9;
                const ReferenceGroup* group =
                    findReferenceGroup(references, cap, exposure);
                if (group == nullptr || group->counts.empty()) {
                    missing_reference = true;
                    continue;
                }
                const std::uint64_t samples = static_cast<std::uint64_t>(
                    std::llround(std::max(0.0, weight.second)));
                for (std::uint64_t k = 0; k < samples; ++k) {
                    const double probability =
                        (static_cast<double>(k) + 0.5) / static_cast<double>(samples);
                    reference_values.push_back(
                        empiricalQuantile(group->counts, probability));
                }
            }
            if (missing_reference || reference_values.empty()) {
                complete = false;
                continue;
            }
            std::sort(reference_values.begin(), reference_values.end());
            for (const double probability : criteria.quantile_probabilities) {
                const double compensated_q =
                    empiricalQuantile(compensated, probability);
                const double reference_q =
                    empiricalQuantile(reference_values, probability);
                const double deviation =
                    relativeDeviation(compensated_q, reference_q, 1e-9);
                maximum = std::max(maximum, deviation);
                QuantileComparison comparison;
                comparison.copy_id = runtime.copy_id;
                comparison.segment_id = runtime.segment_id;
                comparison.probability = probability;
                comparison.compensated_quantile = compensated_q;
                comparison.reference_quantile = reference_q;
                comparison.relative_deviation = deviation;
                comparisons.push_back(std::move(comparison));
            }
        }
    }
}

void computeTailComparisons(
    const std::vector<CopyRuntime>& runtimes,
    const ReferenceStore& references,
    std::vector<TailComparison>& comparisons,
    double& maximum,
    double& maximum_above_30,
    bool& complete) {
    maximum = 0.0;
    maximum_above_30 = 0.0;
    complete = true;
    for (const auto& runtime : runtimes) {
        for (const auto& item : runtime.saturation) {
            const auto& group = item.second;
            TailComparison comparison;
            comparison.copy_id = runtime.accumulator.spec.id;
            comparison.exposure_s = group.exposure_s;
            comparison.saturation_cap = group.cap;
            comparison.saturated_intervals = group.intervals;
            if (group.expected_total > 0.0) {
                comparison.estimated_tail_fraction =
                    std::max(0.0, (group.expected_total
                        - static_cast<double>(group.cap)
                            * static_cast<double>(group.intervals))
                        / group.expected_total);
            }
            comparison.above_30_percent =
                comparison.estimated_tail_fraction > 0.30;

            const ReferenceGroup* reference =
                findReferenceGroup(references, group.cap, group.exposure_s);
            if (reference != nullptr) {
                double excess = 0.0;
                double total = 0.0;
                std::uint64_t conditional_samples = 0;
                for (const double count : reference->counts) {
                    if (count >= static_cast<double>(group.cap)) {
                        excess += count - static_cast<double>(group.cap);
                        total += count;
                        ++conditional_samples;
                    }
                }
                if (total > 0.0) {
                    comparison.reference_tail_fraction = excess / total;
                    comparison.reference_conditional_samples = conditional_samples;
                    comparison.reference_available = true;
                }
            }
            if (comparison.reference_available) {
                comparison.relative_deviation = relativeDeviation(
                    comparison.estimated_tail_fraction,
                    comparison.reference_tail_fraction, 1e-9);
                maximum = std::max(maximum, comparison.relative_deviation);
                if (comparison.above_30_percent) {
                    maximum_above_30 = std::max(
                        maximum_above_30, comparison.relative_deviation);
                }
            } else {
                complete = false;
            }
            comparisons.push_back(std::move(comparison));
        }
    }
}

double averageRank(const std::vector<double>& values, std::size_t index) {
    std::size_t less = 0;
    std::size_t equal = 0;
    for (std::size_t i = 0; i < values.size(); ++i) {
        if (values[i] < values[index]) {
            ++less;
        } else if (std::abs(values[i] - values[index]) < 1e-14) {
            ++equal;
        }
    }
    return static_cast<double>(less) + (static_cast<double>(equal) + 1.0) / 2.0;
}

double spearmanAgainstOrder(const std::vector<CopyReport>& copies) {
    if (copies.size() < 2) {
        return 0.0;
    }
    std::vector<double> rates;
    std::vector<double> orders;
    for (const auto& copy : copies) {
        if (!copy.rate_available) {
            return 0.0;
        }
        rates.push_back(copy.compensated_rate);
        orders.push_back(static_cast<double>(copy.order));
    }
    double mean_rates = 0.0;
    double mean_orders = 0.0;
    for (std::size_t i = 0; i < rates.size(); ++i) {
        mean_rates += averageRank(rates, i);
        mean_orders += averageRank(orders, i);
    }
    mean_rates /= static_cast<double>(rates.size());
    mean_orders /= static_cast<double>(orders.size());
    double numerator = 0.0;
    double rate_variance = 0.0;
    double order_variance = 0.0;
    for (std::size_t i = 0; i < rates.size(); ++i) {
        const double dr = averageRank(rates, i) - mean_rates;
        const double dor = averageRank(orders, i) - mean_orders;
        numerator += dr * dor;
        rate_variance += dr * dr;
        order_variance += dor * dor;
    }
    if (rate_variance <= 0.0 || order_variance <= 0.0) {
        return 0.0;
    }
    return numerator / std::sqrt(rate_variance * order_variance);
}

void computeDrift(std::vector<CopyReport>& copies, CampaignReport& report) {
    std::vector<double> observed;
    std::vector<double> compensated;
    bool covers_all = !copies.empty();
    for (const auto& copy : copies) {
        if (copy.rate_available) {
            observed.push_back(copy.observed_rate);
            compensated.push_back(copy.compensated_rate);
        } else {
            covers_all = false;
        }
    }
    report.drift_covers_all_copies = covers_all;
    if (!compensated.empty()) {
        const auto minmax = std::minmax_element(compensated.begin(), compensated.end());
        report.drift_min_rate = *minmax.first;
        report.drift_max_rate = *minmax.second;
        const double mean = std::accumulate(compensated.begin(), compensated.end(), 0.0)
            / static_cast<double>(compensated.size());
        report.drift_relative_range = mean > 0.0
            ? (report.drift_max_rate - report.drift_min_rate) / mean : 0.0;
    }
    if (!observed.empty()) {
        const auto minmax = std::minmax_element(observed.begin(), observed.end());
        const double mean = std::accumulate(observed.begin(), observed.end(), 0.0)
            / static_cast<double>(observed.size());
        report.observed_drift_relative_range = mean > 0.0
            ? (*minmax.second - *minmax.first) / mean : 0.0;
    }
    bool strictly_increasing = compensated.size() > 1;
    for (std::size_t i = 1; i < compensated.size(); ++i) {
        if (!(compensated[i] > compensated[i - 1])) {
            strictly_increasing = false;
            break;
        }
    }
    report.drift_spearman = spearmanAgainstOrder(copies);
    report.monotonic_increasing = strictly_increasing || report.drift_spearman >= 0.80;
}

StabilityRecord makeStabilityRecord(
    const std::string& category, bool observed, std::uint64_t occurrences,
    const std::string& disposition, const std::string& rule,
    const std::vector<std::string>& samples) {
    StabilityRecord record;
    record.category = category;
    record.observed = observed;
    record.occurrences = occurrences;
    record.disposition = disposition;
    record.reproduction_rule = rule;
    record.sample_interval_ids = samples;
    return record;
}

void computeStabilityRecords(
    const std::vector<CopyRuntime>& runtimes,
    const GlobalDiagnostics& global,
    const std::vector<TailComparison>& tail_comparisons,
    std::vector<StabilityRecord>& records) {
    std::map<std::string, std::uint64_t> counts;
    std::map<std::string, std::vector<std::string>> samples;
    for (const auto& runtime : runtimes) {
        for (const auto& item : runtime.accumulator.diagnostic_counts) {
            counts[item.first] += item.second;
            auto& target = samples[item.first];
            const auto sample_it = runtime.accumulator.diagnostic_samples.find(item.first);
            if (sample_it != runtime.accumulator.diagnostic_samples.end()) {
                for (const auto& sample : sample_it->second) {
                    addSample(target, sample);
                }
            }
        }
        const auto& copy = runtime.accumulator;
        if (copy.trusted_intervals > 0 &&
            static_cast<double>(copy.saturated_intervals)
                / static_cast<double>(copy.trusted_intervals) >= 0.30) {
            counts["saturation_concentrated"] += copy.saturated_intervals;
            addSample(samples["saturation_concentrated"], copy.spec.id + ":copy");
        }
        if (copy.trusted_intervals <= 1 && copy.saturated_intervals > 0) {
            counts["single_short_saturated"] += copy.saturated_intervals;
            addSample(samples["single_short_saturated"], copy.spec.id + ":copy");
        }
        if (copy.rate_status == "all_intervals_saturated_no_uncensored_anchor") {
            ++counts["all_intervals_saturated"];
            addSample(samples["all_intervals_saturated"], copy.spec.id + ":copy");
        }
        const auto zero_it = copy.diagnostic_counts.find("zero_or_negative_exposure");
        if (copy.trusted_intervals > 0 && zero_it != copy.diagnostic_counts.end()) {
            counts["zero_exposure_mix"] += zero_it->second;
            const auto zero_samples =
                copy.diagnostic_samples.find("zero_or_negative_exposure");
            if (zero_samples != copy.diagnostic_samples.end()) {
                for (const auto& sample : zero_samples->second) {
                    addSample(samples["zero_exposure_mix"], sample);
                }
            }
        }
    }
    for (const auto& item : global.counts) {
        counts[item.first] += item.second;
        const auto sample_it = global.samples.find(item.first);
        if (sample_it != global.samples.end()) {
            for (const auto& sample : sample_it->second) {
                addSample(samples[item.first], sample);
            }
        }
    }
    std::uint64_t high_tail = 0;
    for (const auto& comparison : tail_comparisons) {
        if (comparison.above_30_percent) {
            ++high_tail;
            addSample(samples["high_tail_above_30_percent"],
                      comparison.copy_id + ":cap" + std::to_string(comparison.saturation_cap));
        }
    }
    counts["high_tail_above_30_percent"] += high_tail;

    records.push_back(makeStabilityRecord(
        "saturation_concentrated", counts["saturation_concentrated"] > 0,
        counts["saturation_concentrated"],
        "censored-likelihood compensation; saturated rows retained in the ledger",
        "flag when saturated/trusted intervals in a copy is at least 30%",
        samples["saturation_concentrated"]));
    records.push_back(makeStabilityRecord(
        "all_intervals_saturated", counts["all_intervals_saturated"] > 0,
        counts["all_intervals_saturated"],
        "copy rate withheld; no finite uncensored anchor; compensated totals set to 0",
        "every trusted interval in a copy is saturated",
        samples["all_intervals_saturated"]));
    records.push_back(makeStabilityRecord(
        "single_short_saturated", counts["single_short_saturated"] > 0,
        counts["single_short_saturated"],
        "interval remains auditable; copy rate withheld if no uncensored anchor exists",
        "a copy has at most one trusted interval and that interval is saturated",
        samples["single_short_saturated"]));
    records.push_back(makeStabilityRecord(
        "boundary_split_saturated", counts["boundary_split_saturated"] > 0,
        counts["boundary_split_saturated"],
        "interval excluded because a cap crossing cannot be attributed to sub-segments",
        "a segment boundary lies strictly inside a saturated interval",
        samples["boundary_split_saturated"]));
    records.push_back(makeStabilityRecord(
        "zero_exposure_mix", counts["zero_exposure_mix"] > 0,
        counts["zero_exposure_mix"],
        "zero-exposure interval classified as untrusted_zero_or_negative_exposure and excluded",
        "zero exposure occurs in a copy that also contains trusted intervals",
        samples["zero_or_negative_exposure"]));
    records.push_back(makeStabilityRecord(
        "duplicate_delivery", counts["duplicate_delivery_deduped"] > 0,
        counts["duplicate_delivery_deduped"],
        "byte-equivalent redelivery deduplicated; first delivery remains in the cumulative ledger",
        "same copy_id and interval_id with identical payload",
        samples["duplicate_delivery_deduped"]));
    records.push_back(makeStabilityRecord(
        "duplicate_conflict", counts["duplicate_conflict_rejected"] > 0,
        counts["duplicate_conflict_rejected"],
        "later conflicting delivery rejected; first delivery remains authoritative",
        "same copy_id and interval_id with a different payload",
        samples["duplicate_conflict_rejected"]));
    records.push_back(makeStabilityRecord(
        "high_tail_above_30_percent", high_tail > 0, high_tail,
        "same 5% tail-reference tolerance applied without relaxation",
        "estimated tail contribution ratio is strictly above 30%",
        samples["high_tail_above_30_percent"]));
    records.push_back(makeStabilityRecord(
        "malformed_or_unknown_rows", counts["malformed_row"] + counts["unknown_copy_id"] > 0,
        counts["malformed_row"] + counts["unknown_copy_id"],
        "row rejected before accumulation; line/ID retained in this record",
        "CSV parsing fails or copy_id is absent from the configured copy list",
        [&]() {
            std::vector<std::string> merged = samples["malformed_row"];
            for (const auto& sample : samples["unknown_copy_id"]) {
                addSample(merged, sample);
            }
            return merged;
        }()));
}

void computeAffectedSegments(
    const std::map<std::pair<std::size_t, std::size_t>, SegmentRuntime>& segments,
    std::vector<AffectedSegment>& affected) {
    for (const auto& item : segments) {
        const auto& segment = item.second;
        if (segment.reasons.empty()) {
            continue;
        }
        AffectedSegment report;
        report.copy_id = segment.copy_id;
        report.segment_id = segment.segment_id;
        report.reasons = segment.reasons;
        resetEdges(report.reasons);
        report.affected_intervals = segment.interval_count + segment.excluded_interval_count;
        report.saturated_intervals = segment.saturated_interval_count;
        report.excluded_intervals = segment.excluded_interval_count;
        report.sample_interval_ids = segment.samples;
        affected.push_back(std::move(report));
    }
}

}  // namespace

CampaignReport runCampaign(const CampaignConfig& config,
                           const RunOptions& options,
                           std::string& error) {
    const auto started = std::chrono::steady_clock::now();
    const bool trace_timing = std::getenv("GSB_TRACE_TIMING") != nullptr;
    CampaignReport report;
    error.clear();

    ReferenceStore references;
    if (!loadReference(config.reference_path, references, error)) {
        return report;
    }
    std::map<std::pair<std::size_t, std::size_t>, SegmentRuntime> segments;
    std::map<std::string, std::vector<std::size_t>> copy_segments;
    makeSegments(config.copies, segments, copy_segments);
    GlobalDiagnostics global;
    auto runtimes = readAndAggregateObservations(config, segments, global, error);
    if (!error.empty()) {
        return report;
    }
    if (trace_timing) {
        std::cerr << "trace aggregate_ms="
                  << std::chrono::duration<double, std::milli>(
                         std::chrono::steady_clock::now() - started).count()
                  << '\n';
    }
    for (auto& runtime : runtimes) {
        estimateCompensatedRate(runtime);
        prepareSaturationSamples(runtime);
    }
    if (trace_timing) {
        std::cerr << "trace parse+fit_ms="
                  << std::chrono::duration<double, std::milli>(
                         std::chrono::steady_clock::now() - started).count()
                  << '\n';
    }

    report.copies.resize(runtimes.size());

    const std::string output_path = options.output_json.empty()
        ? config.output_path : options.output_json;
    const std::string ledger_path = options.ledger_csv.empty()
        ? config.ledger_csv_path : options.ledger_csv;
    if (output_path.empty()) {
        error = "no JSON output path configured";
        return report;
    }
    const auto output_parent = std::filesystem::path(output_path).parent_path();
    if (!output_parent.empty()) {
        std::error_code ec;
        std::filesystem::create_directories(output_parent, ec);
    }
    std::ofstream output(output_path);
    if (!output) {
        error = "cannot open JSON output: " + output_path;
        return report;
    }
    std::ofstream csv_output;
    if (!ledger_path.empty()) {
        const auto csv_parent = std::filesystem::path(ledger_path).parent_path();
        if (!csv_parent.empty()) {
            std::error_code ec;
            std::filesystem::create_directories(csv_parent, ec);
        }
        csv_output.open(ledger_path);
        if (!csv_output) {
            error = "cannot open ledger CSV output: " + ledger_path;
            return report;
        }
    }

    JsonWriter json(output);
    json.objectBegin();
    json.fieldString("schema_version", "gsb-compensation/1");
    json.fieldString("generated_at_utc", nowUtc());
    json.key("inputs");
    json.objectBegin();
    json.fieldString("config", config.source_path);
    json.fieldString("observations", config.observations_path);
    json.fieldString("reference", config.reference_path);
    json.fieldInt("reference_rows", static_cast<std::int64_t>(references.rows));
    json.objectEnd();

    json.key("criteria");
    json.objectBegin();
    json.fieldDouble("max_drift_relative", config.criteria.max_drift_relative);
    json.fieldDouble("max_quantile_relative", config.criteria.max_quantile_relative);
    json.fieldDouble("max_tail_relative", config.criteria.max_tail_relative);
    json.fieldDouble("max_time_ratio", config.criteria.max_time_ratio);
    json.fieldDouble("max_memory_ratio", config.criteria.max_memory_ratio);
    json.fieldDouble("hard_max_time_ratio", config.criteria.hard_max_time_ratio);
    json.fieldDouble("hard_max_memory_ratio", config.criteria.hard_max_memory_ratio);
    json.fieldDouble("time_swap_step", config.criteria.time_swap_step);
    json.fieldDouble("memory_swap_step", config.criteria.memory_swap_step);
    json.fieldDouble("min_tail_correction_fraction",
                     config.criteria.min_tail_correction_fraction);
    json.fieldBool("require_performance_evidence",
                   config.criteria.require_performance_evidence);
    json.key("quantile_probabilities");
    json.arrayBegin();
    for (const double probability : config.criteria.quantile_probabilities) {
        json.number(probability);
    }
    json.arrayEnd();
    json.objectEnd();

    json.key("copy_definitions");
    json.arrayBegin();
    for (const auto& copy : config.copies) {
        json.objectBegin();
        json.fieldString("copy_id", copy.id);
        json.key("exposure_lengths_s");
        json.arrayBegin();
        for (const double length : copy.exposure_lengths_s) {
            json.number(length);
        }
        json.arrayEnd();
        json.key("boundaries_s");
        json.arrayBegin();
        for (const double boundary : copy.boundaries_s) {
            json.number(boundary);
        }
        json.arrayEnd();
        json.objectEnd();
    }
    json.arrayEnd();

    json.key("intervals");
    json.arrayBegin();
    std::vector<UntrustedIntervalSummary> untrusted_intervals;
    const std::uint64_t emitted_intervals = processIntervals(
        config, runtimes, segments, copy_segments,
        json, csv_output.is_open() ? &csv_output : nullptr, report.copies,
        untrusted_intervals, error);
    json.arrayEnd();
    if (!error.empty()) {
        return report;
    }
    if (trace_timing) {
        std::cerr << "trace first-pass+ledger_ms="
                  << std::chrono::duration<double, std::milli>(
                         std::chrono::steady_clock::now() - started).count()
                  << '\n';
    }
    json.fieldInt("intervals_emitted", static_cast<std::int64_t>(emitted_intervals));
    json.key("untrusted_intervals");
    json.arrayBegin();
    for (const auto& interval : untrusted_intervals) {
        json.objectBegin();
        json.fieldString("copy_id", interval.copy_id);
        json.fieldString("interval_id", interval.interval_id);
        json.fieldString("status", interval.status);
        json.fieldString("reason", interval.reason);
        json.objectEnd();
    }
    json.arrayEnd();

    finalizeCopyReports(runtimes, report.copies);
    std::vector<SegmentReport> segment_reports;
    finalizeSegmentReports(runtimes, segments, copy_segments, segment_reports);
    report.segments = std::move(segment_reports);

    std::vector<QuantileComparison> quantile_comparisons;
    double max_quantile = 0.0;
    bool quantile_complete = true;
    computeQuantileComparisons(runtimes, segments, references, config.criteria,
                               quantile_comparisons, max_quantile, quantile_complete);
    report.quantile_comparisons = std::move(quantile_comparisons);
    report.max_quantile_relative_deviation = max_quantile;

    std::vector<TailComparison> tail_comparisons;
    double max_tail = 0.0;
    double max_tail_above_30 = 0.0;
    bool tail_complete = true;
    computeTailComparisons(runtimes, references, tail_comparisons,
                           max_tail, max_tail_above_30, tail_complete);
    report.tail_comparisons = std::move(tail_comparisons);
    report.max_tail_relative_deviation = max_tail;
    report.max_tail_relative_deviation_above_30_percent = max_tail_above_30;

    computeDrift(report.copies, report);
    for (const auto& copy : report.copies) {
        report.total_trusted_exposure_s += copy.trusted_exposure_s;
        report.total_observed_count += copy.observed_count;
        report.total_compensated_count += copy.compensated_count;
    }
    report.observed_rate = report.total_trusted_exposure_s > 0.0
        ? report.total_observed_count / report.total_trusted_exposure_s : 0.0;
    report.compensated_rate = report.total_trusted_exposure_s > 0.0
        ? report.total_compensated_count / report.total_trusted_exposure_s : 0.0;
    report.tail_correction_fraction = report.total_compensated_count > 0.0
        ? (report.total_compensated_count - report.total_observed_count)
            / report.total_compensated_count : 0.0;

    computeAffectedSegments(segments, report.affected_segments);
    computeStabilityRecords(runtimes, global, report.tail_comparisons,
                            report.stability_records);
    if (trace_timing) {
        std::cerr << "trace diagnostics_ms="
                  << std::chrono::duration<double, std::milli>(
                         std::chrono::steady_clock::now() - started).count()
                  << '\n';
    }

    report.performance.elapsed_ms = std::chrono::duration<double, std::milli>(
        std::chrono::steady_clock::now() - started).count();
    report.performance.input_bytes = fileSize(config.observations_path)
        + fileSize(config.reference_path);
    report.performance.peak_rss_bytes = readPeakRssBytes();
    report.performance.memory_ratio = report.performance.input_bytes > 0
        ? static_cast<double>(report.performance.peak_rss_bytes)
            / static_cast<double>(report.performance.input_bytes)
        : 0.0;
    report.performance.baseline_time_ms = options.baseline_time_ms;
    if (options.baseline_time_ms.has_value() && *options.baseline_time_ms > 0.0) {
        report.performance.time_ratio =
            report.performance.elapsed_ms / *options.baseline_time_ms;
        double allowed_memory = config.criteria.max_memory_ratio;
        if (report.performance.time_ratio.value() > config.criteria.max_time_ratio) {
            const double excess = report.performance.time_ratio.value()
                - config.criteria.max_time_ratio;
            const double steps = std::ceil(
                excess / config.criteria.time_swap_step - 1e-9);
            allowed_memory = std::max(
                0.0,
                config.criteria.max_memory_ratio
                    - config.criteria.memory_swap_step * steps);
        }
        report.performance.allowed_memory_ratio_at_time = allowed_memory;
        report.performance.time_ok = report.performance.time_ratio.value()
            <= config.criteria.hard_max_time_ratio;
        report.performance.memory_ok = report.performance.memory_ratio
            <= allowed_memory
            && report.performance.memory_ratio <= config.criteria.hard_max_memory_ratio;
        report.performance.verified =
            report.performance.time_ok && report.performance.memory_ok;
    }

    bool finite_ok = true;
    auto finite = [&finite_ok](double value) {
        if (!std::isfinite(value)) {
            finite_ok = false;
        }
    };
    finite(report.compensated_rate);
    finite(report.max_quantile_relative_deviation);
    finite(report.max_tail_relative_deviation);
    finite(report.drift_relative_range);
    for (const auto& copy : report.copies) {
        finite(copy.compensated_count);
        finite(copy.compensated_rate);
    }
    for (const auto& segment : report.segments) {
        finite(segment.compensated_count);
        finite(segment.compensated_rate);
    }

    const bool has_trusted = report.total_trusted_exposure_s > 0.0;
    const bool drift_ok = report.drift_covers_all_copies
        && report.drift_relative_range <= config.criteria.max_drift_relative
        && !report.monotonic_increasing;
    const bool quantile_ok = quantile_complete
        && report.max_quantile_relative_deviation
            <= config.criteria.max_quantile_relative;
    const bool tail_ok = tail_complete
        && report.max_tail_relative_deviation <= config.criteria.max_tail_relative;
    const bool correction_retained = report.tail_correction_fraction
        >= config.criteria.min_tail_correction_fraction;
    const bool performance_ok = report.performance.verified
        || !config.criteria.require_performance_evidence;

    report.publication_reasons.clear();
    if (!finite_ok) {
        report.publication_reasons.push_back("non_finite_value_detected");
    }
    if (!has_trusted) {
        report.publication_reasons.push_back("no_trusted_exposure");
    }
    if (!drift_ok) {
        report.publication_reasons.push_back("drift_limit_or_monotonic_trend");
    }
    if (!quantile_ok) {
        report.publication_reasons.push_back(
            quantile_complete ? "quantile_deviation_above_limit"
                              : "quantile_reference_incomplete");
    }
    if (!tail_ok) {
        report.publication_reasons.push_back(
            tail_complete ? "tail_deviation_above_limit"
                          : "tail_reference_incomplete");
    }
    if (!correction_retained) {
        report.publication_reasons.push_back("tail_correction_suppressed");
    }
    if (!performance_ok) {
        report.publication_reasons.push_back(
            report.performance.baseline_time_ms.has_value()
                ? "performance_limit_exceeded"
                : "performance_evidence_missing");
    }
    if (!report.drift_covers_all_copies) {
        report.publication_reasons.push_back("not_all_copies_have_finite_rate");
    }
    report.published = report.publication_reasons.empty();
    report.publication_decision = report.published ? "publish" : "withhold";

    json.key("copies");
    json.arrayBegin();
    for (const auto& copy : report.copies) {
        json.objectBegin();
        json.fieldString("copy_id", copy.id);
        json.fieldInt("copy_order", static_cast<std::int64_t>(copy.order));
        json.key("exposure_lengths_s");
        json.arrayBegin();
        for (const double length : copy.exposure_lengths_s) {
            json.number(length);
        }
        json.arrayEnd();
        json.key("boundaries_s");
        json.arrayBegin();
        for (const double boundary : copy.boundaries_s) {
            json.number(boundary);
        }
        json.arrayEnd();
        json.fieldInt("rows_seen", static_cast<std::int64_t>(copy.rows_seen));
        json.fieldInt("trusted_intervals",
                      static_cast<std::int64_t>(copy.trusted_intervals));
        json.fieldInt("untrusted_intervals",
                      static_cast<std::int64_t>(copy.untrusted_intervals));
        json.fieldDouble("trusted_exposure_s", copy.trusted_exposure_s);
        json.fieldDouble("observed_count", copy.observed_count);
        json.fieldDouble("compensated_count", copy.compensated_count);
        json.fieldDouble("observed_rate", copy.observed_rate);
        json.fieldDouble("compensated_rate", copy.compensated_rate);
        json.fieldDouble("truncated_tail_correction", copy.truncated_tail_correction);
        json.fieldDouble("middle_correction", copy.middle_correction);
        json.fieldString("drift_source", copy.drift_source);
        json.fieldBool("rate_available", copy.rate_available);
        json.fieldString("rate_status", copy.rate_status);
        json.objectEnd();
    }
    json.arrayEnd();

    json.key("segments");
    json.arrayBegin();
    for (const auto& segment : report.segments) {
        json.objectBegin();
        json.fieldString("copy_id", segment.copy_id);
        json.fieldString("segment_id", segment.segment_id);
        json.fieldDouble("start_s", segment.start_s);
        json.fieldDouble("end_s", segment.end_s);
        json.fieldDouble("exposure_s", segment.exposure_s);
        json.fieldDouble("observed_count", segment.observed_count);
        json.fieldDouble("compensated_count", segment.compensated_count);
        json.fieldDouble("observed_rate", segment.observed_rate);
        json.fieldDouble("compensated_rate", segment.compensated_rate);
        json.fieldDouble("tail_contribution_ratio",
                         segment.tail_contribution_ratio);
        json.fieldInt("interval_count",
                      static_cast<std::int64_t>(segment.interval_count));
        json.fieldInt("saturated_interval_count",
                      static_cast<std::int64_t>(segment.saturated_interval_count));
        json.fieldInt("split_interval_count",
                      static_cast<std::int64_t>(segment.split_interval_count));
        json.fieldInt("excluded_interval_count",
                      static_cast<std::int64_t>(segment.excluded_interval_count));
        json.key("reasons");
        writeJsonStringArray(json, segment.reasons);
        json.key("sample_interval_ids");
        writeJsonStringArray(json, segment.sample_interval_ids);
        json.objectEnd();
    }
    json.arrayEnd();

    json.key("drift");
    json.objectBegin();
    json.fieldDouble("minimum_compensated_rate", report.drift_min_rate);
    json.fieldDouble("maximum_compensated_rate", report.drift_max_rate);
    json.fieldDouble("relative_range", report.drift_relative_range);
    json.fieldDouble("observed_relative_range", report.observed_drift_relative_range);
    json.fieldBool("covers_all_copies", report.drift_covers_all_copies);
    json.fieldBool("monotonic_increasing", report.monotonic_increasing);
    json.fieldDouble("spearman_against_copy_order", report.drift_spearman);
    json.key("source_attribution");
    json.objectBegin();
    double tail_correction = 0.0;
    double middle_correction = 0.0;
    for (const auto& copy : report.copies) {
        tail_correction += copy.truncated_tail_correction;
        middle_correction += copy.middle_correction;
    }
    json.fieldDouble("truncated_tail_correction", tail_correction);
    json.fieldDouble("middle_correction", middle_correction);
    json.fieldString("dominant_source",
                     std::abs(tail_correction) >= std::abs(middle_correction)
                         ? "truncated_tail" : "middle_uncensored");
    json.objectEnd();
    json.objectEnd();

    json.key("tail_contribution");
    json.objectBegin();
    json.fieldDouble("max_relative_deviation", report.max_tail_relative_deviation);
    json.fieldDouble("max_relative_deviation_above_30_percent",
                     report.max_tail_relative_deviation_above_30_percent);
    json.fieldBool("reference_complete", tail_complete);
    json.key("comparisons");
    json.arrayBegin();
    for (const auto& comparison : report.tail_comparisons) {
        json.objectBegin();
        json.fieldString("copy_id", comparison.copy_id);
        json.fieldDouble("exposure_s", comparison.exposure_s);
        json.fieldInt("saturation_cap", comparison.saturation_cap);
        json.fieldInt("saturated_intervals",
                      static_cast<std::int64_t>(comparison.saturated_intervals));
        json.fieldDouble("estimated_tail_fraction",
                         comparison.estimated_tail_fraction);
        json.fieldDouble("reference_tail_fraction",
                         comparison.reference_tail_fraction);
        json.fieldDouble("relative_deviation", comparison.relative_deviation);
        json.fieldInt("reference_conditional_samples",
                      static_cast<std::int64_t>(comparison.reference_conditional_samples));
        json.fieldBool("above_30_percent", comparison.above_30_percent);
        json.fieldBool("reference_available", comparison.reference_available);
        json.objectEnd();
    }
    json.arrayEnd();
    json.objectEnd();

    json.key("quantile_distribution");
    json.objectBegin();
    json.fieldDouble("max_relative_deviation", report.max_quantile_relative_deviation);
    json.fieldBool("reference_complete", quantile_complete);
    json.fieldString("definition",
        "compensated interval counts compared with independent uncensored reference "
        "counts matched by exposure; empirical type-7 quantiles");
    json.key("comparisons");
    json.arrayBegin();
    for (const auto& comparison : report.quantile_comparisons) {
        json.objectBegin();
        json.fieldString("copy_id", comparison.copy_id);
        json.fieldString("segment_id", comparison.segment_id);
        json.fieldDouble("probability", comparison.probability);
        json.fieldDouble("compensated_quantile",
                         comparison.compensated_quantile);
        json.fieldDouble("reference_quantile", comparison.reference_quantile);
        json.fieldDouble("relative_deviation", comparison.relative_deviation);
        json.objectEnd();
    }
    json.arrayEnd();
    json.objectEnd();

    json.key("affected_segments");
    json.arrayBegin();
    for (const auto& affected : report.affected_segments) {
        json.objectBegin();
        json.fieldString("copy_id", affected.copy_id);
        json.fieldString("segment_id", affected.segment_id);
        json.key("reasons");
        writeJsonStringArray(json, affected.reasons);
        json.fieldInt("affected_intervals",
                      static_cast<std::int64_t>(affected.affected_intervals));
        json.fieldInt("saturated_intervals",
                      static_cast<std::int64_t>(affected.saturated_intervals));
        json.fieldInt("excluded_intervals",
                      static_cast<std::int64_t>(affected.excluded_intervals));
        json.key("sample_interval_ids");
        writeJsonStringArray(json, affected.sample_interval_ids);
        json.objectEnd();
    }
    json.arrayEnd();

    json.key("stability_record");
    json.arrayBegin();
    for (const auto& record : report.stability_records) {
        json.objectBegin();
        json.fieldString("category", record.category);
        json.fieldBool("observed", record.observed);
        json.fieldInt("occurrences", static_cast<std::int64_t>(record.occurrences));
        json.fieldString("disposition", record.disposition);
        json.fieldString("reproduction_rule", record.reproduction_rule);
        json.key("sample_interval_ids");
        writeJsonStringArray(json, record.sample_interval_ids);
        json.objectEnd();
    }
    json.arrayEnd();

    json.key("performance");
    json.objectBegin();
    json.fieldDouble("elapsed_ms", report.performance.elapsed_ms);
    if (report.performance.baseline_time_ms.has_value()) {
        json.fieldDouble("baseline_sequential_ms",
                         report.performance.baseline_time_ms.value());
    } else {
        json.key("baseline_sequential_ms");
        json.null();
    }
    if (report.performance.time_ratio.has_value()) {
        json.fieldDouble("time_ratio", report.performance.time_ratio.value());
    } else {
        json.key("time_ratio");
        json.null();
    }
    json.fieldInt("peak_rss_bytes",
                  static_cast<std::int64_t>(report.performance.peak_rss_bytes));
    json.fieldInt("input_bytes",
                  static_cast<std::int64_t>(report.performance.input_bytes));
    json.fieldDouble("memory_ratio", report.performance.memory_ratio);
    json.fieldDouble("allowed_memory_ratio_at_time",
                     report.performance.allowed_memory_ratio_at_time);
    json.fieldBool("time_ok", report.performance.time_ok);
    json.fieldBool("memory_ok", report.performance.memory_ok);
    json.fieldBool("verified", report.performance.verified);
    json.objectEnd();

    json.key("publication");
    json.objectBegin();
    json.fieldString("decision", report.publication_decision);
    json.key("reasons");
    writeJsonStringArray(json, report.publication_reasons);
    json.fieldDouble("total_trusted_exposure_s", report.total_trusted_exposure_s);
    json.fieldDouble("total_observed_count", report.total_observed_count);
    json.fieldDouble("total_compensated_count", report.total_compensated_count);
    json.fieldDouble("observed_rate", report.observed_rate);
    json.fieldDouble("compensated_rate", report.compensated_rate);
    json.fieldDouble("tail_correction_fraction", report.tail_correction_fraction);
    json.fieldBool("drift_ok", drift_ok);
    json.fieldBool("quantile_ok", quantile_ok);
    json.fieldBool("tail_ok", tail_ok);
    json.fieldBool("correction_retained", correction_retained);
    json.fieldBool("performance_ok", performance_ok);
    json.objectEnd();

    json.objectEnd();
    output << '\n';
    if (trace_timing) {
        std::cerr << "trace full_ms="
                  << std::chrono::duration<double, std::milli>(
                         std::chrono::steady_clock::now() - started).count()
                  << '\n';
    }
    if (!output) {
        error = "failed while writing JSON output: " + output_path;
        return report;
    }
    return report;
}

}  // namespace gsb
