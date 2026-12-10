#include "gsb/compensation.hpp"

#include <algorithm>
#include <chrono>
#include <fstream>
#include <iostream>
#include <map>
#include <sstream>
#include <string>
#include <vector>

namespace {

std::string trim(const std::string& value) {
    const auto first = value.find_first_not_of(" \t\r\n");
    if (first == std::string::npos) return {};
    const auto last = value.find_last_not_of(" \t\r\n");
    return value.substr(first, last - first + 1);
}

std::vector<std::string> splitCsv(const std::string& line) {
    std::vector<std::string> out;
    std::string field;
    for (const char c : line) {
        if (c == ',') {
            out.push_back(trim(field));
            field.clear();
        } else {
            field.push_back(c);
        }
    }
    out.push_back(trim(field));
    return out;
}

}  // namespace

int main(int argc, char** argv) {
    std::string config_path;
    std::string output_path;
    for (int i = 1; i < argc; ++i) {
        const std::string arg = argv[i];
        if (arg == "--config" && i + 1 < argc) {
            config_path = argv[++i];
        } else if (arg == "--output" && i + 1 < argc) {
            output_path = argv[++i];
        }
    }
    if (config_path.empty() || output_path.empty()) {
        std::cerr << "usage: gsb_sequential_baseline --config <ini> --output <json>\n";
        return 2;
    }
    auto loaded = gsb::loadConfig(config_path);
    if (!loaded.ok) {
        std::cerr << loaded.error << '\n';
        return 2;
    }
    const auto started = std::chrono::steady_clock::now();
    std::ifstream in(loaded.config.observations_path);
    if (!in) {
        std::cerr << "cannot open observations: " << loaded.config.observations_path << '\n';
        return 2;
    }
    std::string header_line;
    std::getline(in, header_line);
    const auto header = splitCsv(header_line);
    std::map<std::string, std::size_t> columns;
    for (std::size_t i = 0; i < header.size(); ++i) {
        columns[header[i]] = i;
    }
    if (columns.find("copy_id") == columns.end() ||
        columns.find("event_count") == columns.end() ||
        columns.find("exposure_s") == columns.end()) {
        std::cerr << "observations CSV missing copy_id/event_count/exposure_s\n";
        return 2;
    }
    std::ofstream out(output_path);
    if (!out) {
        std::cerr << "cannot open output: " << output_path << '\n';
        return 2;
    }
    out << "{\"mode\":\"sequential_single_thread_baseline\",\"intervals\":[";
    std::map<std::string, std::pair<double, std::uint64_t>> totals;
    std::uint64_t rows = 0;
    bool first_interval = true;
    std::string line;
    while (std::getline(in, line)) {
        const auto fields = splitCsv(line);
        if (fields.size() < header.size() ||
            columns["copy_id"] >= fields.size() ||
            columns["event_count"] >= fields.size() ||
            columns["exposure_s"] >= fields.size()) {
            continue;
        }
        try {
            const std::string copy = fields[columns["copy_id"]];
            const double count = std::stod(fields[columns["event_count"]]);
            const double exposure = std::stod(fields[columns["exposure_s"]]);
            auto& total = totals[copy];
            total.first += count;
            total.second += 1;
            ++rows;
            if (!first_interval) out << ',';
            first_interval = false;
            auto field = [&](const std::string& name) {
                const auto it = columns.find(name);
                return it != columns.end() && it->second < fields.size()
                    ? fields[it->second] : std::string("-1");
            };
            out << "{\"copy_id\":\"" << field("copy_id")
                << "\",\"interval_id\":\"" << field("interval_id")
                << "\",\"start_s\":" << field("start_s")
                << ",\"end_s\":" << field("end_s")
                << ",\"count_before\":" << fields[columns["event_count"]]
                << ",\"count_after\":" << fields[columns["event_count"]]
                << ",\"exposure_s\":" << fields[columns["exposure_s"]]
                << ",\"saturation_cap\":" << field("saturation_cap")
                << ",\"saturated\":" << field("saturated")
                << ",\"tail_contribution_ratio\":0"
                << ",\"drift_source\":\"middle_uncensored\""
                << ",\"status\":\"observed\","
                   "\"reason\":\"sequential_baseline\",\"delivery_sequence\":"
                << field("delivery_sequence")
                << ",\"segment_ids\":[]}";
            (void)exposure;
        } catch (const std::exception&) {
            continue;
        }
    }
    out << "],\"rows\":" << rows << ",\"copies\":[";
    bool first = true;
    for (const auto& item : totals) {
        if (!first) out << ',';
        first = false;
        out << "{\"copy_id\":\"" << item.first << "\",\"count\":"
            << item.second.first << ",\"rows\":" << item.second.second << '}';
    }
    const double elapsed_ms = std::chrono::duration<double, std::milli>(
        std::chrono::steady_clock::now() - started).count();
    out << "],\"elapsed_ms\":" << elapsed_ms << "}\n";
    std::cout << "baseline_rows=" << rows << " elapsed_ms=" << elapsed_ms << '\n';
    return 0;
}
