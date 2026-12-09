#include "gsb/runner.hpp"

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <map>
#include <sstream>
#include <stdexcept>
#include <unordered_map>

namespace gsb {
namespace {

using Clock = std::chrono::steady_clock;

std::vector<std::string> split_tabs(const std::string& line) {
    std::vector<std::string> fields;
    std::size_t start = 0;
    for (;;) {
        const std::size_t tab = line.find('\t', start);
        if (tab == std::string::npos) {
            fields.push_back(line.substr(start));
            break;
        }
        fields.push_back(line.substr(start, tab - start));
        start = tab + 1;
    }
    return fields;
}

struct TruthDoc {
    std::uint64_t start{};
    std::uint64_t end{};
    std::string linkage;
    std::uint64_t gap_bytes{};
    std::string buoy;
    std::string station;
    std::string document_id;
};

struct TruthGeneration {
    std::string generation;
    std::string decision;
    std::string reason;
};

struct ExpectedValue {
    std::string value;
    std::string status;
};

std::unordered_map<std::string, TruthDoc>
load_truth_docs(const std::filesystem::path& path) {
    std::unordered_map<std::string, TruthDoc> result;
    if (path.empty()) {
        return result;
    }
    std::ifstream input(path);
    std::string line;
    while (std::getline(input, line)) {
        if (line.empty() || line.front() == '#') {
            continue;
        }
        const auto fields = split_tabs(line);
        if (fields.size() < 9) {
            continue;
        }
        TruthDoc doc;
        doc.start = std::stoull(fields[2]);
        doc.end = std::stoull(fields[3]);
        doc.linkage = fields[4];
        doc.gap_bytes = std::stoull(fields[5]);
        doc.buoy = fields[6];
        doc.station = fields[7];
        doc.document_id = fields[8];
        result.emplace(fields[0] + "\t" + fields[1], std::move(doc));
    }
    return result;
}

std::unordered_map<std::string, TruthGeneration>
load_truth_generations(const std::filesystem::path& path) {
    std::unordered_map<std::string, TruthGeneration> result;
    if (path.empty()) {
        return result;
    }
    std::ifstream input(path);
    std::string line;
    while (std::getline(input, line)) {
        if (line.empty() || line.front() == '#') {
            continue;
        }
        const auto fields = split_tabs(line);
        if (fields.size() < 7) {
            continue;
        }
        TruthGeneration generation;
        generation.generation = fields[4];
        generation.decision = fields[5];
        generation.reason = fields[6];
        result.emplace(fields[0] + "\t" + fields[1] + "\t" + fields[2] + "\t" + fields[3],
                       std::move(generation));
    }
    return result;
}

std::unordered_map<std::string, ExpectedValue>
load_expected_values(const std::filesystem::path& path) {
    std::unordered_map<std::string, ExpectedValue> result;
    if (path.empty()) {
        return result;
    }
    std::ifstream input(path);
    std::string line;
    while (std::getline(input, line)) {
        if (line.empty() || line.front() == '#') {
            continue;
        }
        const auto fields = split_tabs(line);
        if (fields.size() < 7) {
            continue;
        }
        result.emplace(fields[0] + "\t" + fields[1] + "\t" + fields[2] + "\t" + fields[3] +
                           "\t" + fields[4],
                       ExpectedValue{fields[5], fields[6]});
    }
    return result;
}

std::string doc_key(std::string_view source, std::uint64_t seq) {
    return std::string(source) + "\t" + std::to_string(seq);
}

std::string gen_key(std::string_view source, std::uint64_t seq, std::uint32_t occurrence,
                    std::string_view interface_id) {
    return std::string(source) + "\t" + std::to_string(seq) + "\t" +
           std::to_string(occurrence) + "\t" + std::string(interface_id);
}

std::string value_key(std::string_view source, std::uint64_t seq, std::uint32_t occurrence,
                      std::string_view interface_id, std::string_view field) {
    return std::string(source) + "\t" + std::to_string(seq) + "\t" +
           std::to_string(occurrence) + "\t" + std::string(interface_id) + "\t" +
           std::string(field);
}

class ReplaySink final : public Sink {
public:
    ReplaySink(const ReplayOptions& options, std::unordered_map<std::string, TruthDoc> truth_docs,
               std::unordered_map<std::string, TruthGeneration> truth_generations,
               std::unordered_map<std::string, ExpectedValue> expected_values)
        : max_evidence(options.max_evidence),
          truth_docs_(std::move(truth_docs)),
          truth_generations_(std::move(truth_generations)),
          expected_values_(std::move(expected_values)) {
        docs_out_.open(options.output_dir / "docs.tsv");
        gen_out_.open(options.output_dir / "gen.tsv");
        values_out_.open(options.output_dir / "values.tsv");
        pending_out_.open(options.output_dir / "pending.jsonl");
        evidence_out_.open(options.output_dir / "evidence.jsonl");
        mismatches_out_.open(options.output_dir / "mismatches.txt");
        docs_out_ << "# source\tdoc_seq\tstart\tend\tlinkage\tgap_bytes\tbuoy\tstation\t"
                     "document_id\n";
        gen_out_ << "# source\tdoc_seq\toccurrence\tinterface\tgeneration\tdecision\treason\n";
        values_out_ << "# source\tdoc_seq\toccurrence\tinterface\tfield\tvalue\tstatus\n";
    }

