#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <iostream>
#include <iterator>
#include <numeric>
#include <string>
#include <vector>

#include <sys/resource.h>

#include "brm/generator.hpp"
#include "brm/json_writer.hpp"
#include "brm/stream_merger.hpp"
#include "brm/xml_text.hpp"

namespace {

using brm::ByteOffset;

std::string optionValue(int argc, char** argv, const std::string& name,
                        const std::string& fallback = "") {
    for (int i = 1; i + 1 < argc; ++i) {
        if (name == argv[i]) return argv[i + 1];
        std::string arg = argv[i];
        std::string prefix = name + "=";
        if (arg.rfind(prefix, 0) == 0) return arg.substr(prefix.size());
    }
    return fallback;
}

bool hasFlag(int argc, char** argv, const std::string& name) {
    for (int i = 1; i < argc; ++i) {
        if (name == argv[i]) return true;
        std::string arg = argv[i];
        if (arg.rfind(name + "=", 0) == 0) return true;
    }
    return false;
}

std::string readBinaryFile(const std::string& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) throw std::runtime_error("cannot open input file: " + path);
    return std::string((std::istreambuf_iterator<char>(input)),
                       std::istreambuf_iterator<char>());
}

enum class ChunkMode { Whole, Byte, TagMid, Utf8, Burst, Fixed, Probe };

ChunkMode parseChunkMode(const std::string& value) {
    if (value == "whole") return ChunkMode::Whole;
    if (value == "byte") return ChunkMode::Byte;
    if (value == "tag-mid" || value == "half-tag") return ChunkMode::TagMid;
    if (value == "utf8" || value == "utf8-mid" || value == "multibyte")
        return ChunkMode::Utf8;
    if (value == "burst" || value == "large-burst") return ChunkMode::Burst;
    if (value == "fixed") return ChunkMode::Fixed;
    if (value == "probe" || value == "pending-probe") return ChunkMode::Probe;
    throw std::runtime_error("unknown chunk mode: " + value);
}

std::size_t findMarkupEnd(const std::string& data, std::size_t start) {
    if (data.compare(start, 4, "<!--") == 0) {
        std::size_t end = data.find("-->", start + 4);
        return end == std::string::npos ? data.size() : end + 3;
    }
    if (data.compare(start, 9, "<![CDATA[") == 0) {
        std::size_t end = data.find("]]>", start + 9);
        return end == std::string::npos ? data.size() : end + 3;
    }
    if (data.compare(start, 2, "<?") == 0) {
        std::size_t end = data.find("?>", start + 2);
        return end == std::string::npos ? data.size() : end + 2;
    }
    bool quote = false;
    char quote_char = 0;
    for (std::size_t i = start + 1; i < data.size(); ++i) {
        char c = data[i];
        if (quote) {
            if (c == quote_char) quote = false;
            continue;
        }
        if (c == '"' || c == '\'') {
            quote = true;
            quote_char = c;
        } else if (c == '>') {
            return i + 1;
        }
    }
    return data.size();
}

void addCut(std::vector<ByteOffset>& cuts, ByteOffset position,
            ByteOffset size) {
    if (position == 0 || position >= size) return;
    cuts.push_back(position);
}

