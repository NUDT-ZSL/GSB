#include "subtitle_gate/gate.hpp"

#include <algorithm>
#include <chrono>
#include <cctype>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>

#include <sys/resource.h>

namespace fs = std::filesystem;
using namespace subtitle_gate;

namespace {

std::string read_file(const std::string& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) throw std::runtime_error("cannot open input file: " + path);
    std::ostringstream buffer;
    buffer << input.rdbuf();
    return buffer.str();
}

void usage(std::ostream& out) {
    out << "Usage:\n"
           "  subtitle_gate process --stream FILE --out-dir DIR [--run-id ID]\n"
           "      [--mode whole|byte|fixed|start-mid|utf8-mid|burst|plan-sizes]\n"
           "      [--chunk-size N] [--chunk-sizes 100,200] [--profile]\n"
           "  subtitle_gate readback --ledger FILE\n"
           "  subtitle_gate selftest\n";
}

std::string option_value(int argc, char** argv, int& index, const std::string& name) {
    if (index + 1 >= argc) throw std::runtime_error("missing value for " + name);
    return argv[++index];
}

bool json_string_field(const std::string& line, const std::string& key, std::string& value) {
    const std::string pattern = "\"" + key + "\"";
    size_t at = line.find(pattern);
    if (at == std::string::npos) return false;
    at += pattern.size();
    at = line.find(':', at);
    if (at == std::string::npos) return false;
    ++at;
    while (at < line.size() && std::isspace(static_cast<unsigned char>(line[at]))) ++at;
    if (at >= line.size() || line[at] != '"') return false;
    ++at;
    value.clear();
    while (at < line.size()) {
        const char ch = line[at++];
        if (ch == '"') return true;
        if (ch == '\\' && at < line.size()) {
            const char escaped = line[at++];
            switch (escaped) {
                case 'n': value.push_back('\n'); break;
                case 't': value.push_back('\t'); break;
                case 'r': value.push_back('\r'); break;
                case 'b': value.push_back('\b'); break;
                case 'f': value.push_back('\f'); break;
                case '"': value.push_back('"'); break;
                case '\\': value.push_back('\\'); break;
                case '/': value.push_back('/'); break;
                default: value.push_back(escaped); break;
            }
        } else {
            value.push_back(ch);
        }
    }
    return false;
}

bool json_uint_field(const std::string& line, const std::string& key, uint64_t& value) {
    const std::string pattern = "\"" + key + "\"";
    size_t at = line.find(pattern);
    if (at == std::string::npos) return false;
    at += pattern.size();
    at = line.find(':', at);
    if (at == std::string::npos) return false;
    ++at;
    while (at < line.size() && std::isspace(static_cast<unsigned char>(line[at]))) ++at;
    if (at >= line.size() || !std::isdigit(static_cast<unsigned char>(line[at]))) return false;
    value = 0;
    while (at < line.size() && std::isdigit(static_cast<unsigned char>(line[at]))) {
        value = value * 10 + static_cast<uint64_t>(line[at] - '0');
        ++at;
    }
    return true;
}

int run_readback(int argc, char** argv) {
    std::string ledger_path;
    for (int i = 2; i < argc; ++i) {
        const std::string arg = argv[i];
        if (arg == "--ledger") ledger_path = option_value(argc, argv, i, arg);
        else if (arg == "--help" || arg == "-h") {
            usage(std::cout);
            return 0;
        } else {
            std::cerr << "unknown readback argument: " << arg << '\n';
            return 2;
        }
    }
    if (ledger_path.empty()) {
        std::cerr << "readback requires --ledger\n";
        return 2;
    }
    std::ifstream input(ledger_path, std::ios::binary);
    if (!input) {
        std::cerr << "cannot open ledger: " << ledger_path << '\n';
        return 2;
    }

    uint64_t records = 0;
    uint64_t valid = 0;
    uint64_t ledger_index = 0;
    std::string line;
    while (std::getline(input, line)) {
        if (line.empty()) continue;
        ++records;
        std::string record_type, event_language, text, decided_at;
        uint64_t event_seq = 0, start = 0, end = 0, index = 0;
        const bool ok = json_string_field(line, "record_type", record_type) &&
                        record_type == "delivery" &&
                        json_uint_field(line, "ledger_index", index) &&
                        json_uint_field(line, "event_seq", event_seq) &&
                        json_string_field(line, "language", event_language) &&
                        json_string_field(line, "text", text) &&
                        json_uint_field(line, "byte_start", start) &&
                        json_uint_field(line, "byte_end", end) &&
                        json_string_field(line, "decided_at", decided_at) &&
                        end >= start && index == ledger_index + 1;
        if (!ok) {
            std::cerr << "invalid ledger record at line " << records << '\n';
            return 1;
        }
        ledger_index = index;
        ++valid;
    }

    std::cout << "{\"ledger\":\"" << json_escape(ledger_path)
              << "\",\"records\":" << records << ",\"valid\":" << valid
              << ",\"readback_ratio\":1.0}\n";
    return 0;
}

