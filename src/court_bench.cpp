#include "court_parser.h"

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

using namespace courtstream;

namespace {

u64 nowNs() {
    return static_cast<u64>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(
            std::chrono::steady_clock::now().time_since_epoch())
            .count());
}

u64 peakRssKib() {
    FILE *status = std::fopen("/proc/self/status", "r");
    if (!status) return 0;
    char line[512];
    u64 peak = 0;
    while (std::fgets(line, sizeof(line), status)) {
        if (std::strncmp(line, "VmHWM:", 6) == 0) {
            std::sscanf(line + 6, "%llu",
                        reinterpret_cast<unsigned long long *>(&peak));
            break;
        }
    }
    std::fclose(status);
    return peak;
}

class CountSink : public RecordSink {
public:
    u64 fields = 0;
    u64 resends = 0;
    u64 objects = 0;
    u64 syntax_errors = 0;

    void onObjectStarted(u64 index, u64) override { objects = index; }
    void onObjectCompleted(u64, u64, u64, u64) override {}
    void onField(const FieldRecord &) override { ++fields; }
    void onResend(const ResendItem &) override { ++resends; }
    void onSyntaxError(u64, const std::string &) override { ++syntax_errors; }
};

class BufferedChunks {
public:
    BufferedChunks(FILE *input, u64 chunk_size, bool byte_mode)
        : input_(input), buffer_(1 << 20), chunk_size_(chunk_size),
          byte_mode_(byte_mode) {}

    bool next(const u8 *&data, size_t &size) {
        if (position_ >= length_) {
            length_ = std::fread(buffer_.data(), 1, buffer_.size(), input_);
            position_ = 0;
            if (length_ == 0) return false;
        }
        if (byte_mode_) {
            data = &buffer_[position_++];
            size = 1;
            return true;
        }
        size = static_cast<size_t>(
            std::min<u64>(chunk_size_, static_cast<u64>(length_ - position_)));
        data = &buffer_[position_];
        position_ += size;
        return true;
    }

private:
    FILE *input_;
    std::vector<u8> buffer_;
    size_t length_ = 0;
    size_t position_ = 0;
    u64 chunk_size_;
    bool byte_mode_;
};

class PlannedChunks {
public:
    PlannedChunks(FILE *input, bool escape_mode)
        : input_(input), source_(65536), escape_mode_(escape_mode) {}

    bool next(std::vector<u8> &chunk) {
        chunk.clear();
        while (chunk.size() < max_chunk_) {
            if (source_position_ >= source_length_) {
                source_length_ = std::fread(source_.data(), 1, source_.size(), input_);
                source_position_ = 0;
                if (source_length_ == 0) return !chunk.empty();
            }
            const u8 byte = source_[source_position_++];
            chunk.push_back(byte);
            bool cut = false;
            if (escape_mode_) {
                cut = observeEscape(byte);
            } else if ((byte & 0x80u) != 0 &&
                       ((byte & 0xe0u) == 0xc0u || (byte & 0xf0u) == 0xe0u ||
                        (byte & 0xf8u) == 0xf0u)) {
                cut = true;
            }
            if (cut || chunk.size() >= max_chunk_) return true;
        }
        return true;
    }

private:
    bool observeEscape(u8 byte) {
        if (!in_string_) {
            if (byte == '"') in_string_ = true;
            return false;
        }
        if (escape_pending_) {
            escape_pending_ = false;
            return false;
        }
        if (byte == '\\') {
            escape_pending_ = true;
            return true;
        }
        if (byte == '"') in_string_ = false;
        return false;
    }

    FILE *input_;
    std::vector<u8> source_;
    size_t source_length_ = 0;
    size_t source_position_ = 0;
    bool escape_mode_;
    bool in_string_ = false;
    bool escape_pending_ = false;
    static constexpr size_t max_chunk_ = 4096;
};

class BurstChunks {
public:
    explicit BurstChunks(FILE *input) : input_(input) {}

