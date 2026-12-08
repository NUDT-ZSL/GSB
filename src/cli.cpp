#include "puppet_archive/puppet_archive.hpp"

#include <chrono>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

using namespace puppet_archive;

namespace {

void append_json_string_local(std::ostream& out, const std::string& value);

void print_usage(std::ostream& out) {
    out << R"(Puppet Archive C++ decoder kernel and command-line example.

Usage:
  puppet_cli decode <archive.paf> [options]
  puppet_cli split <archive.paf> <output-dir> [--batch-size N]
  puppet_cli index <archive.paf>
  puppet_cli help

Decode options:
  --output PATH           JSONL output path (default: stdout)
  --summary PATH          Write run summary JSON to PATH
  --rejections PATH       Write rejected/cycle/budget member JSONL to PATH
  --field-mode MODE       full (default), digest, or none
  --max-nesting N         Maximum nested compression depth (default 128)
  --hard-expansion-mb N   Per-member hard expansion cap in MiB (default 64)
  --repro-bytes N         Maximum repro fragment bytes (default 112)

Split options:
  --batch-size N          Members per batch file (default: all members)
)";
}

std::string json_member_line(const MemberResult& result, bool full_fields) {
    std::string json = member_result_json(result, full_fields);
    json.insert(1, "\"type\":\"member\",");
    return json;
}

int run_decode(int argc, char** argv) {
    if (argc < 3) {
        print_usage(std::cerr);
        return 2;
    }
    std::string input = argv[2];
    std::string output_path = "-";
    std::string summary_path;
    std::string rejection_path;
    std::string field_mode = "full";
    DecodeOptions options;

    for (int i = 3; i < argc; ++i) {
        std::string arg = argv[i];
        auto require_value = [&](const char* name) -> std::string {
            if (i + 1 >= argc) {
                std::cerr << "missing value for " << name << '\n';
                std::exit(2);
            }
            return argv[++i];
        };
        if (arg == "--output") output_path = require_value("--output");
        else if (arg == "--summary") summary_path = require_value("--summary");
        else if (arg == "--rejections") rejection_path = require_value("--rejections");
        else if (arg == "--field-mode") field_mode = require_value("--field-mode");
        else if (arg == "--max-nesting") options.max_nesting_depth =
                    static_cast<uint32_t>(std::stoul(require_value("--max-nesting")));
        else if (arg == "--hard-expansion-mb")
            options.hard_expansion_bytes =
                static_cast<uint64_t>(std::stoull(require_value("--hard-expansion-mb"))) *
                1024ULL * 1024ULL;
        else if (arg == "--repro-bytes")
            options.repro_bytes = static_cast<size_t>(std::stoul(require_value("--repro-bytes")));
        else if (arg == "--help" || arg == "-h") {
            print_usage(std::cout);
            return 0;
        } else if (!arg.empty() && arg[0] == '-') {
            std::cerr << "unknown option: " << arg << '\n';
            return 2;
        } else if (input == "") {
            input = arg;
        } else {
            std::cerr << "unexpected positional argument: " << arg << '\n';
            return 2;
        }
    }

    bool full_fields = (field_mode == "full");
    if (field_mode != "full" && field_mode != "digest" && field_mode != "none") {
        std::cerr << "invalid --field-mode: " << field_mode << '\n';
        return 2;
    }
    if (field_mode == "none") options.parse_fields = false;

    std::ofstream output_file;
    std::ostream* output = &std::cout;
    if (output_path != "-") {
        output_file.open(output_path, std::ios::binary | std::ios::trunc);
        if (!output_file) {
            std::cerr << "cannot open output file: " << output_path << '\n';
            return 2;
        }
        output = &output_file;
    }

    std::ofstream rejection_file;
    std::ostream* rejection_output = nullptr;
    if (!rejection_path.empty()) {
        rejection_file.open(rejection_path, std::ios::binary | std::ios::trunc);
        if (!rejection_file) {
            std::cerr << "cannot open rejection file: " << rejection_path << '\n';
            return 2;
        }
        rejection_output = &rejection_file;
    }

    PuppetDecoder decoder(options);
    auto started = std::chrono::steady_clock::now();
    ArchiveSummary summary = decoder.decode_file(
        input, [&](const MemberResult& result) {
            std::string line = json_member_line(result, full_fields);
            *output << line << '\n';
            if (rejection_output && result.error != ErrorCode::None) {
                *rejection_output << line << '\n';
            }
        });
    auto finished = std::chrono::steady_clock::now();
    uint64_t elapsed_ms = static_cast<uint64_t>(
        std::chrono::duration_cast<std::chrono::milliseconds>(finished - started).count());

    if (summary.archive_error.has_value()) {
        *output << archive_error_json(*summary.archive_error) << '\n';
    }
    output->flush();
    if (rejection_output) rejection_output->flush();

    if (!summary_path.empty()) {
        std::ofstream summary_file(summary_path, std::ios::binary | std::ios::trunc);
        if (!summary_file) {
            std::cerr << "cannot open summary file: " << summary_path << '\n';
            return 2;
        }
        summary_file << "{"
                     << "\"input\":";
        append_json_string_local(summary_file, input);
        summary_file << ",\"elapsed_ms\":" << elapsed_ms
                     << ",\"file_size\":" << summary.file_size
                     << ",\"header_member_count\":" << summary.header_member_count
                     << ",\"members_seen\":" << summary.members_seen
                     << ",\"ok_count\":" << summary.ok_count
                     << ",\"overlap_count\":" << summary.overlap_count
                     << ",\"rejected_count\":" << summary.rejected_count
                     << ",\"cycle_count\":" << summary.cycle_count
                     << ",\"budget_count\":" << summary.budget_count
                     << ",\"field_mode\":";
        append_json_string_local(summary_file, field_mode);
        summary_file << ",\"archive_error\":";
        if (summary.archive_error) summary_file << archive_error_json(*summary.archive_error);
        else summary_file << "null";
        summary_file << "}\n";
    }

    std::cerr << "decoded " << summary.members_seen << " members: " << summary.ok_count
              << " ok, " << summary.overlap_count << " overlap-safe, "
              << summary.rejected_count << " rejected (" << summary.cycle_count
              << " cycles, " << summary.budget_count << " budget); " << elapsed_ms
              << " ms\n";
    return 0;
}

