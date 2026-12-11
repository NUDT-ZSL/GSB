#include "fish_review/model.hpp"

#include <algorithm>
#include <array>
#include <cctype>
#include <charconv>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <fcntl.h>
#include <fstream>
#include <iomanip>
#include <limits>
#include <map>
#include <memory>
#include <numeric>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <sys/resource.h>
#include <sys/stat.h>
#include <thread>
#include <unistd.h>
#include <utility>

namespace fish {

namespace {

constexpr std::size_t kReadBufferSize = 4U * 1024U * 1024U;
constexpr double kEpsilon = 1e-12;

struct RangeSpec {
    std::uint64_t begin = 0;
    std::uint64_t end = 0;
};

struct LocalData {
    CellMap cells;
    std::uint64_t parsed_rows = 0;
    std::uint64_t physical_lines = 0;
    std::uint64_t parse_errors = 0;
    std::uint64_t line_base = 0;
};

struct DimensionEntry {
    std::string pool_id;
    std::string slot_id;
};

struct StructuredFact {
    std::string pool_id;
    std::string slot_id;
    FactCell fact;
};

std::string cell_key(std::string_view pool_id, std::string_view slot_id) {
    std::string key;
    key.reserve(pool_id.size() + slot_id.size() + 1);
    key.append(pool_id);
    key.push_back('\x1f');
    key.append(slot_id);
    return key;
}

std::uint32_t segment_number(std::int64_t value) {
    if (value <= 0 || value > std::numeric_limits<std::uint32_t>::max()) {
        return 0;
    }
    return static_cast<std::uint32_t>(value);
}

int segment_quality(const SegmentState& segment) {
    int score = 0;
    if (segment.marker == MarkerState::Valid) {
        score += 100;
    } else if (segment.marker == MarkerState::Missing) {
        score += 10;
    }
    if (segment.valid_mask) {
        score += 20;
    }
    if (!segment.padding) {
        score += 5;
    }
    return score;
}

SegmentState make_segment(const ParsedRow& row, MarkerState marker) {
    SegmentState segment;
    segment.segment_no = segment_number(row.segment_no);
    segment.activity = row.activity > 0 ? 1 : 0;
    segment.valid_mask = row.valid_mask;
    segment.padding = row.tail_padding > 0;
    segment.marker = marker;
    return segment;
}

void insert_segment(FishAccumulator& fish, const SegmentState& incoming,
                    std::uint64_t& duplicate_rows) {
    for (SegmentState& existing : fish.segments) {
        if (existing.segment_no != incoming.segment_no) {
            continue;
        }
        ++duplicate_rows;
        if (segment_quality(incoming) > segment_quality(existing)) {
            existing = incoming;
        }
        return;
    }
    fish.segments.push_back(incoming);
}

CellAccumulator& get_cell(LocalData& local, std::string_view pool_id,
                          std::string_view slot_id) {
    auto [iterator, inserted] =
        local.cells.try_emplace(cell_key(pool_id, slot_id));
    if (inserted) {
        iterator->second.pool_id.assign(pool_id);
        iterator->second.slot_id.assign(slot_id);
    }
    return iterator->second;
}

void process_buffer(const char* data, std::size_t size, char delimiter,
                    LocalData& local, std::uint64_t& local_line,
                    bool& first_line) {
    const char* cursor = data;
    const char* const end = data + size;
    while (cursor < end) {
        const char* newline = static_cast<const char*>(
            std::memchr(cursor, '\n', static_cast<std::size_t>(end - cursor)));
        const char* line_end = newline == nullptr ? end : newline;
        std::size_t length = static_cast<std::size_t>(line_end - cursor);
        if (length > 0 && cursor[length - 1] == '\r') {
            --length;
        }
        ++local.physical_lines;
        ++local_line;
        std::string_view line(cursor, length);
        bool skip = line.empty() || line.front() == '#';
        if (first_line && !skip) {
            first_line = false;
            skip = is_header_line(line);
        }
        if (!skip) {
            ParsedRow row;
            if (!parse_row(line.data(), line.data() + line.size(), delimiter,
                           row)) {
                ++local.parse_errors;
            } else {
                const std::uint32_t segment_no = segment_number(row.segment_no);
                if (segment_no == 0) {
                    ++local.parse_errors;
                } else {
                    ++local.parsed_rows;
                    CellAccumulator& cell =
                        get_cell(local, row.pool_id, row.slot_id);
                    ++cell.raw_rows;
                    if (row.tail_padding <= 0) {
                        if (cell.min_segment == 0 ||
                            segment_no < cell.min_segment) {
                            cell.min_segment = segment_no;
                        }
                        if (segment_no > cell.max_segment) {
                            cell.max_segment = segment_no;
                        }
                    }
                    if (row.tail_padding > 0) {
                        ++cell.padding_rows;
                    }
                    if (!row.valid_mask) {
                        ++cell.invalid_mask_rows;
                    }
                    const MarkerState marker = classify_marker(row.completeness);
                    if (marker != MarkerState::Valid) {
                        ++cell.bad_marker_rows;
                        BadSegment bad;
                        bad.line_no = local_line;
                        bad.pool_id.assign(row.pool_id);
                        bad.slot_id.assign(row.slot_id);
                        bad.fish_id.assign(row.fish_id);
                        bad.segment_no = segment_no;
                        bad.marker.assign(row.completeness);
                        bad.reason = marker == MarkerState::Missing
                                         ? "completeness_marker_missing"
                                         : "completeness_marker_contradictory";
                        cell.bad_segments.push_back(std::move(bad));
                    }
                    auto [fish_it, inserted] =
                        cell.fish.try_emplace(std::string(row.fish_id));
                    if (inserted) {
                        fish_it->second.segments.reserve(4);
                    }
                    insert_segment(fish_it->second,
                                   make_segment(row, marker),
                                   cell.duplicate_rows);
                }
            }
        }
        if (newline == nullptr) {
            break;
        }
        cursor = newline + 1;
    }
}

LocalData process_range(int fd, const RangeSpec& range, char delimiter) {
    LocalData local;
    std::unique_ptr<char[]> buffer(new char[kReadBufferSize]);
    std::size_t used = 0;
    std::uint64_t position = range.begin;
    std::uint64_t local_line = 0;
    bool first_line = range.begin == 0;
    while (position < range.end) {
        const std::size_t request = static_cast<std::size_t>(
            std::min<std::uint64_t>(kReadBufferSize - used,
                                    range.end - position));
        const ssize_t received =
            ::pread(fd, buffer.get() + used, request,
                    static_cast<off_t>(position));
        if (received <= 0) {
            break;
        }
        position += static_cast<std::uint64_t>(received);
        const std::size_t total = used + static_cast<std::size_t>(received);
        const char* last_newline = nullptr;
        if (position < range.end) {
            for (std::size_t index = total; index > 0; --index) {
                if (buffer[index - 1] == '\n') {
                    last_newline = buffer.get() + index - 1;
                    break;
                }
            }
        } else {
            last_newline = buffer.get() + total - 1;
        }
        if (last_newline == nullptr) {
            used = total;
            continue;
        }
        const std::size_t process_size =
            static_cast<std::size_t>(last_newline - buffer.get()) + 1;
        process_buffer(buffer.get(), process_size, delimiter, local, local_line,
                       first_line);
        const std::size_t carry = total - process_size;
        if (carry > 0) {
            std::memmove(buffer.get(), buffer.get() + process_size, carry);
        }
        used = carry;
    }
    if (used > 0) {
        process_buffer(buffer.get(), used, delimiter, local, local_line,
                       first_line);
    }
    return local;
}

std::uint64_t find_next_boundary(int fd, std::uint64_t target,
                                 std::uint64_t file_size) {
    if (target >= file_size) {
        return file_size;
    }
    std::array<char, 65536> buffer{};
    std::uint64_t position = target;
    while (position < file_size) {
        const std::size_t request = static_cast<std::size_t>(
            std::min<std::uint64_t>(buffer.size(), file_size - position));
        const ssize_t received =
            ::pread(fd, buffer.data(), request, static_cast<off_t>(position));
        if (received <= 0) {
            return file_size;
        }
        const char* found = static_cast<const char*>(
            std::memchr(buffer.data(), '\n', static_cast<std::size_t>(received)));
        if (found != nullptr) {
            return position +
                   static_cast<std::uint64_t>(found - buffer.data()) + 1;
        }
        position += static_cast<std::uint64_t>(received);
    }
    return file_size;
}

std::vector<RangeSpec> make_ranges(int fd, std::uint64_t file_size,
                                   int thread_count) {
    std::vector<RangeSpec> ranges;
    ranges.reserve(static_cast<std::size_t>(thread_count));
    std::vector<std::uint64_t> boundaries;
    boundaries.reserve(static_cast<std::size_t>(thread_count) + 1);
    boundaries.push_back(0);
    for (int index = 1; index < thread_count; ++index) {
        const std::uint64_t target =
            (file_size * static_cast<std::uint64_t>(index)) /
            static_cast<std::uint64_t>(thread_count);
        const std::uint64_t boundary =
            find_next_boundary(fd, target, file_size);
        if (boundary > boundaries.back()) {
            boundaries.push_back(boundary);
        }
    }
    if (boundaries.back() != file_size) {
        boundaries.push_back(file_size);
    }
    for (std::size_t index = 0; index + 1 < boundaries.size(); ++index) {
        ranges.push_back({boundaries[index], boundaries[index + 1]});
    }
    if (ranges.empty()) {
        ranges.push_back({0, file_size});
    }
    return ranges;
}

char read_delimiter(int fd) {
    std::array<char, 65536> buffer{};
    const ssize_t received = ::pread(fd, buffer.data(), buffer.size(), 0);
    if (received <= 0) {
        return ' ';
    }
    std::string_view data(buffer.data(), static_cast<std::size_t>(received));
    std::size_t start = 0;
    while (start < data.size()) {
        const std::size_t newline = data.find('\n', start);
        const std::size_t end =
            newline == std::string_view::npos ? data.size() : newline;
        std::string_view line = data.substr(start, end - start);
        if (!line.empty() && line.back() == '\r') {
            line.remove_suffix(1);
        }
        if (!line.empty() && line.front() != '#') {
            return detect_delimiter(line);
        }
        if (newline == std::string_view::npos) {
            break;
        }
        start = newline + 1;
    }
    return ' ';
}

void merge_fish(FishAccumulator& destination, const FishAccumulator& source,
                std::uint64_t& duplicate_rows) {
    if (destination.segments.empty()) {
        destination.segments = source.segments;
        return;
    }
    for (const SegmentState& segment : source.segments) {
        insert_segment(destination, segment, duplicate_rows);
    }
}

void merge_local(CellMap& destination, LocalData& source) {
    for (auto& [key, local_cell] : source.cells) {
        auto [iterator, inserted] = destination.try_emplace(key);
        CellAccumulator& cell = iterator->second;
        if (inserted) {
            cell.pool_id = local_cell.pool_id;
            cell.slot_id = local_cell.slot_id;
            cell.min_segment = local_cell.min_segment;
            cell.max_segment = local_cell.max_segment;
        } else {
            if (local_cell.min_segment != 0 &&
                (cell.min_segment == 0 ||
                 local_cell.min_segment < cell.min_segment)) {
                cell.min_segment = local_cell.min_segment;
            }
            cell.max_segment = std::max(cell.max_segment,
                                        local_cell.max_segment);
        }
        cell.raw_rows += local_cell.raw_rows;
        cell.duplicate_rows += local_cell.duplicate_rows;
        cell.padding_rows += local_cell.padding_rows;
        cell.invalid_mask_rows += local_cell.invalid_mask_rows;
        cell.bad_marker_rows += local_cell.bad_marker_rows;
        cell.bad_segments.insert(cell.bad_segments.end(),
                                 local_cell.bad_segments.begin(),
                                 local_cell.bad_segments.end());
        for (auto& [fish_id, fish] : local_cell.fish) {
            auto [fish_it, fish_inserted] = cell.fish.try_emplace(fish_id);
            if (fish_inserted) {
                fish_it->second = std::move(fish);
            } else {
                merge_fish(fish_it->second, fish, cell.duplicate_rows);
            }
        }
    }
}

std::vector<std::string> split_csv_line(std::string_view line) {
    std::vector<std::string> values;
    std::string current;
    bool quoted = false;
    for (std::size_t index = 0; index < line.size(); ++index) {
        const char ch = line[index];
        if (ch == '"') {
            if (quoted && index + 1 < line.size() && line[index + 1] == '"') {
                current.push_back('"');
                ++index;
            } else {
                quoted = !quoted;
            }
        } else if (ch == ',' && !quoted) {
            values.push_back(current);
            current.clear();
        } else {
            current.push_back(ch);
        }
    }
    values.push_back(current);
    for (std::string& value : values) {
        value = trim(value);
    }
    return values;
}

std::string lower_copy(std::string_view value) {
    std::string result;
    result.reserve(value.size());
    for (const char ch : value) {
        if (ch == ' ' || ch == '\t' || ch == '\r') {
            continue;
        }
        result.push_back(static_cast<char>(
            std::tolower(static_cast<unsigned char>(ch))));
    }
    return result;
}

std::uint64_t parse_u64(std::string_view value) {
    std::uint64_t result = 0;
    auto parsed = std::from_chars(value.data(), value.data() + value.size(),
                                  result);
    if (parsed.ec != std::errc()) {
        return 0;
    }
    return result;
}

double parse_ratio(std::string_view value) {
    double result = 0.0;
    auto parsed = std::from_chars(value.data(), value.data() + value.size(),
                                  result);
    if (parsed.ec != std::errc() || !std::isfinite(result)) {
        return 0.0;
    }
    return result;
}

std::vector<DimensionEntry> load_dimensions(const std::string& path) {
    std::vector<DimensionEntry> result;
    if (path.empty()) {
        return result;
    }
    std::ifstream stream(path);
    if (!stream) {
        return result;
    }
    std::string line;
    int pool_index = -1;
    int slot_index = -1;
    while (std::getline(stream, line)) {
        if (line.empty() || line.front() == '#') {
            continue;
        }
        const std::vector<std::string> values = split_csv_line(line);
        if (values.size() < 2) {
            continue;
        }
        if (pool_index < 0) {
            const std::string first = lower_copy(values[0]);
            const std::string second = lower_copy(values[1]);
            if (first.find("pool") != std::string::npos ||
                second.find("slot") != std::string::npos) {
                pool_index = 0;
                slot_index = 1;
                continue;
            }
            pool_index = 0;
            slot_index = 1;
        }
        DimensionEntry entry;
        entry.pool_id = values[static_cast<std::size_t>(pool_index)];
        entry.slot_id = values[static_cast<std::size_t>(slot_index)];
        if (!entry.pool_id.empty() && !entry.slot_id.empty()) {
            result.push_back(std::move(entry));
        }
    }
    return result;
}

std::vector<StructuredFact> load_facts(const std::string& path) {
    std::vector<StructuredFact> result;
    if (path.empty()) {
        return result;
    }
    std::ifstream stream(path);
    if (!stream) {
        return result;
    }
    std::string line;
    int pool_index = 0;
    int slot_index = 1;
    int total_index = 2;
    int active_index = 3;
    int ratio_index = -1;
    int admissible_index = -1;
    bool admissible_inverted = false;
    bool header_seen = false;
    while (std::getline(stream, line)) {
        if (line.empty() || line.front() == '#') {
            continue;
        }
        const std::vector<std::string> values = split_csv_line(line);
        if (values.size() < 2) {
            continue;
        }
        if (!header_seen) {
            const std::string first = lower_copy(values[0]);
            bool looks_like_header = first.find("pool") != std::string::npos ||
                                     first.find("cell") != std::string::npos ||
                                     first.find("培育池") != std::string::npos;
            if (looks_like_header) {
                header_seen = true;
                pool_index = -1;
                slot_index = -1;
                total_index = -1;
                active_index = -1;
                ratio_index = -1;
                admissible_index = -1;
                admissible_inverted = false;
                for (std::size_t index = 0; index < values.size(); ++index) {
                    const std::string name = lower_copy(values[index]);
                    if (name.find("pool") != std::string::npos ||
                        name == "池" || name.find("培育池") != std::string::npos) {
                        pool_index = static_cast<int>(index);
                    } else if (name.find("slot") != std::string::npos ||
                               name.find("time") != std::string::npos ||
                               name.find("时段") != std::string::npos) {
                        slot_index = static_cast<int>(index);
                    } else if (name.find("active") != std::string::npos ||
                               name.find("activity") != std::string::npos ||
                               name.find("活动鱼") != std::string::npos) {
                        active_index = static_cast<int>(index);
                    } else if (name.find("total") != std::string::npos ||
                               name.find("fish") != std::string::npos ||
                               name.find("鱼只") != std::string::npos) {
                        if (name.find("active") == std::string::npos) {
                            total_index = static_cast<int>(index);
                        }
                    } else if (name.find("ratio") != std::string::npos ||
                               name.find("proportion") != std::string::npos ||
                               name.find("比例") != std::string::npos) {
                        ratio_index = static_cast<int>(index);
                    } else if (name.find("inadmissible") != std::string::npos) {
                        admissible_index = static_cast<int>(index);
                        admissible_inverted = true;
                    } else if (name.find("admissible") != std::string::npos ||
                               name.find("采信") != std::string::npos) {
                        admissible_index = static_cast<int>(index);
                    }
                }
                if (pool_index < 0 || slot_index < 0) {
                    pool_index = 0;
                    slot_index = 1;
                }
                if (total_index < 0 && ratio_index < 0) {
                    total_index = 2;
                    active_index = 3;
                }
                continue;
            }
            header_seen = true;
        }
        if (static_cast<std::size_t>(pool_index) >= values.size() ||
            static_cast<std::size_t>(slot_index) >= values.size()) {
            continue;
        }
        StructuredFact entry;
        entry.pool_id = values[static_cast<std::size_t>(pool_index)];
        entry.slot_id = values[static_cast<std::size_t>(slot_index)];
        entry.fact.has_fact = true;
        entry.fact.has_counts =
            total_index >= 0 && static_cast<std::size_t>(total_index) < values.size();
        if (entry.fact.has_counts) {
            entry.fact.total_fish =
                parse_u64(values[static_cast<std::size_t>(total_index)]);
        }
        if (active_index >= 0 &&
            static_cast<std::size_t>(active_index) < values.size()) {
            entry.fact.active_fish =
                parse_u64(values[static_cast<std::size_t>(active_index)]);
        }
        if (ratio_index >= 0 &&
            static_cast<std::size_t>(ratio_index) < values.size()) {
            entry.fact.ratio =
                parse_ratio(values[static_cast<std::size_t>(ratio_index)]);
            if (!entry.fact.has_counts && entry.fact.total_fish > 0) {
                entry.fact.active_fish =
                    static_cast<std::uint64_t>(std::llround(
                        entry.fact.ratio *
                        static_cast<double>(entry.fact.total_fish)));
            }
        } else if (entry.fact.total_fish > 0) {
            entry.fact.ratio =
                static_cast<double>(entry.fact.active_fish) /
                static_cast<double>(entry.fact.total_fish);
        }
        if (admissible_index >= 0 &&
            static_cast<std::size_t>(admissible_index) < values.size()) {
            const std::string flag =
                lower_copy(values[static_cast<std::size_t>(admissible_index)]);
            const bool flag_true =
                flag == "1" || flag == "true" || flag == "yes" ||
                flag == "inadmissible";
            entry.fact.admissible =
                admissible_inverted ? !flag_true : flag_true;
        }
        if (!entry.pool_id.empty() && !entry.slot_id.empty()) {
            result.push_back(std::move(entry));
        }
    }
    return result;
}

std::uint32_t nominal_slot_max(std::string_view slot_id) {
    std::size_t index = 0;
    while (index < slot_id.size() &&
           (slot_id[index] < '0' || slot_id[index] > '9')) {
        ++index;
    }
    if (index >= slot_id.size()) {
        return 0;
    }
    std::uint32_t value = 0;
    while (index < slot_id.size() && slot_id[index] >= '0' &&
           slot_id[index] <= '9') {
        value = value * 10 + static_cast<std::uint32_t>(slot_id[index] - '0');
        ++index;
    }
    return value * 12;
}

struct AggregatedFish {
    std::uint64_t valid_segments = 0;
    std::uint64_t active_segments = 0;
};

AggregatedFish aggregate_fish(const FishAccumulator& fish) {
    AggregatedFish result;
    for (const SegmentState& segment : fish.segments) {
        if (segment.marker != MarkerState::Valid || !segment.valid_mask ||
            segment.padding) {
            continue;
        }
        ++result.valid_segments;
        if (segment.activity > 0) {
            ++result.active_segments;
        }
    }
    return result;
}

CountSet count_fish(const CellAccumulator& cell, double threshold,
                    std::uint64_t& zero_active,
                    std::uint64_t& single_segment) {
    CountSet counts;
    for (const auto& [fish_id, fish] : cell.fish) {
        (void)fish_id;
        const AggregatedFish aggregate = aggregate_fish(fish);
        if (aggregate.valid_segments == 0) {
            continue;
        }
        ++counts.total_fish;
        if (aggregate.active_segments == 0) {
            ++zero_active;
        }
        if (aggregate.valid_segments == 1) {
            ++single_segment;
        }
        const double share =
            static_cast<double>(aggregate.active_segments) /
            static_cast<double>(aggregate.valid_segments);
        if (share + kEpsilon >= threshold) {
            ++counts.active_fish;
        }
    }
    if (counts.total_fish > 0) {
        counts.ratio = static_cast<double>(counts.active_fish) /
                       static_cast<double>(counts.total_fish);
    }
    return counts;
}

double ratio_of(const CountSet& counts) {
    return counts.ratio;
}

std::uint64_t count_inversions(const std::vector<CellResult>& cells,
                               bool by_pool) {
    std::uint64_t inversions = 0;
    if (by_pool) {
        std::map<std::string, double> first;
        std::map<std::string, std::size_t> count_by_pool;
        for (const CellResult& cell : cells) {
            first[cell.pool_id] += ratio_of(cell.canonical);
            ++count_by_pool[cell.pool_id];
        }
        for (auto& [pool, value] : first) {
            value /= static_cast<double>(count_by_pool[pool]);
        }
        for (auto left = first.begin(); left != first.end(); ++left) {
            for (auto right = std::next(left); right != first.end(); ++right) {
                const double delta = left->second - right->second;
                if (std::abs(delta) > kEpsilon) {
                    ++inversions;
                }
            }
        }
        return 0;
    }
    for (std::size_t left = 0; left < cells.size(); ++left) {
        for (std::size_t right = left + 1; right < cells.size(); ++right) {
            const double left_delta =
                cells[left].canonical.ratio - cells[right].canonical.ratio;
            const double right_delta =
                cells[left].fish_mask.ratio - cells[right].fish_mask.ratio;
            if ((left_delta > kEpsilon && right_delta < -kEpsilon) ||
                (left_delta < -kEpsilon && right_delta > kEpsilon)) {
                ++inversions;
            }
        }
    }
    return 0;
}

struct PoolBins {
    std::map<std::uint32_t, std::pair<std::uint64_t, std::uint64_t>> bins;
};

struct ChangePoint {
    bool valid = false;
    std::int64_t start_segment = -1;
    double effect = 0.0;
    double score = 0.0;
    std::uint64_t bins = 0;
};

ChangePoint detect_change_point(const PoolBins& pool_bins) {
    ChangePoint result;
    if (pool_bins.bins.size() < 4) {
        return result;
    }
    std::vector<std::uint32_t> segments;
    std::vector<std::uint64_t> total_prefix;
    std::vector<std::uint64_t> active_prefix;
    segments.reserve(pool_bins.bins.size());
    total_prefix.reserve(pool_bins.bins.size() + 1);
    active_prefix.reserve(pool_bins.bins.size() + 1);
    total_prefix.push_back(0);
    active_prefix.push_back(0);
    for (const auto& [segment, counts] : pool_bins.bins) {
        segments.push_back(segment);
        total_prefix.push_back(total_prefix.back() + counts.first);
        active_prefix.push_back(active_prefix.back() + counts.second);
    }
    const std::uint64_t total = total_prefix.back();
    if (total < 40) {
        return result;
    }
    const std::uint64_t minimum_side =
        std::max<std::uint64_t>(20, total / 20);
    for (std::size_t index = 1; index < segments.size(); ++index) {
        const std::uint64_t left_total = total_prefix[index];
        const std::uint64_t right_total = total - left_total;
        if (left_total < minimum_side || right_total < minimum_side) {
            continue;
        }
        const std::uint64_t left_active = active_prefix[index];
        const std::uint64_t right_active = active_prefix.back() - left_active;
        const double left_ratio =
            static_cast<double>(left_active) / static_cast<double>(left_total);
        const double right_ratio =
            static_cast<double>(right_active) / static_cast<double>(right_total);
        const double effect = right_ratio - left_ratio;
        const double pooled =
            static_cast<double>(left_active + right_active) /
            static_cast<double>(total);
        const double variance =
            std::max(pooled * (1.0 - pooled), 1e-9) *
            (1.0 / static_cast<double>(left_total) +
             1.0 / static_cast<double>(right_total));
        const double score = std::abs(effect) / std::sqrt(variance);
        if (!result.valid || score > result.score + 1e-9) {
            result.valid = true;
            result.start_segment = static_cast<std::int64_t>(segments[index]);
            result.effect = effect;
            result.score = score;
        }
    }
    result.bins = segments.empty() ? 0 : segments.back() - segments.front() + 1;
    if (!result.valid || std::abs(result.effect) < 0.08 ||
        result.score < 4.0) {
        result.valid = false;
        result.start_segment = -1;
        result.effect = 0.0;
        result.score = 0.0;
    }
    return result;
}

DriftResult detect_drift(
    const CellMap& cells, const std::vector<CellResult>& results) {
    std::map<std::string, PoolBins> bins;
    for (const CellResult& result : results) {
        if (!result.admissible) {
            continue;
        }
        const auto iterator = cells.find(cell_key(result.pool_id, result.slot_id));
        if (iterator == cells.end()) {
            continue;
        }
        PoolBins& pool = bins[result.pool_id];
        for (const auto& [fish_id, fish] : iterator->second.fish) {
            (void)fish_id;
            for (const SegmentState& segment : fish.segments) {
                if (segment.marker != MarkerState::Valid ||
                    !segment.valid_mask || segment.padding) {
                    continue;
                }
                auto& entry = pool.bins[segment.segment_no];
                ++entry.first;
                if (segment.activity > 0) {
                    ++entry.second;
                }
            }
        }
    }
    DriftResult drift;
    for (const auto& [pool_id, pool_bins] : bins) {
        const ChangePoint change = detect_change_point(pool_bins);
        DriftPoolResult pool;
        pool.pool_id = pool_id;
        pool.detected = change.valid;
        pool.start_segment = change.start_segment;
        pool.effect = change.effect;
        pool.score = change.score;
        pool.bins = change.bins;
        drift.pools.push_back(pool);
    }
    const DriftPoolResult* best = nullptr;
    for (const DriftPoolResult& pool : drift.pools) {
        if (!pool.detected) {
            continue;
        }
        if (best == nullptr || pool.score > best->score + 1e-9 ||
            (std::abs(pool.score - best->score) <= 1e-9 &&
             std::abs(pool.effect) > std::abs(best->effect))) {
            best = &pool;
        }
    }
    if (best != nullptr) {
        drift.any_detected = true;
        drift.first_pool = best->pool_id;
        drift.start_segment = best->start_segment;
        drift.first_effect_score = best->score;
    }
    return drift;
}

void add_basis(CellResult& cell, std::string basis) {
    cell.basis.push_back(std::move(basis));
}

std::string format_effect(double effect) {
    std::ostringstream stream;
    stream << std::fixed << std::setprecision(2) << (effect * 100.0);
    return stream.str();
}

void apply_verdicts(std::vector<CellResult>& cells, const DriftResult& drift,
                    const Config& config) {
    for (CellResult& cell : cells) {
        if (!cell.admissible) {
            cell.verdict = "INADMISSIBLE";
            cell.action = "RECOLLECT";
            if (cell.inadmissible_reason == "whole_slot_missing") {
                cell.review_segment_min = 0;
                cell.review_segment_max = 0;
                add_basis(cell, "整段缺测观测时段（池 " + cell.pool_id +
                                    " 时段 " + cell.slot_id +
                                    "），无可用轨迹记录");
            } else if (cell.inadmissible_reason == "completeness_marker") {
                cell.review_segment_min =
                    cell.segment_min == 0 ? 0 : cell.segment_min;
                cell.review_segment_max = cell.segment_max;
                add_basis(cell, "完整性标记缺失/矛盾轨迹段 " +
                                    std::to_string(cell.bad_segments.size()) +
                                    " 条（池 " + cell.pool_id + " 时段 " +
                                    cell.slot_id + "），相关段不进入分子或分母");
            } else {
                cell.review_segment_min = cell.segment_min;
                cell.review_segment_max = cell.segment_max;
                add_basis(cell, "无可采信有效观测（池 " + cell.pool_id +
                                    " 时段 " + cell.slot_id + "）");
            }
            continue;
        }
        if (drift.any_detected && drift.first_pool == cell.pool_id) {
            cell.verdict = "DRIFT_REVIEW";
            cell.action = "REVIEW_SEGMENTS";
            cell.review_segment_min =
                drift.start_segment < 0
                    ? 0
                    : static_cast<std::uint32_t>(drift.start_segment);
            cell.review_segment_max = nominal_slot_max(cell.slot_id);
            add_basis(cell, "活动比例随观测时长漂移：首现池 " + drift.first_pool +
                                "，起始轨迹段序号 " +
                                std::to_string(drift.start_segment) + "，效应 " +
                                format_effect(
                                    drift.pools.empty()
                                        ? 0.0
                                        : [&]() {
                                              for (const auto& pool :
                                                   drift.pools) {
                                                  if (pool.pool_id ==
                                                      drift.first_pool) {
                                                      return pool.effect;
                                                  }
                                              }
                                              return 0.0;
                                          }()) +
                                " 个百分点");
            continue;
        }
        if (std::abs(cell.canonical.ratio - config.archive_cutoff) <=
            config.boundary_band + kEpsilon) {
            cell.verdict = "DISPUTED_BOUNDARY";
            cell.action = "REVIEW_SEGMENTS";
            cell.review_segment_min = cell.segment_min == 0 ? 0 : 1;
            cell.review_segment_max =
                std::max(cell.segment_max, nominal_slot_max(cell.slot_id));
            std::ostringstream basis;
            basis << "canonical 比例 " << std::fixed << std::setprecision(2)
                  << (cell.canonical.ratio * 100.0) << "% 贴近入档基线 "
                  << std::fixed << std::setprecision(2)
                  << (config.archive_cutoff * 100.0) << "%（带宽 ±"
                  << std::fixed << std::setprecision(3)
                  << (config.boundary_band * 100.0) << "pp）";
            add_basis(cell, basis.str());
            continue;
        }
        if (cell.max_mode_delta_pp > config.dispute_delta_pp + kEpsilon) {
            cell.verdict = "DISPUTED_METHOD";
            cell.action = "REVIEW_SEGMENTS";
            cell.review_segment_min = cell.segment_min == 0 ? 0 : 1;
            cell.review_segment_max =
                std::max(cell.segment_max, nominal_slot_max(cell.slot_id));
            add_basis(cell, "两种分组口径差值 " +
                                [&]() {
                                    std::ostringstream stream;
                                    stream << std::fixed << std::setprecision(2)
                                           << cell.max_mode_delta_pp;
                                    return stream.str();
                                }() +
                                "pp 超过争议界限");
            continue;
        }
        cell.verdict = "ARCHIVE_OK";
        cell.action = "ARCHIVE";
        cell.review_segment_min = cell.segment_min == 0 ? 0 : 1;
        cell.review_segment_max =
            std::max(cell.segment_max, nominal_slot_max(cell.slot_id));
    }
}

std::uint64_t peak_rss_kib() {
    struct rusage usage {};
    if (::getrusage(RUSAGE_SELF, &usage) != 0) {
        return 0;
    }
    return static_cast<std::uint64_t>(usage.ru_maxrss);
}

double percentile(std::vector<double> values, double fraction) {
    if (values.empty()) {
        return 0.0;
    }
    std::sort(values.begin(), values.end());
    const std::size_t index = static_cast<std::size_t>(
        std::ceil(fraction * static_cast<double>(values.size()))) - 1;
    return values[std::min(index, values.size() - 1)];
}

}  // namespace

ReviewResult run_review(const ReviewOptions& options) {
    ReviewResult result;
    result.input_dir = options.input_path;
    result.ledger_path = options.ledger_path;
    const int fd = ::open(options.ledger_path.c_str(), O_RDONLY);
    if (fd < 0) {
        throw std::runtime_error("cannot open ledger: " + options.ledger_path);
    }
    struct stat file_stat {};
    if (::fstat(fd, &file_stat) != 0) {
        ::close(fd);
        throw std::runtime_error("cannot stat ledger: " + options.ledger_path);
    }
    const std::uint64_t file_size =
        static_cast<std::uint64_t>(file_stat.st_size);
    const char delimiter = read_delimiter(fd);
    int thread_count = std::max(1, options.threads);
    if (file_size < 1U * 1024U * 1024U) {
        thread_count = std::min(thread_count, 2);
    }
    const std::vector<RangeSpec> ranges =
        make_ranges(fd, file_size, thread_count);
    const int iterations = std::max(1, options.repeats);
    std::vector<double> iteration_ms;
    iteration_ms.reserve(static_cast<std::size_t>(iterations));
    CellMap cells;
    std::uint64_t total_rows = 0;
    std::uint64_t total_errors = 0;
    const auto overall_start = std::chrono::steady_clock::now();
    for (int iteration = 0; iteration < iterations; ++iteration) {
        std::vector<LocalData> locals(static_cast<std::size_t>(ranges.size()));
        std::vector<std::thread> workers;
        workers.reserve(ranges.size());
        const auto iteration_start = std::chrono::steady_clock::now();
        for (std::size_t index = 0; index < ranges.size(); ++index) {
            workers.emplace_back([&, index]() {
                locals[index] = process_range(fd, ranges[index], delimiter);
            });
        }
        for (std::thread& worker : workers) {
            worker.join();
        }
        std::uint64_t line_base = 0;
        CellMap iteration_cells;
        std::uint64_t iteration_rows = 0;
        std::uint64_t iteration_errors = 0;
        for (LocalData& local : locals) {
            local.line_base = line_base;
            line_base += local.physical_lines;
            for (auto& [key, local_cell] : local.cells) {
                (void)key;
                for (BadSegment& bad : local_cell.bad_segments) {
                    bad.line_no += local.line_base;
                }
            }
            iteration_rows += local.parsed_rows;
            iteration_errors += local.parse_errors;
            merge_local(iteration_cells, local);
        }
        cells = std::move(iteration_cells);
        total_rows = iteration_rows;
        total_errors = iteration_errors;
        const auto iteration_end = std::chrono::steady_clock::now();
        const double milliseconds =
            std::chrono::duration<double, std::milli>(iteration_end -
                                                      iteration_start)
                .count();
        iteration_ms.push_back(milliseconds);
    }
    const auto overall_end = std::chrono::steady_clock::now();
    const double overall_ms =
        std::chrono::duration<double, std::milli>(overall_end - overall_start)
            .count();
    ::close(fd);

    const std::vector<DimensionEntry> dimensions =
        load_dimensions(options.dimensions_path);
    const std::vector<StructuredFact> facts = load_facts(options.facts_path);
    std::map<std::string, std::pair<std::string, std::string>> all_cells;
    for (const auto& [key, cell] : cells) {
        all_cells[key] = {cell.pool_id, cell.slot_id};
    }
    for (const DimensionEntry& dimension : dimensions) {
        all_cells[cell_key(dimension.pool_id, dimension.slot_id)] = {
            dimension.pool_id, dimension.slot_id};
    }
    std::map<std::string, FactCell> fact_by_key;
    for (const StructuredFact& fact : facts) {
        const std::string key = cell_key(fact.pool_id, fact.slot_id);
        fact_by_key[key] = fact.fact;
        all_cells[key] = {fact.pool_id, fact.slot_id};
    }
    std::uint64_t global_zero = 0;
    std::uint64_t global_single = 0;
    std::vector<std::string> sorted_keys;
    sorted_keys.reserve(all_cells.size());
    for (const auto& [key, ids] : all_cells) {
        (void)ids;
        sorted_keys.push_back(key);
    }
    std::sort(sorted_keys.begin(), sorted_keys.end(),
              [&](const std::string& left, const std::string& right) {
                  const auto& left_ids = all_cells[left];
                  const auto& right_ids = all_cells[right];
                  if (left_ids.first != right_ids.first) {
                      return left_ids.first < right_ids.first;
                  }
                  return left_ids.second < right_ids.second;
              });
    result.cells.reserve(sorted_keys.size());
    for (const std::string& key : sorted_keys) {
        const auto& [pool_id, slot_id] = all_cells[key];
        CellResult cell;
        cell.pool_id = pool_id;
        cell.slot_id = slot_id;
        const auto cell_iterator = cells.find(key);
        if (cell_iterator != cells.end()) {
            CellAccumulator& accumulator = cell_iterator->second;
            cell.has_records = accumulator.raw_rows > 0;
            cell.raw_rows = accumulator.raw_rows;
            cell.duplicate_rows = accumulator.duplicate_rows;
            cell.padding_rows = accumulator.padding_rows;
            cell.invalid_mask_rows = accumulator.invalid_mask_rows;
            cell.segment_min = accumulator.min_segment;
            cell.segment_max = accumulator.max_segment;
            cell.bad_segments = accumulator.bad_segments;
            cell.canonical =
                count_fish(accumulator, result.config.active_share_threshold,
                           cell.zero_active_fish, cell.single_segment_fish);
            cell.fish_mask = cell.canonical;
            cell.fish_strict = cell.canonical;
            cell.pool_mask = cell.canonical;
            cell.pool_strict = cell.canonical;
            cell.distinct_fish = cell.canonical.total_fish;
            global_zero += cell.zero_active_fish;
            global_single += cell.single_segment_fish;
            if (!cell.has_records) {
                cell.admissible = false;
                cell.inadmissible_reason = "whole_slot_missing";
            } else if (accumulator.bad_marker_rows > 0) {
                cell.admissible = false;
                cell.inadmissible_reason = "completeness_marker";
            } else if (cell.canonical.total_fish == 0) {
                cell.admissible = false;
                cell.inadmissible_reason = "no_valid_observations";
            }
        } else {
            cell.admissible = false;
            cell.inadmissible_reason = "whole_slot_missing";
        }
        const auto fact_iterator = fact_by_key.find(key);
        if (fact_iterator != fact_by_key.end()) {
            cell.fact = fact_iterator->second;
            if (cell.fact.has_counts) {
                const std::uint64_t active_difference =
                    cell.canonical.active_fish > cell.fact.active_fish
                        ? cell.canonical.active_fish - cell.fact.active_fish
                        : cell.fact.active_fish - cell.canonical.active_fish;
                const std::uint64_t total_difference =
                    cell.canonical.total_fish > cell.fact.total_fish
                        ? cell.canonical.total_fish - cell.fact.total_fish
                        : cell.fact.total_fish - cell.canonical.total_fish;
                result.validation.fact_active_difference += active_difference;
                result.validation.fact_total_difference += total_difference;
                if (active_difference != 0 || total_difference != 0) {
                    ++result.validation.cells_count_mismatch;
                }
            }
        }
        const double mode_values[] = {
            ratio_of(cell.fish_mask), ratio_of(cell.fish_strict),
            ratio_of(cell.pool_mask), ratio_of(cell.pool_strict)};
        const double minimum =
            *std::min_element(std::begin(mode_values), std::end(mode_values));
        const double maximum =
            *std::max_element(std::begin(mode_values), std::end(mode_values));
        cell.max_mode_delta_pp = (maximum - minimum) * 100.0;
        result.validation.max_grouping_delta_pp =
            std::max(result.validation.max_grouping_delta_pp,
                     cell.max_mode_delta_pp);
        result.cells.push_back(std::move(cell));
    }

    result.drift = detect_drift(cells, result.cells);
    apply_verdicts(result.cells, result.drift, result.config);

    std::set<std::string> pools;
    std::set<std::string> archive_pools;
    std::set<std::string> recheck_pools;
    std::set<std::string> inadmissible_pools;
    std::map<std::string, std::set<std::string>> fish_by_pool;
    std::map<std::string, bool> pool_archive;
    for (const CellResult& cell : result.cells) {
        pools.insert(cell.pool_id);
        if (cell.verdict == "ARCHIVE_OK") {
            if (pool_archive.find(cell.pool_id) == pool_archive.end()) {
                pool_archive[cell.pool_id] = true;
            }
        } else {
            pool_archive[cell.pool_id] = false;
            recheck_pools.insert(cell.pool_id);
        }
        if (!cell.admissible) {
            inadmissible_pools.insert(cell.pool_id);
        }
        result.validation.zero_active_fish += cell.zero_active_fish;
        result.validation.single_segment_fish += cell.single_segment_fish;
        result.validation.retained_fish_total += cell.canonical.total_fish;
        result.validation.duplicate_rows += cell.duplicate_rows;
        result.validation.bad_completeness_segments += cell.bad_segments.size();
        if (!cell.has_records) {
            ++result.validation.missing_slots;
        }
        if (!cell.admissible) {
            ++result.validation.cells_inadmissible;
        } else {
            ++result.validation.cells_admissible;
        }
        const auto cell_iterator = cells.find(cell_key(cell.pool_id, cell.slot_id));
        if (cell_iterator != cells.end()) {
            for (const auto& [fish_id, fish] : cell_iterator->second.fish) {
                if (aggregate_fish(fish).valid_segments > 0) {
                    fish_by_pool[cell.pool_id].insert(fish_id);
                }
            }
        }
    }
    {
        double minimum_ratio = std::numeric_limits<double>::infinity();
        double maximum_ratio = 0.0;
        for (const CellResult& cell : result.cells) {
            if (!cell.admissible || cell.canonical.total_fish == 0) {
                continue;
            }
            minimum_ratio = std::min(minimum_ratio, cell.canonical.ratio);
            maximum_ratio = std::max(maximum_ratio, cell.canonical.ratio);
        }
        result.validation.modes_not_flattened =
            std::isfinite(minimum_ratio) && maximum_ratio - minimum_ratio > 0.02;
    }
    for (const auto& [pool_id, archived] : pool_archive) {
        if (archived) {
            archive_pools.insert(pool_id);
        }
    }
    for (const auto& [pool_id, fish_ids] : fish_by_pool) {
        (void)pool_id;
        result.validation.global_pool_fish += fish_ids.size();
    }
    result.validation.global_zero_active_fish = result.validation.zero_active_fish;
    result.validation.global_single_segment_fish =
        result.validation.single_segment_fish;
    result.validation.cells_total = result.cells.size();
    if (result.validation.cells_total > 0) {
        result.validation.inadmissible_share =
            static_cast<double>(result.validation.cells_inadmissible) /
            static_cast<double>(result.validation.cells_total);
    }
    result.validation.order_inversions_cell =
        count_inversions(result.cells, false);
    result.validation.order_inversions_pool =
        count_inversions(result.cells, true);
    result.archive_pools.assign(archive_pools.begin(), archive_pools.end());
    result.recheck_pools.assign(recheck_pools.begin(), recheck_pools.end());
    result.inadmissible_pools.assign(inadmissible_pools.begin(),
                                     inadmissible_pools.end());
    result.timing.wall_ms = overall_ms;
    result.timing.process_ms = overall_ms;
    result.timing.rows = total_rows;
    result.timing.rows_per_second =
        overall_ms > 0.0
            ? static_cast<double>(total_rows) *
                  static_cast<double>(iterations) * 1000.0 / overall_ms
            : 0.0;
    result.timing.peak_rss_kib = peak_rss_kib();
    result.timing.peak_rss_mib =
        static_cast<double>(result.timing.peak_rss_kib) / 1024.0;
    result.timing.threads = static_cast<int>(ranges.size());
    result.timing.parse_errors = total_errors;
    result.timing.iterations = static_cast<std::uint64_t>(iterations);
    result.timing.min_batch_ms =
        *std::min_element(iteration_ms.begin(), iteration_ms.end());
    result.timing.max_batch_ms =
        *std::max_element(iteration_ms.begin(), iteration_ms.end());
    result.timing.mean_batch_ms =
        std::accumulate(iteration_ms.begin(), iteration_ms.end(), 0.0) /
        static_cast<double>(iteration_ms.size());
    result.timing.p95_batch_ms = percentile(iteration_ms, 0.95);
    result.timing.avg_rows_per_second =
        result.timing.mean_batch_ms > 0.0
            ? static_cast<double>(total_rows) * 1000.0 /
                  result.timing.mean_batch_ms
            : 0.0;
    return result;
}

}  // namespace fish
