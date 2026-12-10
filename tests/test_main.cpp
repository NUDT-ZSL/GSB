#include "aerowx/gateway.hpp"
#include "aerowx/generator.hpp"
#include "aerowx/output.hpp"
#include "aerowx/reference.hpp"
#include "aerowx/runner.hpp"

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <string>
#include <string_view>
#include <sys/stat.h>
#include <unistd.h>
#include <vector>

namespace {

int failures = 0;
int checks = 0;

void check(bool condition, std::string_view message) {
    ++checks;
    if (!condition) {
        ++failures;
        std::fprintf(stderr, "FAIL: %.*s\n", static_cast<int>(message.size()),
                     message.data());
    }
}

void check_equal(std::uint64_t actual, std::uint64_t expected,
                 std::string_view message) {
    ++checks;
    if (actual != expected) {
        ++failures;
        std::fprintf(stderr, "FAIL: %.*s actual=%llu expected=%llu\n",
                     static_cast<int>(message.size()), message.data(),
                     static_cast<unsigned long long>(actual),
                     static_cast<unsigned long long>(expected));
    }
}

class MemorySink : public aerowx::RecordSink {
public:
    void on_record(const aerowx::Record& record) override {
        records.push_back(record);
    }

    std::vector<aerowx::Record> records;
};

std::vector<aerowx::Record> parse_data(
    const std::string& data, std::size_t chunk_size = 1U,
    aerowx::GatewayOptions options = {}) {
    MemorySink sink;
    aerowx::Gateway gateway(options, &sink);
    for (std::size_t i = 0; i < data.size(); i += chunk_size) {
        const std::size_t count = std::min(chunk_size, data.size() - i);
        gateway.receive_in_order(
            reinterpret_cast<const std::uint8_t*>(data.data() + i), count);
    }
    gateway.finish();
    check_equal(gateway.stats().pending_after_finish, 0U,
                "pending list must finish empty");
    return sink.records;
}

void test_single_and_blank() {
    const std::string data =
        "\n\nMETAR KJFK REV0001\nVIS 3200M \\| SHRA \xE2\x98\x81\n=\n\n";
    const auto records = parse_data(data);
    check_equal(records.size(), 1U, "single record count");
    if (records.empty()) {
        return;
    }
    check(records[0].decision == aerowx::Decision::Accepted,
          "single record accepted");
    check(records[0].header.station == "KJFK", "single station");
    check(records[0].header.revision == "REV0001", "single revision");
    check(records[0].body == "VIS 3200M | SHRA \xE2\x98\x81",
          "escaped delimiter decoded");
    check_equal(records[0].start, 2U, "single start offset");

    const auto blanks = parse_data("\n\r\n\n", 3U);
    check_equal(blanks.size(), 0U, "blank-only stream count");
}

void test_duplicates_and_revision_order() {
    const std::string data =
        "METAR ZBAA REV0001\nALPHA \\= ONE\n=\n\n"
        "METAR ZBAA REV0001\nBETA\n=\n\n"
        "TAF AMD ZSPD\nTHIRD\n=\n";
    const auto records = parse_data(data, 7U);
    check_equal(records.size(), 3U, "duplicate stream count");
    if (records.size() != 3U) {
        return;
    }
    check(records[0].decision == aerowx::Decision::Accepted,
          "first duplicate accepted");
    check(records[1].decision == aerowx::Decision::Duplicate,
          "second duplicate marked");
    check(records[1].has_duplicate_of && records[1].duplicate_of == 0U,
          "second duplicate references first");
    check(records[2].header.station == "ZSPD", "TAF revision before station");
    check(records[2].header.revision == "AMD", "TAF AMD ownership");
    check_equal(records[2].header.revision_offset, records[2].start + 4U,
                "TAF AMD revision offset");
}

void test_incremental_utf8_and_escape() {
    const std::string data =
        "METAR ZGGG REV0002\n"
        "WIND \\| \\\\ \\= \xF0\x9F\x9B\xAB \xE2\x9A\xA1\n"
        "=\n";
    const auto records = parse_data(data, 1U);
    check_equal(records.size(), 1U, "byte-split UTF-8 record count");
    if (records.empty()) {
        return;
    }
    check(records[0].decision == aerowx::Decision::Accepted,
          "byte-split UTF-8 accepted");
    check(records[0].body == "WIND | \\ = \xF0\x9F\x9B\xAB \xE2\x9A\xA1",
          "byte-split escapes and UTF-8 body");
}

void test_rejections() {
    {
        const std::string data = "METAR ZUUU REV0003\nVIS 9999\n==\n=\n";
        const auto records = parse_data(data, 1U);
        check_equal(records.size(), 1U, "ambiguous record count");
        check(!records.empty() &&
              records[0].decision == aerowx::Decision::Rejected &&
              records[0].reject == aerowx::RejectReason::AmbiguousEndMarker,
              "ambiguous end rejected");
        check(!records.empty() && records[0].reject_offset == 28U,
              "ambiguous anchor offset");
    }
    {
        const std::string data = "METAR ZSSS REV0004\nBODY\\";
        const auto records = parse_data(data, 1U);
        check(!records.empty() &&
              records[0].reject == aerowx::RejectReason::TrailingEscape,
              "trailing escape rejected");
    }
    {
        const std::string data = "METAR ZSHC REV0005\nBODY\n\\=";
        const auto records = parse_data(data, 1U);
        check(!records.empty() &&
              records[0].reject == aerowx::RejectReason::EscapedEndMarker,
              "escaped-only end marker rejected");
    }
    {
        const std::string data = "METAR VHHH REV0006\nBODY\xE2\x9A";
        const auto records = parse_data(data, 1U);
        check(!records.empty() &&
              records[0].reject == aerowx::RejectReason::TruncatedUtf8,
              "truncated UTF-8 rejected");
    }
    {
        const std::string data = std::string("METAR VIDP REV0007\nBODY") +
                                 static_cast<char>(0x80) + "\n=\n";
        const auto records = parse_data(data, 1U);
        check(!records.empty() &&
              records[0].reject == aerowx::RejectReason::InvalidUtf8,
              "invalid UTF-8 rejected");
    }
}

void test_missing_marker_recovery() {
    const std::string data =
        "METAR ZBAA REV0100\nFIRST BODY\n"
        "METAR ZBAA REV0101\nSECOND\n=\n";
    const auto records = parse_data(data, 1U);
    check_equal(records.size(), 2U, "recovery record count");
    if (records.size() != 2U) {
        return;
    }
    check(records[0].decision == aerowx::Decision::Rejected &&
          records[0].reject == aerowx::RejectReason::MissingEndMarker,
          "missing marker rejected at next header");
    check(records[1].decision == aerowx::Decision::Accepted,
          "record after recovery accepted");
    check_equal(records[0].reject_offset, records[1].start,
                "recovery anchor is next header start");
}

void test_plain_fast_path_consistency() {
    aerowx::GatewayOptions fast_options;
    fast_options.capture_raw_body = false;
    fast_options.capture_decoded_offsets = false;
    const std::string data =
        "METAR KJFK REV0102\n"
        "WIND \\| \xF0\x9F\x9B\xAB TEMP \\= 12\n"
        "=\n\n"
        "TAF ZSPD REV0103\nSCT \\\\ BKN\n=\n";
    const auto records = parse_data(data, data.size(), fast_options);
    check_equal(records.size(), 2U, "fast path record count");
    if (records.size() == 2U) {
        check(records[0].body ==
                  "WIND | \xF0\x9F\x9B\xAB TEMP = 12",
              "fast path escape and UTF-8 body");
        check(records[1].body == "SCT \\ BKN",
              "fast path escaped backslash body");
    }

    const std::string invalid =
        std::string("METAR ZGGG REV0104\nBODY") + "\xF0" + "\\|TAIL\n=\n";
    const auto rejected = parse_data(invalid, invalid.size(), fast_options);
    check(!rejected.empty() &&
              rejected[0].reject == aerowx::RejectReason::InvalidUtf8,
          "fast path does not hide interrupted UTF-8");
}

void test_out_of_order_chunks() {
    const std::string data =
        "METAR OMDB REV0001\nALPHA BODY\n=\n\n"
        "TAF OMDB REV0002\nBETA BODY\n=\n";
    MemorySink sink;
    aerowx::Gateway gateway(aerowx::GatewayOptions{}, &sink);
    std::string error;
    gateway.receive(0U, reinterpret_cast<const std::uint8_t*>(data.data()), 14U,
                    &error);
    gateway.receive(28U,
                    reinterpret_cast<const std::uint8_t*>(data.data() + 28U),
                    data.size() - 28U, &error);
    gateway.receive(14U,
                    reinterpret_cast<const std::uint8_t*>(data.data() + 14U),
                    14U, &error);
    gateway.finish();
    check(error.empty(), "out-of-order reassembly error");
    check_equal(sink.records.size(), 2U, "out-of-order record count");
    if (sink.records.size() == 2U) {
        check(sink.records[0].body == "ALPHA BODY", "out-of-order first body");
        check(sink.records[1].body == "BETA BODY", "out-of-order second body");
        check(gateway.stats().reorder_peak_bytes > 0U,
              "reorder queued bytes");
    }
}

std::string make_temp_path(std::string& directory, std::string_view name) {
    return directory + "/" + std::string(name);
}

bool run_generated_compare(std::uint64_t count, bool dense, bool corrupt,
                           std::uint32_t seed, std::string& directory) {
    const std::string data =
        make_temp_path(directory, corrupt ? "corrupt.bin" : "normal.bin");
    const std::string reference =
        make_temp_path(directory, corrupt ? "corrupt.ref" : "normal.ref");
    aerowx::GenerateOptions options;
    options.data_path = data;
    options.reference_path = reference;
    options.count = count;
    options.dense = dense;
    options.corrupt = corrupt;
    options.seed = seed;
    const aerowx::GenerateResult generated = aerowx::generate_corpus(options);
    check(generated.ok, "generator completed");
    if (!generated.ok) {
        return false;
    }

    bool all_ok = true;
    const std::vector<aerowx::ChunkProfile> profiles = {
        aerowx::ChunkProfile::Byte,
        aerowx::ChunkProfile::Escape,
        aerowx::ChunkProfile::Utf8,
        aerowx::ChunkProfile::Burst,
        aerowx::ChunkProfile::Junction,
    };
    for (const auto profile : profiles) {
        aerowx::ReferenceCompareSink compare(reference);
        if (!compare.opened()) {
            check(false, "generated reference opens");
            return false;
        }
        aerowx::GatewayOptions gateway_options;
        gateway_options.capture_raw_body = true;
        gateway_options.capture_decoded_offsets = true;
        const aerowx::ProfileResult result = aerowx::run_profile(
            data, profile, reference, gateway_options, &compare);
        const aerowx::CompareResult comparison = compare.finish();
        all_ok = all_ok && result.ok && comparison.differing_records == 0U &&
                 comparison.expected_records == comparison.actual_records &&
                 !comparison.reference_extra && !comparison.actual_extra &&
                 comparison.false_broadcast == 0U &&
                 comparison.false_reject <= 2U;
        if (comparison.differing_records != 0U) {
            char message[160]{};
            std::snprintf(message, sizeof(message),
                          "%s profile differs=%llu first=%llu field=%s",
                          std::string(aerowx::profile_name(profile)).c_str(),
                          static_cast<unsigned long long>(
                              comparison.differing_records),
                          static_cast<unsigned long long>(
                              comparison.first_diff_byte),
                          comparison.first_diff_field.c_str());
            check(false, message);
        }
    }
    return all_ok;
}

void test_generated_truth() {
    char template_path[] = "aerowx-test-XXXXXX";
    const char* created = mkdtemp(template_path);
    if (created == nullptr) {
        check(false, "mkdtemp for integration test");
        return;
    }
    std::string directory(created);
    const bool normal =
        run_generated_compare(80U, false, false, 1234U, directory);
    const bool dense =
        run_generated_compare(60U, true, false, 5678U, directory);
    const bool corrupt =
        run_generated_compare(8U, false, true, 9001U, directory);
    check(normal, "sparse generated truth all profiles");
    check(dense, "dense generated truth all profiles");
    check(corrupt, "corrupt generated truth all profiles");
}

void test_audit_cap() {
    std::string data;
    data.reserve(320000U);
    for (std::uint32_t i = 0; i < 22000U; ++i) {
        char revision[24]{};
        std::snprintf(revision, sizeof(revision), "REV%04u", i);
        data += "METAR ZBAA ";
        data += revision;
        data += "\nBODY";
        data += std::to_string(i);
        data += "\n=\n";
    }

    MemorySink sink;
    aerowx::AuditTrail audit;
    std::vector<aerowx::RecordSink*> sinks = {&sink, &audit};
    aerowx::MultiSink multi(sinks);
    aerowx::Gateway gateway(aerowx::GatewayOptions{}, &multi);
    gateway.receive_in_order(reinterpret_cast<const std::uint8_t*>(data.data()),
                             data.size());
    gateway.finish();
    check_equal(sink.records.size(), 22000U, "audit corpus count");

    char template_path[] = "aerowx-audit-XXXXXX";
    const char* created = mkdtemp(template_path);
    check(created != nullptr, "mkdtemp for audit");
    if (created == nullptr) {
        return;
    }
    const std::string path = std::string(created) + "/audit.jsonl";
    check(audit.write(path, gateway.stats(), gateway.pending()),
          "audit archive written");
    struct stat info {};
    check(stat(path.c_str(), &info) == 0, "audit archive stat");
    check(static_cast<std::uint64_t>(info.st_size) <=
              aerowx::AuditTrail::kArchiveLimit,
          "audit archive under 8 MiB");
    check_equal(audit.retained_details(), 2000U,
                "audit retains latest 2000 after cap");
}

void test_full_size(std::string& directory) {
    const std::string data = make_temp_path(directory, "full.bin");
    const std::string reference = make_temp_path(directory, "full.ref");
    aerowx::GenerateOptions options;
    options.data_path = data;
    options.reference_path = reference;
    options.count = 4800U;
    options.dense = false;
    options.seed = 2026U;
    const aerowx::GenerateResult generated = aerowx::generate_corpus(options);
    check(generated.ok, "full corpus generated");
    check(generated.records >= 4000U && generated.records <= 6000U,
          "full corpus record count range");
    check(generated.bytes >= 24U * 1024U * 1024U,
          "full corpus size at least 24 MiB");

    bool all = true;
    for (const auto profile : {aerowx::ChunkProfile::Byte,
                               aerowx::ChunkProfile::Escape,
                               aerowx::ChunkProfile::Utf8,
                               aerowx::ChunkProfile::Burst,
                               aerowx::ChunkProfile::Junction}) {
        aerowx::ReferenceCompareSink compare(reference);
        aerowx::GatewayOptions gateway_options;
        gateway_options.capture_raw_body = true;
        gateway_options.capture_decoded_offsets = true;
        const aerowx::ProfileResult result = aerowx::run_profile(
            data, profile, reference, gateway_options, &compare);
        const aerowx::CompareResult comparison = compare.finish();
        const bool ok = result.ok && comparison.differing_records == 0U &&
                        comparison.expected_records == comparison.actual_records &&
                        result.stats.pending_after_finish == 0U;
        all = all && ok;
        check(ok, "full-size five-profile zero difference");
    }
    check(all, "full-size aggregate");
}

} // namespace

int main(int argc, char** argv) {
    const bool full =
        argc > 1 && std::string_view(argv[1]) == "--full";
    test_single_and_blank();
    test_duplicates_and_revision_order();
    test_incremental_utf8_and_escape();
    test_rejections();
    test_missing_marker_recovery();
    test_plain_fast_path_consistency();
    test_out_of_order_chunks();
    test_generated_truth();
    test_audit_cap();
    if (full) {
        char template_path[] = "aerowx-full-XXXXXX";
        const char* created = mkdtemp(template_path);
        if (created != nullptr) {
            std::string directory(created);
            test_full_size(directory);
        } else {
            check(false, "mkdtemp for full test");
        }
    }

    std::fprintf(stderr, "%d checks, %d failures\n", checks, failures);
    return failures == 0 ? 0 : 1;
}