void append_json_string_local(std::ostream& out, const std::string& value) {
    out << '"';
    for (unsigned char c : value) {
        if (c == '"' || c == '\\') out << '\\' << static_cast<char>(c);
        else if (c == '\n') out << "\\n";
        else if (c == '\r') out << "\\r";
        else if (c == '\t') out << "\\t";
        else out << static_cast<char>(c);
    }
    out << '"';
}

int run_split(int argc, char** argv) {
    if (argc < 4) {
        print_usage(std::cerr);
        return 2;
    }
    std::string input = argv[2];
    std::string output_dir = argv[3];
    uint32_t batch_size = 0;
    for (int i = 4; i < argc; ++i) {
        std::string arg = argv[i];
        if (arg == "--batch-size") {
            if (i + 1 >= argc) {
                std::cerr << "missing value for --batch-size\n";
                return 2;
            }
            batch_size = static_cast<uint32_t>(std::stoul(argv[++i]));
        } else if (arg == "--help" || arg == "-h") {
            print_usage(std::cout);
            return 0;
        } else {
            std::cerr << "unknown split argument: " << arg << '\n';
            return 2;
        }
    }
    try {
        uint64_t files = split_archive(input, output_dir, batch_size);
        std::cout << "wrote " << files << " batch archive(s) to " << output_dir << '\n';
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "split failed: " << error.what() << '\n';
        return 1;
    }
}

int run_index(int argc, char** argv) {
    if (argc < 3) {
        print_usage(std::cerr);
        return 2;
    }
    try {
        ArchiveIndex index = index_archive(argv[2]);
        std::cout << "{\"file_size\":" << index.file_size
                  << ",\"member_count\":" << index.member_count
                  << ",\"end_marker_offset\":" << index.end_marker_offset
                  << ",\"members\":[";
        for (size_t i = 0; i < index.members.size(); ++i) {
            const MemberSpan& member = index.members[i];
            if (i) std::cout << ',';
            std::cout << "{\"ordinal\":" << member.ordinal
                      << ",\"archive_offset\":" << member.archive_offset
                      << ",\"member_size\":" << member.member_size
                      << ",\"member_id\":";
            append_json_string_local(std::cout, member.member_id);
            std::cout << '}';
        }
        std::cout << "]}\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "index failed: " << error.what() << '\n';
        return 1;
    }
}

}  // namespace

int main(int argc, char** argv) {
    if (argc < 2 || std::string(argv[1]) == "help" || std::string(argv[1]) == "--help" ||
        std::string(argv[1]) == "-h") {
        print_usage(std::cout);
        return argc < 2 ? 2 : 0;
    }
    std::string command = argv[1];
    if (command == "decode") return run_decode(argc, argv);
    if (command == "split") return run_split(argc, argv);
    if (command == "index") return run_index(argc, argv);
    if (command[0] != '-') {
        std::cerr << "unknown command: " << command << '\n';
        print_usage(std::cerr);
        return 2;
    }
    return run_decode(argc, argv);
}
