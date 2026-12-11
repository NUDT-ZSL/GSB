#include "embroidery/util.hpp"
#include "embroidery/model.hpp"

#include <chrono>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <sstream>
#include <sys/resource.h>

namespace embroidery {

std::string ReadFileToString(const std::string& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) {
        throw ReviewError("FILE_OPEN_FAILED", "cannot open " + path);
    }
    std::ostringstream buffer;
    buffer << input.rdbuf();
    if (!input.good() && !input.eof()) {
        throw ReviewError("FILE_READ_FAILED", "cannot read " + path);
    }
    return buffer.str();
}

std::vector<uint8_t> ReadFileBytes(const std::string& path) {
    std::ifstream input(path, std::ios::binary | std::ios::ate);
    if (!input) {
        throw ReviewError("FILE_OPEN_FAILED", "cannot open " + path);
    }
    std::streamoff size = input.tellg();
    if (size < 0) {
        throw ReviewError("FILE_READ_FAILED", "cannot determine size of " + path);
    }
    std::vector<uint8_t> bytes(static_cast<size_t>(size));
    if (size > 0) {
        input.seekg(0);
        input.read(reinterpret_cast<char*>(bytes.data()), size);
        if (!input) {
            throw ReviewError("FILE_READ_FAILED", "cannot read " + path);
        }
    }
    return bytes;
}

void WriteFileAtomic(const std::string& path, const std::string& contents) {
    std::filesystem::path target(path);
    if (target.has_parent_path()) {
        std::error_code error;
        std::filesystem::create_directories(target.parent_path(), error);
    }
    std::filesystem::path temporary = target;
    temporary += ".tmp";
    {
        std::ofstream output(temporary, std::ios::binary | std::ios::trunc);
        if (!output) {
            throw ReviewError("FILE_WRITE_FAILED", "cannot open " + temporary.string());
        }
        output.write(contents.data(), static_cast<std::streamsize>(contents.size()));
        output.flush();
        if (!output) {
            throw ReviewError("FILE_WRITE_FAILED", "cannot write " + temporary.string());
        }
    }
    std::error_code rename_error;
    std::filesystem::rename(temporary, target, rename_error);
    if (rename_error) {
        std::filesystem::remove(temporary);
        throw ReviewError("FILE_WRITE_FAILED", "cannot rename " + temporary.string() +
                                                " to " + target.string() + ": " + rename_error.message());
    }
}

uint64_t NowNanoseconds() {
    return static_cast<uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(
            std::chrono::steady_clock::now().time_since_epoch())
            .count());
}

int64_t ReadPeakRssKib() {
    struct rusage usage {};
    if (getrusage(RUSAGE_SELF, &usage) != 0) {
        return -1;
    }
    return static_cast<int64_t>(usage.ru_maxrss);
}

uint16_t LoadLittleEndian16(const uint8_t* pointer) {
    return static_cast<uint16_t>(pointer[0]) |
           static_cast<uint16_t>(static_cast<uint16_t>(pointer[1]) << 8);
}

uint32_t LoadLittleEndian32(const uint8_t* pointer) {
    return static_cast<uint32_t>(pointer[0]) |
           (static_cast<uint32_t>(pointer[1]) << 8) |
           (static_cast<uint32_t>(pointer[2]) << 16) |
           (static_cast<uint32_t>(pointer[3]) << 24);
}

uint64_t LoadLittleEndian64(const uint8_t* pointer) {
    uint64_t value = 0;
    for (int index = 0; index < 8; ++index) {
        value |= static_cast<uint64_t>(pointer[index]) << (8 * index);
    }
    return value;
}

std::string Trim(std::string_view text) {
    size_t begin = 0;
    while (begin < text.size() &&
           (text[begin] == ' ' || text[begin] == '\t' || text[begin] == '\r' ||
            text[begin] == '\n')) {
        ++begin;
    }
    size_t end = text.size();
    while (end > begin &&
           (text[end - 1] == ' ' || text[end - 1] == '\t' || text[end - 1] == '\r' ||
            text[end - 1] == '\n')) {
        --end;
    }
    return std::string(text.substr(begin, end - begin));
}

std::vector<std::string> SplitLines(const std::string& text) {
    std::vector<std::string> lines;
    std::string current;
    for (char character : text) {
        if (character == '\n') {
            lines.push_back(Trim(current));
            current.clear();
        } else if (character != '\r') {
            current.push_back(character);
        }
    }
    lines.push_back(Trim(current));
    return lines;
}

std::vector<std::string> SplitDelimited(const std::string& text, char delimiter) {
    std::vector<std::string> parts;
    std::string current;
    for (char character : text) {
        if (character == delimiter) {
            parts.push_back(Trim(current));
            current.clear();
        } else {
            current.push_back(character);
        }
    }
    parts.push_back(Trim(current));
    return parts;
}

std::string JsonEscape(std::string_view text) {
    std::string escaped;
    escaped.reserve(text.size() + 8);
    for (char character : text) {
        auto unsigned_character = static_cast<unsigned char>(character);
        switch (character) {
            case '"': escaped += "\\\""; break;
            case '\\': escaped += "\\\\"; break;
            case '\b': escaped += "\\b"; break;
            case '\f': escaped += "\\f"; break;
            case '\n': escaped += "\\n"; break;
            case '\r': escaped += "\\r"; break;
            case '\t': escaped += "\\t"; break;
            default:
                if (unsigned_character < 0x20) {
                    char buffer[7];
                    std::snprintf(buffer, sizeof(buffer), "\\u%04x", unsigned_character);
                    escaped += buffer;
                } else {
                    escaped.push_back(character);
                }
                break;
        }
    }
    return escaped;
}

std::string FormatLongDouble(long double value) {
    std::ostringstream output;
    output << std::setprecision(21) << value;
    return output.str();
}

bool StartsWith(std::string_view text, std::string_view prefix) {
    return text.size() >= prefix.size() && text.substr(0, prefix.size()) == prefix;
}

std::string ToLowerAscii(std::string text) {
    for (char& character : text) {
        if (character >= 'A' && character <= 'Z') {
            character = static_cast<char>(character + ('a' - 'A'));
        }
    }
    return text;
}

}  // namespace embroidery
