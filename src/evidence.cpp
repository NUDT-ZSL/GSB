#include "gsb/runner.hpp"

#include <iomanip>
#include <sstream>

namespace gsb {

std::string json_escape(std::string_view text) {
    std::string result;
    result.reserve(text.size() + 8);
    for (const char ch : text) {
        switch (ch) {
            case '"':
                result.append("\\\"");
                break;
            case '\\':
                result.append("\\\\");
                break;
            case '\b':
                result.append("\\b");
                break;
            case '\f':
                result.append("\\f");
                break;
            case '\n':
                result.append("\\n");
                break;
            case '\r':
                result.append("\\r");
                break;
            case '\t':
                result.append("\\t");
                break;
            default:
                if (static_cast<unsigned char>(ch) < 0x20U) {
                    std::ostringstream escaped;
                    escaped << "\\u" << std::hex << std::setw(4) << std::setfill('0')
                            << static_cast<unsigned int>(static_cast<unsigned char>(ch));
                    result.append(escaped.str());
                } else {
                    result.push_back(ch);
                }
                break;
        }
    }
    return result;
}

namespace {

void write_bool(std::ostream& out, bool value) {
    out << (value ? "true" : "false");
}

}  // namespace

void write_summary_json(const ReplaySummary& summary, std::ostream& out) {
    out << std::fixed << std::setprecision(3);
    out << "{\n";
    out << "  \"schema\": \"gsb-summary-v1\",\n";
    out << "  \"label\": \"" << json_escape(summary.label) << "\",\n";
    out << "  \"streams\": " << summary.streams << ",\n";
    out << "  \"input_bytes\": " << summary.input_bytes << ",\n";
    out << "  \"input_digest_fnv1a64\": \"" << std::hex << summary.input_digest << std::dec
        << "\",\n";
    out << "  \"chunks_digest_fnv1a64\": \"" << std::hex << summary.chunks_digest << std::dec
        << "\",\n";
    out << "  \"chunk_events\": " << summary.chunk_events << ",\n";
    out << "  \"snapshot_events\": " << summary.snapshot_events << ",\n";
    out << "  \"elapsed_ns\": " << summary.elapsed_ns << ",\n";
    out << "  \"throughput_mib_s\": " << summary.throughput_mib_s << ",\n";
    out << "  \"p99_chunk_ns_upper\": " << summary.p99_chunk_ns_upper << ",\n";
    out << "  \"max_chunk_ns\": " << summary.max_chunk_ns << ",\n";
    out << "  \"peak_rss_bytes\": " << summary.peak_rss_bytes << ",\n";
    out << "  \"peak_rss_per_input\": "
        << (summary.input_bytes == 0
                ? 0.0
                : static_cast<double>(summary.peak_rss_bytes) /
                      static_cast<double>(summary.input_bytes))
        << ",\n";
    out << "  \"completed_docs\": " << summary.completed_docs << ",\n";
    out << "  \"expected_docs\": " << summary.expected_docs << ",\n";
    out << "  \"expected_sensor_decisions\": " << summary.expected_sensor_decisions << ",\n";
    out << "  \"boundary_consistency\": " << std::setprecision(9)
        << summary.boundary_consistency << ",\n";
    out << "  \"generation_consistency\": " << std::setprecision(9)
        << summary.generation_consistency << ",\n";
    out << std::setprecision(3);
    out << "  \"boundary_mismatches\": " << summary.boundary_mismatches << ",\n";
    out << "  \"sensor_count_mismatches\": " << summary.sensor_count_mismatches << ",\n";
    out << "  \"generation_mismatches\": " << summary.generation_mismatches << ",\n";
    out << "  \"false_continuations\": " << summary.false_continuations << ",\n";
    out << "  \"false_resets\": " << summary.false_resets << ",\n";
    out << "  \"extra_sensors\": " << summary.extra_sensors << ",\n";
    out << "  \"max_source_generation_errors\": " << summary.max_source_generation_errors
        << ",\n";
    out << "  \"max_interface_generation_errors\": "
        << summary.max_interface_generation_errors << ",\n";
    out << "  \"pending_snapshots\": " << summary.pending_snapshots << ",\n";
    out << "  \"pending_fields\": " << summary.pending_fields << ",\n";
    out << "  \"pending_invariant_failures\": " << summary.pending_invariant_failures << ",\n";
    out << "  \"final_pending_docs\": " << summary.final_pending_docs << ",\n";
    out << "  \"evidence_stored\": " << summary.evidence_stored << ",\n";
    out << "  \"evidence_dropped\": " << summary.evidence_dropped << ",\n";
    out << "  \"malformed_tags\": " << summary.malformed_tags << ",\n";
    out << "  \"unmatched_close_tags\": " << summary.unmatched_close_tags << ",\n";
    out << "  \"numeric_errors\": " << summary.numeric_errors << ",\n";
    out << "  \"numeric_fields_completed\": " << summary.numeric_fields_completed << ",\n";
    out << "  \"ok\": ";
    write_bool(out, summary.ok);
    out << "\n}\n";
}

}  // namespace gsb
