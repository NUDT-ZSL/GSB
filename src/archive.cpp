#include "archive.hpp"

#include "kernel.hpp"

#include <algorithm>
#include <cstdio>
#include <fstream>
#include <iomanip>
#include <sstream>
#include <stdexcept>

namespace gsk {
namespace {

std::vector<std::string> split_tabs(const std::string& line) {
    std::vector<std::string> fields;
    std::size_t begin = 0;
    while (true) {
        const std::size_t tab = line.find('\t', begin);
        if (tab == std::string::npos) {
            fields.push_back(line.substr(begin));
            break;
        }
        fields.push_back(line.substr(begin, tab - begin));
        begin = tab + 1;
    }
    return fields;
}

std::uint64_t parse_u64(const std::string& value) {
    if (value.empty()) {
        return 0;
    }
    return static_cast<std::uint64_t>(std::stoull(value));
}

double parse_double(const std::string& value) {
    if (value.empty()) {
        return 0.0;
    }
    return std::stod(value);
}

std::string serialize(const ArchiveRow& row) {
    std::ostringstream out;
    out << std::setprecision(10) << escape_field(row.round_tag) << '\t'
        << escape_field(row.timestamp) << '\t' << row.entries_sha256 << '\t'
        << row.queries_sha256 << '\t' << row.entry_count << '\t' << row.query_count
        << '\t' << row.unique_fragments << '\t' << row.duplicate_ratio << '\t'
        << row.calls << '\t' << row.p50_ms << '\t' << row.p95_ms << '\t'
        << row.p99_ms << '\t' << row.max_ms << '\t' << row.peak_rss_kib << '\t'
        << row.start_rss_kib << '\t' << row.end_rss_kib << '\t'
        << escape_field(row.decision);
    return out.str();
}

ArchiveRow deserialize(const std::vector<std::string>& fields) {
    if (fields.size() < 17) {
        throw std::runtime_error("archive row has fewer than 17 fields");
    }
    ArchiveRow row;
    row.round_tag = unescape_field(fields[0]);
    row.timestamp = unescape_field(fields[1]);
    row.entries_sha256 = fields[2];
    row.queries_sha256 = fields[3];
    row.entry_count = parse_u64(fields[4]);
    row.query_count = parse_u64(fields[5]);
    row.unique_fragments = parse_u64(fields[6]);
    row.duplicate_ratio = parse_double(fields[7]);
    row.calls = parse_u64(fields[8]);
    row.p50_ms = parse_double(fields[9]);
    row.p95_ms = parse_double(fields[10]);
    row.p99_ms = parse_double(fields[11]);
    row.max_ms = parse_double(fields[12]);
    row.peak_rss_kib = parse_u64(fields[13]);
    row.start_rss_kib = parse_u64(fields[14]);
    row.end_rss_kib = parse_u64(fields[15]);
    row.decision = unescape_field(fields[16]);
    return row;
}

} // namespace

std::vector<ArchiveRow> read_archive(const std::string& path, std::size_t capacity) {
    std::vector<ArchiveRow> rows;
    std::ifstream input(path, std::ios::binary);
    if (!input) {
        return rows;
    }
    std::string line;
    if (std::getline(input, line)) {
        // Header. The first archive schema is intentionally stable.
    }
    while (std::getline(input, line)) {
        if (!line.empty() && line.back() == '\r') {
            line.pop_back();
        }
        if (line.empty()) {
            continue;
        }
        rows.push_back(deserialize(split_tabs(line)));
    }
    if (capacity != 0 && rows.size() > capacity) {
        rows.erase(rows.begin(), rows.begin() + static_cast<std::ptrdiff_t>(
                                                     rows.size() - capacity));
    }
    return rows;
}

void write_archive(const std::string& path, const std::vector<ArchiveRow>& rows,
                   std::size_t capacity) {
    std::vector<ArchiveRow> kept = rows;
    if (capacity != 0 && kept.size() > capacity) {
        kept.erase(kept.begin(),
                   kept.begin() + static_cast<std::ptrdiff_t>(kept.size() - capacity));
    }
    const std::string temporary = path + ".tmp";
    std::ofstream output(temporary, std::ios::binary | std::ios::trunc);
    if (!output) {
        throw std::runtime_error("cannot write archive: " + path);
    }
    output << "round_tag\ttimestamp\tentries_sha256\tqueries_sha256\tentry_count\t"
              "query_count\tunique_fragments\tduplicate_ratio\tcalls\tp50_ms\t"
              "p95_ms\tp99_ms\tmax_ms\tpeak_rss_kib\tstart_rss_kib\tend_rss_kib\t"
              "decision\n";
    for (const ArchiveRow& row : kept) {
        output << serialize(row) << '\n';
    }
    output.close();
    if (!output) {
        throw std::runtime_error("failed while writing archive: " + path);
    }
    std::remove(path.c_str());
    if (std::rename(temporary.c_str(), path.c_str()) != 0) {
        throw std::runtime_error("cannot replace archive: " + path);
    }
}

void append_archive(const std::string& path, const ArchiveRow& row, std::size_t capacity) {
    std::vector<ArchiveRow> rows = read_archive(path, capacity);
    rows.push_back(row);
    write_archive(path, rows, capacity);
}

} // namespace gsk
