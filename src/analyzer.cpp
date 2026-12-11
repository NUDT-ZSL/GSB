#include "embroidery/model.hpp"
#include "embroidery/util.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <unordered_map>

namespace embroidery {
namespace {

std::vector<Stitch> LoadStitches(const std::vector<std::string>& paths,
                                 uint64_t& input_record_count) {
    uint64_t planned_records = 0;
    for (const std::string& path : paths) {
        std::error_code error;
        uintmax_t file_size = std::filesystem::file_size(path, error);
        if (error) {
            throw ReviewError("FILE_OPEN_FAILED", "cannot stat record stream " + path + ": " + error.message());
        }
        if (file_size % kWireRecordSize != 0) {
            throw ReviewError("TRUNCATED_RECORD_STREAM",
                              path + " size " + std::to_string(file_size) +
                                  " is not a multiple of " + std::to_string(kWireRecordSize));
        }
        planned_records += static_cast<uint64_t>(file_size / kWireRecordSize);
    }

    std::vector<Stitch> stitches;
    stitches.reserve(static_cast<size_t>(planned_records));
    std::array<uint8_t, kWireRecordSize> wire{};

    for (const std::string& path : paths) {
        std::ifstream input(path, std::ios::binary);
        if (!input) {
            throw ReviewError("FILE_OPEN_FAILED", "cannot open record stream " + path);
        }
        while (input.read(reinterpret_cast<char*>(wire.data()),
                          static_cast<std::streamsize>(wire.size()))) {
            Stitch stitch;
            stitch.station_id = static_cast<int32_t>(LoadLittleEndian32(wire.data() + 0));
            stitch.color_id = LoadLittleEndian32(wire.data() + 4);
            stitch.stitch_index = LoadLittleEndian32(wire.data() + 8);
            stitch.x = static_cast<int32_t>(LoadLittleEndian32(wire.data() + 12));
            stitch.y = static_cast<int32_t>(LoadLittleEndian32(wire.data() + 16));
            stitch.scale_code = LoadLittleEndian16(wire.data() + 20);
            stitch.flags = LoadLittleEndian16(wire.data() + 22);
            stitch.timestamp = LoadLittleEndian64(wire.data() + 24);
            stitches.push_back(stitch);
            ++input_record_count;
        }
        if (input.gcount() != 0 || !input.eof()) {
            throw ReviewError("TRUNCATED_RECORD_STREAM", "short fixed-width record in " + path);
        }
    }
    return stitches;
}

bool CompareStitchOrder(const Stitch& left, const Stitch& right) {
    if (left.station_id != right.station_id) return left.station_id < right.station_id;
    if (left.stitch_index != right.stitch_index) return left.stitch_index < right.stitch_index;
    if (left.color_id != right.color_id) return left.color_id < right.color_id;
    if (left.x != right.x) return left.x < right.x;
    if (left.y != right.y) return left.y < right.y;
    if (left.scale_code != right.scale_code) return left.scale_code < right.scale_code;
    if (left.flags != right.flags) return left.flags < right.flags;
    return left.timestamp < right.timestamp;
}

bool SameStitchIdentity(const Stitch& left, const Stitch& right) {
    return left.station_id == right.station_id && left.stitch_index == right.stitch_index;
}

long double DistanceMillimeters(const Stitch& previous, const Stitch& current,
                                const ReviewConfig& config) {
    __int128 delta_x = static_cast<__int128>(current.x) - previous.x;
    __int128 delta_y = static_cast<__int128>(current.y) - previous.y;
    __int128 squared_ticks = delta_x * delta_x + delta_y * delta_y;
    long double raw_distance_ticks = sqrtl(static_cast<long double>(squared_ticks));
    return raw_distance_ticks * config.ScaleFactor(current.scale_code);
}

void AddDistance(CellStats& cell, long double distance) {
    long double adjusted = distance - cell.distance_compensation_mm;
    long double new_sum = cell.distance_sum_mm + adjusted;
    cell.distance_compensation_mm = (new_sum - cell.distance_sum_mm) - adjusted;
    cell.distance_sum_mm = new_sum;
    ++cell.distance_gap_count;
}

}  // namespace

AnalysisResult Analyze(const AnalyzeOptions& options) {
    uint64_t start_ns = NowNanoseconds();
    if (options.record_paths.empty()) {
        throw ReviewError("NO_RECORDS", "at least one --records path is required");
    }

    ReviewConfig config = LoadReviewConfig(options);
    BatchTotals totals;
    std::vector<Stitch> stitches = LoadStitches(options.record_paths, totals.input_records);

    std::sort(stitches.begin(), stitches.end(), CompareStitchOrder);

    size_t unique_count = 0;
    for (size_t index = 0; index < stitches.size(); ++index) {
        if (unique_count > 0 && SameStitchIdentity(stitches[unique_count - 1], stitches[index])) {
            ++totals.duplicate_records;
            continue;
        }
        if (unique_count != index) {
            stitches[unique_count] = stitches[index];
        }
        ++unique_count;
    }
    stitches.resize(unique_count);
    totals.unique_stitches = static_cast<uint64_t>(stitches.size());

    std::unordered_map<int32_t, size_t> station_index;
    std::unordered_map<uint32_t, size_t> color_index;
    station_index.reserve(config.stations.size() * 2 + 1);
    color_index.reserve(config.colors.size() * 2 + 1);
    for (size_t index = 0; index < config.stations.size(); ++index) {
        station_index.emplace(config.stations[index], index);
    }
    for (size_t index = 0; index < config.colors.size(); ++index) {
        color_index.emplace(config.colors[index], index);
    }

    const size_t color_count = config.colors.size();
    std::vector<CellStats> cells;
    cells.reserve(config.stations.size() * color_count);
    for (int32_t station_id : config.stations) {
        for (uint32_t color_id : config.colors) {
            CellStats cell;
            cell.station_id = station_id;
            cell.color_id = color_id;
            cells.push_back(cell);
        }
    }

    bool have_previous_stitch = false;
    Stitch previous_stitch{};
    bool have_previous_color = false;
    uint32_t previous_color = 0;

    for (const Stitch& stitch : stitches) {
        auto station_found = station_index.find(stitch.station_id);
        auto color_found = color_index.find(stitch.color_id);
        if (station_found == station_index.end() || color_found == color_index.end()) {
            throw ReviewError("ILLEGAL_IDENTIFIER",
                              "record uses unlisted station/color: station=" +
                                  std::to_string(stitch.station_id) + " color=" +
                                  std::to_string(stitch.color_id));
        }
        size_t cell_index = station_found->second * color_count + color_found->second;
        CellStats& cell = cells[cell_index];
        ++cell.stitch_count;

        const Boundary& boundary = config.boundary.ForStation(stitch.station_id);
        if (!boundary.Contains(stitch.x, stitch.y)) {
            ++cell.out_of_bounds_count;
            ++totals.out_of_bounds_stitches;
            cell.blocked = true;
        }

        if (!have_previous_stitch || previous_stitch.station_id != stitch.station_id) {
            have_previous_color = false;
        }
        if (!have_previous_color || previous_color != stitch.color_id) {
            ++cell.color_segment_count;
            ++totals.color_segments;
            previous_color = stitch.color_id;
            have_previous_color = true;
        }

        if (have_previous_stitch && previous_stitch.station_id == stitch.station_id &&
            previous_stitch.color_id == stitch.color_id) {
            AddDistance(cell, DistanceMillimeters(previous_stitch, stitch, config));
        }

        previous_stitch = stitch;
        have_previous_stitch = true;
    }
    totals.unique_stitches = static_cast<uint64_t>(stitches.size());

    BatchVerdict verdict;
    for (CellStats& cell : cells) {
        if (cell.distance_gap_count > 0) {
            cell.has_average_distance = true;
            cell.average_stitch_distance_mm =
                cell.distance_sum_mm / static_cast<long double>(cell.distance_gap_count);
            cell.average_status = "same_color_adjacent_gaps";
        } else if (cell.stitch_count == 0) {
            cell.average_status = "empty_unit";
        } else {
            cell.average_status = "single_point_runs_without_internal_gap";
        }
        if (cell.out_of_bounds_count > 0) {
            ReturnUnit unit;
            unit.station_id = cell.station_id;
            unit.color_id = cell.color_id;
            unit.stitch_count = cell.stitch_count;
            unit.out_of_bounds_count = cell.out_of_bounds_count;
            unit.color_segment_count = cell.color_segment_count;
            unit.distance_gap_count = cell.distance_gap_count;
            unit.average_stitch_distance_mm = cell.average_stitch_distance_mm;
            unit.average_status = cell.average_status;
            verdict.return_units.push_back(unit);
        }
        if (cell.stitch_count > 0) {
            ++totals.nonempty_unit_count;
        } else {
            ++totals.empty_unit_count;
        }
    }

    totals.unit_count = cells.size();
    if (!verdict.return_units.empty()) {
        verdict.decision_code = "RETURN_REQUIRED";
        verdict.decision = "return_for_reexport";
        verdict.reason_codes.push_back("OUT_OF_BOUNDS");
    }

    AnalysisResult result;
    result.batch_id = options.batch_id;
    result.config = std::move(config);
    result.cells = std::move(cells);
    result.totals = totals;
    result.verdict = std::move(verdict);
    result.elapsed_ns = NowNanoseconds() - start_ns;
    result.peak_rss_kib = ReadPeakRssKib();
    return result;
}

}  // namespace embroidery
