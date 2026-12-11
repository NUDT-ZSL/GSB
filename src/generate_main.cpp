#include "gsb/generator.hpp"
#include "gsb/json.hpp"

#include <cerrno>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <limits>
#include <string>
#include <vector>

namespace {

void print_help() {
    std::cout
        << "Usage: gsb_generate --output DIR [options]\n"
        << "\n"
        << "Options:\n"
        << "  --samples N                 Number of samples (default 1000)\n"
        << "  --points N                  Fixed points per record (default 64)\n"
        << "  --point-width N             Bytes per point: 1, 2, or 4 (default 1)\n"
        << "  --labels N                  Valid label domain 0..N-1 (default 16)\n"
        << "  --shards N                  Number of fixed-width files (default 1)\n"
        << "  --seed N                    Deterministic PRNG seed\n"
        << "  --prefix NAME               Shard filename prefix (default samples)\n"
        << "  --no-manifest               Do not write manifest.tsv\n"
        << "  --no-expected               Do not write expected.json\n"
        << "  --help                      Show this help\n";
}

bool parse_u64(const std::string& value, std::uint64_t& out) {
    if (value.empty() || value[0] == '-') {
        return false;
    }
    errno = 0;
    char* end = nullptr;
    const unsigned long long parsed = std::strtoull(value.c_str(), &end, 10);
    if (errno != 0 || end == value.c_str() || *end != '\0') {
        return false;
    }
    out = static_cast<std::uint64_t>(parsed);
    return true;
}

std::string render(const gsb::GenerateResult& result) {
    std::string out;
    out += "{\"ok\":";
    out += result.ok ? "true" : "false";
    if (!result.error.empty()) {
        gsb::json_key(out, "error");
        gsb::json_string(out, result.error);
    }
    gsb::json_key(out, "accepted");
    gsb::json_u64(out, result.accepted);
    gsb::json_key(out, "rejected");
    gsb::json_u64(out, result.rejected);
    gsb::json_key(out, "label_out_of_range");
    gsb::json_u64(out, result.label_out_of_range);
    gsb::json_key(out, "empty_points");
    gsb::json_u64(out, result.empty_points);
    gsb::json_key(out, "padding_points_ignored");
    gsb::json_u64(out, result.padding_points_ignored);
    gsb::json_key(out, "manifest");
    gsb::json_string(out, result.manifest_path);
    gsb::json_key(out, "expected");
    gsb::json_string(out, result.expected_path);
    gsb::json_key(out, "files");
    out.push_back('[');
    for (std::size_t i = 0; i < result.files.size(); ++i) {
        if (i != 0) {
            out.push_back(',');
        }
        const auto& file = result.files[i];
        out.push_back('{');
        gsb::json_key(out, "path");
        gsb::json_string(out, file.path);
        out.push_back(',');
        gsb::json_key(out, "samples");
        gsb::json_u64(out, file.samples);
        out.push_back(',');
        gsb::json_key(out, "bytes");
        gsb::json_u64(out, file.bytes);
        out.push_back('}');
    }
    out += "]}";
    return out;
}

}  // namespace

int main(int argc, char** argv) {
    gsb::GenerateOptions options;
    bool output_set = false;

    for (int i = 1; i < argc; ++i) {
        const std::string arg = argv[i];
        auto next = [&](const char* name) -> const char* {
            if (i + 1 >= argc) {
                std::cerr << "missing value for " << name << "\n";
                std::exit(2);
            }
            return argv[++i];
        };
        auto parse_u32 = [&](const char* name) -> std::uint32_t {
            std::uint64_t value = 0;
            if (!parse_u64(next(name), value) ||
                value > std::numeric_limits<std::uint32_t>::max()) {
                std::cerr << "invalid value for " << name << "\n";
                std::exit(2);
            }
            return static_cast<std::uint32_t>(value);
        };

        if (arg == "--help" || arg == "-h") {
            print_help();
            return 0;
        } else if (arg == "--output" || arg == "-o") {
            options.output_dir = next("--output");
            output_set = true;
        } else if (arg == "--samples") {
            if (!parse_u64(next("--samples"), options.samples)) {
                std::cerr << "invalid --samples\n";
                return 2;
            }
        } else if (arg == "--points") {
            options.points_per_sample = parse_u32("--points");
        } else if (arg == "--point-width") {
            const std::uint32_t value = parse_u32("--point-width");
            if (value != 1 && value != 2 && value != 4) {
                std::cerr << "--point-width must be 1, 2, or 4\n";
                return 2;
            }
            options.point_width = static_cast<std::uint8_t>(value);
        } else if (arg == "--labels") {
            options.label_count = parse_u32("--labels");
        } else if (arg == "--shards") {
            options.shards = parse_u32("--shards");
        } else if (arg == "--seed") {
            if (!parse_u64(next("--seed"), options.seed)) {
                std::cerr << "invalid --seed\n";
                return 2;
            }
        } else if (arg == "--prefix") {
            options.prefix = next("--prefix");
        } else if (arg == "--no-manifest") {
            options.write_manifest = false;
        } else if (arg == "--no-expected") {
            options.write_expected = false;
        } else {
            std::cerr << "unknown option: " << arg << "\n";
            return 2;
        }
    }

    if (!output_set) {
        std::cerr << "--output is required\n";
        return 2;
    }

    const gsb::GenerateResult result = gsb::generate_samples(options);
    std::cout << render(result) << '\n';
    return result.ok ? 0 : 1;
}
