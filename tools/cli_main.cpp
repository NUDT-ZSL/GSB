#include "embroidery/model.hpp"
#include "embroidery/report.hpp"
#include "embroidery/util.hpp"

#include <algorithm>
#include <filesystem>
#include <iostream>
#include <string>
#include <vector>

namespace {

struct CliOptions {
    std::string batch_id = "embroidery-batch";
    std::vector<std::string> records;
    std::string stations;
    std::string colors;
    std::string boundary;
    std::string scales;
    std::string output;
    std::string cells_csv;
};

void PrintUsage(std::ostream& output) {
    output <<
        "Usage:\n"
        "  embroidery-review analyze --records <stitch.bin> [--records <another.bin>]\n"
        "      --stations <stations.list> --colors <colors.list>\n"
        "      --boundary <boundary.properties> --scales <scales.properties>\n"
        "      [--input-dir <dir>] [--batch-id <id>] [--out <report.json>]\n"
        "      [--cells-csv <cells.csv>]\n"
        "  embroidery-review help\n";
}

std::string GetOptionValue(const std::vector<std::string>& arguments, size_t& index,
                           const std::string& key) {
    std::string argument = arguments[index];
    std::string prefix = "--" + key + "=";
    if (argument.rfind(prefix, 0) == 0) return argument.substr(prefix.size());
    if (argument == "--" + key) {
        if (index + 1 >= arguments.size()) {
            throw embroidery::ReviewError("MISSING_OPTION_VALUE", "--" + key + " requires a value");
        }
        return arguments[++index];
    }
    return "";
}

void AppendRecordPaths(CliOptions& options, const std::string& value) {
    for (const std::string& part : embroidery::SplitDelimited(value, ',')) {
        std::string path = embroidery::Trim(part);
        if (!path.empty()) options.records.push_back(path);
    }
}

void AddDirectoryRecords(CliOptions& options, const std::string& directory) {
    std::vector<std::filesystem::path> paths;
    for (const auto& entry : std::filesystem::directory_iterator(directory)) {
        if (entry.is_regular_file() && entry.path().extension() == ".bin") {
            paths.push_back(entry.path());
        }
    }
    std::sort(paths.begin(), paths.end());
    for (const auto& path : paths) options.records.push_back(path.string());
}

CliOptions ParseArguments(int argc, char** argv) {
    if (argc < 2) {
        throw embroidery::ReviewError("USAGE", "missing command");
    }
    std::string command = argv[1];
    if (command == "help" || command == "--help" || command == "-h") {
        return CliOptions{};
    }
    if (command != "analyze") {
        throw embroidery::ReviewError("UNKNOWN_COMMAND", "unknown command: " + command);
    }

    CliOptions options;
    std::vector<std::string> arguments(argv + 2, argv + argc);
    for (size_t index = 0; index < arguments.size(); ++index) {
        const std::string& argument = arguments[index];
        if (argument == "--help" || argument == "-h") {
            PrintUsage(std::cerr);
            std::exit(0);
        }
        if (argument.rfind("--records", 0) == 0) {
            AppendRecordPaths(options, GetOptionValue(arguments, index, "records"));
        } else if (argument.rfind("--input-dir", 0) == 0) {
            AddDirectoryRecords(options, GetOptionValue(arguments, index, "input-dir"));
        } else if (argument.rfind("--batch-id", 0) == 0) {
            options.batch_id = GetOptionValue(arguments, index, "batch-id");
        } else if (argument.rfind("--stations", 0) == 0) {
            options.stations = GetOptionValue(arguments, index, "stations");
        } else if (argument.rfind("--colors", 0) == 0) {
            options.colors = GetOptionValue(arguments, index, "colors");
        } else if (argument.rfind("--boundary", 0) == 0) {
            options.boundary = GetOptionValue(arguments, index, "boundary");
        } else if (argument.rfind("--scales", 0) == 0) {
            options.scales = GetOptionValue(arguments, index, "scales");
        } else if (argument.rfind("--out", 0) == 0) {
            options.output = GetOptionValue(arguments, index, "out");
        } else if (argument.rfind("--cells-csv", 0) == 0) {
            options.cells_csv = GetOptionValue(arguments, index, "cells-csv");
        } else {
            throw embroidery::ReviewError("UNKNOWN_OPTION", "unknown argument: " + argument);
        }
    }
    return options;
}

}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc < 2 || std::string(argv[1]) == "help" || std::string(argv[1]) == "--help" ||
            std::string(argv[1]) == "-h") {
            PrintUsage(std::cout);
            return 0;
        }
        CliOptions options = ParseArguments(argc, argv);
        if (options.records.empty()) {
            throw embroidery::ReviewError("MISSING_RECORDS", "--records or --input-dir is required");
        }
        embroidery::AnalyzeOptions analyze_options;
        analyze_options.batch_id = options.batch_id;
        analyze_options.record_paths = options.records;
        analyze_options.stations_path = options.stations;
        analyze_options.colors_path = options.colors;
        analyze_options.boundary_path = options.boundary;
        analyze_options.scales_path = options.scales;

        embroidery::AnalysisResult result = embroidery::Analyze(analyze_options);
        std::string report = embroidery::RenderReportJson(result);
        if (options.output.empty()) {
            std::cout << report;
        } else {
            embroidery::WriteFileAtomic(options.output, report);
        }
        if (!options.cells_csv.empty()) {
            embroidery::WriteCellsCsv(result, options.cells_csv);
        }
        if (!options.output.empty()) {
            std::cerr << "analyze ok batch=" << result.batch_id
                      << " records=" << result.totals.input_records
                      << " unique=" << result.totals.unique_stitches
                      << " units=" << result.totals.unit_count
                      << " verdict=" << result.verdict.decision_code
                      << " elapsed_ms=" << (result.elapsed_ns / 1'000'000) << '\n';
        }
        return 0;
    } catch (const embroidery::ReviewError& error) {
        std::cerr << "error[" << error.code() << "]: " << error.what() << '\n';
        PrintUsage(std::cerr);
        return 2;
    } catch (const std::exception& error) {
        std::cerr << "error: " << error.what() << '\n';
        return 2;
    }
}