    bool next(std::vector<u8> &chunk) {
        u64 desired;
        if ((index_ & 1u) == 0) {
            lcg_ = lcg_ * 1664525u + 1013904223u;
            desired = 1 + static_cast<u64>(lcg_ % 256u);
        } else {
            lcg_ = lcg_ * 1664525u + 1013904223u;
            desired = 262144 + static_cast<u64>(lcg_ % (1024u * 1024u - 262144 + 1));
        }
        ++index_;
        chunk.resize(static_cast<size_t>(desired));
        size_t total = 0;
        while (total < chunk.size()) {
            const size_t read_count =
                std::fread(chunk.data() + total, 1, chunk.size() - total, input_);
            if (read_count == 0) break;
            total += read_count;
        }
        chunk.resize(total);
        return total != 0;
    }

private:
    FILE *input_;
    u64 index_ = 0;
    u32 lcg_ = 0x12345678u;
};

struct PassResult {
    u64 bytes = 0;
    u64 chunks = 0;
    u64 wall_ns = 0;
    u64 objects = 0;
    u64 fields = 0;
    u64 resends = 0;
    u64 syntax_errors = 0;
};

PassResult runPass(const std::string &input_path, const std::string &mode,
                   u64 block_size, bool measure_latency,
                   LatencyHistogram *histogram) {
    FILE *input = std::fopen(input_path.c_str(), "rb");
    if (!input) throw std::runtime_error("cannot open input: " + input_path);

    CountSink sink;
    StreamParser parser(sink);
    PassResult result;
    const u64 start = nowNs();

    auto feed = [&](const u8 *data, size_t size) {
        if (measure_latency && histogram) {
            const u64 before = nowNs();
            parser.feed(data, size);
            histogram->record(nowNs() - before);
        } else {
            parser.feed(data, size);
        }
        result.bytes += size;
        ++result.chunks;
    };

    if (mode == "fixed" || mode == "byte") {
        BufferedChunks reader(input, block_size, mode == "byte");
        const u8 *data = nullptr;
        size_t size = 0;
        while (reader.next(data, size)) feed(data, size);
    } else if (mode == "escape_mid" || mode == "utf8_mid") {
        PlannedChunks reader(input, mode == "escape_mid");
        std::vector<u8> chunk;
        while (reader.next(chunk)) feed(chunk.data(), chunk.size());
    } else if (mode == "burst") {
        BurstChunks reader(input);
        std::vector<u8> chunk;
        while (reader.next(chunk)) feed(chunk.data(), chunk.size());
    } else {
        std::fclose(input);
        throw std::runtime_error("unknown mode: " + mode);
    }

    parser.finish();
    result.wall_ns = nowNs() - start;
    result.objects = parser.object_count();
    result.fields = sink.fields;
    result.resends = sink.resends;
    result.syntax_errors = parser.syntax_error_count();
    std::fclose(input);
    return result;
}

void printJsonNumber(std::string &out, double value) {
    char buffer[64];
    std::snprintf(buffer, sizeof(buffer), "%.6f", value);
    out += buffer;
}

} // namespace

