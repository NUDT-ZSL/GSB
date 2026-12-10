#include "aerowx/generator.hpp"
#include "aerowx/json.hpp"
#include "aerowx/output.hpp"
#include "aerowx/reference.hpp"
#include "aerowx/runner.hpp"

#include <algorithm>
#include <cerrno>
#include <charconv>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <limits>
#include <memory>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

namespace {

struct Args {
    std::vector<std::string> values;

    bool has(std::string_view key) const {
        for (const auto& value : values) {
            if (value == key) {
                return true;
            }
        }
        return false;
    }

    std::string get(std::string_view key, std::string fallback = {}) const {
        const std::string with_equals = std::string(key) + "=";
        for (std::size_t i = 0; i < values.size(); ++i) {
            if (values[i] == key && i + 1U < values.size()) {
                return values[i + 1U];
            }
            if (values[i].size() > with_equals.size() &&
                values[i].compare(0U, with_equals.size(), with_equals) == 0) {
                return values[i].substr(with_equals.size());
            }
        }
        return fallback;
    }

    std::uint64_t get_u64(std::string_view key, std::uint64_t fallback) const {
        const std::string text = get(key);
        if (text.empty()) {
            return fallback;
        }
        std::uint64_t value = 0U;
        const auto parsed =
            std::from_chars(text.data(), text.data() + text.size(), value);
        if (parsed.ec != std::errc{} || parsed.ptr != text.data() + text.size()) {
            return fallback;
        }
        return value;
    }
};

std::string profile_summary(const aerowx::ProfileResult& result,
                            const Args& args) {
    std::string line;
    line.reserve(640U);
    line += "{\"kind\":\"profile_summary\"";
    line += ",\"profile\":" + aerowx::json_quote(
        aerowx::profile_name(result.profile));
    line += ",\"ok\":" + aerowx::json_bool(result.ok);
    line += ",\"input_bytes\":" + aerowx::json_number(result.file_bytes);
    line += ",\"chunks\":" + aerowx::json_number(result.chunks);
    line += ",\"elapsed_s\":" + aerowx::json_float(result.elapsed_seconds, 6);
    line += ",\"throughput_mib_s\":" +
            aerowx::json_float(result.throughput_mib_s, 3);
    line += ",\"p99_chunk_ns\":" + aerowx::json_number(result.p99_ns);
    line += ",\"max_chunk_ns\":" +
            aerowx::json_number(result.max_chunk_ns);
    line += ",\"peak_rss_mib\":" +
            aerowx::json_float(result.peak_rss_mib, 3);
    line += ",\"records\":" +
            aerowx::json_number(result.stats.records_total);
    line += ",\"broadcastable\":" +
            aerowx::json_number(result.stats.accepted_records);
    line += ",\"duplicates\":" +
            aerowx::json_number(result.stats.duplicate_records);
    line += ",\"rejected\":" +
            aerowx::json_number(result.stats.rejected_records);
    line += ",\"unique_broadcastable\":" +
            aerowx::json_number(result.stats.broadcastable_unique);
    line += ",\"pending_observations\":" +
            aerowx::json_number(result.stats.pending_observations);
    line += ",\"pending_after_finish\":" +
            aerowx::json_number(result.stats.pending_after_finish);
    line += ",\"density_label\":" +
            aerowx::json_quote(args.get("--density", "unspecified"));
    if (!result.error.empty()) {
        line += ",\"error\":" + aerowx::json_quote(result.error);
    }
    line += "}\n";
    return line;
}

std::vector<aerowx::ChunkProfile> requested_profiles(const Args& args,
                                                     bool default_all) {
    const std::string requested = args.get("--profile");
    std::vector<aerowx::ChunkProfile> profiles;
    if (requested.empty() || requested == "all") {
        if (!default_all) {
            profiles.push_back(aerowx::ChunkProfile::Burst);
        } else {
            profiles = {
                aerowx::ChunkProfile::Byte,
                aerowx::ChunkProfile::Escape,
                aerowx::ChunkProfile::Utf8,
                aerowx::ChunkProfile::Burst,
                aerowx::ChunkProfile::Junction,
            };
        }
        return profiles;
    }

    std::size_t start = 0U;
    while (start <= requested.size()) {
        const std::size_t comma = requested.find(',', start);
        const std::string_view token = comma == std::string::npos
            ? std::string_view(requested).substr(start)
            : std::string_view(requested).substr(start, comma - start);
        aerowx::ChunkProfile profile;
        if (!aerowx::parse_profile(token, profile)) {
            std::fprintf(stderr, "unknown profile: %.*s\n",
                         static_cast<int>(token.size()), token.data());
            return {};
        }
        profiles.push_back(profile);
        if (comma == std::string::npos) {
            break;
        }
        start = comma + 1U;
    }
    return profiles;
}

int command_generate(const Args& args) {
    aerowx::GenerateOptions options;
    options.data_path = args.get("--data");
    options.reference_path = args.get("--reference");
    options.count = args.get_u64("--count", options.count);
    options.seed = static_cast<std::uint32_t>(
        args.get_u64("--seed", options.seed));
    options.dense = args.has("--dense");
    options.corrupt = args.has("--corrupt");
    if (options.data_path.empty() || options.reference_path.empty()) {
        std::fprintf(stderr,
                     "generate requires --data FILE --reference FILE\n");
        return 2;
    }

    const aerowx::GenerateResult result = aerowx::generate_corpus(options);
    std::printf(
        "{\"kind\":\"generate\",\"ok\":%s,\"records\":%llu,\"bytes\":%llu,"
        "\"accepted\":%llu,\"duplicates\":%llu,\"rejected\":%llu,\"dense\":%s,"
        "\"corrupt\":%s",
        aerowx::json_bool(result.ok).c_str(),
        static_cast<unsigned long long>(result.records),
        static_cast<unsigned long long>(result.bytes),
        static_cast<unsigned long long>(result.accepted),
        static_cast<unsigned long long>(result.duplicates),
        static_cast<unsigned long long>(result.rejected),
        aerowx::json_bool(options.dense).c_str(),
        aerowx::json_bool(options.corrupt).c_str());
    if (!result.error.empty()) {
        std::printf(",\"error\":%s", aerowx::json_quote(result.error).c_str());
    }
    std::printf("}\n");
    return result.ok ? 0 : 1;
}

int command_parse(const Args& args) {
    const std::string input = args.get("--input");
    if (input.empty()) {
        std::fprintf(stderr, "parse requires --input FILE\n");
        return 2;
    }
    const auto profiles = requested_profiles(args, false);
    if (profiles.empty()) {
        return 2;
    }
    const std::string records_path = args.get("--records");
    const std::string audit_path = args.get("--audit");

    std::unique_ptr<aerowx::JsonlRecordSink> record_sink;
    aerowx::AuditTrail audit;
    std::vector<aerowx::RecordSink*> sinks;
    if (!records_path.empty()) {
        record_sink = std::make_unique<aerowx::JsonlRecordSink>(records_path);
        if (!record_sink->ok()) {
            std::fprintf(stderr, "%s\n", record_sink->error().c_str());
            return 1;
        }
        sinks.push_back(record_sink.get());
    }
    if (!audit_path.empty()) {
        sinks.push_back(&audit);
    }
    aerowx::MultiSink multi(sinks);

    aerowx::GatewayOptions gateway_options;
    gateway_options.capture_raw_body = true;
    gateway_options.capture_decoded_offsets = false;
    gateway_options.recover_at_header_line = true;
    const std::uint64_t reorder = args.get_u64(
        "--max-reorder-bytes", gateway_options.reorder_capacity_bytes);
    gateway_options.reorder_capacity_bytes =
        static_cast<std::size_t>(reorder);

    const aerowx::ProfileResult result = aerowx::run_profile(
        input, profiles.front(), args.get("--reference"), gateway_options,
        sinks.empty() ? nullptr : &multi);
    bool ok = result.ok;
    if (record_sink && !record_sink->ok()) {
        std::fprintf(stderr, "%s\n", record_sink->error().c_str());
        ok = false;
    }

    if (!audit_path.empty()) {
        const bool audit_ok =
            audit.write(audit_path, result.stats, aerowx::PendingView{});
        if (!audit_ok) {
            std::fprintf(stderr, "unable to write audit archive\n");
            ok = false;
        }
    }

    std::printf("%s", profile_summary(result, args).c_str());
    if (!audit_path.empty()) {
        std::printf(
            "{\"kind\":\"audit_summary\",\"archive_bytes\":%llu,"
            "\"retained_details\":%llu,\"retained_reject_anchors\":%llu,"
            "\"dropped_details\":%llu,\"dropped_reject_anchors\":%llu,"
            "\"truncated\":%s}\n",
            static_cast<unsigned long long>(audit.archive_bytes()),
            static_cast<unsigned long long>(audit.retained_details()),
            static_cast<unsigned long long>(audit.retained_reject_anchors()),
            static_cast<unsigned long long>(audit.dropped_details()),
            static_cast<unsigned long long>(audit.dropped_reject_anchors()),
            aerowx::json_bool(audit.truncated()).c_str());
    }
    return ok ? 0 : 1;
}

int command_compare(const Args& args) {
    const std::string input = args.get("--input");
    const std::string reference = args.get("--reference");
    if (input.empty() || reference.empty()) {
        std::fprintf(stderr,
                     "compare requires --input FILE --reference FILE\n");
        return 2;
    }
    auto profiles = requested_profiles(args, true);
    if (profiles.empty()) {
        return 2;
    }

    bool all_ok = true;
    for (const auto profile : profiles) {
        aerowx::ReferenceCompareSink sink(reference);
        if (!sink.opened()) {
            std::fprintf(stderr, "unable to open reference: %s\n",
                         reference.c_str());
            return 1;
        }
        aerowx::GatewayOptions options;
        options.capture_raw_body = true;
        options.capture_decoded_offsets = true;
        options.recover_at_header_line = true;
        const aerowx::ProfileResult result = aerowx::run_profile(
            input, profile, reference, options, &sink);
        const aerowx::CompareResult comparison = sink.finish();
        const bool consistent =
            result.ok && result.stats.pending_after_finish == 0U &&
            comparison.differing_records == 0U &&
            !comparison.reference_extra && !comparison.actual_extra &&
            comparison.expected_records == comparison.actual_records;
        all_ok = all_ok && consistent;
        std::printf(
            "{\"kind\":\"comparison\",\"profile\":%s,\"ok\":%s,"
            "\"expected_records\":%llu,\"actual_records\":%llu,"
            "\"differing_records\":%llu,\"first_diff_byte\":",
            aerowx::json_quote(aerowx::profile_name(profile)).c_str(),
            aerowx::json_bool(consistent).c_str(),
            static_cast<unsigned long long>(comparison.expected_records),
            static_cast<unsigned long long>(comparison.actual_records),
            static_cast<unsigned long long>(comparison.differing_records));
        if (comparison.has_first_diff) {
            std::printf("%llu",
                        static_cast<unsigned long long>(
                            comparison.first_diff_byte));
        } else {
            std::printf("null");
        }
        std::printf(",\"first_diff_field\":");
        if (comparison.has_first_diff) {
            std::printf("%s",
                        aerowx::json_quote(comparison.first_diff_field).c_str());
        } else {
            std::printf("null");
        }
        std::printf(",\"pending_after_finish\":%llu",
                    static_cast<unsigned long long>(
                        result.stats.pending_after_finish));
        std::printf(",\"expected_accepted\":%llu,\"expected_duplicates\":%llu,"
                    "\"expected_rejected\":%llu,\"false_broadcast\":%llu,"
                    "\"false_reject\":%llu",
                    static_cast<unsigned long long>(
                        comparison.expected_accepted),
                    static_cast<unsigned long long>(
                        comparison.expected_duplicates),
                    static_cast<unsigned long long>(
                        comparison.expected_rejected),
                    static_cast<unsigned long long>(
                        comparison.false_broadcast),
                    static_cast<unsigned long long>(
                        comparison.false_reject));
        if (!comparison.sample_differences.empty()) {
            std::printf(",\"samples\":[");
            for (std::size_t i = 0; i < comparison.sample_differences.size();
                 ++i) {
                if (i != 0U) {
                    std::printf(",");
                }
                std::printf("%s",
                            aerowx::json_quote(
                                comparison.sample_differences[i]).c_str());
            }
            std::printf("]");
        }
        if (!result.error.empty()) {
            std::printf(",\"error\":%s",
                        aerowx::json_quote(result.error).c_str());
        }
        std::printf("}\n");
    }
    std::printf("{\"kind\":\"comparison_aggregate\",\"profiles\":%llu,"
                "\"all_ok\":%s}\n",
                static_cast<unsigned long long>(profiles.size()),
                aerowx::json_bool(all_ok).c_str());
    return all_ok ? 0 : 1;
}

int command_bench(const Args& args) {
    const std::string input = args.get("--input");
    const std::string reference = args.get("--reference");
    if (input.empty()) {
        std::fprintf(stderr, "bench requires --input FILE\n");
        return 2;
    }
    auto profiles = requested_profiles(args, true);
    if (profiles.empty()) {
        return 2;
    }
    if (reference.empty()) {
        profiles.erase(
            std::remove(profiles.begin(), profiles.end(),
                        aerowx::ChunkProfile::Junction),
            profiles.end());
        if (profiles.empty()) {
            std::fprintf(stderr,
                         "bench junction profile requires --reference FILE\n");
            return 2;
        }
    }

    std::vector<aerowx::ProfileResult> results;
    results.reserve(profiles.size());
    for (const auto profile : profiles) {
        aerowx::GatewayOptions options;
        options.capture_raw_body = false;
        options.capture_decoded_offsets = false;
        options.recover_at_header_line = true;
        results.push_back(aerowx::run_profile(
            input, profile, reference, options, nullptr));
    }

    const aerowx::ProfileResult* burst = nullptr;
    for (const auto& result : results) {
        if (result.profile == aerowx::ChunkProfile::Burst) {
            burst = &result;
            break;
        }
    }

    bool all_ok = true;
    double minimum_ratio = std::numeric_limits<double>::infinity();
    for (const auto& result : results) {
        const double ratio =
            burst != nullptr && burst->throughput_mib_s > 0.0
                ? result.throughput_mib_s / burst->throughput_mib_s
                : 0.0;
        minimum_ratio = std::min(minimum_ratio, ratio);
        const bool ratio_ok = ratio >= 0.7;
        const bool p99_ok = result.p99_ns <= 3'000'000U;
        const bool max_ok = result.max_chunk_ns <= 25'000'000U;
        const bool memory_ok = result.peak_rss_mib <= 192.0;
        const bool pending_ok = result.stats.pending_after_finish == 0U;
        const bool ok =
            result.ok && ratio_ok && p99_ok && max_ok && memory_ok && pending_ok;
        all_ok = all_ok && ok;
        std::printf("%s", profile_summary(result, args).c_str());
        std::printf(
            "{\"kind\":\"limit_check\",\"profile\":%s,\"throughput_ratio\":%s,"
            "\"ratio_ok\":%s,\"p99_ok\":%s,\"max_ok\":%s,\"memory_ok\":%s,"
            "\"pending_ok\":%s,\"ok\":%s}\n",
            aerowx::json_quote(aerowx::profile_name(result.profile)).c_str(),
            aerowx::json_float(ratio, 4).c_str(),
            aerowx::json_bool(ratio_ok).c_str(),
            aerowx::json_bool(p99_ok).c_str(),
            aerowx::json_bool(max_ok).c_str(),
            aerowx::json_bool(memory_ok).c_str(),
            aerowx::json_bool(pending_ok).c_str(),
            aerowx::json_bool(ok).c_str());
    }

    std::printf(
        "{\"kind\":\"bench_aggregate\",\"profiles\":%llu,"
        "\"minimum_throughput_ratio\":%s,\"all_ok\":%s,"
        "\"limits\":{\"throughput_ratio_min\":0.7,\"p99_ns_max\":3000000,"
        "\"max_chunk_ns_max\":25000000,\"peak_rss_mib_max\":192}}\n",
        static_cast<unsigned long long>(results.size()),
        aerowx::json_float(minimum_ratio, 4).c_str(),
        aerowx::json_bool(all_ok).c_str());
    return all_ok ? 0 : 1;
}

void print_help() {
    std::printf(
        "aerowx-gateway commands:\n"
        "  generate --data FILE --reference FILE [--count N] [--dense] "
        "[--corrupt] [--seed N]\n"
        "  parse --input FILE [--profile byte|escape|utf8|burst|junction] "
        "[--records FILE] [--audit FILE]\n"
        "  compare --input FILE --reference FILE [--profile all|...]\n"
        "  bench --input FILE [--reference FILE] [--profile all|...] "
        "[--density sparse|dense]\n");
}

} // namespace

int main(int argc, char** argv) {
    if (argc < 2) {
        print_help();
        return 2;
    }
    Args args;
    for (int i = 2; i < argc; ++i) {
        args.values.emplace_back(argv[i]);
    }
    const std::string command = argv[1];
    if (command == "generate") {
        return command_generate(args);
    }
    if (command == "parse") {
        return command_parse(args);
    }
    if (command == "compare") {
        return command_compare(args);
    }
    if (command == "bench") {
        return command_bench(args);
    }
    if (command == "-h" || command == "--help" || command == "help") {
        print_help();
        return 0;
    }
    std::fprintf(stderr, "unknown command: %s\n", command.c_str());
    print_help();
    return 2;
}
