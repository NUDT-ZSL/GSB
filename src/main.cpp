#include "fish_review/model.hpp"

#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <thread>

namespace {

namespace fs = std::filesystem;

void print_usage() {
    std::cout
        << "fish_review <ledger|directory> [options]\n"
        << "  --ledger PATH             轨迹台账文件\n"
        << "  --input DIR               台账目录（自动发现 ledger.txt）\n"
        << "  --facts PATH              逐池活动个体计数事实\n"
        << "  --dimensions PATH         池-时段完整维度清单\n"
        << "  --out-dir DIR             输出 result.json/CSV/Markdown\n"
        << "  --json PATH               JSON 结果\n"
        << "  --csv PATH                逐池逐时段 CSV\n"
        << "  --bad-segments PATH       完整性异常段 CSV\n"
        << "  --recheck-csv PATH        重采/复核清单 CSV\n"
        << "  --markdown PATH           人读报告\n"
        << "  --threads N               解析线程数（默认 8）\n"
        << "  --repeat N                同批连续处理次数\n"
        << "  --format json|csv|none    标准输出格式\n"
        << "  --quiet                   不打印标准输出结果\n"
        << "  --selftest                内核内建自检\n";
}

bool exists_file(const fs::path& path) {
    return fs::is_regular_file(path);
}

std::string resolve_ledger(const fs::path& path) {
    if (fs::is_regular_file(path)) {
        return path.string();
    }
    if (!fs::is_directory(path)) {
        return {};
    }
    const fs::path preferred = path / "ledger.txt";
    if (exists_file(preferred)) {
        return preferred.string();
    }
    for (const fs::directory_entry& entry : fs::directory_iterator(path)) {
        if (!entry.is_regular_file()) {
            continue;
        }
        const std::string name = entry.path().filename().string();
        if (name == "facts.csv" || name == "dimensions.csv" ||
            name == "truth.json" || name == "oracle.csv" ||
            name == "metrics.json") {
            continue;
        }
        const std::string extension = entry.path().extension().string();
        if (extension == ".txt" || extension == ".tsv" || extension == ".csv" ||
            extension == ".log") {
            return entry.path().string();
        }
    }
    return {};
}

bool selftest() {
    const fs::path directory =
        fs::temp_directory_path() / "fish_review_selftest";
    fs::create_directories(directory);
    const fs::path ledger = directory / "ledger.txt";
    {
        std::ofstream stream(ledger);
        stream << "F1 P01 T01 1 100 10 2.0 1 1 0 1\n";
        stream << "F1 P01 T01 1 100 10 2.0 1 1 0 1\n";
        stream << "F1 P01 T01 2 100 10 0.0 0 1 0 1\n";
        stream << "F2 P01 T01 1 100 0 0.0 0 1 0 1\n";
        stream << "F3 P01 T01 1 100 10 2.0 1 0 5 1\n";
        stream << "F4 P01 T01 1 100 10 2.0 1 1 0 NA\n";
    }
    fish::ReviewOptions options;
    options.input_path = directory.string();
    options.ledger_path = ledger.string();
    options.threads = 1;
    options.skip_outputs = true;
    const fish::ReviewResult result = fish::run_review(options);
    if (result.cells.size() != 1) {
        return false;
    }
    const fish::CellResult& cell = result.cells.front();
    return cell.canonical.total_fish == 2 && cell.canonical.active_fish == 1 &&
           cell.duplicate_rows == 1 && cell.bad_segments.size() == 1;
}

}  // namespace

int main(int argc, char** argv) {
    fish::ReviewOptions options;
    std::string positional;
    bool selftest_requested = false;
    int hardware_threads = static_cast<int>(std::thread::hardware_concurrency());
    if (hardware_threads <= 0) {
        hardware_threads = 4;
    }
    options.threads = std::min(hardware_threads, 8);
    for (int index = 1; index < argc; ++index) {
        const std::string argument = argv[index];
        auto value = [&]() -> std::string {
            if (index + 1 >= argc) {
                throw std::runtime_error("missing value for " + argument);
            }
            return argv[++index];
        };
        if (argument == "--help" || argument == "-h") {
            print_usage();
            return 0;
        }
        if (argument == "--selftest") {
            selftest_requested = true;
        } else if (argument == "--ledger") {
            options.ledger_path = value();
        } else if (argument == "--input") {
            options.input_path = value();
        } else if (argument == "--facts") {
            options.facts_path = value();
        } else if (argument == "--dimensions" ||
                   argument == "--dimension") {
            options.dimensions_path = value();
        } else if (argument == "--out-dir" || argument == "--out") {
            options.out_dir = value();
        } else if (argument == "--json") {
            options.json_path = value();
        } else if (argument == "--csv") {
            options.csv_path = value();
        } else if (argument == "--bad-segments") {
            options.bad_segments_path = value();
        } else if (argument == "--recheck-csv") {
            options.recheck_csv_path = value();
        } else if (argument == "--markdown") {
            options.markdown_path = value();
        } else if (argument == "--threads") {
            options.threads = std::max(1, std::stoi(value()));
        } else if (argument == "--repeat" ||
                   argument == "--benchmark-repeats") {
            options.repeats = std::max(1, std::stoi(value()));
        } else if (argument == "--format") {
            options.format = value();
        } else if (argument == "--quiet") {
            options.quiet = true;
        } else if (!argument.empty() && argument.front() == '-') {
            throw std::runtime_error("unknown option: " + argument);
        } else {
            positional = argument;
        }
    }
    if (selftest_requested) {
        const bool passed = selftest();
        std::cout << (passed ? "selftest: ok\n" : "selftest: failed\n");
        return passed ? 0 : 1;
    }
    if (options.input_path.empty() && !positional.empty()) {
        options.input_path = positional;
    }
    if (options.input_path.empty() && options.ledger_path.empty()) {
        print_usage();
        return 2;
    }
    try {
        if (!options.input_path.empty() && options.ledger_path.empty()) {
            options.ledger_path = resolve_ledger(options.input_path);
        }
        if (options.ledger_path.empty()) {
            throw std::runtime_error("cannot resolve ledger file");
        }
        if (options.input_path.empty()) {
            options.input_path =
                fs::path(options.ledger_path).parent_path().string();
        }
        const fs::path input_path(options.input_path);
        if (fs::is_directory(input_path)) {
            if (options.facts_path.empty()) {
                for (const char* name : {"facts.csv", "facts.tsv",
                                         "oracle.csv"}) {
                    const fs::path candidate = input_path / name;
                    if (exists_file(candidate)) {
                        options.facts_path = candidate.string();
                        break;
                    }
                }
            }
            if (options.dimensions_path.empty()) {
                for (const char* name : {"dimensions.csv", "grid.csv",
                                         "cells.csv"}) {
                    const fs::path candidate = input_path / name;
                    if (exists_file(candidate)) {
                        options.dimensions_path = candidate.string();
                        break;
                    }
                }
            }
        }
        const fish::ReviewResult result = fish::run_review(options);
        fish::write_outputs(result, options);
        if (!options.quiet && options.format != "none") {
            if (options.format == "csv") {
                std::cout << fish::result_to_csv(result);
            } else if (options.format == "markdown") {
                std::cout << fish::result_to_markdown(result);
            } else {
                std::cout << fish::result_to_json(result);
            }
        }
    } catch (const std::exception& error) {
        std::cerr << "fish_review: " << error.what() << "\n";
        return 1;
    }
    return 0;
}
