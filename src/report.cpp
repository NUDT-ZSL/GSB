#include "embroidery/report.hpp"
#include "embroidery/util.hpp"

#include <algorithm>
#include <iomanip>
#include <sstream>

namespace embroidery {
namespace {

std::string AverageJson(const CellStats& cell) {
    return cell.has_average_distance ? FormatLongDouble(cell.average_stitch_distance_mm)
                                     : std::string("null");
}

std::string AverageCsv(const CellStats& cell) {
    return cell.has_average_distance ? FormatLongDouble(cell.average_stitch_distance_mm)
                                     : std::string();
}

void WriteBoundaryJson(std::ostringstream& out, const Boundary& boundary, const std::string& indent) {
    out << indent << "{\n"
        << indent << "  \"x_min_raw\": " << boundary.x_min << ",\n"
        << indent << "  \"x_max_raw\": " << boundary.x_max << ",\n"
        << indent << "  \"y_min_raw\": " << boundary.y_min << ",\n"
        << indent << "  \"y_max_raw\": " << boundary.y_max << "\n"
        << indent << "}";
}

}  // namespace

std::string RenderReportJson(const AnalysisResult& result) {
    std::ostringstream out;
    out << std::setprecision(21);
    out << "{\n";
    out << "  \"schema\": \"embroidery-review-report/v1\",\n";
    out << "  \"batch_id\": \"" << JsonEscape(result.batch_id) << "\",\n";
    out << "  \"wire\": {\n";
    out << "    \"format\": \"ESR1-fixed-width/v1\",\n";
    out << "    \"record_size_bytes\": " << kWireRecordSize << ",\n";
    out << "    \"byte_order\": \"little-endian\",\n";
    out << "    \"fields\": [\"station_id:int32@0\", \"color_segment_id:uint32@4\", "
           "\"stitch_index:uint32@8\", \"x_fixed:int32@12\", \"y_fixed:int32@16\", "
           "\"scale_code:uint16@20\", \"flags:uint16@22\", \"timestamp_ns:uint64@24\", "
           "\"reserved:bytes@32\"]\n";
    out << "  },\n";

    out << "  \"configuration\": {\n";
    out << "    \"stations\": [";
    for (size_t index = 0; index < result.config.stations.size(); ++index) {
        if (index) out << ", ";
        out << result.config.stations[index];
    }
    out << "],\n";
    out << "    \"color_segment_ids\": [";
    for (size_t index = 0; index < result.config.colors.size(); ++index) {
        if (index) out << ", ";
        out << result.config.colors[index];
    }
    out << "],\n";
    out << "    \"boundary_global\": ";
    WriteBoundaryJson(out, result.config.boundary.global, "    ");
    out << ",\n";

    std::vector<int32_t> station_boundary_ids;
    station_boundary_ids.reserve(result.config.boundary.by_station.size());
    for (const auto& [station_id, boundary] : result.config.boundary.by_station) {
        station_boundary_ids.push_back(station_id);
    }
    std::sort(station_boundary_ids.begin(), station_boundary_ids.end());
    out << "    \"station_boundaries\": {";
    for (size_t index = 0; index < station_boundary_ids.size(); ++index) {
        int32_t station_id = station_boundary_ids[index];
        if (index) out << ',';
        out << "\n      \"" << station_id << "\": ";
        WriteBoundaryJson(out, result.config.boundary.by_station.at(station_id), "      ");
    }
    if (!station_boundary_ids.empty()) out << '\n';
    out << "    },\n";

    std::vector<uint16_t> scale_codes;
    scale_codes.reserve(result.config.scale_mm_per_tick.size());
    for (const auto& [code, factor] : result.config.scale_mm_per_tick) scale_codes.push_back(code);
    std::sort(scale_codes.begin(), scale_codes.end());
    out << "    \"scale_definitions\": [\n";
    out << "      {\"code\": " << kDefaultScaleCode
        << ", \"mm_per_raw_tick\": " << FormatLongDouble(result.config.default_mm_per_tick)
        << ", \"default\": true}";
    for (uint16_t code : scale_codes) {
        out << ",\n      {\"code\": " << code
            << ", \"mm_per_raw_tick\": "
            << FormatLongDouble(result.config.scale_mm_per_tick.at(code)) << "}";
    }
    out << "\n    ]\n";
    out << "  },\n";

    const BatchTotals& totals = result.totals;
    out << "  \"totals\": {\n";
    out << "    \"input_records\": " << totals.input_records << ",\n";
    out << "    \"unique_stitches\": " << totals.unique_stitches << ",\n";
    out << "    \"duplicate_records_removed\": " << totals.duplicate_records << ",\n";
    out << "    \"legal_units\": " << totals.unit_count << ",\n";
    out << "    \"nonempty_units\": " << totals.nonempty_unit_count << ",\n";
    out << "    \"empty_units_retained\": " << totals.empty_unit_count << ",\n";
    out << "    \"out_of_bounds_stitches\": " << totals.out_of_bounds_stitches << ",\n";
    out << "    \"color_continuous_segments\": " << totals.color_segments << "\n";
    out << "  },\n";

    const BatchVerdict& verdict = result.verdict;
    out << "  \"verdict\": {\n";
    out << "    \"decision_code\": \"" << JsonEscape(verdict.decision_code) << "\",\n";
    out << "    \"decision\": \"" << JsonEscape(verdict.decision) << "\",\n";
    out << "    \"send_to_machine\": " << (verdict.return_units.empty() ? "true" : "false") << ",\n";
    out << "    \"reason_codes\": [";
    for (size_t index = 0; index < verdict.reason_codes.size(); ++index) {
        if (index) out << ", ";
        out << '"' << JsonEscape(verdict.reason_codes[index]) << '"';
    }
    out << "],\n";
    out << "    \"return_scope\": [\n";
    for (size_t index = 0; index < verdict.return_units.size(); ++index) {
        const ReturnUnit& unit = verdict.return_units[index];
        if (index) out << ",\n";
        out << "      {\"station_id\": " << unit.station_id
            << ", \"color_segment_id\": " << unit.color_id
            << ", \"stitch_count\": " << unit.stitch_count
            << ", \"out_of_bounds_count\": " << unit.out_of_bounds_count
            << ", \"color_segment_count\": " << unit.color_segment_count
            << ", \"distance_gap_count\": " << unit.distance_gap_count
            << ", \"average_stitch_distance_mm\": "
            << (unit.distance_gap_count > 0 ? FormatLongDouble(unit.average_stitch_distance_mm) : "null")
            << ", \"average_distance_status\": \"" << JsonEscape(unit.average_status) << "\"}";
    }
    out << (verdict.return_units.empty() ? "" : "\n");
    out << "    ]\n";
    out << "  },\n";

    out << "  \"units\": [\n";
    for (size_t index = 0; index < result.cells.size(); ++index) {
        const CellStats& cell = result.cells[index];
        if (index) out << ",\n";
        out << "    {\"station_id\": " << cell.station_id
            << ", \"color_segment_id\": " << cell.color_id
            << ", \"stitch_count\": " << cell.stitch_count
            << ", \"out_of_bounds_count\": " << cell.out_of_bounds_count
            << ", \"color_segment_count\": " << cell.color_segment_count
            << ", \"distance_gap_count\": " << cell.distance_gap_count
            << ", \"average_stitch_distance_mm\": " << AverageJson(cell)
            << ", \"average_distance_status\": \"" << JsonEscape(cell.average_status) << "\""
            << ", \"blocked\": " << (cell.blocked ? "true" : "false") << '}';
    }
    out << "\n  ],\n";

    out << "  \"timing\": {\n";
    out << "    \"analysis_elapsed_ns\": " << result.elapsed_ns << ",\n";
    out << "    \"analysis_elapsed_ms\": "
        << FormatLongDouble(static_cast<long double>(result.elapsed_ns) / 1'000'000.0L) << ",\n";
    out << "    \"peak_rss_kib\": " << result.peak_rss_kib << ",\n";
    out << "    \"peak_rss_mib\": "
        << FormatLongDouble(static_cast<long double>(result.peak_rss_kib) / 1024.0L) << "\n";
    out << "  }\n";
    out << "}\n";
    return out.str();
}

void WriteCellsCsv(const AnalysisResult& result, const std::string& path) {
    std::ostringstream csv;
    csv << "station_id,color_segment_id,stitch_count,out_of_bounds_count,"
           "color_segment_count,distance_gap_count,average_stitch_distance_mm,"
           "average_distance_status,blocked\n";
    for (const CellStats& cell : result.cells) {
        csv << cell.station_id << ',' << cell.color_id << ',' << cell.stitch_count << ','
            << cell.out_of_bounds_count << ',' << cell.color_segment_count << ','
            << cell.distance_gap_count << ',' << AverageCsv(cell) << ','
            << cell.average_status << ',' << (cell.blocked ? "true" : "false") << '\n';
    }
    WriteFileAtomic(path, csv.str());
}

}  // namespace embroidery
