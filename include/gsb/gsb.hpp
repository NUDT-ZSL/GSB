#pragma once

#include <cstddef>
#include <cstdint>
#include <functional>
#include <memory>
#include <span>
#include <string>
#include <string_view>
#include <vector>

namespace gsb {

enum class Decision {
    First,
    Continuation,
    Reset,
    Boundary,
};

struct DocumentEvent {
    std::string source;
    std::uint64_t doc_seq{};
    std::uint64_t start{};
    std::uint64_t end{};
    std::string linkage;
    std::uint64_t gap_bytes{};
    std::string buoy;
    std::string station;
    std::string document_id;
};

struct SensorEvent {
    std::string source;
    std::uint64_t doc_seq{};
    std::uint64_t start{};
    std::uint64_t end{};
    std::string document_id;
    std::uint32_t occurrence{};
    std::string interface_id;
    std::string generation;
    Decision decision{};
    std::string reason;
    std::string pending_field;
    std::string tail;
    bool anomaly{};
};

struct ValueEvent {
    std::string source;
    std::uint64_t doc_seq{};
    std::uint32_t occurrence{};
    std::string interface_id;
    std::string field;
    std::string value;
    std::string status;
};

struct PendingFieldEvent {
    std::string interface_id;
    std::string field;
    std::string tail;
    std::uint64_t start{};
    std::uint64_t end{};
};

struct PendingEvent {
    std::string source;
    std::uint64_t doc_seq{};
    std::string document_id;
    std::uint64_t start{};
    std::uint64_t received_end{};
    std::vector<std::string> interfaces;
    std::vector<PendingFieldEvent> fields;
    std::uint64_t completed{};
    std::uint64_t started{};
    bool invariant_ok{true};
};

struct DiagnosticEvent {
    std::string source;
    std::uint64_t offset{};
    std::string kind;
    std::string detail;
};

class Sink {
public:
    virtual ~Sink() = default;
    virtual void on_document(const DocumentEvent&) {}
    virtual void on_sensor(const SensorEvent&) {}
    virtual void on_value(const ValueEvent&) {}
    virtual void on_pending(const PendingEvent&) {}
    virtual void on_diagnostic(const DiagnosticEvent&) {}
};

struct SourceCounters {
    std::uint64_t received_bytes{};
    std::uint64_t completed_docs{};
    std::uint64_t started_docs{};
    std::uint64_t sensor_decisions{};
    std::uint64_t values_completed{};
    std::uint64_t pending_fields{};
    std::uint64_t pending_invariant_failures{};
    std::uint64_t malformed_tags{};
    std::uint64_t unmatched_close_tags{};
    std::uint64_t numeric_errors{};
};

class StreamParser {
public:
    StreamParser(std::string source, Sink& sink);
    StreamParser(StreamParser&&) noexcept;
    StreamParser& operator=(StreamParser&&) noexcept;
    ~StreamParser();

    void feed(std::string_view bytes);
    void feed_byte(char byte);
    void snapshot();
    void finish();

    const std::string& source() const;
    const SourceCounters& counters() const;
    bool document_open() const;
    std::uint64_t received_bytes() const;
    std::uint64_t completed_docs() const;

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

struct IngestOptions {
    std::size_t max_evidence{65536};
    bool capture_values{true};
};

class MultiplexIngest {
public:
    MultiplexIngest(Sink& sink, IngestOptions options = {});
    ~MultiplexIngest();

    void feed(std::string_view source, std::string_view bytes);
    void feed_byte(std::string_view source, char byte);
    void snapshot();
    void snapshot(std::string_view source);
    void snapshot_all();
    void finish();

    SourceCounters counters(std::string_view source) const;
    std::size_t open_documents() const;
    std::size_t source_count() const;

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

std::string_view decision_name(Decision decision);
std::string_view reason_name(Decision decision);
bool is_valid_number(std::string_view text);
std::uint64_t fnv1a64(std::string_view bytes, std::uint64_t seed = 0xcbf29ce484222325ULL);
std::uint64_t peak_rss_bytes();

}  // namespace gsb