std::vector<ByteOffset> buildCuts(const std::string& data, ChunkMode mode,
                                  std::size_t chunk_size) {
    const ByteOffset size = static_cast<ByteOffset>(data.size());
    std::vector<ByteOffset> cuts;
    cuts.reserve(std::min<std::size_t>(data.size() / 2 + 2, 200000));

    auto addFixed = [&](std::size_t step) {
        for (ByteOffset p = step; p < size; p += step) cuts.push_back(p);
    };

    if (mode == ChunkMode::Whole) {
        cuts.push_back(size);
        return cuts;
    }
    if (mode == ChunkMode::Byte) {
        cuts.resize(data.size());
        for (std::size_t i = 0; i < data.size(); ++i) cuts[i] = i + 1;
        return cuts;
    }
    if (mode == ChunkMode::Fixed) {
        addFixed(chunk_size == 0 ? 65536 : chunk_size);
        cuts.push_back(size);
        std::sort(cuts.begin(), cuts.end());
        cuts.erase(std::unique(cuts.begin(), cuts.end()), cuts.end());
        return cuts;
    }
    if (mode == ChunkMode::Burst) {
        static const std::size_t sizes[] = {1, 3, 7, 16, 64, 256, 1024, 4096,
                                           65536, 1, 2, 5, 13, 128, 8192,
                                           32768, 2048};
        ByteOffset p = 0;
        std::size_t pattern = 0;
        while (p < size) {
            ByteOffset step = sizes[pattern++ % std::size(sizes)];
            p += std::min<ByteOffset>(step, size - p);
            cuts.push_back(p);
        }
        return cuts;
    }

    addFixed(mode == ChunkMode::Utf8 ? 4096 : 8192);

    for (std::size_t i = 0; i < data.size(); ++i) {
        unsigned char c = static_cast<unsigned char>(data[i]);
        if (mode == ChunkMode::Utf8 && c >= 0x80 &&
            ((c & 0xE0) == 0xC0 || (c & 0xF0) == 0xE0 ||
             (c & 0xF8) == 0xF0)) {
            addCut(cuts, static_cast<ByteOffset>(i + 1), size);
        }

        if (c == '<' && (i + 1 < data.size())) {
            std::size_t end = findMarkupEnd(data, i);
            if (mode == ChunkMode::TagMid || mode == ChunkMode::Probe) {
                ByteOffset middle = static_cast<ByteOffset>(i + (end - i) / 2);
                addCut(cuts, middle, size);
            }
            if (mode == ChunkMode::Probe) {
                if (data.compare(i, 9, "<![CDATA[") == 0) {
                    addCut(cuts, i + 3, size);
                    addCut(cuts, i + 8, size);
                } else if (data.compare(i, 4, "<!--") == 0) {
                    addCut(cuts, i + 2, size);
                    addCut(cuts, i + 3, size);
                } else if (data.compare(i, 2, "<?") == 0) {
                    addCut(cuts, i + 1, size);
                }
            }
        }

        if (mode == ChunkMode::Probe) {
            if (data.compare(i, 3, "]]>") == 0) {
                addCut(cuts, i + 1, size);
                addCut(cuts, i + 2, size);
            }
            if (data.compare(i, 3, "-->") == 0) {
                addCut(cuts, i + 1, size);
                addCut(cuts, i + 2, size);
            }
            if (data.compare(i, 2, "?>") == 0) {
                addCut(cuts, i + 1, size);
            }
        }
    }

    cuts.push_back(size);
    std::sort(cuts.begin(), cuts.end());
    cuts.erase(std::unique(cuts.begin(), cuts.end()), cuts.end());
    return cuts;
}

double percentileNs(std::vector<std::uint64_t> values, double percentile) {
    if (values.empty()) return 0.0;
    std::sort(values.begin(), values.end());
    std::size_t index = static_cast<std::size_t>(std::ceil(percentile * values.size())) - 1;
    index = std::min(index, values.size() - 1);
    return static_cast<double>(values[index]);
}

long currentPeakRssKb() {
    std::ifstream status("/proc/self/status");
    std::string line;
    while (std::getline(status, line)) {
        if (line.rfind("VmHWM:", 0) == 0) {
            try {
                return std::stol(line.substr(7));
            } catch (const std::exception&) {
                break;
            }
        }
    }
    struct rusage usage {};
    getrusage(RUSAGE_SELF, &usage);
    return usage.ru_maxrss;
}

struct StreamingPass {
    double wall_seconds = 0.0;
    double feed_seconds = 0.0;
    std::uint64_t bytes = 0;
    std::vector<std::uint64_t> latencies;
};

