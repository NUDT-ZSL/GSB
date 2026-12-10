#pragma once

#include "aerowx/model.hpp"

#include <cstdint>
#include <cstdio>
#include <fstream>
#include <string>
#include <vector>

namespace aerowx {

struct RefRecord {
    std::uint64_t sequence = 0;
    std::uint64_t start = 0;
    std::uint64_t end = 0;
    std::uint64_t header_end = 0;
    std::uint64_t body_start = 0;
    std::uint64_t body_end = 0;
    std::uint64_t marker_offset = 0;
    std::uint64_t revision_offset = 0;
    std::uint64_t duplicate_of = 0;
    std::uint64_t reject_offset = 0;
    bool has_duplicate = false;
    bool has_reject_offset = false;
    std::string type;
    std::string station;
    std::string revision;
    std::string decision;
    std::string reject;
    std::string body;
    std::string raw_body;
};

class ReferenceReader {
public:
    explicit ReferenceReader(const std::string& path);

    bool is_open() const;
    bool next(RefRecord& out, std::string* error = nullptr);
    std::uint64_t consumed() const;
    const std::string& error() const;

private:
    std::ifstream stream_;
    std::string pending_error_;
    std::uint64_t consumed_ = 0;
};

bool read_reference_boundaries(const std::string& path,
                               std::vector<std::uint64_t>& boundaries,
                               std::string* error);

struct CompareResult {
    std::uint64_t expected_records = 0;
    std::uint64_t actual_records = 0;
    std::uint64_t differing_records = 0;
    std::uint64_t first_diff_byte = 0;
    bool has_first_diff = false;
    bool reference_extra = false;
    bool actual_extra = false;
    std::uint64_t expected_accepted = 0;
    std::uint64_t expected_duplicates = 0;
    std::uint64_t expected_rejected = 0;
    std::uint64_t false_broadcast = 0;
    std::uint64_t false_reject = 0;
    std::string first_diff_field;
    std::vector<std::string> sample_differences;
};

class ReferenceCompareSink : public RecordSink {
public:
    explicit ReferenceCompareSink(const std::string& path);

    void on_record(const Record& record) override;
    CompareResult finish();
    bool opened() const;

private:
    void mark_difference(const Record& record, std::uint64_t offset,
                         const std::string& field, const std::string& detail);

    ReferenceReader reader_;
    CompareResult result_;
    bool done_ = false;
};

} // namespace aerowx