int run_selftest() {
    const unsigned char combining[] = {'e', 0xCC, 0x81};
    const Utf8Result ok = decode_utf8_strict(combining, sizeof(combining));
    const unsigned char truncated[] = {0xE4, 0xB8};
    const Utf8Result incomplete = decode_utf8_strict(truncated, sizeof(truncated));
    const unsigned char invalid[] = {0xFF};
    const Utf8Result bad = decode_utf8_strict(invalid, sizeof(invalid));
    if (!ok.ok || ok.text != "e\xCC\x81" || !incomplete.incomplete || bad.ok) {
        std::cerr << "subtitle gate selftest failed\n";
        return 1;
    }
    std::string data(10, 'x');
    std::vector<ChunkRange> byte_chunks = make_chunks(data, "byte", 0, "");
    if (byte_chunks.size() != data.size()) {
        std::cerr << "chunk selftest failed\n";
        return 1;
    }
    std::cout << "subtitle-gate selftest ok\n";
    return 0;
}

int run_process(int argc, char** argv) {
    std::string stream_path;
    std::string out_dir = ".";
    std::string run_id = "run";
    std::string mode = "whole";
    std::string chunk_sizes;
    std::string fixed_timestamp;
    uint64_t chunk_size = 0;
    bool profile = false;

    for (int i = 2; i < argc; ++i) {
        const std::string arg = argv[i];
        if (arg == "--stream") stream_path = option_value(argc, argv, i, arg);
        else if (arg == "--out-dir") out_dir = option_value(argc, argv, i, arg);
        else if (arg == "--run-id") run_id = option_value(argc, argv, i, arg);
        else if (arg == "--mode") mode = option_value(argc, argv, i, arg);
        else if (arg == "--chunk-size") chunk_size = std::stoull(option_value(argc, argv, i, arg));
        else if (arg == "--chunk-sizes") chunk_sizes = option_value(argc, argv, i, arg);
        else if (arg == "--fixed-timestamp") fixed_timestamp = option_value(argc, argv, i, arg);
        else if (arg == "--profile") profile = true;
        else if (arg == "--help" || arg == "-h") {
            usage(std::cout);
            return 0;
        } else {
            std::cerr << "unknown process argument: " << arg << '\n';
            usage(std::cerr);
            return 2;
        }
    }
    if (stream_path.empty()) {
        std::cerr << "process requires --stream\n";
        usage(std::cerr);
        return 2;
    }

    std::string data;
    try {
        data = read_file(stream_path);
        fs::create_directories(out_dir);
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 2;
    }

    std::ofstream fragments_out(out_dir + "/fragments.jsonl", std::ios::binary | std::ios::trunc);
    std::ofstream ledger_out(out_dir + "/deliveries.jsonl", std::ios::binary | std::ios::trunc);
    std::ofstream seals_out(out_dir + "/seals.jsonl", std::ios::binary | std::ios::trunc);
    std::ofstream requests_out(out_dir + "/requests.jsonl", std::ios::binary | std::ios::trunc);
    if (!fragments_out || !ledger_out || !seals_out || !requests_out) {
        std::cerr << "cannot create output files in " << out_dir << '\n';
        return 2;
    }

    GateConfig config;
    config.run_id = run_id;
    config.fixed_timestamp = fixed_timestamp;
    config.fragments_out = &fragments_out;
    config.ledger_out = &ledger_out;
    config.seals_out = &seals_out;
    config.requests_out = &requests_out;
    Gate gate(config);

    std::vector<uint64_t> latencies_ns;
    if (profile) {
        if (mode == "byte" || (mode == "fixed" && chunk_size == 1) || mode == "fixed:1") {
            latencies_ns.reserve(data.size());
        } else {
            latencies_ns.reserve(4096);
        }
    }

    uint64_t chunk_count = 0;
    const auto wall_start = std::chrono::steady_clock::now();
    try {
        for_each_chunk(data, mode, chunk_size, chunk_sizes, [&](size_t offset, size_t length) {
            ++chunk_count;
            const auto start = std::chrono::steady_clock::now();
            gate.feed(reinterpret_cast<const unsigned char*>(data.data() + offset), length);
            const auto end = std::chrono::steady_clock::now();
            if (profile) {
                latencies_ns.push_back(static_cast<uint64_t>(
                    std::chrono::duration_cast<std::chrono::nanoseconds>(end - start).count()));
            }
        });
        gate.finish();
    } catch (const std::exception& error) {
        std::cerr << "processing failed: " << error.what() << '\n';
        return 1;
    }
    const auto wall_end = std::chrono::steady_clock::now();

    fragments_out.flush();
    ledger_out.flush();
    seals_out.flush();
    requests_out.flush();

    uint64_t p95_ns = 0;
    uint64_t max_ns = 0;
    uint64_t sum_ns = 0;
    if (profile && !latencies_ns.empty()) {
        std::sort(latencies_ns.begin(), latencies_ns.end());
        max_ns = latencies_ns.back();
        const uint64_t rank = (static_cast<uint64_t>(latencies_ns.size()) * 95 + 99) / 100;
        p95_ns = latencies_ns[std::max<uint64_t>(1, rank) - 1];
        for (uint64_t value : latencies_ns) sum_ns += value;
    }

    struct rusage usage {};
    getrusage(RUSAGE_SELF, &usage);
    const double wall_seconds = std::chrono::duration<double>(wall_end - wall_start).count();
    const double wall_throughput = static_cast<double>(data.size()) / 1'000'000.0 / wall_seconds;
    const double kernel_throughput = (profile && sum_ns != 0)
        ? static_cast<double>(data.size()) / 1'000'000.0 / (static_cast<double>(sum_ns) / 1'000'000'000.0)
        : wall_throughput;

    const GateStats& stats = gate.stats();
    std::ofstream result(out_dir + "/result.json", std::ios::binary | std::ios::trunc);
    if (!result) {
        std::cerr << "cannot write result.json\n";
        return 2;
    }
    result << "{\n"
           << "  \"tool\": \"subtitle-gate\",\n"
           << "  \"version\": \"1.0.0\",\n"
           << "  \"run_id\": \"" << json_escape(run_id) << "\",\n"
           << "  \"mode\": \"" << json_escape(mode) << "\",\n"
           << "  \"stream\": \"" << json_escape(stream_path) << "\",\n"
           << "  \"input_bytes\": " << data.size() << ",\n"
           << "  \"chunk_count\": " << chunk_count << ",\n"
           << "  \"frames_seen\": " << stats.frames_seen << ",\n"
           << "  \"fragments\": " << stats.fragments << ",\n"
           << "  \"deliveries\": " << stats.deliveries << ",\n"
           << "  \"seals\": " << stats.seals << ",\n"
           << "  \"requests\": " << stats.requests << ",\n"
           << "  \"empty_fragments\": " << stats.empty_fragments << ",\n"
           << "  \"canceled_fragments\": " << stats.canceled_fragments << ",\n"
           << "  \"unknown_owner_fragments\": " << stats.unknown_owner_fragments << ",\n"
           << "  \"decode_failed_fragments\": " << stats.decode_failed_fragments << ",\n"
           << "  \"premature_screen_count\": " << stats.premature_screen << ",\n"
           << "  \"replacement_screen_count\": " << stats.replacement_screen << ",\n"
           << "  \"cross_event_attribution_count\": " << stats.cross_event_attribution << ",\n"
           << "  \"peak_rss_kb\": " << static_cast<uint64_t>(usage.ru_maxrss) << ",\n"
           << "  \"wall_ms\": " << (wall_seconds * 1000.0) << ",\n"
           << "  \"throughput_mb_s\": " << wall_throughput << ",\n"
           << "  \"wall_throughput_mb_s\": " << wall_throughput << ",\n"
           << "  \"kernel_throughput_mb_s\": " << kernel_throughput << ",\n"
           << "  \"p95_ms\": " << (static_cast<double>(p95_ns) / 1'000'000.0) << ",\n"
           << "  \"max_ms\": " << (static_cast<double>(max_ns) / 1'000'000.0) << "\n"
           << "}\n";
    result.flush();

    std::cout << "subtitle-gate " << run_id << " mode=" << mode
              << " chunks=" << chunk_count << " fragments=" << stats.fragments
              << " deliveries=" << stats.deliveries << " seals=" << stats.seals
              << " requests=" << stats.requests << " rss_kb=" << usage.ru_maxrss << '\n';
    return 0;
}

}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc < 2) {
            usage(std::cerr);
            return 2;
        }
        const std::string command = argv[1];
        if (command == "process") return run_process(argc, argv);
        if (command == "readback") return run_readback(argc, argv);
        if (command == "selftest") return run_selftest();
        if (command == "--help" || command == "-h") {
            usage(std::cout);
            return 0;
        }
        std::cerr << "unknown command: " << command << '\n';
        usage(std::cerr);
        return 2;
    } catch (const std::exception& error) {
        std::cerr << "fatal: " << error.what() << '\n';
        return 1;
    }
}