StreamingPass runStreamingPass(const std::string& input, ChunkMode mode,
                               std::size_t chunk_size) {
    std::ifstream stream(input, std::ios::binary);
    if (!stream) throw std::runtime_error("cannot open input file: " + input);

    static const std::size_t burst_sizes[] = {
        1, 3, 7, 16, 64, 256, 1024, 4096, 65536, 1, 2, 5, 13, 128, 8192,
        32768, 2048
    };
    std::vector<char> buffer(65536);
    std::vector<std::uint64_t> latencies;
    brm::StreamMerger merger(brm::ParserOptions{},
                             [&](const brm::RecordResult& record) {
                                 latencies.push_back(record.finalize_ns);
                             });

    auto wall_start = std::chrono::steady_clock::now();
    double feed_seconds = 0.0;
    std::uint64_t bytes = 0;
    std::size_t pattern = 0;

    while (stream) {
        std::size_t wanted = 1 << 20;
        if (mode == ChunkMode::Byte) wanted = 1;
        else if (mode == ChunkMode::Fixed) wanted = chunk_size == 0 ? 65536 : chunk_size;
        else if (mode == ChunkMode::Burst)
            wanted = burst_sizes[pattern++ % std::size(burst_sizes)];
        if (wanted > buffer.size()) buffer.resize(wanted);

        stream.read(buffer.data(), static_cast<std::streamsize>(wanted));
        std::streamsize got = stream.gcount();
        if (got <= 0) break;

        auto feed_start = std::chrono::steady_clock::now();
        merger.feed(reinterpret_cast<const std::uint8_t*>(buffer.data()),
                    static_cast<std::size_t>(got));
        auto feed_stop = std::chrono::steady_clock::now();
        feed_seconds += std::chrono::duration<double>(feed_stop - feed_start).count();
        bytes += static_cast<std::uint64_t>(got);
    }

    auto finish_start = std::chrono::steady_clock::now();
    merger.finish();
    auto finish_stop = std::chrono::steady_clock::now();
    feed_seconds += std::chrono::duration<double>(finish_stop - finish_start).count();
    auto wall_stop = std::chrono::steady_clock::now();

    return {
        std::chrono::duration<double>(wall_stop - wall_start).count(),
        feed_seconds,
        bytes,
        std::move(latencies)
    };
}

int runStreamingBenchCommand(const std::string& input, const std::string& mode_name,
                            ChunkMode mode, std::size_t chunk_size, int repeats,
                            const std::string& output) {
    std::string json = "{\"tool\":\"brm-bench\",\"input\":" +
                       brm::jsonQuote(input) + ",\"mode\":" +
                       brm::jsonQuote(mode_name) + ",\"streaming\":true,\"passes\":[";
    double best_throughput = 0.0;
    double worst_p99_ms = 0.0;

    for (int repeat = 0; repeat < repeats; ++repeat) {
        StreamingPass pass = runStreamingPass(input, mode, chunk_size);
        double throughput = static_cast<double>(pass.bytes) / pass.feed_seconds;
        double wall_throughput = static_cast<double>(pass.bytes) / pass.wall_seconds;
        double p99_ns = percentileNs(pass.latencies, 0.99);
        double max_ns = pass.latencies.empty()
                            ? 0.0
                            : static_cast<double>(*std::max_element(
                                  pass.latencies.begin(), pass.latencies.end()));
        best_throughput = std::max(best_throughput, throughput);
        worst_p99_ms = std::max(worst_p99_ms, p99_ns / 1'000'000.0);
        if (repeat) json.push_back(',');
        json += "{\"repeat\":" + std::to_string(repeat + 1) +
                ",\"elapsed_seconds\":" + std::to_string(pass.wall_seconds) +
                ",\"feed_seconds\":" + std::to_string(pass.feed_seconds) +
                ",\"bytes\":" + std::to_string(pass.bytes) +
                ",\"throughput_bytes_per_second\":" + std::to_string(throughput) +
                ",\"wall_throughput_bytes_per_second\":" +
                std::to_string(wall_throughput) +
                ",\"records\":" + std::to_string(pass.latencies.size()) +
                ",\"p99_finalize_ns\":" + std::to_string(p99_ns) +
                ",\"p99_finalize_ms\":" + std::to_string(p99_ns / 1'000'000.0) +
                ",\"max_finalize_ns\":" + std::to_string(max_ns) + "}";
    }
    json += "],\"best_throughput_bytes_per_second\":" +
            std::to_string(best_throughput) +
            ",\"worst_p99_finalize_ms\":" + std::to_string(worst_p99_ms) +
            ",\"threshold_throughput_bytes_per_second\":" +
            std::to_string(6.0 * 1024.0 * 1024.0) +
            ",\"threshold_p99_finalize_ms\":8.0";

    long rss_kb = currentPeakRssKb();
    json += ",\"peak_rss_kb\":" + std::to_string(rss_kb) +
            ",\"peak_rss_mib\":" + std::to_string(rss_kb / 1024.0) + "}";

    if (!output.empty()) {
        std::ofstream out(output, std::ios::binary | std::ios::trunc);
        out << json << '\n';
    } else {
        std::cout << json << '\n';
    }
    return 0;
}