    void on_document(const DocumentEvent& event) override {
        ++documents;
        actual_docs_[doc_key(event.source, event.doc_seq)] = event;
        docs_out_ << event.source << '\t' << event.doc_seq << '\t' << event.start << '\t'
                  << event.end << '\t' << event.linkage << '\t' << event.gap_bytes << '\t'
                  << event.buoy << '\t' << event.station << '\t' << event.document_id << '\n';
    }

    void on_sensor(const SensorEvent& event) override {
        if (event.decision == Decision::Boundary) {
            write_evidence(event);
            return;
        }
        ++sensor_decisions;
        ++sensor_counts_[doc_key(event.source, event.doc_seq)];
        actual_generations_[gen_key(event.source, event.doc_seq, event.occurrence,
                                    event.interface_id)] = event;
        gen_out_ << event.source << '\t' << event.doc_seq << '\t' << event.occurrence << '\t'
                 << event.interface_id << '\t' << event.generation << '\t'
                 << decision_name(event.decision) << '\t' << event.reason << '\n';
        write_evidence(event);
    }

    void on_value(const ValueEvent& event) override {
        ++values;
        if (event.status == "valid") {
            ++numeric_fields_completed;
        } else {
            ++numeric_errors;
        }
        actual_values_[value_key(event.source, event.doc_seq, event.occurrence,
                                 event.interface_id, event.field)] = event;
        values_out_ << event.source << '\t' << event.doc_seq << '\t' << event.occurrence << '\t'
                    << event.interface_id << '\t' << event.field << '\t' << event.value << '\t'
                    << event.status << '\n';
    }

    void on_pending(const PendingEvent& event) override {
        ++pending_snapshots;
        pending_fields += event.fields.size();
        if (!event.invariant_ok) {
            ++pending_invariant_failures;
        }
        pending_out_ << "{\"source\":\"" << json_escape(event.source) << "\",\"doc_seq\":"
                     << event.doc_seq << ",\"document_id\":\"" << json_escape(event.document_id)
                     << "\",\"start\":" << event.start << ",\"received_end\":"
                     << event.received_end << ",\"interfaces\":[";
        for (std::size_t i = 0; i < event.interfaces.size(); ++i) {
            if (i != 0) {
                pending_out_ << ',';
            }
            pending_out_ << '"' << json_escape(event.interfaces[i]) << '"';
        }
        pending_out_ << "],\"fields\":[";
        for (std::size_t i = 0; i < event.fields.size(); ++i) {
            if (i != 0) {
                pending_out_ << ',';
            }
            const auto& field = event.fields[i];
            pending_out_ << "{\"interface\":\"" << json_escape(field.interface_id)
                         << "\",\"field\":\"" << json_escape(field.field) << "\",\"tail\":\""
                         << json_escape(field.tail) << "\",\"start\":" << field.start
                         << ",\"end\":" << field.end << '}';
        }
        pending_out_ << "],\"completed\":" << event.completed
                     << ",\"started\":" << event.started << ",\"invariant_ok\":";
        pending_out_ << (event.invariant_ok ? "true" : "false") << "}\n";
    }

    void on_diagnostic(const DiagnosticEvent& event) override {
        if (event.kind == "malformed-tag" || event.kind == "sensor-without-interface" ||
            event.kind == "field-outside-sensor" || event.kind == "unexpected-root" ||
            event.kind == "unexpected-document-tag") {
            ++malformed_tags;
        }
        if (event.kind == "unmatched-close-tag" || event.kind == "unmatched-sensor-close") {
            ++unmatched_close_tags;
        }
    }