int main(int argc, char **argv) {
    std::string input;
    std::string mode = "all";
    std::string output;
    u64 block_size = 65536;
    u64 repeat = 1;

    for (int i = 1; i < argc; ++i) {
        std::string arg = argv[i];
        auto next = [&]() -> std::string {
            if (i + 1 >= argc) throw std::runtime_error("missing value for " + arg);
            return argv[++i];
        };
        if (arg == "--input" || arg == "-i") input = next();
        else if (arg == "--mode") mode = next();
        else if (arg == "--output" || arg == "-o") output = next();
        else if (arg == "--block-size") block_size = std::stoull(next());
        else if (arg == "--repeat") repeat = std::stoull(next());
        else if (arg == "--help" || arg == "-h") {
            std::cout << "court-bench --input FILE [--mode all|byte|escape_mid|utf8_mid|burst] "
                         "[--output JSON] [--repeat N] [--block-size N]\n";
            return 0;
        } else {
            std::cerr << "unknown argument: " << arg << '\n';
            return 2;
        }
    }
    if (input.empty()) {
        std::cerr << "error: --input is required\n";
        return 2;
    }

    std::vector<std::string> modes;
    if (mode == "all") modes = {"byte", "escape_mid", "utf8_mid", "burst"};
    else modes.push_back(mode);

    std::string json = "{\n  \"schema\": \"court-bench/v1\",\n";
    json += "  \"input\": " + quoteJson(input) + ",\n";
    json += "  \"repeat\": " + std::to_string(repeat) + ",\n";
    json += "  \"peak_rss_kib\": " + std::to_string(peakRssKib()) + ",\n";
    json += "  \"modes\": [\n";

    try {
        for (size_t mi = 0; mi < modes.size(); ++mi) {
            const std::string &current = modes[mi];
            PassResult best;
            u64 best_wall = UINT64_MAX;
            for (u64 attempt = 0; attempt < std::max<u64>(1, repeat); ++attempt) {
                PassResult pass = runPass(input, current, block_size, false, nullptr);
                if (pass.wall_ns < best_wall) {
                    best_wall = pass.wall_ns;
                    best = pass;
                }
            }

            LatencyHistogram histogram;
            PassResult latency_pass = runPass(input, current, block_size, true, &histogram);
            const double seconds = static_cast<double>(best.wall_ns) / 1.0e9;
            const double mib = seconds > 0 ? (best.bytes / 1048576.0) / seconds : 0.0;
            const double mb = seconds > 0 ? (best.bytes / 1.0e6) / seconds : 0.0;

            json += "    {\n";
            json += "      \"mode\": " + quoteJson(current) + ",\n";
            json += "      \"input_bytes\": " + std::to_string(best.bytes) + ",\n";
            json += "      \"chunks\": " + std::to_string(best.chunks) + ",\n";
            json += "      \"objects\": " + std::to_string(best.objects) + ",\n";
            json += "      \"fields\": " + std::to_string(best.fields) + ",\n";
            json += "      \"resends\": " + std::to_string(best.resends) + ",\n";
            json += "      \"syntax_errors\": " + std::to_string(best.syntax_errors) + ",\n";
            json += "      \"best_wall_ns\": " + std::to_string(best.wall_ns) + ",\n";
            json += "      \"throughput_mib_per_s\": ";
            printJsonNumber(json, mib);
            json += ",\n      \"throughput_decimal_mb_per_s\": ";
            printJsonNumber(json, mb);
            json += ",\n      \"latency_pass_wall_ns\": " +
                    std::to_string(latency_pass.wall_ns) + ",\n";
            json += "      \"latency\": {\n";
            json += "        \"samples\": " + std::to_string(histogram.count()) + ",\n";
            json += "        \"max_ns\": " + std::to_string(histogram.max_ns()) + ",\n";
            json += "        \"p95_ns_upper\": " +
                    std::to_string(histogram.percentileUpperNs(0.95)) + ",\n";
            json += "        \"p99_ns_upper\": " +
                    std::to_string(histogram.percentileUpperNs(0.99)) + "\n";
            json += "      }\n";
            json += "    }";
            json += (mi + 1 == modes.size() ? "\n" : ",\n");

            std::cout << current << " MiB/s=" << mib
                      << " decimal_MB/s=" << mb
                      << " p95_us_upper=" << histogram.percentileUpperNs(0.95) / 1000
                      << " max_us=" << histogram.max_ns() / 1000
                      << " chunks=" << best.chunks << '\n';
        }
        json += "  ]\n}\n";

        if (!output.empty()) {
            FILE *out = std::fopen(output.c_str(), "wb");
            if (!out) throw std::runtime_error("cannot open output: " + output);
            std::fwrite(json.data(), 1, json.size(), out);
            std::fclose(out);
        } else {
            std::cout << json;
        }
        return 0;
    } catch (const std::exception &error) {
        std::cerr << "bench fatal: " << error.what() << '\n';
        return 2;
    }
}