int runGenerate(int argc, char** argv) {
    brm::GenerateOptions options;
    options.profile = optionValue(argc, argv, "--profile", "base");
    options.output_path = optionValue(argc, argv, "--out");
    options.manifest_path = optionValue(argc, argv, "--manifest");
    if (hasFlag(argc, argv, "--seed"))
        options.seed = static_cast<std::uint64_t>(
            std::stoull(optionValue(argc, argv, "--seed", "20261211")));
    if (hasFlag(argc, argv, "--records"))
        options.record_count = std::stoi(optionValue(argc, argv, "--records", "0"));
    if (options.output_path.empty()) {
        std::cerr << "generate requires --out PATH\n";
        return 2;
    }
    return brm::generateCorpus(options);
}

int runParse(int argc, char** argv) {
    std::string input = optionValue(argc, argv, "--input");
    std::string output = optionValue(argc, argv, "--out", "-");
    std::string mode_name = optionValue(argc, argv, "--mode", "burst");
    std::string pending_path = optionValue(argc, argv, "--pending-trace");
    std::string summary_path = optionValue(argc, argv, "--summary");
    std::size_t chunk_size = static_cast<std::size_t>(
        std::stoull(optionValue(argc, argv, "--chunk-size", "65536")));
    if (input.empty()) {
        std::cerr << "parse requires --input PATH\n";
        return 2;
    }

    ChunkMode mode = parseChunkMode(mode_name);
    std::string data = readBinaryFile(input);
    std::vector<ByteOffset> cuts = buildCuts(data, mode, chunk_size);

    std::ofstream out;
    std::ostream* out_stream = &std::cout;
    if (output != "-") {
        out.open(output, std::ios::binary | std::ios::trunc);
        if (!out) throw std::runtime_error("cannot open output: " + output);
        out_stream = &out;
    }

    std::ofstream pending_out;
    if (!pending_path.empty()) {
        pending_out.open(pending_path, std::ios::binary | std::ios::trunc);
        if (!pending_out) throw std::runtime_error("cannot open pending trace: " + pending_path);
    }
    const bool emit_pending_trace = !pending_path.empty();

    brm::ParserOptions parser_options;
    parser_options.recover_malformed = hasFlag(argc, argv, "--recover-malformed");
    brm::StreamMerger merger(parser_options,
                            [&](const brm::RecordResult& record) {
                                *out_stream << brm::recordToJson(record) << '\n';
                            });

    ByteOffset previous = 0;
    std::uint64_t chunk_index = 0;
    for (ByteOffset cut : cuts) {
        merger.feed(reinterpret_cast<const std::uint8_t*>(data.data() + previous),
                    static_cast<std::size_t>(cut - previous));
        previous = cut;
        ++chunk_index;
        if (emit_pending_trace) {
            std::vector<brm::PendingFragment> pending = merger.pendingFragments();
            pending_out << brm::pendingSnapshotToJson(chunk_index, cut, pending)
                        << '\n';
        }
    }
    merger.finish();
    if (out) out.flush();

    if (!summary_path.empty()) {
        std::ofstream summary(summary_path, std::ios::binary | std::ios::trunc);
        summary << brm::metricsToJson(merger.metrics(), data.size()) << '\n';
    }
    return 0;
}