    void finalize() {
        for (const auto& [key, expected] : truth_docs_) {
            const auto found = actual_docs_.find(key);
            if (found == actual_docs_.end()) {
                ++boundary_mismatches;
                mismatches_out_ << "missing-document\t" << key << '\n';
                continue;
            }
            const auto& actual = found->second;
            if (actual.start != expected.start || actual.end != expected.end ||
                actual.linkage != expected.linkage ||
                actual.gap_bytes != expected.gap_bytes || actual.buoy != expected.buoy ||
                actual.station != expected.station ||
                actual.document_id != expected.document_id) {
                ++boundary_mismatches;
                mismatches_out_ << "document-mismatch\t" << key << '\n';
            }
        }
        for (const auto& [key, actual] : actual_docs_) {
            (void)actual;
            if (truth_docs_.find(key) == truth_docs_.end()) {
                ++boundary_mismatches;
                mismatches_out_ << "extra-document\t" << key << '\n';
            }
        }

        std::unordered_map<std::string, std::uint64_t> expected_sensor_counts;
        for (const auto& [key, expected] : truth_generations_) {
            (void)expected;
            const auto fields = split_tabs(key);
            const std::string document = fields[0] + "\t" + fields[1];
            ++expected_sensor_counts[document];
        }
        for (const auto& [document, expected_count] : expected_sensor_counts) {
            const auto found = sensor_counts_.find(document);
            const std::uint64_t actual_count =
                found == sensor_counts_.end() ? 0 : found->second;
            if (actual_count != expected_count) {
                ++sensor_count_mismatches;
                mismatches_out_ << "sensor-count\t" << document << '\t' << actual_count
                                << '\t' << expected_count << '\n';
            }
        }
        for (const auto& [document, actual_count] : sensor_counts_) {
            (void)actual_count;
            if (expected_sensor_counts.find(document) == expected_sensor_counts.end()) {
                ++sensor_count_mismatches;
                mismatches_out_ << "unexpected-sensor-document\t" << document << '\n';
            }
        }

        std::unordered_map<std::string, std::uint64_t> source_errors;
        std::unordered_map<std::string, std::uint64_t> interface_errors;
        for (const auto& [key, expected] : truth_generations_) {
            const auto found = actual_generations_.find(key);
            if (found == actual_generations_.end()) {
                ++generation_mismatches;
                const auto fields = split_tabs(key);
                ++source_errors[fields[0]];
                ++interface_errors[fields[3]];
                mismatches_out_ << "missing-generation\t" << key << '\n';
                continue;
            }
            const auto& actual = found->second;
            if (actual.generation != expected.generation ||
                std::string(decision_name(actual.decision)) != expected.decision ||
                actual.reason != expected.reason) {
                ++generation_mismatches;
                const auto fields = split_tabs(key);
                ++source_errors[fields[0]];
                ++interface_errors[fields[3]];
                if (actual.decision == Decision::Continuation && expected.decision == "reset") {
                    ++false_continuations;
                }
                if (actual.decision == Decision::Reset && expected.decision == "continuation") {
                    ++false_resets;
                }
                mismatches_out_ << "generation-mismatch\t" << key << '\n';
            }
        }
        for (const auto& [key, actual] : actual_generations_) {
            (void)actual;
            if (truth_generations_.find(key) == truth_generations_.end()) {
                ++extra_sensors;
                mismatches_out_ << "extra-generation\t" << key << '\n';
            }
        }
        for (const auto& [source, count] : source_errors) {
            (void)source;
            max_source_generation_errors = std::max(max_source_generation_errors, count);
        }
        for (const auto& [interface_id, count] : interface_errors) {
            (void)interface_id;
            max_interface_generation_errors =
                std::max(max_interface_generation_errors, count);
        }

        for (const auto& [key, expected] : expected_values_) {
            const auto found = actual_values_.find(key);
            if (found == actual_values_.end() || found->second.value != expected.value ||
                found->second.status != expected.status) {
                ++numeric_errors;
                mismatches_out_ << "value-mismatch\t" << key << '\n';
            }
        }

        for (std::size_t i = 0; i < chunk_durations_.size(); ++i) {
            const auto duration = static_cast<std::uint64_t>(
                std::chrono::duration_cast<std::chrono::nanoseconds>(chunk_durations_[i]).count());
            max_chunk_ns = std::max(max_chunk_ns, duration);
        }
        if (!chunk_durations_.empty()) {
            std::sort(chunk_durations_.begin(), chunk_durations_.end());
            const std::size_t rank = static_cast<std::size_t>(
                std::ceil(0.99 * static_cast<double>(chunk_durations_.size())));
            const std::size_t index = rank == 0 ? 0 : rank - 1;
            p99_chunk_ns = static_cast<std::uint64_t>(
                std::chrono::duration_cast<std::chrono::nanoseconds>(
                    chunk_durations_[std::min(index, chunk_durations_.size() - 1)]).count());
        }
        for (const auto& record : evidence_archive_) {
            write_evidence_json(record.event);
        }
        evidence_stored = evidence_archive_.size();
        docs_out_.flush();
        gen_out_.flush();
        values_out_.flush();
        pending_out_.flush();
        evidence_out_.flush();
        mismatches_out_.flush();
    }

