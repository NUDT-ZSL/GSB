#pragma once

#include <cstdint>
#include <sstream>
#include <string>

namespace tilecheck {

inline std::string json_escape(const std::string& value) {
    std::string output;
    output.reserve(value.size() + 8);
    for (unsigned char ch : value) {
        switch (ch) {
            case '"':
                output += "\\\"";
                break;
            case '\\':
                output += "\\\\";
                break;
            case '\b':
                output += "\\b";
                break;
            case '\f':
                output += "\\f";
                break;
            case '\n':
                output += "\\n";
                break;
            case '\r':
                output += "\\r";
                break;
            case '\t':
                output += "\\t";
                break;
            default:
                if (ch < 0x20) {
                    std::ostringstream stream;
                    stream << "\\u" << std::hex << static_cast<unsigned>(ch);
                    output += stream.str();
                } else {
                    output.push_back(static_cast<char>(ch));
                }
                break;
        }
    }
    return output;
}

inline std::string json_string(const std::string& value) {
    return "\"" + json_escape(value) + "\"";
}

inline std::string json_number(uint64_t value) {
    return std::to_string(value);
}

}  // namespace tilecheck