int runBench(int argc, char** argv) {
    std::string input = optionValue(argc, argv, "--input");
    std::string mode_name = optionValue(argc, argv, "--mode", "burst");
    std::string output = optionValue(argc, argv, "--out");
    std::size_t chunk_size = static_cast<std::size_t>(
        std::stoull(optionValue(argc, argv, "--chunk-size", "65536")));
    int repeats = std::stoi(optionValue(argc, argv, "--repeat", "3"));
    if (input.empty()) {
        std::cerr << "bench requires --input PATH\n";
        return 2;
    }

    ChunkMode mode = parseChunkMode(mode_name);
    if (mode == ChunkMode::Whole || mode == ChunkMode::Byte ||
        mode == ChunkMode::Fixed || mode == ChunkMode::Burst) {
        return runStreamingBenchCommand(input, mode_name, mode, chunk_size, repeats,
                                        output);
    }
    std::string data = readBinaryFile(input);
    std::vector<ByteOffset> cuts = buildCuts(data, mode, chunk_size);

    std::string json = "{\"tool\":\"brm-bench\",\"input\":" +
                       brm::jsonQuote(input) + ",\"mode\":" +
                       brm::jsonQuote(mode_name) + ",\"bytes\":" +
                       std::to_string(data.size()) + ",\"passes\":[";
    double best_throughput = 0.0;
    double worst_p99_ms = 0.0;

    for (int repeat = 0; repeat < repeats; ++repeat) {
        std::vector<std::uint64_t> latencies;
        brm::StreamMerger merger(brm::ParserOptions{},
                                 [&](const brm::RecordResult& record) {
                                     latencies.push_back(record.finalize_ns);
                                 });
        auto start = std::chrono::steady_clock::now();
        ByteOffset previous = 0;
        for (ByteOffset cut : cuts) {
            merger.feed(reinterpret_cast<const std::uint8_t*>(data.data() + previous),
                        static_cast<std::size_t>(cut - previous));
            previous = cut;
        }
        merger.finish();
        auto stop = std::chrono::steady_clock::now();
        double seconds = std::chrono::duration<double>(stop - start).count();
        double throughput = static_cast<double>(data.size()) / seconds;
        double p99_ns = percentileNs(latencies, 0.99);
        double max_ns = latencies.empty() ? 0.0
                                          : static_cast<double>(*std::max_element(
                                                latencies.begin(), latencies.end()));
        best_throughput = std::max(best_throughput, throughput);
        worst_p99_ms = std::max(worst_p99_ms, p99_ns / 1'000'000.0);
        if (repeat) json.push_back(',');
        json += "{\"repeat\":" + std::to_string(repeat + 1) +
                ",\"elapsed_seconds\":" + std::to_string(seconds) +
                ",\"throughput_bytes_per_second\":" + std::to_string(throughput) +
                ",\"records\":" + std::to_string(latencies.size()) +
                ",\"p99_finalize_ns\":" + std::to_string(p99_ns) +
                ",\"p99_finalize_ms\":" + std::to_string(p99_ns / 1'000'000.0) +
                ",\"max_finalize_ns\":" + std::to_string(max_ns) + "}";
    }
    json += "],\"best_throughput_bytes_per_second\":" +
            std::to_string(best_throughput) +
            ",\"worst_p99_finalize_ms\":" + std::to_string(worst_p99_ms) +
            ",\"threshold_throughput_bytes_per_second\":" +
            std::to_string(6.0 * 1024.0 * 1024.0) +
            ",\"threshold_p99_finalize_ms\":8.0";

    long rss_kb = currentPeakRssKb();
    json += ",\"peak_rss_kb\":" + std::to_string(rss_kb) +
            ",\"peak_rss_mib\":" + std::to_string(rss_kb / 1024.0) + "}";

    if (!output.empty()) {
        std::ofstream out(output, std::ios::binary | std::ios::trunc);
        out << json << '\n';
    } else {
        std::cout << json << '\n';
    }
    return 0;
}

void printUsage() {
    std::cerr <<
        "brm <command> [options]\n"
        "  generate --profile base|triple|edge|faults --out PATH [--manifest PATH] [--seed N] [--records N]\n"
        "  parse --input PATH --out PATH [--mode whole|byte|tag-mid|utf8|burst|fixed|probe] [--chunk-size N] [--pending-trace PATH] [--summary PATH]\n"
        "  bench --input PATH [--mode burst|byte|tag-mid|utf8|fixed] [--chunk-size N] [--repeat N] [--out PATH]\n"
        "  version\n";
}

} // namespace

int main(int argc, char** argv) {
    try {
        if (argc < 2) {
            printUsage();
            return 2;
        }
        std::string command = argv[1];
        if (command == "version") {
            std::cout << "bird-ringing-merge 1.0.0\n";
            return 0;
        }
        if (command == "generate") return runGenerate(argc, argv);
        if (command == "parse") return runParse(argc, argv);
        if (command == "bench") return runBench(argc, argv);
        printUsage();
        return 2;
    } catch (const std::exception& error) {
        std::cerr << "brm failed: " << error.what() << '\n';
        return 1;
    }
}