    void record_chunk_duration(std::chrono::steady_clock::duration duration) {
        chunk_durations_.push_back(duration);
    }

    std::unordered_map<std::string, DocumentEvent> actual_docs_;
    std::unordered_map<std::string, SensorEvent> actual_generations_;
    std::unordered_map<std::string, ValueEvent> actual_values_;
    std::unordered_map<std::string, std::uint64_t> sensor_counts_;
    std::size_t max_evidence{};
    std::uint64_t documents{};
    std::uint64_t sensor_decisions{};
    std::uint64_t values{};
    std::uint64_t numeric_fields_completed{};
    std::uint64_t numeric_errors{};
    std::uint64_t pending_snapshots{};
    std::uint64_t pending_fields{};
    std::uint64_t pending_invariant_failures{};
    std::uint64_t malformed_tags{};
    std::uint64_t unmatched_close_tags{};
    std::uint64_t evidence_stored{};
    std::uint64_t evidence_dropped{};
    std::uint64_t boundary_mismatches{};
    std::uint64_t sensor_count_mismatches{};
    std::uint64_t generation_mismatches{};
    std::uint64_t false_continuations{};
    std::uint64_t false_resets{};
    std::uint64_t extra_sensors{};
    std::uint64_t max_source_generation_errors{};
    std::uint64_t max_interface_generation_errors{};
    std::uint64_t p99_chunk_ns{};
    std::uint64_t max_chunk_ns{};

private:
    struct EvidenceRecord {
        SensorEvent event;
        bool prioritized{};
    };

    void write_evidence(const SensorEvent& event) {
        const bool prioritized =
            event.decision == Decision::Boundary || event.decision == Decision::Reset;
        if (evidence_archive_.size() >= max_evidence) {
            if (!prioritized) {
                ++evidence_dropped;
                return;
            }
            const auto victim = std::find_if(
                evidence_archive_.begin(), evidence_archive_.end(),
                [](const EvidenceRecord& record) { return !record.prioritized; });
            if (victim == evidence_archive_.end()) {
                ++evidence_dropped;
                return;
            }
            evidence_archive_.erase(victim);
            ++evidence_dropped;
        }
        evidence_archive_.push_back({event, prioritized});
    }

    void write_evidence_json(const SensorEvent& event) {
        evidence_out_ << "{\"source\":\"" << json_escape(event.source) << "\",\"doc_seq\":"
                      << event.doc_seq << ",\"document_id\":\""
                      << json_escape(event.document_id) << "\",\"start\":" << event.start
                      << ",\"received_end\":" << event.end << ",\"interface\":\""
                      << json_escape(event.interface_id) << "\",\"generation\":\""
                      << json_escape(event.generation) << "\",\"decision\":\""
                      << decision_name(event.decision) << "\",\"reason\":\""
                      << json_escape(event.reason) << "\",\"pending_field\":\""
                      << json_escape(event.pending_field) << "\",\"tail\":\""
                      << json_escape(event.tail) << "\",\"anomaly\":";
        evidence_out_ << (event.anomaly ? "true" : "false") << "}\n";
    }

