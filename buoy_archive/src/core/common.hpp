#pragma once

#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>
#include <fstream>
#include <sstream>
#include <stdexcept>
#include <algorithm>
#include <filesystem>
#include <chrono>
#include <unordered_map>

namespace ba {

using u8  = std::uint8_t;
using u16 = std::uint16_t;
using u32 = std::uint32_t;
using u64 = std::uint64_t;
using i32 = std::int32_t;
using i64 = std::int64_t;

[[noreturn]] inline void fail(const std::string& msg) {
    throw std::runtime_error(msg);
}

// ---------- little-endian helpers ----------
inline u16 rdLe16(const u8* p) {
    return static_cast<u16>(p[0]) | (static_cast<u16>(p[1]) << 8);
}
inline u32 rdLe32(const u8* p) {
    return static_cast<u32>(p[0]) | (static_cast<u32>(p[1]) << 8) |
           (static_cast<u32>(p[2]) << 16) | (static_cast<u32>(p[3]) << 24);
}
inline u64 rdLe64(const u8* p) {
    u64 v = 0;
    for (int i = 0; i < 8; ++i) v |= static_cast<u64>(p[i]) << (8 * i);
    return v;
}
inline i32 rdLeI32(const u8* p) { return static_cast<i32>(rdLe32(p)); }
inline i64 rdLeI64(const u8* p) { return static_cast<i64>(rdLe64(p)); }

inline void wrLe16(u8* p, u16 v) { p[0] = static_cast<u8>(v); p[1] = static_cast<u8>(v >> 8); }
inline void wrLe32(u8* p, u32 v) {
    p[0] = static_cast<u8>(v); p[1] = static_cast<u8>(v >> 8);
    p[2] = static_cast<u8>(v >> 16); p[3] = static_cast<u8>(v >> 24);
}
inline void wrLe64(u8* p, u64 v) {
    for (int i = 0; i < 8; ++i) p[i] = static_cast<u8>(v >> (8 * i));
}
inline void wrLeI32(u8* p, i32 v) { wrLe32(p, static_cast<u32>(v)); }
inline void wrLeI64(u8* p, i64 v) { wrLe64(p, static_cast<u64>(v)); }

inline std::string le32Hex(u32 v) {
    char buf[16];
    std::snprintf(buf, sizeof(buf), "%08x", v);
    return buf;
}

// ---------- CRC32 (ISO-HDLC / zlib polynomial) ----------
inline u32 crc32Buf(const u8* data, std::size_t len) {
    static u32 table[256];
    static bool init = false;
    if (!init) {
        for (u32 i = 0; i < 256; ++i) {
            u32 c = i;
            for (int k = 0; k < 8; ++k) c = (c & 1) ? (0xEDB88320u ^ (c >> 1)) : (c >> 1);
            table[i] = c;
        }
        init = true;
    }
    u32 crc = 0xFFFFFFFFu;
    for (std::size_t i = 0; i < len; ++i) crc = table[(crc ^ data[i]) & 0xFFu] ^ (crc >> 8);
    return crc ^ 0xFFFFFFFFu;
}
inline u32 crc32Str(const std::string& s) { return crc32Buf(reinterpret_cast<const u8*>(s.data()), s.size()); }

// ---------- deterministic RNG (splitmix64) ----------
struct Rng {
    u64 state;
    explicit Rng(u64 seed = 0x123456789abcdefULL) : state(seed) {}
    u64 nextU64() {
        u64 z = (state += 0x9E3779B97F4A7C15ULL);
        z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
        z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
        return z ^ (z >> 31);
    }
    u32 nextU32() { return static_cast<u32>(nextU64() >> 32); }
    u32 below(u32 n) { return n == 0 ? 0 : nextU32() % n; }
    int range(int lo, int hi) { return lo + static_cast<int>(below(static_cast<u32>(hi - lo + 1))); }
    double uniform01() { return static_cast<double>(nextU64() >> 11) / 9007199254740992.0; }
};

// ---------- file helpers ----------
inline std::vector<u8> readFileBytes(const std::string& path) {
    std::ifstream in(path, std::ios::binary);
    if (!in) fail("cannot open file: " + path);
    std::vector<u8> out;
    in.seekg(0, std::ios::end);
    std::streamoff sz = in.tellg();
    if (sz < 0) fail("cannot stat file: " + path);
    out.resize(static_cast<std::size_t>(sz));
    if (sz > 0) {
        in.seekg(0, std::ios::beg);
        in.read(reinterpret_cast<char*>(out.data()), sz);
        if (!in) fail("cannot read file: " + path);
    }
    return out;
}

inline std::string readFileText(const std::string& path) {
    std::ifstream in(path);
    if (!in) fail("cannot open text file: " + path);
    std::ostringstream ss;
    ss << in.rdbuf();
    return ss.str();
}

inline void writeFileBytes(const std::string& path, const u8* data, std::size_t len) {
    std::filesystem::create_directories(std::filesystem::path(path).parent_path());
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out) fail("cannot write file: " + path);
    if (len > 0) out.write(reinterpret_cast<const char*>(data), static_cast<std::streamsize>(len));
    if (!out) fail("write failed: " + path);
}
inline void writeFileBytes(const std::string& path, const std::vector<u8>& data) {
    writeFileBytes(path, data.data(), data.size());
}
inline void writeFileText(const std::string& path, const std::string& text) {
    writeFileBytes(path, reinterpret_cast<const u8*>(text.data()), text.size());
}

