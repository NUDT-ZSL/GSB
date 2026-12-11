#include "fish_review/model.hpp"

#include <algorithm>
#include <charconv>
#include <cctype>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <limits>

namespace fish {

size_t StringHash::operator()(std::string_view value) const noexcept {
    std::uint64_t hash = 1469598103934665603ULL;
    for (const unsigned char ch : value) {
        hash ^= ch;
        hash *= 1099511628211ULL;
    }
    return static_cast<size_t>(hash);
}

std::string trim(std::string_view value) {
    while (!value.empty() &&
           std::isspace(static_cast<unsigned char>(value.front())) != 0) {
        value.remove_prefix(1);
    }
    while (!value.empty() &&
           std::isspace(static_cast<unsigned char>(value.back())) != 0) {
        value.remove_suffix(1);
    }
    return std::string(value);
}

char detect_delimiter(std::string_view line) {
    constexpr char candidates[] = {'\t', ',', ';', '|'};
    for (const char candidate : candidates) {
        if (line.find(candidate) != std::string_view::npos) {
            return candidate;
        }
    }
    return ' ';
}

bool is_header_line(std::string_view line) {
    std::string lower;
    lower.reserve(std::min<std::size_t>(line.size(), 96));
    for (const char ch : line.substr(0, std::min<std::size_t>(line.size(), 96))) {
        lower.push_back(static_cast<char>(
            std::tolower(static_cast<unsigned char>(ch))));
    }
    return lower.find("fish_id") != std::string::npos ||
           lower.find("pool_id") != std::string::npos ||
           lower.find("slot_id") != std::string::npos ||
           lower.find("segment") != std::string::npos ||
           lower.find("鱼只标识") != std::string::npos ||
           lower.find("培育池") != std::string::npos;
}

namespace {

bool is_space(char ch) {
    return ch == ' ' || ch == '\t' || ch == '\r' || ch == '\n';
}

bool next_token(const char*& cursor, const char* end, char delimiter,
                std::string_view& token) {
    if (delimiter == ' ') {
        while (cursor < end && is_space(*cursor)) {
            ++cursor;
        }
        if (cursor == end) {
            return false;
        }
        const char* start = cursor;
        while (cursor < end && !is_space(*cursor)) {
            ++cursor;
        }
        token = std::string_view(start, static_cast<std::size_t>(cursor - start));
        return true;
    }
    if (cursor > end) {
        return false;
    }
    const char* start = cursor;
    const char* found = static_cast<const char*>(
        std::memchr(cursor, delimiter, static_cast<std::size_t>(end - cursor)));
    if (found == nullptr) {
        cursor = end;
        token = std::string_view(start, static_cast<std::size_t>(end - start));
        return true;
    }
    cursor = found + 1;
    token = std::string_view(start, static_cast<std::size_t>(found - start));
    return true;
}

template <typename Integer>
bool parse_integer(std::string_view token, Integer& value) {
    const char* begin = token.data();
    const char* end = begin + token.size();
    auto result = std::from_chars(begin, end, value);
    return result.ec == std::errc() && result.ptr == end;
}

bool parse_double(std::string_view token, double& value) {
    if (token.empty()) {
        return false;
    }
    const char* begin = token.data();
    const char* end = begin + token.size();
    auto result = std::from_chars(begin, end, value);
    if (result.ec == std::errc() && result.ptr == end && std::isfinite(value)) {
        return true;
    }
    double fallback = 0.0;
    std::string copy(token);
    char* parsed_end = nullptr;
    fallback = std::strtod(copy.c_str(), &parsed_end);
    if (parsed_end == copy.c_str() || *parsed_end != '\0' ||
        !std::isfinite(fallback)) {
        return false;
    }
    value = fallback;
    return true;
}

bool parse_bool(std::string_view token, bool& value) {
    if (token.empty()) {
        return false;
    }
    if (token == "1" || token == "true" || token == "TRUE" || token == "T" ||
        token == "yes" || token == "Y") {
        value = true;
        return true;
    }
    if (token == "0" || token == "false" || token == "FALSE" || token == "F" ||
        token == "no" || token == "N") {
        value = false;
        return true;
    }
    std::int64_t numeric = 0;
    if (parse_integer(token, numeric)) {
        value = numeric != 0;
        return true;
    }
    return false;
}

}  // namespace

MarkerState classify_marker(std::string_view marker) {
    if (marker.empty() || marker == "NA" || marker == "na" || marker == "N/A" ||
        marker == "null" || marker == "NULL" || marker == "-") {
        return MarkerState::Missing;
    }
    std::int64_t numeric = 0;
    if (parse_integer(marker, numeric)) {
        if (numeric == 1) {
            return MarkerState::Valid;
        }
        if (numeric == 0) {
            return MarkerState::Missing;
        }
        return MarkerState::Contradictory;
    }
    if (marker == "C" || marker == "complete" || marker == "COMPLETE" ||
        marker == "true" || marker == "TRUE") {
        return MarkerState::Valid;
    }
    return MarkerState::Contradictory;
}

bool parse_row(const char* begin, const char* end, char delimiter,
               ParsedRow& row) {
    const char* cursor = begin;
    std::string_view tokens[12];
    std::size_t count = 0;
    while (count < 12 && next_token(cursor, end, delimiter, tokens[count])) {
        ++count;
    }
    if (count < 10) {
        return false;
    }
    row.fish_id = tokens[0];
    row.pool_id = tokens[1];
    row.slot_id = tokens[2];
    if (count >= 11) {
        row.tail_padding = 0;
        parse_integer(tokens[9], row.tail_padding);
        row.completeness = tokens[10];
    } else {
        row.tail_padding = 0;
        row.completeness = tokens[9];
    }
    return parse_integer(tokens[3], row.segment_no) &&
           parse_integer(tokens[4], row.duration_ms) &&
           parse_integer(tokens[5], row.displacement) &&
           parse_double(tokens[6], row.speed) &&
           parse_integer(tokens[7], row.activity) &&
           parse_bool(tokens[8], row.valid_mask);
}

}  // namespace fish