    std::unordered_map<std::string, TruthDoc> truth_docs_;
    std::unordered_map<std::string, TruthGeneration> truth_generations_;
    std::unordered_map<std::string, ExpectedValue> expected_values_;
    std::vector<EvidenceRecord> evidence_archive_;
    std::vector<std::chrono::steady_clock::duration> chunk_durations_;
    std::ofstream docs_out_;
    std::ofstream gen_out_;
    std::ofstream values_out_;
    std::ofstream pending_out_;
    std::ofstream evidence_out_;
    std::ofstream mismatches_out_;
};

std::map<std::string, std::string> load_streams(const std::filesystem::path& directory) {
    std::map<std::string, std::string> streams;
    if (!std::filesystem::exists(directory)) {
        throw std::runtime_error("stream directory does not exist: " + directory.string());
    }
    for (const auto& entry : std::filesystem::directory_iterator(directory)) {
        if (!entry.is_regular_file() || entry.path().extension() != ".bin") {
            continue;
        }
        std::ifstream input(entry.path(), std::ios::binary);
        std::string data((std::istreambuf_iterator<char>(input)),
                         std::istreambuf_iterator<char>());
        streams.emplace(entry.path().stem().string(), std::move(data));
    }
    if (streams.empty()) {
        throw std::runtime_error("no .bin streams in " + directory.string());
    }
    return streams;
}

}  // namespace

std::vector<ChunkEvent> load_chunks(const std::filesystem::path& path) {
    std::vector<ChunkEvent> chunks;
    std::ifstream input(path);
    if (!input) {
        throw std::runtime_error("cannot open chunk plan: " + path.string());
    }
    std::string line;
    while (std::getline(input, line)) {
        if (line.empty() || line.front() == '#') {
            continue;
        }
        const auto fields = split_tabs(line);
        if (fields.size() < 5) {
            continue;
        }
        ChunkEvent event;
        event.kind = static_cast<char>(fields[0].empty() ? 'C' : fields[0][0]);
        event.seq = std::stoull(fields[1]);
        event.source = fields[2];
        event.offset = std::stoull(fields[3]);
        event.length = std::stoull(fields[4]);
        chunks.push_back(std::move(event));
    }
    return chunks;
}

ReplaySummary replay_run(const ReplayOptions& options) {
    std::filesystem::create_directories(options.output_dir);

    const auto streams = load_streams(options.streams_dir);
    const auto chunks = load_chunks(options.chunks_file);
    const auto truth_docs = load_truth_docs(options.truth_docs);
    const auto truth_generations = load_truth_generations(options.truth_gen);
    const auto expected_values = load_expected_values(options.reference_values);

    ReplaySink sink(options, truth_docs, truth_generations, expected_values);
    MultiplexIngest ingest(sink, IngestOptions{options.max_evidence, true});

    std::uint64_t input_bytes = 0;
    std::uint64_t input_digest = 0xcbf29ce484222325ULL;
    for (const auto& [source, data] : streams) {
        (void)source;
        input_bytes += data.size();
        input_digest = fnv1a64(data, input_digest);
    }
    std::uint64_t chunks_digest = 0xcbf29ce484222325ULL;
    for (const auto& chunk : chunks) {
        const std::string canonical =
            std::string(1, chunk.kind) + "\t" + std::to_string(chunk.seq) + "\t" +
            chunk.source + "\t" + std::to_string(chunk.offset) + "\t" +
            std::to_string(chunk.length);
        chunks_digest = fnv1a64(canonical, chunks_digest);
    }

    std::uint64_t chunk_events = 0;
    std::uint64_t snapshot_events = 0;
    const auto start = Clock::now();
    for (const auto& chunk : chunks) {
        if (chunk.kind == 'S') {
            ++snapshot_events;
            ingest.snapshot(chunk.source);
            continue;
        }
        const auto source = streams.find(chunk.source);
        if (source == streams.end()) {
            throw std::runtime_error("unknown source in chunk plan: " + chunk.source);
        }
        if (chunk.offset > source->second.size() ||
            chunk.length > source->second.size() - chunk.offset) {
            throw std::runtime_error("chunk range outside stream: " + chunk.source);
        }
        ++chunk_events;
        const auto chunk_start = Clock::now();
        ingest.feed(chunk.source,
                    std::string_view(source->second).substr(chunk.offset, chunk.length));
        sink.record_chunk_duration(Clock::now() - chunk_start);
    }
    ingest.finish();
    const auto elapsed = Clock::now() - start;
    sink.finalize();

    ReplaySummary summary;
    summary.label = options.label;
    summary.streams = streams.size();
    summary.input_bytes = input_bytes;
    summary.input_digest = input_digest;
    summary.chunks_digest = chunks_digest;
    summary.chunk_events = chunk_events;
    summary.snapshot_events = snapshot_events;
    summary.elapsed_ns = static_cast<std::uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(elapsed).count());
    summary.throughput_mib_s =
        summary.elapsed_ns == 0
            ? 0.0
            : (static_cast<double>(input_bytes) / (1024.0 * 1024.0)) /
                  (static_cast<double>(summary.elapsed_ns) / 1e9);
    summary.p99_chunk_ns_upper = sink.p99_chunk_ns;
    summary.max_chunk_ns = sink.max_chunk_ns;
    summary.peak_rss_bytes = peak_rss_bytes();
    summary.completed_docs = sink.documents;
    summary.expected_docs = truth_docs.size();
    summary.expected_sensor_decisions = truth_generations.size();
    summary.boundary_mismatches = sink.boundary_mismatches;
    summary.sensor_count_mismatches = sink.sensor_count_mismatches;
    summary.generation_mismatches = sink.generation_mismatches;
    summary.false_continuations = sink.false_continuations;
    summary.false_resets = sink.false_resets;
    summary.extra_sensors = sink.extra_sensors;
    summary.max_source_generation_errors = sink.max_source_generation_errors;
    summary.max_interface_generation_errors = sink.max_interface_generation_errors;
    summary.pending_snapshots = sink.pending_snapshots;
    summary.pending_fields = sink.pending_fields;
    summary.pending_invariant_failures = sink.pending_invariant_failures;
    summary.final_pending_docs = ingest.open_documents();
    summary.evidence_stored = sink.evidence_stored;
    summary.evidence_dropped = sink.evidence_dropped;
    summary.malformed_tags = sink.malformed_tags;
    summary.unmatched_close_tags = sink.unmatched_close_tags;
    summary.numeric_errors = sink.numeric_errors;
    summary.numeric_fields_completed = sink.numeric_fields_completed;

