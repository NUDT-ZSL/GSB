#pragma once

#include "ivk/model.hpp"

#include <algorithm>
#include <cctype>
#include <charconv>
#include <iomanip>
#include <sstream>
#include <string>
#include <vector>

namespace ivk::util {

inline std::string trim_copy(const std::string& value) {
    std::size_t begin = 0;
    while (begin < value.size() &&
           std::isspace(static_cast<unsigned char>(value[begin])) != 0) {
        ++begin;
    }
    std::size_t end = value.size();
    while (end > begin &&
           std::isspace(static_cast<unsigned char>(value[end - 1])) != 0) {
        --end;
    }
    return value.substr(begin, end - begin);
}

inline std::vector<std::string> split_delimited(const std::string& value,
                                               char delimiter,
                                               bool trim_items = true) {
    std::vector<std::string> result;
    std::string current;
    for (char ch : value) {
        if (ch == delimiter) {
            result.push_back(trim_items ? trim_copy(current) : current);
            current.clear();
        } else {
            current.push_back(ch);
        }
    }
    result.push_back(trim_items ? trim_copy(current) : current);
    return result;
}

inline std::vector<std::string> split_whitespace(const std::string& value) {
    std::vector<std::string> result;
    std::string current;
    bool in_token = false;
    for (char ch : value) {
        if (std::isspace(static_cast<unsigned char>(ch)) != 0) {
            if (in_token) {
                result.push_back(current);
                current.clear();
                in_token = false;
            }
        } else {
            current.push_back(ch);
            in_token = true;
        }
    }
    if (in_token) {
        result.push_back(current);
    }
    return result;
}

inline std::int64_t parse_i64(const std::string& value, const std::string& context) {
    std::string text = trim_copy(value);
    if (text.empty() || text == "-") {
        throw FormatError("expected integer in " + context + ", got empty value");
    }
    std::int64_t result = 0;
    const char* begin = text.data();
    const char* end = text.data() + text.size();
    auto [ptr, error] = std::from_chars(begin, end, result);
    if (error != std::errc() || ptr != end) {
        throw FormatError("invalid integer '" + text + "' in " + context);
    }
    return result;
}

inline std::size_t parse_size(const std::string& value, const std::string& context) {
    const std::int64_t parsed = parse_i64(value, context);
    if (parsed < 0) {
        throw FormatError("negative size in " + context);
    }
    return static_cast<std::size_t>(parsed);
}

inline std::vector<std::int64_t> parse_integer_list(const std::string& value,
                                                    const std::string& context) {
    std::string text = trim_copy(value);
    if (text.empty() || text == "-" || text == "[]") {
        return {};
    }
    std::vector<std::int64_t> result;
    for (const std::string& item : split_delimited(text, ',')) {
        if (item.empty()) {
            continue;
        }
        result.push_back(parse_i64(item, context));
    }
    return result;
}

inline std::string json_quote(const std::string& value) {
    std::string result;
    result.reserve(value.size() + 2);
    result.push_back('"');
    for (unsigned char ch : value) {
        switch (ch) {
            case '"': result += "\\\""; break;
            case '\\': result += "\\\\"; break;
            case '\b': result += "\\b"; break;
            case '\f': result += "\\f"; break;
            case '\n': result += "\\n"; break;
            case '\r': result += "\\r"; break;
            case '\t': result += "\\t"; break;
            default:
                if (ch < 0x20) {
                    std::ostringstream out;
                    out << "\\u" << std::hex << std::setw(4) << std::setfill('0')
                        << static_cast<unsigned int>(ch);
                    result += out.str();
                } else {
                    result.push_back(static_cast<char>(ch));
                }
        }
    }
    result.push_back('"');
    return result;
}

inline std::string hex_encode(const std::vector<std::uint8_t>& bytes) {
    static const char digits[] = "0123456789abcdef";
    std::string result;
    result.resize(bytes.size() * 2);
    for (std::size_t i = 0; i < bytes.size(); ++i) {
        result[2 * i] = digits[bytes[i] >> 4];
        result[2 * i + 1] = digits[bytes[i] & 0x0F];
    }
    return result;
}

inline std::vector<std::uint8_t> hex_decode(const std::string& value) {
    std::string text = trim_copy(value);
    if (text.size() % 2 != 0) {
        throw FormatError("odd-length hexadecimal mask");
    }
    auto nibble = [](char ch) -> int {
        if (ch >= '0' && ch <= '9') return ch - '0';
        if (ch >= 'a' && ch <= 'f') return ch - 'a' + 10;
        if (ch >= 'A' && ch <= 'F') return ch - 'A' + 10;
        return -1;
    };
    std::vector<std::uint8_t> bytes;
    bytes.reserve(text.size() / 2);
    for (std::size_t i = 0; i < text.size(); i += 2) {
        int high = nibble(text[i]);
        int low = nibble(text[i + 1]);
        if (high < 0 || low < 0) {
            throw FormatError("invalid hexadecimal mask");
        }
        bytes.push_back(static_cast<std::uint8_t>((high << 4) | low));
    }
    return bytes;
}

struct RleRun {
    std::uint32_t value;
    std::uint32_t length;
};

inline std::vector<RleRun> rle_packed_mask(const std::vector<std::uint8_t>& mask,
                                          std::size_t bit_count) {
    std::vector<RleRun> runs;
    for (std::size_t bit = 0; bit < bit_count; ++bit) {
        const std::uint32_t value =
            static_cast<std::uint32_t>((mask[bit >> 3] >> (bit & 7)) & 1U);
        if (!runs.empty() && runs.back().value == value) {
            ++runs.back().length;
        } else {
            runs.push_back({value, 1});
        }
    }
    return runs;
}

inline std::string normalize_sample_identifier(const std::string& identifier) {
    std::string result;
    result.reserve(identifier.size());
    bool in_digits = false;
    for (char ch : identifier) {
        if (std::isdigit(static_cast<unsigned char>(ch)) != 0) {
            result.push_back(ch);
            in_digits = true;
        } else if (in_digits) {
            result.push_back('_');
            in_digits = false;
        }
    }
    while (!result.empty() && result.back() == '_') {
        result.pop_back();
    }
    return result;
}

inline bool label_matches(const SampleRecord& sample, const std::string& label) {
    if (sample.group_label == label) {
        return true;
    }
    return std::find(sample.labels.begin(), sample.labels.end(), label) !=
           sample.labels.end();
}

}  // namespace ivk::util