inline u64 fileSizeBytes(const std::string& path) {
    std::error_code ec;
    auto sz = std::filesystem::file_size(path, ec);
    if (ec) fail("cannot file_size: " + path);
    return static_cast<u64>(sz);
}

inline void ensureDir(const std::string& path) {
    std::filesystem::create_directories(path);
}

// ---------- CSV helpers (our schema uses no quoted commas) ----------
inline std::string csvCell(const std::string& s) {
    if (s.find_first_of(",\"\n\r") == std::string::npos) return s;
    std::string out = "\"";
    for (char c : s) { if (c == '"') out += "\"\""; else out += c; }
    out += "\"";
    return out;
}

inline std::vector<std::string> splitCsvLine(const std::string& line) {
    std::vector<std::string> cells;
    std::string cur;
    bool inQ = false;
    for (std::size_t i = 0; i < line.size(); ++i) {
        char c = line[i];
        if (inQ) {
            if (c == '"') {
                if (i + 1 < line.size() && line[i + 1] == '"') { cur.push_back('"'); ++i; }
                else inQ = false;
            } else cur.push_back(c);
        } else {
            if (c == '"') inQ = true;
            else if (c == ',') { cells.push_back(cur); cur.clear(); }
            else if (c == '\r') { /* skip */ }
            else cur.push_back(c);
        }
    }
    cells.push_back(cur);
    return cells;
}

struct CsvTable {
    std::vector<std::string> header;
    std::vector<std::vector<std::string>> rows;
    std::unordered_map<std::string, std::size_t> col;

    static CsvTable load(const std::string& path) {
        CsvTable t;
        std::ifstream in(path);
        if (!in) fail("cannot open csv: " + path);
        std::string line;
        bool first = true;
        while (std::getline(in, line)) {
            if (!line.empty() && line.back() == '\r') line.pop_back();
            if (line.empty()) continue;
            auto cells = splitCsvLine(line);
            if (first) {
                t.header = cells;
                for (std::size_t i = 0; i < cells.size(); ++i) t.col[cells[i]] = i;
                first = false;
            } else {
                t.rows.push_back(std::move(cells));
            }
        }
        return t;
    }
    const std::string& at(const std::vector<std::string>& row, const std::string& name) const {
        auto it = col.find(name);
        if (it == col.end()) fail("csv missing column " + name);
        return row.at(it->second);
    }
    std::string get(const std::vector<std::string>& row, const std::string& name,
                    const std::string& def = "") const {
        auto it = col.find(name);
        if (it == col.end() || it->second >= row.size()) return def;
        return row[it->second];
    }
};

inline std::string jsonEscape(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 8);
    for (char c : s) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (static_cast<unsigned char>(c) < 0x20) {
                    char buf[8];
                    std::snprintf(buf, sizeof(buf), "\\u%04x", c);
                    out += buf;
                } else out.push_back(c);
        }
    }
    return out;
}

// Peak resident set size of this process from /proc/self/status (VmHWM, kB).
inline long peakRssKb() {
    std::ifstream in("/proc/self/status");
    std::string line;
    while (std::getline(in, line)) {
        if (line.rfind("VmHWM:", 0) == 0) {
            std::istringstream ss(line.substr(6));
            long kb = 0;
            ss >> kb;
            return kb;
        }
    }
    return -1;
}

inline double nowMs() {
    using namespace std::chrono;
    return duration<double, std::milli>(steady_clock::now().time_since_epoch()).count();
}

inline std::string isoTime(i64 unixSec) {
    // Deterministic UTC formatting (no timezone dependency in data).
    long long days = unixSec / 86400;
    long long rem = unixSec % 86400;
    if (rem < 0) { rem += 86400; --days; }
    // days since 1970-01-01
    long long y = 1970;
    while (true) {
        long long yd = (y % 4 == 0 && (y % 100 != 0 || y % 400 == 0)) ? 366 : 365;
        if (days >= yd) { days -= yd; ++y; } else break;
    }
    long long m = 1;
    static const int md[] = {31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
    while (m <= 12) {
        int dim = md[m - 1];
        if (m == 2 && (y % 4 == 0 && (y % 100 != 0 || y % 400 == 0))) dim = 29;
        if (days >= dim) { days -= dim; ++m; } else break;
    }
    long long hh = rem / 3600; rem %= 3600;
    long long mm = rem / 60; long long ss = rem % 60;
    char buf[32];
    std::snprintf(buf, sizeof(buf), "%04lld-%02lld-%02lldT%02lld:%02lld:%02lldZ",
                 y, m, days + 1, hh, mm, ss);
    return buf;
}

} // namespace ba
