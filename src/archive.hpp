#ifndef GS_ARCHIVE_HPP
#define GS_ARCHIVE_HPP

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace gsk {

struct ArchiveRow {
    std::string round_tag;
    std::string timestamp;
    std::string entries_sha256;
    std::string queries_sha256;
    std::uint64_t entry_count = 0;
    std::uint64_t query_count = 0;
    std::uint64_t unique_fragments = 0;
    double duplicate_ratio = 0.0;
    std::uint64_t calls = 0;
    double p50_ms = 0.0;
    double p95_ms = 0.0;
    double p99_ms = 0.0;
    double max_ms = 0.0;
    std::uint64_t peak_rss_kib = 0;
    std::uint64_t start_rss_kib = 0;
    std::uint64_t end_rss_kib = 0;
    std::string decision;
};

std::vector<ArchiveRow> read_archive(const std::string& path, std::size_t capacity);
void write_archive(const std::string& path, const std::vector<ArchiveRow>& rows,
                   std::size_t capacity);
void append_archive(const std::string& path, const ArchiveRow& row, std::size_t capacity);

} // namespace gsk

#endif