    for (const auto& entry : streams) {
        const auto counters = ingest.counters(entry.first);
        summary.pending_invariant_failures += counters.pending_invariant_failures;
        summary.malformed_tags += counters.malformed_tags;
        summary.unmatched_close_tags += counters.unmatched_close_tags;
    }

    const bool docs_ok = truth_docs.empty() || summary.completed_docs == truth_docs.size();
    summary.boundary_consistency =
        truth_docs.empty()
            ? 1.0
            : std::max(0.0, 1.0 - static_cast<double>(summary.boundary_mismatches) /
                                      static_cast<double>(truth_docs.size()));
    summary.generation_consistency =
        truth_generations.empty()
            ? 1.0
            : std::max(0.0, 1.0 - static_cast<double>(summary.generation_mismatches) /
                                      static_cast<double>(truth_generations.size()));
    summary.ok = docs_ok && summary.boundary_mismatches == 0 &&
                 summary.sensor_count_mismatches == 0 && summary.generation_mismatches == 0 &&
                 summary.false_continuations == 0 && summary.false_resets == 0 &&
                 summary.extra_sensors == 0 && summary.pending_invariant_failures == 0 &&
                 summary.final_pending_docs == 0 && summary.malformed_tags == 0 &&
                 summary.unmatched_close_tags == 0 && summary.numeric_errors == 0;

    std::ofstream summary_out(options.output_dir / "summary.json");
    write_summary_json(summary, summary_out);
    return summary;
}

void reproduce_fixture(const std::filesystem::path& fixture_dir,
                       const std::filesystem::path& output_dir,
                       std::size_t max_evidence,
                       bool keep_existing_inputs) {
    (void)keep_existing_inputs;
    static constexpr std::array<std::string_view, 6> modes = {
        "whole", "byte", "half-tag", "numeric", "chinese", "ultra"};
    for (const auto mode : modes) {
        ReplayOptions options;
        options.streams_dir = fixture_dir / "streams";
        options.chunks_file = fixture_dir / "scenarios" / std::string(mode) / "chunks.tsv";
        options.output_dir = output_dir / std::string(mode);
        options.truth_docs = fixture_dir / "truth_docs.tsv";
        options.truth_gen = fixture_dir / "truth_gen.tsv";
        options.reference_values = output_dir / "whole" / "values.tsv";
        options.label = std::string(mode);
        options.max_evidence = max_evidence;
        if (mode == "whole") {
            options.reference_values.clear();
        }
        const auto summary = replay_run(options);
        if (!summary.ok) {
            throw std::runtime_error("split mode failed conformance: " + std::string(mode));
        }
    }
}

}  // namespace gsb
